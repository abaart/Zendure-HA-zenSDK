"""Tests voor de MQTT-logger van de Quooker-stekker.

Eisen: elk Zigbee2MQTT-bericht wordt vastgelegd (ook bij onveranderde waarden),
met U, I, P en E op één tijdstempel; bij uitval van VictoriaMetrics wordt
gebufferd en nagestuurd; verlies wordt altijd gelogd.
"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "appdaemon" / "apps"))


def _installeer_fake_appdaemon() -> None:
    appdaemon = types.ModuleType("appdaemon")
    plugins = types.ModuleType("appdaemon.plugins")
    hass = types.ModuleType("appdaemon.plugins.hass")
    hassapi = types.ModuleType("appdaemon.plugins.hass.hassapi")

    class FakeHass:
        pass

    hassapi.Hass = FakeHass
    sys.modules.setdefault("appdaemon", appdaemon)
    sys.modules.setdefault("appdaemon.plugins", plugins)
    sys.modules.setdefault("appdaemon.plugins.hass", hass)
    sys.modules.setdefault("appdaemon.plugins.hass.hassapi", hassapi)


_installeer_fake_appdaemon()

from quooker_mqtt_logger import (  # noqa: E402
    LoggerKern,
    PermanenteSchrijffout,
    influx_regel,
    lees_secret,
    parse_bericht,
)

PAYLOAD = {
    "current": 9.649,
    "energy": 406.952,
    "linkquality": 30,
    "power": 2133,
    "power_on_behavior": "on",
    "state": "ON",
    "update": {"installed_version": 33816645, "state": "idle"},
    "voltage": 230.1,
}


class FakeVm:
    def __init__(self) -> None:
        self.online = True
        self.permanent_fout = False
        self.ontvangen: list[str] = []
        self.pogingen = 0

    def verzend(self, body: str) -> None:
        self.pogingen += 1
        if self.permanent_fout:
            raise PermanenteSchrijffout("400 Bad Request")
        if not self.online:
            raise ConnectionError("VictoriaMetrics onbereikbaar")
        self.ontvangen.extend(r for r in body.split("\n") if r)


class Logs:
    def __init__(self) -> None:
        self.regels: list[tuple[str, str]] = []

    def __call__(self, bericht: str, level: str = "INFO") -> None:
        self.regels.append((level, bericht))

    def met_level(self, level: str) -> list[str]:
        return [b for lv, b in self.regels if lv == level]


def maak_kern(tmp_path: Path, vm: FakeVm, logs: Logs, **kwargs) -> LoggerKern:
    opties = {
        "measurement": "z2m_quooker",
        "tags": {"device": "quooker_powermeter"},
        "max_regels": 1000,
        "gat_drempel_s": 30,
        "spool_pad": tmp_path / "spool.lp",
        "status_pad": tmp_path / "status.json",
    }
    opties.update(kwargs)
    return LoggerKern(verzend=vm.verzend, log=logs, **opties)


# --- parsen en regelformaat -------------------------------------------------


def test_parse_haalt_meetwaarden_uit_een_bericht():
    velden = parse_bericht(json.dumps(PAYLOAD))
    assert velden == {
        "voltage": 230.1,
        "current": 9.649,
        "power": 2133.0,
        "energy": 406.952,
        "linkquality": 30.0,
        "state": 1.0,
    }


@pytest.mark.parametrize(
    "payload",
    ["", "geen json", "[1, 2]", json.dumps({"state": "ON"}), json.dumps({"voltage": True})],
)
def test_parse_weigert_berichten_zonder_meetwaarden(payload):
    assert parse_bericht(payload) is None


def test_parse_state_off_wordt_nul():
    assert parse_bericht(json.dumps({**PAYLOAD, "state": "OFF"}))["state"] == 0.0


def test_regel_zet_alle_waarden_op_een_tijdstempel_in_ns():
    regel = influx_regel(
        "z2m_quooker", {"device": "quooker powermeter"}, {"voltage": 230.1, "current": 9.649}, 1796208146081
    )
    assert regel == "z2m_quooker,device=quooker\\ powermeter voltage=230.1,current=9.649 1796208146081000000"


# --- elk bericht vastleggen ---------------------------------------------------


def test_onveranderde_berichten_worden_allemaal_vastgelegd(tmp_path):
    vm, logs = FakeVm(), Logs()
    kern = maak_kern(tmp_path, vm, logs)
    for ts in (1000, 2500, 4000):
        kern.bij_bericht(json.dumps(PAYLOAD), ts)
    kern.flush()
    assert len(vm.ontvangen) == 3
    assert [r.rsplit(" ", 1)[1] for r in vm.ontvangen] == ["1000000000", "2500000000", "4000000000"]
    assert all("voltage=230.1" in r and "current=9.649" in r and "power=2133" in r for r in vm.ontvangen)


def test_bericht_zonder_meetwaarden_wordt_genegeerd(tmp_path):
    vm, logs = FakeVm(), Logs()
    kern = maak_kern(tmp_path, vm, logs)
    kern.bij_bericht(json.dumps({"state": "ON"}), 1000)
    kern.flush()
    assert vm.ontvangen == []


# --- uitval van VictoriaMetrics -----------------------------------------------


def test_uitval_wordt_gebufferd_en_in_volgorde_nagestuurd(tmp_path):
    vm, logs = FakeVm(), Logs()
    kern = maak_kern(tmp_path, vm, logs)
    vm.online = False
    for ts in range(1000, 1000 + 120 * 1500, 1500):  # 3 minuten berichten
        kern.bij_bericht(json.dumps(PAYLOAD), ts)
        kern.flush()
    assert vm.ontvangen == []
    assert len(logs.met_level("WARNING")) == 1  # storing één keer gemeld, niet per poging

    vm.online = True
    kern.flush()
    assert len(vm.ontvangen) == 120
    tijden = [int(r.rsplit(" ", 1)[1]) for r in vm.ontvangen]
    assert tijden == sorted(tijden)
    assert any("hersteld" in b for b in logs.met_level("INFO"))
    assert logs.met_level("ERROR") == []


def test_overloop_gooit_oudste_weg_en_logt_verlies(tmp_path):
    vm, logs = FakeVm(), Logs()
    kern = maak_kern(tmp_path, vm, logs, max_regels=10)
    vm.online = False
    for ts in range(15):
        kern.bij_bericht(json.dumps(PAYLOAD), 1000 + ts)
    kern.flush()
    fouten = logs.met_level("ERROR")
    assert fouten and "5" in fouten[0]
    vm.online = True
    kern.flush()
    assert [int(r.rsplit(" ", 1)[1]) // 1_000_000 for r in vm.ontvangen] == list(range(1005, 1015))


def test_permanente_fout_blokkeert_de_buffer_niet(tmp_path):
    vm, logs = FakeVm(), Logs()
    kern = maak_kern(tmp_path, vm, logs)
    kern.bij_bericht(json.dumps(PAYLOAD), 1000)
    vm.permanent_fout = True
    kern.flush()
    assert logs.met_level("ERROR")
    vm.permanent_fout = False
    kern.bij_bericht(json.dumps(PAYLOAD), 2000)
    kern.flush()
    assert len(vm.ontvangen) == 1


# --- herstart van AppDaemon -------------------------------------------------------


def test_stoppen_bewaart_onverzonden_regels_en_herstart_stuurt_ze_na(tmp_path):
    vm, logs = FakeVm(), Logs()
    kern = maak_kern(tmp_path, vm, logs)
    vm.online = False
    for ts in (1000, 2500):
        kern.bij_bericht(json.dumps(PAYLOAD), ts)
    kern.stop()
    assert (tmp_path / "spool.lp").exists()

    vm.online = True
    nieuwe_logs = Logs()
    nieuw = maak_kern(tmp_path, vm, nieuwe_logs)
    nieuw.start(nu_ms=5000)
    nieuw.bij_bericht(json.dumps(PAYLOAD), 6000)
    nieuw.flush()
    assert [int(r.rsplit(" ", 1)[1]) // 1_000_000 for r in vm.ontvangen] == [1000, 2500, 6000]
    assert not (tmp_path / "spool.lp").exists()


def test_herstart_meldt_gat_sinds_laatste_bericht(tmp_path):
    vm, logs = FakeVm(), Logs()
    kern = maak_kern(tmp_path, vm, logs)
    kern.bij_bericht(json.dumps(PAYLOAD), 1_000_000)
    kern.flush()
    kern.stop()

    nieuwe_logs = Logs()
    nieuw = maak_kern(tmp_path, vm, nieuwe_logs)
    nieuw.start(nu_ms=1_000_000 + 95_000)
    assert any("95" in b for b in nieuwe_logs.met_level("WARNING"))


def test_gat_tussen_berichten_wordt_gelogd(tmp_path):
    vm, logs = FakeVm(), Logs()
    kern = maak_kern(tmp_path, vm, logs)
    kern.bij_bericht(json.dumps(PAYLOAD), 1000)
    kern.bij_bericht(json.dumps(PAYLOAD), 2500)
    assert logs.met_level("WARNING") == []
    kern.bij_bericht(json.dumps(PAYLOAD), 2500 + 45_000)
    assert any("45" in b for b in logs.met_level("WARNING"))


# --- configuratie -----------------------------------------------------------------


def test_lees_secret_haalt_wachtwoord_uit_secrets_yaml(tmp_path):
    pad = tmp_path / "secrets.yaml"
    pad.write_text("andere: x\nvictoriametrics_push_password: \"geheim\"\n", encoding="utf-8")
    assert lees_secret(pad, "victoriametrics_push_password") == "geheim"
    with pytest.raises(KeyError):
        lees_secret(pad, "bestaat_niet")
