"""Leg elk Zigbee2MQTT-bericht van de Quooker-stekker vast in VictoriaMetrics.

De HA Recorder en de InfluxDB-koppeling bewaren alleen statuswijzigingen per
entiteit. Daardoor ontbreken herhaalde, gelijke waarden en krijgen spanning,
stroom en vermogen elk een eigen tijdstempel. Deze app luistert direct naar het
z2m-topic en schrijft per bericht één regel met alle meetwaarden op één
tijdstempel (ontvangstmoment in AppDaemon, ms-resolutie).

Metrics in VictoriaMetrics: ``<measurement>_<veld>``, standaard
``z2m_quooker_voltage``, ``_current``, ``_power``, ``_energy``,
``_linkquality`` en ``_state`` (1 = aan), met label ``db="z2m_logger"``.

Robuustheid:
- Schrijven gebeurt in een eigen thread; de MQTT-callback zet alleen een
  tijdstempel en voegt een regel toe aan een begrensde buffer.
- Bij uitval van VictoriaMetrics blijven regels in de buffer en worden ze later
  in volgorde nagestuurd. De buffer houdt standaard 100 000 regels vast
  (ruim 9 uur bij ~3 berichten per seconde).
- Bij stoppen en tijdens een storing worden onverzonden regels naar een
  spoolbestand geschreven; bij de volgende start worden ze nagestuurd.
- Verlies (bufferoverloop, door VictoriaMetrics geweigerde regels) en gaten in
  de berichtenstroom (ook over een herstart heen) worden gelogd.
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from base64 import b64encode
from collections import deque
from pathlib import Path
from typing import Callable

import appdaemon.plugins.hass.hassapi as hass

MEETVELDEN = ("voltage", "current", "power", "energy")
EXTRA_VELDEN = ("linkquality",)
STATE_WAARDEN = {"ON": 1.0, "OFF": 0.0}


class PermanenteSchrijffout(Exception):
    """VictoriaMetrics weigert de data zelf (HTTP 400); opnieuw proberen helpt niet."""


def parse_bericht(payload: str | bytes) -> dict[str, float] | None:
    """Haal de numerieke meetwaarden uit een z2m-payload.

    Geeft ``None`` als het geen JSON-object is of als er geen enkele meetwaarde
    (spanning, stroom, vermogen, energie) in staat.
    """
    if isinstance(payload, bytes):
        payload = payload.decode("utf-8", errors="replace")
    try:
        data = json.loads(payload)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None

    velden: dict[str, float] = {}
    for naam in MEETVELDEN + EXTRA_VELDEN:
        waarde = data.get(naam)
        if isinstance(waarde, bool) or not isinstance(waarde, (int, float)):
            continue
        velden[naam] = float(waarde)
    if not any(naam in velden for naam in MEETVELDEN):
        return None
    state = data.get("state")
    if isinstance(state, str) and state.upper() in STATE_WAARDEN:
        velden["state"] = STATE_WAARDEN[state.upper()]
    return velden


def _escape(tekst: str) -> str:
    return tekst.replace("\\", "\\\\").replace(",", "\\,").replace("=", "\\=").replace(" ", "\\ ")


def _getal(waarde: float) -> str:
    if float(waarde).is_integer():
        return str(int(waarde))
    return repr(float(waarde))


def influx_regel(measurement: str, tags: dict[str, str], velden: dict[str, float], ts_ms: int) -> str:
    """Bouw één InfluxDB-line-protocolregel met tijdstempel in nanoseconden."""
    kop = _escape(measurement)
    for sleutel, waarde in sorted(tags.items()):
        kop += f",{_escape(str(sleutel))}={_escape(str(waarde))}"
    veldtekst = ",".join(f"{_escape(k)}={_getal(v)}" for k, v in velden.items())
    return f"{kop} {veldtekst} {int(ts_ms) * 1_000_000}"


def lees_secret(pad: Path | str, sleutel: str) -> str:
    """Lees één waarde uit een HA ``secrets.yaml`` zonder hem te loggen."""
    import yaml

    data = yaml.safe_load(Path(pad).read_text(encoding="utf-8")) or {}
    if sleutel not in data:
        raise KeyError(f"{sleutel} ontbreekt in {pad}")
    return str(data[sleutel])


class Regelbuffer:
    """Thread-veilige, begrensde FIFO; bij overloop verdwijnt de oudste regel."""

    def __init__(self, max_regels: int) -> None:
        self._regels: deque[str] = deque()
        self._max = max(1, int(max_regels))
        self._lock = threading.Lock()
        self._verloren = 0

    def toevoegen(self, regel: str) -> None:
        with self._lock:
            self._regels.append(regel)
            while len(self._regels) > self._max:
                self._regels.popleft()
                self._verloren += 1

    def vooraan_laden(self, regels: list[str]) -> None:
        with self._lock:
            self._regels.extendleft(reversed(regels))
            while len(self._regels) > self._max:
                self._regels.popleft()
                self._verloren += 1

    def neem(self, max_n: int) -> list[str]:
        with self._lock:
            return [self._regels[i] for i in range(min(max_n, len(self._regels)))]

    def bevestig(self, n: int) -> None:
        with self._lock:
            for _ in range(min(n, len(self._regels))):
                self._regels.popleft()

    def snapshot(self) -> list[str]:
        with self._lock:
            return list(self._regels)

    def haal_verloren(self) -> int:
        with self._lock:
            verloren, self._verloren = self._verloren, 0
            return verloren

    def __len__(self) -> int:
        with self._lock:
            return len(self._regels)


def _schrijf_atomair(pad: Path, tekst: str) -> None:
    pad.parent.mkdir(parents=True, exist_ok=True)
    tijdelijk = pad.with_suffix(pad.suffix + ".tmp")
    tijdelijk.write_text(tekst, encoding="utf-8")
    os.replace(tijdelijk, pad)


class LoggerKern:
    """Logica zonder AppDaemon: parsen, bufferen, versturen, spoolen en gaten melden."""

    def __init__(
        self,
        *,
        verzend: Callable[[str], None],
        log: Callable[..., None],
        measurement: str,
        tags: dict[str, str],
        max_regels: int,
        gat_drempel_s: float,
        spool_pad: Path | str,
        status_pad: Path | str,
        batch_regels: int = 5000,
        spool_interval_s: float = 30.0,
        klok: Callable[[], float] = time.time,
    ) -> None:
        self._verzend = verzend
        self._log = log
        self._measurement = measurement
        self._tags = dict(tags)
        self._buffer = Regelbuffer(max_regels)
        self._gat_drempel_ms = float(gat_drempel_s) * 1000
        self._spool_pad = Path(spool_pad)
        self._status_pad = Path(status_pad)
        self._batch = int(batch_regels)
        self._spool_interval_s = float(spool_interval_s)
        self._klok = klok
        self._vorige_ts_ms: int | None = None
        self._storing_sinds: float | None = None
        self._laatste_spool: float | None = None
        self._flush_lock = threading.Lock()

    # -- levenscyclus ----------------------------------------------------------

    def start(self, nu_ms: int) -> None:
        """Laad gespoolde regels en meld het gat sinds het laatst vastgelegde bericht."""
        if self._spool_pad.exists():
            regels = [r for r in self._spool_pad.read_text(encoding="utf-8").splitlines() if r.strip()]
            self._buffer.vooraan_laden(regels)
            self._log(f"{len(regels)} onverzonden regels uit {self._spool_pad} geladen.")
        laatste = self._lees_status()
        if laatste is not None:
            self._vorige_ts_ms = laatste
            gat_ms = nu_ms - laatste
            if gat_ms > self._gat_drempel_ms:
                self._log(
                    f"Gat in de vastlegging: laatste bericht {gat_ms / 1000:.1f} s voor deze start.",
                    level="WARNING",
                )

    def stop(self) -> None:
        """Probeer nog één keer te versturen en spool wat overblijft."""
        self.flush()
        if len(self._buffer):
            self._spool()
            self._log(f"Gestopt met {len(self._buffer)} onverzonden regels; bewaard in {self._spool_pad}.", level="WARNING")
        self._schrijf_status()

    # -- berichten -----------------------------------------------------------

    def bij_bericht(self, payload: str | bytes, ts_ms: int) -> bool:
        velden = parse_bericht(payload)
        if velden is None:
            return False
        if self._vorige_ts_ms is not None and ts_ms - self._vorige_ts_ms > self._gat_drempel_ms:
            self._log(
                f"Gat in de berichtenstroom: {(ts_ms - self._vorige_ts_ms) / 1000:.1f} s geen bericht ontvangen.",
                level="WARNING",
            )
        self._vorige_ts_ms = ts_ms
        self._buffer.toevoegen(influx_regel(self._measurement, self._tags, velden, ts_ms))
        return True

    # -- versturen -----------------------------------------------------------

    def flush(self) -> int:
        """Verstuur de buffer in batches. Geeft het aantal verstuurde regels terug."""
        with self._flush_lock:
            verstuurd = 0
            while True:
                batch = self._buffer.neem(self._batch)
                if not batch:
                    break
                try:
                    self._verzend("\n".join(batch) + "\n")
                except PermanenteSchrijffout as fout:
                    self._buffer.bevestig(len(batch))
                    self._log(f"VictoriaMetrics weigerde {len(batch)} regels; verloren: {fout}", level="ERROR")
                    continue
                except Exception as fout:  # noqa: BLE001 - elke andere fout is tijdelijk
                    self._bij_storing(fout)
                    break
                self._buffer.bevestig(len(batch))
                verstuurd += len(batch)
                if self._storing_sinds is not None:
                    duur = self._klok() - self._storing_sinds
                    self._log(f"Schrijven naar VictoriaMetrics hersteld na {duur:.0f} s; achterstand wordt nagestuurd.")
                    self._storing_sinds = None
                    self._laatste_spool = None

            verloren = self._buffer.haal_verloren()
            if verloren:
                self._log(f"Buffer vol: {verloren} oudste regels verloren.", level="ERROR")
            if not len(self._buffer) and self._spool_pad.exists():
                self._spool_pad.unlink()
            if verstuurd:
                self._schrijf_status()
            return verstuurd

    def _bij_storing(self, fout: Exception) -> None:
        nu = self._klok()
        if self._storing_sinds is None:
            self._storing_sinds = nu
            self._log(
                f"Schrijven naar VictoriaMetrics mislukt ({fout}); regels blijven gebufferd.",
                level="WARNING",
            )
        if self._laatste_spool is None or nu - self._laatste_spool >= self._spool_interval_s:
            self._spool()
            self._laatste_spool = nu

    # -- bestanden -----------------------------------------------------------

    def _spool(self) -> None:
        regels = self._buffer.snapshot()
        try:
            _schrijf_atomair(self._spool_pad, "\n".join(regels) + ("\n" if regels else ""))
        except OSError as fout:
            self._log(f"Spoolbestand {self._spool_pad} schrijven mislukt: {fout}", level="ERROR")

    def _schrijf_status(self) -> None:
        if self._vorige_ts_ms is None:
            return
        try:
            _schrijf_atomair(self._status_pad, json.dumps({"laatste_ts_ms": self._vorige_ts_ms}))
        except OSError as fout:
            self._log(f"Statusbestand {self._status_pad} schrijven mislukt: {fout}", level="ERROR")

    def _lees_status(self) -> int | None:
        try:
            return int(json.loads(self._status_pad.read_text(encoding="utf-8"))["laatste_ts_ms"])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    @property
    def gebufferd(self) -> int:
        return len(self._buffer)


def maak_verzender(url: str, gebruiker: str, wachtwoord: str, db: str, timeout_s: float) -> Callable[[str], None]:
    """POST naar het InfluxDB-endpoint ``/write`` van VictoriaMetrics."""
    doel = f"{url.rstrip('/')}/write?db={db}"
    auth = "Basic " + b64encode(f"{gebruiker}:{wachtwoord}".encode()).decode()

    def verzend(body: str) -> None:
        verzoek = urllib.request.Request(
            doel,
            data=body.encode("utf-8"),
            method="POST",
            headers={"Authorization": auth, "Content-Type": "text/plain; charset=utf-8"},
        )
        try:
            with urllib.request.urlopen(verzoek, timeout=timeout_s) as antwoord:
                antwoord.read()
        except urllib.error.HTTPError as fout:
            if fout.code == 400:
                raise PermanenteSchrijffout(f"HTTP 400: {fout.read()[:200]!r}") from fout
            raise ConnectionError(f"HTTP {fout.code}") from fout

    return verzend


class QuookerMqttLogger(hass.Hass):
    """AppDaemon-app; configuratie in ``apps.yaml`` (zie ``quooker_mqtt_logger``)."""

    def initialize(self) -> None:
        a = self.args
        self._topic = a.get("topic", "zigbee2mqtt/Quooker powermeter")
        self._mqtt_namespace = a.get("mqtt_namespace", "mqtt")
        interval_s = float(a.get("flush_interval_s", 5))
        wachtwoord = lees_secret(
            a.get("vm_secrets_pad", "/homeassistant/secrets.yaml"),
            a.get("vm_wachtwoord_secret", "victoriametrics_push_password"),
        )
        verzend = maak_verzender(
            a.get("vm_url", "http://a0d7b954-victoriametrics:8428"),
            a.get("vm_gebruiker", "victoriametrics"),
            wachtwoord,
            a.get("vm_db", "z2m_logger"),
            float(a.get("vm_timeout_s", 10)),
        )
        opslag = Path(a.get("opslag_map", "/share/quooker_mqtt_logger"))
        self._kern = LoggerKern(
            verzend=verzend,
            log=lambda bericht, level="INFO": self.log(bericht, level=level),
            measurement=a.get("measurement", "z2m_quooker"),
            tags={"device": a.get("device_tag", "quooker_powermeter")},
            max_regels=int(a.get("max_regels", 100_000)),
            gat_drempel_s=float(a.get("gat_drempel_s", 30)),
            spool_pad=opslag / "spool.lp",
            status_pad=opslag / "status.json",
        )
        self._kern.start(nu_ms=time.time_ns() // 1_000_000)

        self._stop = threading.Event()
        self._schrijver = threading.Thread(
            target=self._schrijflus, args=(interval_s,), name="quooker_mqtt_logger", daemon=True
        )
        self._schrijver.start()
        self.listen_event(self._bij_mqtt, "MQTT_MESSAGE", topic=self._topic, namespace=self._mqtt_namespace)
        self.log(f"Quooker MQTT-logger actief op '{self._topic}', flush elke {interval_s:g} s.")

    def _bij_mqtt(self, event_name, data, kwargs) -> None:
        ts_ms = time.time_ns() // 1_000_000
        if data.get("topic") != self._topic:
            return
        self._kern.bij_bericht(data.get("payload", ""), ts_ms)

    def _schrijflus(self, interval_s: float) -> None:
        while not self._stop.wait(interval_s):
            try:
                self._kern.flush()
            except Exception as fout:  # noqa: BLE001 - de lus mag nooit stoppen
                self.log(f"Onverwachte fout bij flush: {fout!r}", level="ERROR")

    def terminate(self) -> None:
        self._stop.set()
        self._schrijver.join(timeout=15)
        self._kern.stop()
