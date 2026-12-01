"""Mega-kwartiertarieven uit de kale Nederlandse day-aheadprijs."""

from datetime import date, datetime, time, timedelta, timezone
import math
from zoneinfo import ZoneInfo

import appdaemon.plugins.hass.hassapi as hass


TIJDZONE = ZoneInfo("Europe/Amsterdam")
EINDE_SALDERING = date(2027, 1, 1)
AFNAME = "sensor.mega_stroom_afnameprijs"
TERUGLEVERING = "sensor.mega_stroom_terugleverprijs"
SALDEERWAARDE = "sensor.mega_stroom_terugleverwaarde"


def mega_prijzen(spot, start, voorwaarden, *, na_saldering=False):
    """Bereken variabele bedragen in EUR/kWh voor een particulier."""
    datum = start.astimezone(TIJDZONE).date()
    btw = 1.21
    salderen = datum < EINDE_SALDERING and not na_saldering
    belasting = voorwaarden["energiebelasting_2026" if salderen else "energiebelasting_2027"]
    afname = (spot + voorwaarden["afnameopslag"] + belasting) * btw
    levering = spot - voorwaarden["terugleveropslag"] * btw
    saldeerwaarde = (spot - voorwaarden["terugleveropslag"] + belasting) * btw if salderen else levering
    return afname, levering, saldeerwaarde


class MegaTarieven(hass.Hass):
    def initialize(self):
        self._bron = self.args["spot_entity"]
        self._contract_start = date.fromisoformat(self.args["contract_start"])
        self._voorwaarden = {
            sleutel: float(self.args[sleutel])
            for sleutel in ("afnameopslag", "terugleveropslag", "energiebelasting_2026", "energiebelasting_2027")
        }
        self.listen_state(self._bron_gewijzigd, self._bron, attribute="all")
        self.run_in(self._publiceer, 1)
        volgende_minuut = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=1)
        self.run_every(self._publiceer, volgende_minuut, 60)

    def _bron_gewijzigd(self, entity, attribute, old, new, kwargs):
        self._publiceer({})

    def _publiceer(self, kwargs):
        nu = datetime.now(TIJDZONE)
        bron = self.get_state(self._bron, attribute="all") or {}
        attrs = bron.get("attributes", {})
        vandaag, morgen = {}, {}
        for reeks in ("raw_today", "raw_tomorrow"):
            if reeks == "raw_tomorrow" and attrs.get("tomorrow_valid") is False:
                continue
            for regel in attrs.get(reeks) or []:
                try:
                    start = datetime.fromisoformat(regel["start"])
                    einde = datetime.fromisoformat(regel["end"])
                    waarde = regel["value"]
                    if isinstance(waarde, bool):
                        continue
                    spot = float(waarde)
                except (KeyError, TypeError, ValueError):
                    continue
                if start.tzinfo is None or einde.tzinfo is None or not math.isfinite(spot):
                    continue
                start_utc = start.astimezone(timezone.utc)
                if (
                    einde.astimezone(timezone.utc) - start_utc != timedelta(minutes=15)
                    or start_utc.timestamp() % 900
                ):
                    continue
                datum = start.astimezone(TIJDZONE).date()
                if datum < self._contract_start or datum not in (nu.date(), nu.date() + timedelta(days=1)):
                    continue
                afname, teruglevering, waarde = mega_prijzen(spot, start, self._voorwaarden)
                doel = vandaag if datum == nu.date() else morgen
                doel[start_utc] = {
                    "start": int(start_utc.timestamp()),
                    "spot": spot,
                    "buy_price": round(afname, 7),
                    "export_price": round(teruglevering, 7),
                    "sell_price": round(waarde, 7),
                }

        huidig = vandaag.get(datetime.fromtimestamp(int(nu.timestamp()) // 900 * 900, timezone.utc))
        voorheen = datetime.combine(self._contract_start, time.min, TIJDZONE).isoformat()
        for entity, naam, veld in (
            (TERUGLEVERING, "Mega terugleververgoeding zonder saldeertegoed", "export_price"),
            (SALDEERWAARDE, "Mega terugleverwaarde", "sell_price"),
            (AFNAME, "Mega stroom afnameprijs", "buy_price"),
        ):
            attributen = {
                "friendly_name": naam,
                "unit_of_measurement": "EUR/kWh",
                "icon": "mdi:cash",
                "state_class": "measurement",
                "contract_start": voorheen,
                "bron": self._bron,
                "saldering_tot": EINDE_SALDERING.isoformat(),
            }
            for reeks, kwartieren in (("raw_today", vandaag), ("raw_tomorrow", morgen)):
                slots = []
                for t in sorted(kwartieren):
                    regel = kwartieren[t]
                    tarieven = {"value": regel[veld]}
                    if entity == AFNAME:
                        tarieven.update(spot=regel["spot"], sell_price=regel["sell_price"])
                    # AppDaemon 4.5.13 verwijdert numerieke nullen doordat 0.0 == False.
                    slots.append({
                        "start": regel["start"],
                        **{naam: "0.0" if prijs == 0 else prijs for naam, prijs in tarieven.items()},
                    })
                attributen[reeks] = slots
            if entity == AFNAME:
                attributen["mega_voorwaarden"] = self._voorwaarden
            if entity == SALDEERWAARDE:
                attributen["berekening"] = "Binnen de salderingsgrens: beursprijs en energiebelasting inclusief btw, minus terugleveropslag"
                attributen["grondslag_teruglevering"] = "Schatting tot bevestiging op de Mega-afrekening"
            if entity == TERUGLEVERING:
                attributen["berekening"] = "Kale beursprijs min terugleveropslag inclusief btw"
            state = str(huidig[veld]) if huidig else "unavailable"
            bestaande = self.get_state(entity, attribute="all") or {}
            if bestaande.get("state") != state or bestaande.get("attributes") != attributen:
                self.set_state(entity, state=state, attributes=attributen)
