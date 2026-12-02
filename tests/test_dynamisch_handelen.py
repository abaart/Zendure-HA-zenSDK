"""
Unit tests voor AppDaemon-specifieke strategie-logica.

De tests gebruiken een kleine fake voor appdaemon.plugins.hass.hassapi, zodat
we DynamischHandelen kunnen importeren zonder Home Assistant of AppDaemon.
"""

import math
import sys
import types
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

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

import dynamisch_handelen as dynamisch_handelen_module  # noqa: E402
import mega_tarieven as mega_tarieven_module  # noqa: E402
from dynamisch_handelen import (  # noqa: E402
    DEFAULT_MINIMALE_SPREAD_CT_PER_KWH,
    ECONOMISCHE_STRATEGIE_ENTITY,
    DynamischHandelen,
    bereken_penalty_totalen_eur,
    bereken_prijs_rte_winst_eur,
    bereken_thermische_meetstatistiek,
    bouw_grafiek_slots,
    formatteer_penalty_attributen,
    haal_grafiek_slots_uit_history_items,
)

def test_mega_prijshorizon_scheidt_afname_en_teruglevering_rond_jaargrens():
    zone = ZoneInfo("Europe/Amsterdam")
    start = datetime(2026, 12, 31, 23, 45, tzinfo=zone)
    grens = datetime(2027, 1, 1, tzinfo=zone)
    bron = "sensor.mega_stroom_afnameprijs"
    app = _maak_app({
        "input_text.dynamisch_nordpool_sensor": bron,
        bron: {"attributes": {
            "mega_voorwaarden": {
                "afnameopslag": 0.007, "terugleveropslag": 0.013,
                "energiebelasting_2026": 0.09161, "energiebelasting_2027": 0.08802,
            },
            "raw_today": [{"start": int(start.timestamp()), "value": 0.25, "spot": -0.05}],
            "raw_tomorrow": [{"start": int(grens.timestamp()), "value": 0.25, "spot": -0.05}],
        }},
    })
    app._huidige_planning_tijd = lambda: start - timedelta(minutes=1)

    voor_grens, na_grens = app._haal_prijsslots(planning_start=start)

    assert voor_grens["buy_price"] == pytest.approx(0.0588181)
    assert voor_grens["sell_price"] == pytest.approx(0.0346181)
    assert voor_grens["mega_na_saldering"]["sell_price"] == pytest.approx(-0.06573)
    assert voor_grens["end"] == na_grens["start"] == grens
    assert na_grens["buy_price"] == pytest.approx(0.0544742)
    assert na_grens["sell_price"] == pytest.approx(-0.06573)
    assert na_grens["end"] == grens + timedelta(minutes=15)


def _history_item(state: str, tijd: str) -> dict:
    return {
        "state": state,
        "last_changed": tijd,
        "last_updated": tijd,
    }


def _maak_app(
    states: dict[str, object] | None = None,
    history: dict[str, list[dict]] | None = None,
    history_calls: list[dict] | None = None,
) -> DynamischHandelen:
    app = object.__new__(DynamischHandelen)
    states = states or {}
    history = history or {}

    def get_state(entity: str, attribute: str | None = None):
        waarde = states.get(entity)
        if attribute is None:
            if isinstance(waarde, dict) and "state" in waarde:
                return waarde["state"]
            return waarde

        if attribute == "all":
            if isinstance(waarde, dict) and "attributes" in waarde:
                return waarde
            return {"state": waarde, "attributes": {}}

        if isinstance(waarde, dict):
            attributes = waarde.get("attributes", waarde)
            if isinstance(attributes, dict):
                return attributes.get(attribute)
        return None

    def get_history(*args, **kwargs):
        if history_calls is not None:
            history_calls.append({"args": args, "kwargs": kwargs})
        entity = kwargs.get("entity_id") or (args[0] if args else None)
        return history.get(entity, [])

    app.get_state = get_state
    app.get_history = get_history
    app.log = lambda *args, **kwargs: None
    app.set_state = lambda *args, **kwargs: None
    app.args = {}
    app._bewaar_nordpool_prijzen = lambda *args: None
    return app


def _appdaemon_http_filter(waarde):
    # AppDaemon 4.5.13 gebruikt gelijkheid bij het weglaten van None en False.
    if isinstance(waarde, dict):
        return {k: _appdaemon_http_filter(v) for k, v in waarde.items() if v not in (None, False)}
    if isinstance(waarde, list):
        return [_appdaemon_http_filter(v) for v in waarde if v not in (None, False)]
    return waarde


@pytest.mark.parametrize("entity", [
    dynamisch_handelen_module.GEKOZEN_STRATEGIE_ENTITY,
    ECONOMISCHE_STRATEGIE_ENTITY,
    dynamisch_handelen_module.NA_SALDERING_STRATEGIE_ENTITY,
])
def test_nulrestwaarde_bereikt_home_assistant(entity):
    module = dynamisch_handelen_module
    app = _maak_app()
    start = datetime(2026, 12, 1, 13, tzinfo=timezone.utc)
    schema = module.los_dp_op(
        [{"start": start, "end": start + timedelta(minutes=15), "price": 0.4, "duration_h": 0.25}],
        module.Accustatus(huidig_kwh=0, max_kwh=5, eta_laad=0.9, eta_ontlaad=0.9,
                          max_laad_w=0, max_ontlaad_w=2400),
        volledige_slots=True,
        soc_min_pct=10,
        standby_verbruik_w=60,
    )
    assert schema[-1]["soc_na_kwh"] < 0
    sleutel = "terminale_restwaarde_eur"
    assert schema[-1][sleutel] == 0.0
    attributen = module._terminale_restwaarde_attributen(schema)
    gepubliceerd = {}

    def set_state(entity, *, state, replace, attributes):
        gepubliceerd.update(_appdaemon_http_filter(attributes))

    app.set_state = set_state
    app._publiceer_strategie_sensor(entity, "0.0", {**attributen, "slots": schema})

    assert float(gepubliceerd[sleutel]) == 0.0
    assert gepubliceerd["slots"][-1][sleutel] == gepubliceerd[sleutel]
    assert gepubliceerd["terminale_restwaarde_basis_uren"] == 0.25
    assert gepubliceerd["terminale_restwaarde_eur_per_dc_kwh"] == pytest.approx(0.36)
    assert isinstance(schema[-1][sleutel], float)


@pytest.mark.parametrize("tomorrow_valid", [False, True, None])
def test_mega_publiceert_alleen_geldige_morgenprijzen(monkeypatch, tomorrow_valid):
    zone = ZoneInfo("Europe/Amsterdam")
    nu = datetime(2026, 11, 30, 13, tzinfo=zone)
    morgen = datetime(2026, 12, 1, tzinfo=zone)

    class Klok(datetime):
        @classmethod
        def now(cls, tz=None):
            return nu.astimezone(tz)

    monkeypatch.setattr(mega_tarieven_module, "datetime", Klok)
    prijzen = {
        "raw_today": [_bron_prijs_slot(nu, 15, 0.1)],
        "raw_tomorrow": [
            _bron_prijs_slot(morgen, 15, 0.2),
            _bron_prijs_slot(morgen + timedelta(days=1), 15, 0.3),
        ],
    }
    if tomorrow_valid is not None:
        prijzen["tomorrow_valid"] = tomorrow_valid

    app = object.__new__(mega_tarieven_module.MegaTarieven)
    app._bron = "sensor.nordpool"
    app._contract_start = nu.date()
    app._voorwaarden = {
        "afnameopslag": 0.007,
        "terugleveropslag": 0.013,
        "energiebelasting_2026": 0.09161,
        "energiebelasting_2027": 0.08802,
    }
    gepubliceerd = {}
    app.get_state = lambda entity, attribute: {"attributes": prijzen} if entity == app._bron else None
    app.set_state = lambda entity, state, attributes: gepubliceerd.update({entity: attributes})

    app._publiceer({})

    assert set(gepubliceerd) == {
        mega_tarieven_module.AFNAME,
        mega_tarieven_module.TERUGLEVERING,
        mega_tarieven_module.SALDEERWAARDE,
    }
    for attributen in gepubliceerd.values():
        assert [slot["start"] for slot in attributen["raw_today"]] == [int(nu.timestamp())]
        verwacht = [] if tomorrow_valid is False else [int(morgen.timestamp())]
        assert [slot["start"] for slot in attributen["raw_tomorrow"]] == verwacht


@pytest.mark.parametrize("onbekende_prijs", [None, False, True])
def test_mega_plant_door_nulprijzen_en_stopt_bij_werkelijk_ontbrekende_prijs(monkeypatch, onbekende_prijs):
    mega = mega_tarieven_module
    vandaag = datetime(2026, 12, 1, 22, 30, tzinfo=mega.TIJDZONE)
    morgen = datetime(2026, 12, 2, tzinfo=mega.TIJDZONE)
    kwartier = timedelta(minutes=15)
    voorwaarden = {
        "afnameopslag": 0.007,
        "terugleveropslag": 0.013,
        "energiebelasting_2026": 0.09161,
        "energiebelasting_2027": 0.08802,
    }
    spots = (
        0.20, 0.0, -0.05,
        -(voorwaarden["afnameopslag"] + voorwaarden["energiebelasting_2026"]),
        voorwaarden["terugleveropslag"] - voorwaarden["energiebelasting_2026"],
        voorwaarden["terugleveropslag"] * 1.21,
    )

    class Klok(datetime):
        @classmethod
        def now(cls, tz=None):
            return vandaag.astimezone(tz)

    monkeypatch.setattr(mega, "datetime", Klok)
    bron = "sensor.nordpool"
    kenmerken = {
        reeks: [_bron_prijs_slot(dag + i * kwartier, 15, spot) for i, spot in enumerate(spots)]
        for reeks, dag in (("raw_today", vandaag), ("raw_tomorrow", morgen))
    }
    gat = _bron_prijs_slot(morgen + len(spots) * kwartier, 15, 0.2)
    if onbekende_prijs is None:
        del gat["value"]
    else:
        gat["value"] = onbekende_prijs
    kenmerken["raw_tomorrow"].extend([gat, _bron_prijs_slot(morgen + (len(spots) + 1) * kwartier, 15, 0.3)])
    states = {bron: {"attributes": kenmerken}, "input_text.dynamisch_nordpool_sensor": mega.AFNAME}
    adapter = object.__new__(mega.MegaTarieven)
    adapter._bron = bron
    adapter._contract_start = vandaag.date()
    adapter._voorwaarden = voorwaarden
    adapter.get_state = lambda entity, *, attribute: states.get(entity)

    def publiceer(entity, *, state, attributes):
        states[entity] = _appdaemon_http_filter({"state": state, "attributes": attributes})

    adapter.set_state = publiceer
    adapter._publiceer({})
    planner = _maak_app(states)
    planner._huidige_planning_tijd = lambda: vandaag
    plan = planner._haal_prijsslots(planning_start=vandaag)

    assert len(plan) == 2 * len(spots)
    assert plan[-1]["end"] == morgen + len(spots) * kwartier
    for reeks, dag in (("raw_today", vandaag), ("raw_tomorrow", morgen)):
        verwachte_tariefregels = [
            tuple(round(prijs, 7) for prijs in mega.mega_prijzen(spot, dag + i * kwartier, voorwaarden))
            for i, spot in enumerate(spots)
        ]
        afname, teruglevering, saldeerwaarde = (
            states[entity]["attributes"][reeks]
            for entity in (mega.AFNAME, mega.TERUGLEVERING, mega.SALDEERWAARDE)
        )
        for i, (koop, export, verkoop) in enumerate(verwachte_tariefregels):
            velden = (
                (afname[i]["spot"], spots[i]), (afname[i]["value"], koop),
                (afname[i]["sell_price"], verkoop), (teruglevering[i]["value"], export),
                (saldeerwaarde[i]["value"], verkoop),
            )
            for gepubliceerd, verwacht in velden:
                assert gepubliceerd == ("0.0" if verwacht == 0 else verwacht)
        assert int((morgen + len(spots) * kwartier).timestamp()) not in {slot["start"] for slot in afname}


@pytest.mark.parametrize("p1_actief", (True, False))
@pytest.mark.parametrize("morgen_gepland", (True, False))
def test_dagwinst_combineert_bewaarde_kwartieren_en_lopende_p1_meting(monkeypatch, p1_actief, morgen_gepland):
    zone = ZoneInfo("Europe/Amsterdam")
    begin = datetime(2027, 1, 1, tzinfo=zone)
    nu = begin + timedelta(minutes=35)

    class Klok(datetime):
        @classmethod
        def now(cls, tz=None):
            return nu.astimezone(tz)

    monkeypatch.setattr(dynamisch_handelen_module, "datetime", Klok)
    bron = "sensor.mega_stroom_afnameprijs"
    rows = [
        dict(quarter_start=int(begin.timestamp()) + i * 900,
             quarter_end=int(begin.timestamp()) + (i + 1) * 900,
             status="pending", price_eur_kwh=0.30, export_price_eur_kwh=0.10,
             price_source=bron)
        for i in range(192)
    ]
    rows[0].update(status="complete", price_source="sensor.zonneplan", p1_net_kwh=None,
                   import_cost_eur=0.05, export_revenue_eur=0.08)
    rows[1].update(status="complete", p1_net_kwh=0.0,
                   import_cost_eur=0.00, export_revenue_eur=0.09)
    monkeypatch.setattr(dynamisch_handelen_module, "lees_kwartieren", lambda *args: rows)
    batterij_afname = "sensor.zendure_2400_ac_energie_import"
    batterij_ontlading = "sensor.zendure_2400_ac_energie_export"
    p1_afname = ["sensor.p1_afname_1", "sensor.p1_afname_2"]
    p1_teruglevering = ["sensor.p1_teruglevering_1", "sensor.p1_teruglevering_2"]
    standen = {batterij_afname: (10.0, 10.0), batterij_ontlading: (11.0, 11.5)}
    for entity in p1_afname + p1_teruglevering:
        standen[entity] = (20.0, 20.0)
    standen[p1_afname[1]] = (20.0, 20.1)
    app = _maak_app(states={
        **{entity: eind for entity, (_, eind) in standen.items()},
        "sensor.zendure_2400_ac_totale_capaciteit": 5.0,
        "sensor.zendure_2400_ac_kwartieradministratie": {"attributes": {
            "p1_prijsbron": bron if p1_actief else None,
            "p1_afname": p1_afname,
            "p1_teruglevering": p1_teruglevering,
        }},
    })
    app._historische_float_state = lambda entity, moment, **kwargs: (
        standen[entity][0] if entity in standen else 50.0, "history"
    )
    gepubliceerd = {}
    app.set_state = lambda entity, **kwargs: gepubliceerd.update({entity: kwargs})
    schema = [dict(start=nu.isoformat(), end=(begin + timedelta(days=1 + morgen_gepland)).isoformat(),
                   actie="rust", soc_voor_pct=50, soc_na_pct=50)]

    app._ververs_dagwinst({"schema": schema, "eta_ontlaad": 1.0})

    vandaag = gepubliceerd["sensor.dynamisch_winst_vandaag"]["attributes"]
    assert vandaag["gerealiseerde_kwartieren_p1"] == (2 if p1_actief else 1)
    assert vandaag["gerealiseerde_kwartieren_batterijtarief"] == (1 if p1_actief else 2)
    assert vandaag["gerealiseerde_kasstroom_eur"] == pytest.approx(
        0.03 + 0.09 + 0.50 * (0.30 if p1_actief else 0.10)
    )
    assert vandaag["verwachte_kasstroom_eur"] == 0
    morgen = gepubliceerd["sensor.dynamisch_winst_morgen"]
    if morgen_gepland:
        assert morgen["attributes"]["gerealiseerde_kwartieren_p1"] == 0
        assert morgen["attributes"]["gerealiseerde_kwartieren_batterijtarief"] == 0
    else:
        assert gepubliceerd["sensor.dynamisch_winst_vandaag"]["state"] != "unavailable"
        assert morgen["state"] == "unavailable"
        assert morgen["replace"] is True
        assert "Planning dekt 0.0" in morgen["attributes"]["reden"]
        assert "winst_eur" not in morgen["attributes"]


def test_meterstand_op_grens_gebruikt_geen_later_meetpunt():
    grens = datetime(2027, 1, 1, tzinfo=timezone.utc)
    entity = "sensor.p1_afname"
    calls = []
    app = _maak_app(
        states={entity: "12.5"},
        history={entity: [_history_item("12.4", (grens + timedelta(seconds=0.5)).isoformat())]},
        history_calls=calls,
    )

    assert app._historische_float_state(entity, grens, op_grens=True)[0] is None
    assert calls[0]["kwargs"]["start_time"] == grens
    assert calls[0]["kwargs"]["end_time"] == grens + timedelta(seconds=1)


def _slot(start: datetime, duur_uren: float, label: str) -> dict:
    return {
        "start": start.isoformat(),
        "end": (start + timedelta(hours=duur_uren)).isoformat(),
        "label": label,
    }


def _bron_prijs_slot(start: datetime, duur_minuten: int, prijs: float) -> dict:
    return {
        "start": start.isoformat(),
        "end": (start + timedelta(minutes=duur_minuten)).isoformat(),
        "value": prijs,
    }


def _advies_slot(
    start: datetime,
    duur_uren: float,
    actie: str = "rust",
    voorspelde_temp: float = 25.0,
) -> dict:
    return {
        "start": start.isoformat(),
        "end": (start + timedelta(hours=duur_uren)).isoformat(),
        "actie": actie,
        "c_waarde": 0.1 if actie != "rust" else 0.0,
        "batterij_temp_na_c": voorspelde_temp,
        "warmte_penalty_eur": 0.0,
        "overtemp_penalty_eur": 0.0,
    }


def test_uurplanning_en_publicatie_van_actieve_prijsbron():
    helper = "input_text.dynamisch_nordpool_sensor"
    bron = "sensor.nordpool_kwartier"
    nieuwe_bron = "sensor.mega_stroom_afnameprijs"
    states = {helper: bron}
    app = _maak_app(states)
    uur_taken = []
    dag_taken = []
    startup_taken = []
    state_listeners = {}
    herberekeningen = []
    prijs_attributen = {"raw_today", "raw_tomorrow", "tomorrow_valid"}

    def listen_state(callback, entity, **kwargs):
        handle = object()
        state_listeners[handle] = (callback, entity, kwargs)
        return handle

    def actieve_prijs_listeners():
        return {kwargs["attribute"]: (callback, entity)
                for callback, entity, kwargs in state_listeners.values()
                if kwargs.get("attribute") in prijs_attributen}

    app.run_hourly = lambda callback, start: uur_taken.append((callback, start))
    app.run_every = lambda *args: None
    app.run_daily = lambda callback, start: dag_taken.append((callback, start))
    app.run_in = lambda callback, delay, **kwargs: startup_taken.append((callback, delay, kwargs))
    app.listen_state = listen_state
    app.cancel_listen_state = lambda handle, **kwargs: state_listeners.pop(handle)
    app._zet_berekening_bezig = lambda bezig: None
    app._initialiseer_berekening_duur_sensor = lambda: None
    app._initialiseer_advies_sensor = lambda: None
    app.bereken_strategie = herberekeningen.append

    app.initialize()

    assert uur_taken == [(app.bereken_strategie, time(0, 55))]
    assert all(callback != app.bereken_strategie for callback, _ in dag_taken)
    assert startup_taken == [(app._bereken_na_startup, 15, {"poging": 1})]
    instellingen = {entity for _, entity, _ in state_listeners.values()}
    assert "input_number.dynamisch_minimum_vermogen_w" in instellingen
    assert "input_number.zendure_2400_ac_max_oplaadvermogen" in instellingen
    assert "input_number.zendure_2400_ac_max_ontlaadvermogen" in instellingen

    listeners = actieve_prijs_listeners()
    assert set(listeners) == prijs_attributen
    assert {entity for _, entity in listeners.values()} == {bron}
    prijs = [{"value": 0.1}]
    for attribute in ("raw_today", "raw_tomorrow"):
        callback, entity = listeners[attribute]
        callback(entity, attribute, prijs, prijs, {})
        assert not herberekeningen
        callback(entity, attribute, [], prijs, {})
        assert herberekeningen.pop()["trigger"]

    geldig_callback, entity = listeners["tomorrow_valid"]
    geldig_callback(entity, "tomorrow_valid", False, False, {})
    assert not herberekeningen
    geldig_callback(entity, "tomorrow_valid", False, True, {})
    assert herberekeningen.pop()["trigger"]

    states[helper] = nieuwe_bron
    (wijzig_bron,) = [callback for callback, entity, _ in state_listeners.values() if entity == helper]
    wijzig_bron(helper, "state", bron, nieuwe_bron, {})
    assert herberekeningen.pop()["trigger"]
    assert set(actieve_prijs_listeners()) == prijs_attributen
    assert {entity for _, entity in actieve_prijs_listeners().values()} == {nieuwe_bron}
    assert not any(entity == bron for _, entity, _ in state_listeners.values())
    oude_callback, _ = listeners["raw_today"]
    oude_callback(bron, "raw_today", [], prijs, {})
    assert not herberekeningen

    callback, entity = actieve_prijs_listeners()["raw_tomorrow"]
    callback(entity, "raw_tomorrow", prijs, [], {})
    assert herberekeningen.pop()["trigger"]


class TestStartupBerekening:
    def maak_startup_app(self, overrides=None):
        states = {
            "sensor.zendure_2400_ac_laadpercentage": "10",
            "sensor.zendure_2400_ac_indicatie_beschikbare_energie": "0",
            "sensor.zendure_2400_ac_indicatie_benodigde_energie": "10",
            **(overrides or {}),
        }
        app = _maak_app(states)
        app._berekening_bezig = False
        app._startup_bijgewerkt = None
        app.retry = []
        app.calls = []
        app.run_in = lambda callback, delay, **kwargs: app.retry.append((delay, kwargs))

        def bereken(kwargs):
            app.calls.append(kwargs)
            states["sensor.dynamisch_handelsstrategie"] = {
                "state": "ok", "attributes": {"slots": [{"actie": "rust"}], "bijgewerkt": "nieuw"}
            }
        app.bereken_strategie = bereken
        return app, states

    def test_berekent_eenmaal_en_herhaalde_callback_stopt_bij_vers_schema(self):
        app, _ = self.maak_startup_app()
        app._bereken_na_startup({"poging": 1})
        app._bereken_na_startup({"poging": 2})
        assert app.calls == [{"trigger": "startup"}]
        assert app.retry == []

    @pytest.mark.parametrize("waarde", [None, "unknown", "unavailable", "nan", "inf", "-1", "101"])
    def test_wacht_op_soc_en_berekent_na_herstel(self, waarde):
        app, states = self.maak_startup_app({"sensor.zendure_2400_ac_laadpercentage": waarde})
        app._bereken_na_startup({"poging": 1})
        assert app.calls == []
        assert app.retry == [(30, {"poging": 2})]
        states["sensor.zendure_2400_ac_laadpercentage"] = "10"
        app._bereken_na_startup({"poging": 2})
        assert app.calls == [{"trigger": "startup"}]

    @pytest.mark.parametrize("waarde", [None, "unavailable", "nan", "-1", "0"])
    def test_wacht_op_beschikbare_capaciteit(self, waarde):
        app, _ = self.maak_startup_app({"sensor.zendure_2400_ac_indicatie_benodigde_energie": waarde})
        app._bereken_na_startup({"poging": 1})
        assert app.calls == []
        assert app.retry == [(30, {"poging": 2})]

    def test_annuleert_geen_lopende_berekening(self):
        app, _ = self.maak_startup_app()
        app._berekening_bezig = True
        app._bereken_na_startup({"poging": 1})
        assert app.calls == []
        assert app.retry == [(30, {"poging": 2})]

    def test_stopt_retries_na_twintig_pogingen(self):
        app, _ = self.maak_startup_app({"sensor.zendure_2400_ac_laadpercentage": None})
        app._bereken_na_startup({"poging": 20})
        assert app.retry == []
        assert app.calls == []

    def test_mislukte_berekening_plant_retry(self):
        app, _ = self.maak_startup_app()
        app.bereken_strategie = lambda kwargs: (_ for _ in ()).throw(RuntimeError("tijdelijk"))
        app._bereken_na_startup({"poging": 1})
        assert app.retry == [(30, {"poging": 2})]

    def test_oud_schema_wordt_opnieuw_berekend(self):
        app, states = self.maak_startup_app({
            "sensor.dynamisch_handelsstrategie": {
                "state": "ok", "attributes": {"slots": [{"actie": "laden"}], "bijgewerkt": "oud"}
            }
        })
        app._startup_bijgewerkt = "oud"
        app._bereken_na_startup({"poging": 1})
        assert app.calls == [{"trigger": "startup"}]
        assert states["sensor.dynamisch_handelsstrategie"]["attributes"]["bijgewerkt"] == "nieuw"


class TestMinimaleSpread:
    def test_leest_persistente_helperwaarde(self):
        app = _maak_app({"input_number.dynamisch_minimale_spread": "1.0"})

        assert app._haal_minimale_spread() == 1.0

    @pytest.mark.parametrize("waarde", [None, "unknown", "unavailable", "ongeldig"])
    def test_gebruikt_twee_cent_bij_ontbrekende_of_ongeldige_helper(self, waarde):
        app = _maak_app({"input_number.dynamisch_minimale_spread": waarde})

        assert app._haal_minimale_spread() == DEFAULT_MINIMALE_SPREAD_CT_PER_KWH

    def test_staat_nul_toe_als_bewuste_gebruikerskeuze(self):
        app = _maak_app({"input_number.dynamisch_minimale_spread": "0"})

        assert app._haal_minimale_spread() == 0.0


def test_prijs_rte_winst_telt_geen_penalties_mee():
    schema = [
        {
            "winst_eur": -0.2,
            "warmte_penalty_eur": 5.0,
            "overtemp_penalty_eur": 7.0,
            "soc_verblijf_penalty_eur": 11.0,
        },
        {
            "winst_eur": 0.5,
            "warmte_penalty_eur": 13.0,
            "overtemp_penalty_eur": 17.0,
            "soc_verblijf_penalty_eur": 19.0,
        },
    ]

    assert bereken_prijs_rte_winst_eur(schema) == pytest.approx(0.3)


def test_penalty_totalen_splitsen_categorieen_zonder_dubbeltelling():
    schema = [
        {
            "actie": "rust",
            "geplande_actie": "laden",
            "warmte_penalty_eur": 0.1,
            "overtemp_penalty_eur": 0.2,
            "temp_penalty_eur": 99.0,
            "soc_verblijf_penalty_eur": 0.7,
            "hoge_soc_verblijf_penalty_eur": 0.3,
            "lage_soc_verblijf_penalty_eur": 0.4,
        },
        {
            "actie": "ontladen",
            "warmte_penalty_eur": 0.5,
            "temp_penalty_eur": 0.6,
            "soc_verblijf_penalty_eur": 0.1,
            "hoge_soc_verblijf_penalty_eur": 0.0,
            "lage_soc_verblijf_penalty_eur": 0.1,
        },
    ]

    assert bereken_penalty_totalen_eur(schema) == {
        "warmte_laden_eur": 0.1,
        "warmte_ontladen_eur": 0.5,
        "overtemp_eur": 0.8,
        "hoge_soc_verblijf_eur": 0.3,
        "lage_soc_verblijf_eur": 0.5,
        "totaal_eur": 2.2,
    }


def test_penalty_attributen_behouden_nulwaarden_als_decimale_tekst():
    assert formatteer_penalty_attributen({"totaal_eur": 1.25}) == {
        "penalty_totaal_eur": "1.250000",
        "warmte_penalty_laden_totaal_eur": "0.000000",
        "warmte_penalty_ontladen_totaal_eur": "0.000000",
        "overtemp_penalty_totaal_eur": "0.000000",
        "hoge_soc_verblijf_penalty_totaal_eur": "0.000000",
        "lage_soc_verblijf_penalty_totaal_eur": "0.000000",
    }


def test_economische_strategie_zet_keuzepenalties_uit(monkeypatch):
    ontvangen = {}

    def fake_los_dp_op(slots, accu, **kwargs):
        ontvangen["slots"] = slots
        ontvangen["accu"] = accu
        ontvangen["kwargs"] = kwargs
        return [{"actie": "rust"}]

    monkeypatch.setattr(dynamisch_handelen_module, "los_dp_op", fake_los_dp_op)
    app = _maak_app()
    slots = [{"price": 0.1}]
    accu = object()

    def annuleer_check():
        return False

    resultaat = app._bereken_economisch_schema(
        slots,
        accu,
        standby_verbruik_w=8.0,
        minimum_vermogen_w=225,
        hw_min_pct=5.0,
        hw_max_pct=95.0,
        annuleer_check=annuleer_check,
    )

    assert resultaat == [{"actie": "rust"}]
    assert ontvangen["slots"] is slots
    assert ontvangen["accu"] is accu
    assert ontvangen["kwargs"] == {
        "min_spread_ct_per_kwh": 0.0,
        "plateau_spreiding": False,
        "volledige_slots": True,
        "warmte_penalty_laden_factor": 0.0,
        "warmte_penalty_ontladen_factor": 0.0,
        "standby_verbruik_w": 8.0,
        "minimum_vermogen_w": 225,
        "batterij_temp_start_c": None,
        "temp_penalty_factor": 0.0,
        "temp_penalty_100_soc_factor": 1.0,
        "hoge_soc_verblijf_penalty_factor": 0.0,
        "lage_soc_verblijf_penalty_factor": 0.0,
        "soc_min_pct": 5.0,
        "soc_max_pct": 95.0,
        "annuleer_check": annuleer_check,
    }


def test_koude_laadlimieten_volgen_packtemperatuur_en_sturen_lopend_slot_niet_bij():
    app = _maak_app()
    states = {
        "sensor.zendure_2400_ac_productserie": "solarFlow800Plus",
        "sensor.zendure_2400_ac_aantal_batterijen": "3",
        **{f"sensor.zendure_2400_ac_batterij_{i}_temperatuur": "11" for i in range(1, 4)},
    }

    def get_state(entity, attribute=None):
        if attribute == "charge_max_watts":
            return 1000
        return states.get(entity)

    app.get_state = get_state
    behouden = {"actie": "laden", "vermogen_w": 3000, "verwacht_vermogen_w": 3000}
    slots = [{"buiten_temp_c": 0.0, "duration_h": 4.5}]

    projectie = app._verwerk_koude_laadlimieten(slots, 0.0, behouden, uren=0.0)

    assert projectie["verwacht_vermogen_w"] == 1875
    assert projectie["vermogen_w"] == behouden["vermogen_w"] == 3000
    assert behouden["verwacht_vermogen_w"] == 3000
    assert slots[0]["koudste_batterij_temp_c"] == pytest.approx(7.25)
    assert slots[0]["koude_laadlimieten_w"] == pytest.approx((387.5,) * 3)

    states["sensor.zendure_2400_ac_batterij_3_temperatuur"] = "unavailable"
    onbeperkt = [{"buiten_temp_c": 0.0, "duration_h": 0.25}]
    assert app._verwerk_koude_laadlimieten(onbeperkt, 0.0, behouden, uren=0.0) is behouden
    assert "koude_laadlimieten_w" not in onbeperkt[0]


def test_na_saldering_verlaagt_alleen_de_verkoopprijs(monkeypatch):
    ontvangen = {}

    def fake_economisch_schema(
        slots,
        accu,
        standby_verbruik_w,
        minimum_vermogen_w,
        hw_min_pct,
        hw_max_pct,
        annuleer_check,
    ):
        ontvangen["slots"] = slots
        ontvangen["accu"] = accu
        return [{"actie": "rust"}]

    app = _maak_app()
    monkeypatch.setattr(app, "_bereken_economisch_schema", fake_economisch_schema)
    slots = [{"price": 0.20, "duration_h": 0.25}]
    accu = object()

    resultaat = app._bereken_na_saldering_schema(
        slots,
        accu,
        standby_verbruik_w=8.0,
        minimum_vermogen_w=225,
        hw_min_pct=5.0,
        hw_max_pct=95.0,
        annuleer_check=lambda: False,
    )

    assert resultaat == [{"actie": "rust"}]
    assert ontvangen["accu"] is accu
    assert ontvangen["slots"] is not slots
    assert slots == [{"price": 0.20, "duration_h": 0.25}]
    assert ontvangen["slots"][0]["buy_price"] == pytest.approx(0.20)
    assert ontvangen["slots"][0]["sell_price"] == pytest.approx(0.0891519)


def test_geen_prijsdata_publiceert_strategiesensoren_en_onbeschikbare_dagwinst(monkeypatch):
    nu = datetime(2026, 10, 23, 12, 4, tzinfo=timezone.utc)

    class VasteKlok(datetime):
        @classmethod
        def now(cls, tz=None):
            return nu if tz is None else nu.astimezone(tz)

    monkeypatch.setattr(dynamisch_handelen_module, "datetime", VasteKlok)
    app = _maak_app()
    app._berekening_generatie = 4
    app._haal_prijsslots = lambda **kwargs: []
    gepubliceerd = []
    app.set_state = lambda entity, state, attributes, replace=False: gepubliceerd.append(
        (entity, state, attributes, replace)
    )

    app._bereken_strategie_impl({"trigger": "test"}, 4)

    gepubliceerd, dagwinst = gepubliceerd[:3], gepubliceerd[3:]
    assert [entity for entity, _, _, _ in dagwinst] == [
        "sensor.dynamisch_winst_vandaag", "sensor.dynamisch_winst_morgen",
    ]
    assert all(state == "unavailable" and replace for _, state, _, replace in dagwinst)
    assert all("winst_eur" not in attrs for _, _, attrs, _ in dagwinst)
    assert [item[0] for item in gepubliceerd] == [
        "sensor.dynamisch_handelsstrategie",
        ECONOMISCHE_STRATEGIE_ENTITY,
        dynamisch_handelen_module.NA_SALDERING_STRATEGIE_ENTITY,
    ]
    assert all(state == "geen_data" and replace for _, state, _, replace in gepubliceerd)
    assert [attrs["friendly_name"] for _, _, attrs, _ in gepubliceerd] == [
        "Gekozen Strategie Verwachte Kasstroom",
        "Economische Strategie Verwachte Kasstroom",
        "Strategie Na Saldering Verwachte Kasstroom",
    ]
    assert [attrs["strategie_type"] for _, _, attrs, _ in gepubliceerd] == [
        "gekozen_met_penalties", "economisch_optimaal", "na_salderingsregeling",
    ]
    for _, _, attributes, _ in gepubliceerd:
        assert attributes["unit_of_measurement"] == "EUR"
        assert attributes["device_class"] == "monetary"
        assert attributes["penalty_totaal_eur"] == "0.000000"
        assert attributes["slots_grafiek"] == []


@pytest.mark.parametrize("lopend_slot_beschikbaar", [False, True])
@pytest.mark.parametrize("minuut", [0, 4])
def test_ontbrekende_toekomstprijzen_laten_geen_oude_toekomstacties_staan(
    monkeypatch, lopend_slot_beschikbaar, minuut,
):
    zone = ZoneInfo("Europe/Amsterdam")
    begin = datetime(2026, 10, 23, 12, tzinfo=zone)
    nu = begin.replace(minute=minuut)
    grens = begin + timedelta(minutes=15)

    class VasteKlok(datetime):
        @classmethod
        def now(cls, tz=None):
            return nu if tz is None else nu.astimezone(tz)

    monkeypatch.setattr(dynamisch_handelen_module, "datetime", VasteKlok)
    entiteiten = (
        "sensor.dynamisch_handelsstrategie",
        ECONOMISCHE_STRATEGIE_ENTITY,
        dynamisch_handelen_module.NA_SALDERING_STRATEGIE_ENTITY,
    )
    uurgrens = begin + timedelta(hours=1)
    lopend = {"start": begin.isoformat(), "end": uurgrens.isoformat(), "actie": "laden", "vermogen_w": 600}
    oud_toekomstslot = {
        "start": uurgrens.isoformat(), "end": (uurgrens + timedelta(minutes=15)).isoformat(),
        "actie": "ontladen", "vermogen_w": 900,
    }
    historie = {"start": (begin - timedelta(minutes=15)).isoformat(), "end": begin.isoformat(), "actie": "rust"}
    oude_slots = [lopend, oud_toekomstslot] if lopend_slot_beschikbaar else [oud_toekomstslot]
    states = {entity: {"attributes": {
        "slots": oude_slots,
        "slots_grafiek": [historie, *oude_slots],
        "oude_voorspelstatus": "verouderd",
        "planning_geldig_vanaf": uurgrens.isoformat(),
    }} for entity in entiteiten}
    app = _maak_app(states)
    app._berekening_generatie = 4

    def geen_prijzen(*, planning_start):
        assert planning_start == grens
        return []

    app._haal_prijsslots = geen_prijzen

    def publiceer(entity, state, attributes, replace=False):
        if not replace:
            attributes = {**states[entity]["attributes"], **attributes}
        states[entity] = {"state": state, "attributes": attributes}

    app.set_state = publiceer

    app._bereken_strategie_impl({"trigger": "test"}, 4)

    for entity in entiteiten:
        assert states[entity]["state"] == "geen_data"
        attributes = states[entity]["attributes"]
        assert "oude_voorspelstatus" not in attributes
        assert attributes["planning_geldig_vanaf"] is None
        assert attributes["planning_horizon_h"] == 0
        if lopend_slot_beschikbaar:
            (slot,) = attributes["slots"]
            assert datetime.fromisoformat(slot["start"]) == begin
            assert datetime.fromisoformat(slot["end"]) == grens
            assert slot["actie"] == "laden"
            assert slot["vermogen_w"] == 600
        else:
            assert attributes["slots"] == []
        assert attributes["slots_grafiek"] == [historie, *attributes["slots"]]


class TestKwartierPrijsslots:
    def maak_prijsapp(self, nu, raw_today, raw_tomorrow=(), **attributen):
        bron = "sensor.nordpool_kwartier"
        app = _maak_app({
            "input_text.dynamisch_nordpool_sensor": bron,
            bron: {"attributes": {"raw_today": raw_today, "raw_tomorrow": raw_tomorrow, **attributen}},
            "sensor.dynamisch_nordpool": {"attributes": {
                "raw_today": [_bron_prijs_slot(nu, 60, 0.30)],
            }},
        })
        app._huidige_planning_tijd = lambda: nu
        return app, bron

    def test_planning_volgt_gepubliceerde_kwartieren_over_middernacht(self):
        zone = ZoneInfo("Europe/Amsterdam")
        start = datetime(2026, 10, 23, 23, 30, tzinfo=zone)
        bronnen = [_bron_prijs_slot(start + timedelta(minutes=15 * i), 15, prijs)
                   for i, prijs in enumerate((0.05, 0.08, -0.12, 0.13))]
        app, bron = self.maak_prijsapp(start - timedelta(minutes=5), bronnen[:2], bronnen[2:])

        slots = app._haal_prijsslots(planning_start=start)

        assert [slot["price"] for slot in slots] == [0.05, 0.08, -0.12, 0.13]
        assert [slot["duration_h"] for slot in slots] == [0.25] * 4
        assert {slot["resolutie"] for slot in slots} == {"kwartierprijs"}
        assert {slot["prijs_bron"] for slot in slots} == {bron}
        assert [slot["source_series"] for slot in slots] == ["raw_today"] * 2 + ["raw_tomorrow"] * 2
        assert slots[0]["start"] == start
        assert slots[-1]["end"] == start + timedelta(hours=1)

    @pytest.mark.parametrize("microseconden", [0, 1])
    def test_kwartier_dat_al_begon_blijft_buiten_prijshorizon(self, microseconden):
        start = datetime(2026, 10, 23, 10, tzinfo=timezone.utc)
        prijzen = [_bron_prijs_slot(start, 15, 0.10),
                   _bron_prijs_slot(start + timedelta(minutes=15), 15, 0.20)]
        app, _ = self.maak_prijsapp(start.replace(microsecond=microseconden), prijzen)

        slots = app._haal_prijsslots()

        assert len(slots) == 1
        assert slots[0]["start"] == start + timedelta(minutes=15)
        assert slots[0]["price"] == 0.20

    @pytest.mark.parametrize("probleem", ["ontbreekt", "ongeldige_prijs", "uurprijs"])
    def test_stopt_bij_eerste_gat_ook_als_later_prijzen_beschikbaar_zijn(self, probleem):
        start = datetime(2026, 10, 23, 10, tzinfo=timezone.utc)
        begin = _bron_prijs_slot(start, 15, 0.10)
        gat = start + timedelta(minutes=15)
        na_gat = _bron_prijs_slot(start + timedelta(minutes=30), 15, 0.30)
        probleemslot = {
            "ontbreekt": [],
            "ongeldige_prijs": [_bron_prijs_slot(gat, 15, float("nan"))],
            "uurprijs": [_bron_prijs_slot(gat, 60, 0.20)],
        }[probleem]
        app, _ = self.maak_prijsapp(start - timedelta(minutes=1), [na_gat, *probleemslot, begin])

        slots = app._haal_prijsslots(planning_start=start)

        assert [slot["price"] for slot in slots] == [0.10]
        assert slots[-1]["end"] == gat

    def test_geen_plan_als_eerste_toekomstige_kwartier_ontbreekt(self):
        reeds_begonnen = datetime(2026, 10, 23, 10, tzinfo=timezone.utc)
        prijzen = [_bron_prijs_slot(reeds_begonnen, 15, 0.10),
                   _bron_prijs_slot(reeds_begonnen + timedelta(minutes=30), 15, 0.30)]
        app, _ = self.maak_prijsapp(reeds_begonnen + timedelta(minutes=4), prijzen)

        assert app._haal_prijsslots(planning_start=reeds_begonnen + timedelta(minutes=15)) == []

    def test_negeert_morgenprijs_als_bron_die_expliciet_ongeldig_noemt(self):
        zone = ZoneInfo("Europe/Amsterdam")
        start = datetime(2026, 10, 23, 23, 45, tzinfo=zone)
        morgen = start + timedelta(minutes=15)
        app, _ = self.maak_prijsapp(
            start - timedelta(minutes=3), [_bron_prijs_slot(start, 15, 0.10)],
            [_bron_prijs_slot(morgen, 15, 0.20)], tomorrow_valid=False,
        )

        slots = app._haal_prijsslots(planning_start=start)

        assert [slot["price"] for slot in slots] == [0.10]
        assert slots[-1]["end"] == morgen

    @pytest.mark.parametrize("datum,aantal", [("2026-03-29", 92), ("2026-10-25", 100)])
    def test_handhaaft_elk_werkelijk_kwartier_op_klokwisseldagen(self, datum, aantal):
        zone = ZoneInfo("Europe/Amsterdam")
        lokaal = datetime.fromisoformat(datum).replace(tzinfo=zone)
        start = lokaal.astimezone(timezone.utc)
        stappen = [start + timedelta(minutes=15 * i) for i in range(aantal + 1)]
        morgen = [{"start": a.astimezone(zone).isoformat(), "end": b.astimezone(zone).isoformat(),
                   "value": i / 1000} for i, (a, b) in enumerate(zip(stappen, stappen[1:]))]
        app, _ = self.maak_prijsapp(start - timedelta(minutes=1), [], list(reversed(morgen)))

        slots = app._haal_prijsslots(planning_start=start)

        assert len(slots) == aantal
        assert [slot["start"].astimezone(timezone.utc) for slot in slots] == stappen[:-1]
        assert [slot["end"].astimezone(timezone.utc) for slot in slots] == stappen[1:]
        assert sum(slot["duration_h"] for slot in slots) == aantal / 4
        twee_uur = [slot["start"].astimezone(zone) for slot in slots
                    if slot["start"].astimezone(zone).hour == 2]
        assert len(twee_uur) == (0 if aantal == 92 else 8)
        if aantal == 100:
            assert [tijd.fold for tijd in twee_uur] == [0] * 4 + [1] * 4


class TestHistorischeStates:
    def test_haal_history_items_vraagt_volledige_attributen(self):
        history_calls = []
        app = _maak_app(
            history={"sensor.test": [_history_item("1.0", "2026-05-24T14:00:00+02:00")]},
            history_calls=history_calls,
        )

        items = app._haal_history_items(
            "sensor.test",
            dagen=2,
            volledige_attributen=True,
        )

        assert len(items) == 1
        assert history_calls[0]["kwargs"]["entity_id"] == "sensor.test"
        assert history_calls[0]["kwargs"]["days"] == 2
        assert history_calls[0]["kwargs"]["minimal_response"] is False
        assert history_calls[0]["kwargs"]["no_attributes"] is False
        assert history_calls[0]["kwargs"]["significant_changes_only"] is False

    def test_haal_history_items_laat_attributen_weg_voor_numerieke_history(self):
        history_calls = []
        app = _maak_app(
            history={"sensor.test": [_history_item("1.0", "2026-05-24T14:00:00+02:00")]},
            history_calls=history_calls,
        )

        app._haal_history_items("sensor.test", dagen=2)

        assert "minimal_response" not in history_calls[0]["kwargs"]
        assert "no_attributes" not in history_calls[0]["kwargs"]
        assert history_calls[0]["kwargs"]["significant_changes_only"] is False

    def test_historische_float_state_gebruikt_laatst_bekende_waarde_op_starttijd(self):
        app = _maak_app(
            states={"sensor.test": "9.0"},
            history={
                "sensor.test": [
                    _history_item("1.0", "2026-05-24T13:50:00+02:00"),
                    _history_item("2.0", "2026-05-24T14:00:00+02:00"),
                    _history_item("3.0", "2026-05-24T14:01:00+02:00"),
                ]
            },
        )

        waarde, bron = app._historische_float_state(
            "sensor.test",
            datetime.fromisoformat("2026-05-24T14:00:00+02:00"),
        )

        assert waarde == 2.0
        assert bron == "history"

    def test_haal_accustatus_gebruikt_history_op_dp_start(self):
        tijd = "2026-05-24T14:00:00+02:00"
        app = _maak_app(
            history={
                "sensor.zendure_2400_ac_indicatie_beschikbare_energie": [
                    _history_item("2.33", tijd),
                ],
                "sensor.zendure_2400_ac_indicatie_benodigde_energie": [
                    _history_item("1.20", tijd),
                ],
                "sensor.zendure_2400_ac_rte_totaal": [
                    _history_item("85", tijd),
                ],
                "input_number.zendure_2400_ac_max_oplaadvermogen": [
                    _history_item("2100", tijd),
                ],
                "input_number.zendure_2400_ac_max_ontlaadvermogen": [
                    _history_item("1500", tijd),
                ],
                "sensor.zendure_2400_ac_minimale_laadpercentage": [
                    _history_item("5", tijd),
                ],
                "sensor.zendure_2400_ac_maximale_laadpercentage": [
                    _history_item("95", tijd),
                ],
            }
        )

        accu, hw_min_pct, hw_max_pct, bronnen = app._haal_accustatus(
            datetime.fromisoformat(tijd)
        )
        eta = math.sqrt(0.85)

        assert accu.huidig_kwh == pytest.approx(2.33 / eta)
        assert accu.max_kwh == pytest.approx(2.33 / eta + 1.20 * eta)
        assert accu.max_laad_w == 2100
        assert accu.max_ontlaad_w == 1500
        assert hw_min_pct == 5
        assert hw_max_pct == 95
        assert bronnen["beschikbare_energie"] == "history"
        assert bronnen["benodigde_energie"] == "history"

    def test_haal_accustatus_gebruikt_actueel_als_historische_som_nul_is(self):
        tijd = "2026-08-12T21:45:00+02:00"
        logregels = []
        app = _maak_app(
            states={
                "sensor.zendure_2400_ac_indicatie_beschikbare_energie": "0",
                "sensor.zendure_2400_ac_indicatie_benodigde_energie": "5.55",
            },
            history={
                "sensor.zendure_2400_ac_indicatie_beschikbare_energie": [
                    _history_item("0", tijd),
                ],
                "sensor.zendure_2400_ac_indicatie_benodigde_energie": [
                    _history_item("0.0", tijd),
                ],
            },
        )
        app.log = lambda bericht, **kwargs: logregels.append((bericht, kwargs))

        accu, _, _, bronnen = app._haal_accustatus(datetime.fromisoformat(tijd))
        eta = math.sqrt(0.90)

        assert accu.huidig_kwh == 0.0
        assert accu.max_kwh == pytest.approx(5.55 * eta)
        assert bronnen["beschikbare_energie"] == "huidig_wegens_ongeldige_history"
        assert bronnen["benodigde_energie"] == "huidig_wegens_ongeldige_history"
        assert len(logregels) == 1
        assert "actuele energie-indicaties gebruikt" in logregels[0][0]
        assert logregels[0][1]["level"] == "WARNING"

    def test_haal_accustatus_houdt_nul_als_actuele_combinatie_onvolledig_is(self):
        tijd = "2026-08-12T21:45:00+02:00"
        app = _maak_app(
            states={
                "sensor.zendure_2400_ac_indicatie_beschikbare_energie": "0",
                "sensor.zendure_2400_ac_indicatie_benodigde_energie": "unavailable",
            },
            history={
                "sensor.zendure_2400_ac_indicatie_beschikbare_energie": [
                    _history_item("0", tijd),
                ],
                "sensor.zendure_2400_ac_indicatie_benodigde_energie": [
                    _history_item("0.0", tijd),
                ],
            },
        )

        accu, _, _, bronnen = app._haal_accustatus(datetime.fromisoformat(tijd))

        assert accu.max_kwh == 0.0
        assert bronnen["beschikbare_energie"] == "history"
        assert bronnen["benodigde_energie"] == "history"


class TestStrategieAdvies:
    def test_thermische_meetstatistiek_houdt_ongewijzigde_recorder_state_vast(self):
        start = datetime(2026, 8, 26, 20, 0, tzinfo=timezone.utc)
        temperatuur_samples = []
        buiten_samples = []
        for index in range(97):
            tijd = start + timedelta(minutes=5 * index)
            duur_h = index * 5 / 60.0
            temperatuur_samples.append((tijd, 20.0 + 10.0 * (0.5 ** (duur_h / 6.0))))
            buiten_samples.append((tijd, 20.0))

        statistiek = bereken_thermische_meetstatistiek(
            [(start, 0.0)],
            temperatuur_samples,
            5.0,
            buiten_samples=buiten_samples,
            nu=start + timedelta(hours=8),
        )

        assert statistiek["afkoeling"]["blokken"] == 1
        assert statistiek["afkoeling"]["blokken_voldoende_duur"] == 1
        assert statistiek["afkoeling"]["metingen"] == 1
        assert statistiek["afkoeling"]["schatting_h"] == pytest.approx(6.0)

    def test_numerieke_samples_bewaart_unknown_als_onderbreking(self):
        start = datetime(2026, 8, 26, 20, 0, tzinfo=timezone.utc)
        app = _maak_app()

        samples = app._haal_numerieke_samples(
            [
                _history_item("0", start.isoformat()),
                _history_item("unavailable", (start + timedelta(hours=1)).isoformat()),
                _history_item("100", (start + timedelta(hours=2)).isoformat()),
            ],
            behoud_gaten=True,
        )

        assert [waarde for _, waarde in samples] == [0.0, None, 100.0]

    def test_thermische_meetstatistiek_schat_factor_uit_vermogen_en_temperatuur(self):
        start = datetime(2026, 8, 26, 8, 0, tzinfo=timezone.utc)
        vermogen_samples = []
        temperatuur_samples = []
        for index in range(13):
            tijd = start + timedelta(minutes=5 * index)
            vermogen_samples.append((tijd, 2500.0 if index < 12 else 0.0))
            temperatuur_samples.append((tijd, 20.0 + 5.0 * index / 12.0))

        statistiek = bereken_thermische_meetstatistiek(
            vermogen_samples,
            temperatuur_samples,
            5.0,
            nu=start + timedelta(minutes=65),
        )

        assert statistiek["status"] == "ok"
        assert statistiek["laden"]["blokken"] == 1
        assert statistiek["laden"]["stijgende_blokken"] == 1
        assert statistiek["laden"]["schatting_c_per_c2h"] == pytest.approx(20.0)
        assert statistiek["laden"]["mediaan_c_per_c2h"] == pytest.approx(20.0)
        assert statistiek["afkoeling"]["status"] == "geen_omgevingssensor"

    def test_thermische_meetstatistiek_schat_halvering_uit_rust_en_omgeving(self):
        start = datetime(2026, 8, 26, 8, 0, tzinfo=timezone.utc)
        vermogen_samples = []
        temperatuur_samples = []
        buiten_samples = []
        for index in range(13):
            tijd = start + timedelta(minutes=5 * index)
            duur_h = index * 5 / 60.0
            vermogen_samples.append((tijd, 0.0))
            temperatuur_samples.append((tijd, 20.0 + 8.0 * (0.5**duur_h)))
            buiten_samples.append((tijd, 20.0))

        statistiek = bereken_thermische_meetstatistiek(
            vermogen_samples,
            temperatuur_samples,
            5.0,
            buiten_samples=buiten_samples,
            nu=start + timedelta(hours=1),
        )

        assert statistiek["status"] == "ok"
        assert statistiek["afkoeling"]["status"] == "ok"
        assert statistiek["afkoeling"]["metingen"] == 1
        assert statistiek["afkoeling"]["schatting_h"] == pytest.approx(1.0)

    def test_afkoeling_accepteert_exact_dertig_minuten_zonder_floatafrondingsfout(self):
        start = datetime(2026, 8, 26, 8, 0, tzinfo=timezone.utc)
        vermogen_samples = []
        temperatuur_samples = []
        buiten_samples = []
        for index in range(7):
            tijd = start + timedelta(minutes=5 * index)
            duur_h = index * 5 / 60.0
            vermogen_samples.append((tijd, 0.0))
            temperatuur_samples.append((tijd, 20.0 + 8.0 * (0.5**duur_h)))
            buiten_samples.append((tijd, 20.0))

        statistiek = bereken_thermische_meetstatistiek(
            vermogen_samples,
            temperatuur_samples,
            5.0,
            buiten_samples=buiten_samples,
            nu=start + timedelta(minutes=30),
        )

        assert statistiek["afkoeling"]["blokken_voldoende_duur"] == 1
        assert statistiek["afkoeling"]["metingen"] == 1
        assert statistiek["afkoeling"]["schatting_h"] == pytest.approx(1.0)

    def test_afkoeling_staat_thermisch_kleine_vermogensbewegingen_toe(self):
        start = datetime(2026, 8, 26, 8, 0, tzinfo=timezone.utc)
        vermogen_samples = []
        temperatuur_samples = []
        buiten_samples = []
        for index in range(7):
            tijd = start + timedelta(minutes=5 * index)
            duur_h = index * 5 / 60.0
            vermogen_samples.append((tijd, 400.0))
            temperatuur_samples.append((tijd, 20.0 + 8.0 * (0.5**duur_h)))
            buiten_samples.append((tijd, 20.0))

        statistiek = bereken_thermische_meetstatistiek(
            vermogen_samples,
            temperatuur_samples,
            5.0,
            buiten_samples=buiten_samples,
            nu=start + timedelta(minutes=30),
        )

        assert statistiek["afkoeling"]["thermische_rust_max_w"] == 500
        assert statistiek["afkoeling"]["metingen"] == 1

    def test_afkoeling_sluit_vermogen_boven_tien_procent_c_uit(self):
        start = datetime(2026, 8, 26, 8, 0, tzinfo=timezone.utc)
        vermogen_samples = []
        temperatuur_samples = []
        buiten_samples = []
        for index in range(7):
            tijd = start + timedelta(minutes=5 * index)
            duur_h = index * 5 / 60.0
            vermogen_samples.append((tijd, 600.0))
            temperatuur_samples.append((tijd, 20.0 + 8.0 * (0.5**duur_h)))
            buiten_samples.append((tijd, 20.0))

        statistiek = bereken_thermische_meetstatistiek(
            vermogen_samples,
            temperatuur_samples,
            5.0,
            buiten_samples=buiten_samples,
            nu=start + timedelta(minutes=30),
        )

        assert statistiek["afkoeling"]["blokken"] == 0
        assert statistiek["afkoeling"]["metingen"] == 0

    def test_advies_gebruikt_buienradar_history_zonder_ingestelde_sensor(self):
        nu = datetime.now().astimezone()
        slot = _advies_slot(nu - timedelta(minutes=30), 0.25)
        slot["buiten_temp_c"] = 99.0
        app = _maak_app(
            states={
                "sensor.buienradar_temperature": "18.5",
                "sensor.dynamisch_handelsstrategie": {
                    "state": "0.0",
                    "attributes": {
                        "slots_grafiek": [slot],
                        "accu_max_kwh": 5.0,
                    },
                },
            },
            history={
                "sensor.buienradar_temperature": [
                    _history_item("18.5", (nu - timedelta(minutes=30)).isoformat()),
                ],
            },
        )
        app.args["default_buitentemperatuur_sensor"] = "sensor.buienradar_temperature"
        gepubliceerd = {}

        def set_state(entity_id, *, state, attributes):
            gepubliceerd[entity_id] = {"state": state, "attributes": attributes}

        app.set_state = set_state

        app.bereken_strategie_advies({"trigger": "test"})

        attributen = gepubliceerd["sensor.dynamisch_strategie_advies"]["attributes"]
        assert attributen["buitentemperatuur_bron"] == (
            "sensor.buienradar_temperature.state_history"
        )
        assert attributen["buitentemperatuur_samples"] == 1
        assert attributen["buitentemperatuur_sensor_samples"] == 1

    def test_ingestelde_buitentemperatuur_sensor_heeft_voorrang_op_buienradar(self):
        app = _maak_app(
            states={
                "input_text.dynamisch_buitentemperatuur_sensor": "sensor.temperatuur_tuin",
                "sensor.buienradar_temperature": "18.5",
            }
        )
        app.args["default_buitentemperatuur_sensor"] = "sensor.buienradar_temperature"

        assert app._haal_buitentemperatuur_sensor_entity() == "sensor.temperatuur_tuin"

    def test_advies_gebruikt_geen_forecastslots_als_historische_buitentemperatuur(self):
        nu = datetime.now().astimezone()
        slot = _advies_slot(nu - timedelta(minutes=30), 0.25)
        slot["buiten_temp_c"] = 18.5
        app = _maak_app(
            states={
                "sensor.dynamisch_handelsstrategie": {
                    "state": "0.0",
                    "attributes": {
                        "slots_grafiek": [slot],
                        "accu_max_kwh": 5.0,
                    },
                },
            }
        )
        gepubliceerd = {}
        app.set_state = lambda entity_id, *, state, attributes: gepubliceerd.update(
            {entity_id: {"state": state, "attributes": attributes}}
        )

        app.bereken_strategie_advies({"trigger": "test"})

        attributen = gepubliceerd["sensor.dynamisch_strategie_advies"]["attributes"]
        assert attributen["buitentemperatuur_bron"] == "niet_beschikbaar"
        assert attributen["buitentemperatuur_samples"] == 0

    def test_statistische_opwarming_is_onafhankelijk_van_huidige_helperwaarde(self):
        meetstatistiek = {
            "status": "ok",
            "laden": {
                "schatting_c_per_c2h": 42.0,
                "mediaan_c_per_c2h": 41.0,
                "p25_c_per_c2h": 38.0,
                "p75_c_per_c2h": 45.0,
                "blokken": 5,
                "stijgende_blokken": 4,
                "gemiddelde_c": 0.4,
                "betrouwbaarheid": "middel",
            },
            "ontladen": {},
            "afkoeling": {
                "status": "geen_omgevingssensor",
                "metingen": 0,
                "betrouwbaarheid": "laag",
            },
        }

        adviezen = []
        for huidige_waarde in (96.0, 63.0):
            app = _maak_app(
                states={
                    "input_number.dynamisch_warmte_stijging_laden_c_per_c2h": str(
                        huidige_waarde
                    ),
                }
            )
            adviezen.append(
                app._bouw_strategie_advies(
                    [],
                    [],
                    14,
                    meetstatistiek=meetstatistiek,
                )
            )

        assert [
            advies["statistische_schatting_warmte_stijging_laden_c_per_c2h"]
            for advies in adviezen
        ] == [42.0, 42.0]
        assert [
            advies["aanbevolen_warmte_stijging_laden_c_per_c2h"]
            for advies in adviezen
        ] == [42.0, 42.0]
        assert [
            advies["ingesteld_warmte_stijging_laden_c_per_c2h"]
            for advies in adviezen
        ] == [96.0, 63.0]

    def test_advies_gebruikt_actuele_slots_grafiek_als_history_geen_slots_heeft(self):
        nu = datetime.now().astimezone()
        slots = [
            _advies_slot(nu - timedelta(hours=10 - index), 1.0, "laden", 25.0)
            for index in range(8)
        ]
        temp_history = [
            _history_item("25.0", slot["end"])
            for slot in slots
        ]
        gepubliceerde_states = []
        app = _maak_app(
            states={
                "input_number.dynamisch_advies_analyse_dagen": "14",
                "sensor.dynamisch_handelsstrategie": {
                    "state": "1.0",
                    "attributes": {"slots_grafiek": slots},
                },
            },
            history={
                "sensor.dynamisch_handelsstrategie": [
                    {
                        "state": "1.0",
                        "attributes": {},
                        "last_changed": (nu - timedelta(hours=1)).isoformat(),
                    }
                ],
                "sensor.zendure_2400_ac_warmste_batterij_temperatuur": temp_history,
            },
        )
        app.set_state = lambda entity, state, attributes: gepubliceerde_states.append(
            {"entity": entity, "state": state, "attributes": attributes}
        )

        app.bereken_strategie_advies({"trigger": "test"})

        advies = gepubliceerde_states[-1]
        attributes = advies["attributes"]
        assert advies["entity"] == "sensor.dynamisch_strategie_advies"
        # The deployed advice also requires measured power history, absent here.
        assert advies["state"] == "te_weinig_meetdata"
        assert attributes["geanalyseerde_slots"] == 8
        assert attributes["temperatuur_vergelijkingen"] == 8
        assert attributes["strategie_slots_uit_history"] == 0
        assert attributes["strategie_slots_uit_huidige_sensor"] == 8
        assert attributes["strategie_history_items_met_slots"] == 0
        assert attributes["vermogen_samples"] == 0
        assert (
            attributes["statistische_schatting_warmte_stijging_laden_tekst"]
            == "Onvoldoende data"
        )


class TestStrategieConfig:
    def test_haal_standby_verbruik_gebruikt_helperwaarde(self):
        app = _maak_app(
            states={"input_number.dynamisch_standby_verbruik_w": "7.5"}
        )

        assert app._haal_standby_verbruik_w() == 7.5

    def test_haal_standby_verbruik_gebruikt_default_bij_onbekende_helper(self):
        app = _maak_app(
            states={"input_number.dynamisch_standby_verbruik_w": "unknown"}
        )

        assert app._haal_standby_verbruik_w() == 5.0

    def test_haal_standby_verbruik_blijft_niet_negatief(self):
        app = _maak_app(
            states={"input_number.dynamisch_standby_verbruik_w": "-2"}
        )

        assert app._haal_standby_verbruik_w() == 0.0

    def test_haal_minimum_vermogen_gebruikt_helperwaarde(self):
        app = _maak_app(
            states={"input_number.dynamisch_minimum_vermogen_w": "225"}
        )

        assert app._haal_minimum_vermogen_w() == 225

    def test_haal_minimum_vermogen_rondt_omhoog_naar_aansturingstap(self):
        app = _maak_app(
            states={"input_number.dynamisch_minimum_vermogen_w": "226"}
        )

        assert app._haal_minimum_vermogen_w() == 250

    def test_haal_minimum_vermogen_gebruikt_default_bij_onbekende_helper(self):
        app = _maak_app(
            states={"input_number.dynamisch_minimum_vermogen_w": "unknown"}
        )

        assert app._haal_minimum_vermogen_w() == 100

    def test_haal_minimum_vermogen_begrenst_bereik(self):
        app_laag = _maak_app(
            states={"input_number.dynamisch_minimum_vermogen_w": "25"}
        )
        app_hoog = _maak_app(
            states={"input_number.dynamisch_minimum_vermogen_w": "3500"}
        )

        assert app_laag._haal_minimum_vermogen_w() == 50
        assert app_hoog._haal_minimum_vermogen_w() == 3000


def test_strategie_input_numbers_hebben_geen_initial_waarde():
    package = (
        Path(__file__).parent.parent
        / "Dutch (NL) Integration"
        / "packages"
        / "zendure_local_nl.yaml"
    )
    tekst = package.read_text(encoding="utf-8")
    input_number_blok = tekst.split("input_number:", 1)[1].split("template:", 1)[0]

    assert "initial:" not in input_number_blok


def test_strategie_helpernamen_zijn_kort():
    package = (
        Path(__file__).parent.parent
        / "Dutch (NL) Integration"
        / "packages"
        / "zendure_local_nl.yaml"
    )
    tekst = package.read_text(encoding="utf-8")

    oude_labels = (
        "Dynamisch Packtemp",
        "Dynamisch C-waarde Penalty",
        "Dynamisch Actuele Buitentemperatuur Sensor",
        "Dynamisch Forecast Weather Entity",
        "Dynamisch Handelsstrategie Herberekenen",
        "Dynamisch Strategie Advies Herberekenen",
    )
    for label in oude_labels:
        assert label not in tekst

    nieuwe_labels = (
        "name: Strategie verversen",
        "name: Advies verversen",
        "name: Warmtestraf laden",
        "name: Afkoeling halveertijd",
        "name: Opwarming laden",
        "name: Max temp bij SoC >80%",
        "name: Straf boven temp-limiet",
        "name: Minimum vermogen",
        "name: Buitentemp sensor",
        "name: Weer forecast",
    )
    for label in nieuwe_labels:
        assert label in tekst


def test_strategie_dashboard_groepeert_korte_instellingen():
    dashboard = (
        Path(__file__).parent.parent
        / "Dutch (NL) Integration"
        / "dashboard_strategie.yaml"
    )
    tekst = dashboard.read_text(encoding="utf-8")

    for label in ("Packtemp", "packtemp", "Pack temp"):
        assert label not in tekst

    for titel in (
        "title: Advies",
        "title: Warmtemodel",
        "title: Temperatuurgrenzen",
        "title: Vermogensgrenzen",
        "title: SoC-sturing",
        "title: Weerdata",
        "title: Straf per slot",
    ):
        assert titel in tekst

    assert "input_number.dynamisch_minimum_vermogen_w" in tekst
    assert "attribute: dp_vermogen_stap_w" in tekst
    assert "sensor.dynamisch_handelsstrategie_economisch" in tekst
    assert "sensor.dynamisch_handelsstrategie_na_saldering" in tekst
    assert "name: Gekozen met penalties" in tekst
    assert "name: Economisch optimaal" in tekst
    assert "name: Na salderingsregeling" in tekst
    assert "title: Verwachte prijs+RTE-winst per slot" in tekst
    assert "title: Cumulatieve penalties — huidige planning" in tekst
    for attribuut in (
        "penalty_totaal_eur",
        "warmte_penalty_laden_totaal_eur",
        "warmte_penalty_ontladen_totaal_eur",
        "overtemp_penalty_totaal_eur",
        "hoge_soc_verblijf_penalty_totaal_eur",
        "lage_soc_verblijf_penalty_totaal_eur",
    ):
        assert f"attribute: {attribuut}" in tekst

    for attribuut in (
        "statistische_schatting_warmte_stijging_laden_tekst",
        "statistische_schatting_warmte_stijging_ontladen_tekst",
        "statistische_schatting_afkoeling_tekst",
        "statistische_spreiding_warmte_stijging_laden_tekst",
        "statistische_spreiding_warmte_stijging_ontladen_tekst",
        "aanbevolen_temp_penalty_tekst",
        "aanbevolen_warmte_penalty_laden_tekst",
        "aanbevolen_warmte_penalty_ontladen_tekst",
    ):
        assert f"attribute: {attribuut}" in tekst

    assert "title: Berekening per waarde" in tekst
    assert tekst.count("<details>") >= 6
    assert tekst.count("<summary>") >= 6
    assert "komt niet voor in de schattingsformule" in tekst
    assert "attribute: buitentemperatuur_bron" in tekst
    assert "attribute: buitentemperatuur_samples" in tekst
    assert "attribute: statistische_afkoeling_blokken_voldoende_duur" in tekst
    assert "attribute: statistische_afkoeling_afwijzingen_tekst" in tekst
    assert "sensor.dynamisch_handelsstrategie.attributes.slots[].buiten_temp_c" in tekst
    assert "wordt niet gebruikt" in tekst


def test_bouw_grafiek_slots_bewaart_laatste_acht_uur():
    nu = datetime(2026, 5, 24, 14, 0, tzinfo=timezone.utc)
    oud = _slot(nu - timedelta(hours=10), 1, "te-oud")
    recent = _slot(nu - timedelta(hours=5), 1, "recent")
    toekomst = _slot(nu + timedelta(hours=1), 1, "toekomst")

    grafiek_slots = bouw_grafiek_slots([oud, recent], [toekomst], nu)

    assert [slot["label"] for slot in grafiek_slots] == ["recent", "toekomst"]


def test_bouw_grafiek_slots_gebruikt_nieuwe_slot_bij_dubbele_tijd():
    nu = datetime(2026, 5, 24, 14, 0, tzinfo=timezone.utc)
    start = nu + timedelta(hours=1)
    vorig = _slot(start, 1, "vorig")
    nieuw = _slot(start, 1, "nieuw")

    grafiek_slots = bouw_grafiek_slots([vorig], [nieuw], nu)

    assert [slot["label"] for slot in grafiek_slots] == ["nieuw"]


def test_haal_grafiek_slots_uit_history_items_leest_recente_slots():
    nu = datetime(2026, 5, 24, 14, 0, tzinfo=timezone.utc)
    oud = _slot(nu - timedelta(hours=10), 1, "te-oud")
    recent_vroeg = _slot(nu - timedelta(hours=2), 1, "recent-vroeg")
    recent_laat = _slot(nu - timedelta(hours=2), 1, "recent-laat")
    te_laat_gepubliceerd = _slot(nu - timedelta(hours=1), 1, "na-slot-einde")

    history_items = [
        {
            "last_changed": (nu - timedelta(hours=7)).isoformat(),
            "attributes": {"slots": [oud]},
        },
        {
            "last_changed": (nu - timedelta(hours=2, minutes=30)).isoformat(),
            "attributes": {"slots": [recent_vroeg]},
        },
        {
            "last_changed": (nu - timedelta(hours=1, minutes=15)).isoformat(),
            "attributes": {"slots": [recent_laat]},
        },
        {
            "last_changed": (nu + timedelta(minutes=5)).isoformat(),
            "attributes": {"slots": [te_laat_gepubliceerd]},
        },
        {
            "last_changed": (nu - timedelta(hours=1)).isoformat(),
            "attributes": {"slots_grafiek": [recent_laat]},
        },
    ]

    grafiek_slots = haal_grafiek_slots_uit_history_items(history_items, nu)

    assert [slot["label"] for slot in grafiek_slots] == ["recent-laat"]


def test_volledig_actief_slot_behoudt_opdracht_in_plaats_van_restdoel():
    nu = datetime.now().astimezone()
    slot = {
        'start': (nu - timedelta(minutes=10)).isoformat(),
        'end': (nu + timedelta(minutes=5)).isoformat(),
        'actie': 'laden', 'vermogen_w': 600, 'volledige_slots': True,
        'soc_na_kwh': 1.5, 'stop_soc_pct': 100,
    }
    app = _maak_app()
    voor = dict(slot)
    app._corrigeer_actief_slot_vermogen([slot], object(), 10, 100)
    assert slot == voor


class TestRendementPerVermogenConfig:
    def _accu(self, args):
        tijd = "2026-12-01T22:00:00+01:00"
        app = _maak_app(history={
            "sensor.zendure_2400_ac_indicatie_beschikbare_energie": [_history_item("1.0", tijd)],
            "sensor.zendure_2400_ac_indicatie_benodigde_energie": [_history_item("1.0", tijd)],
            "sensor.zendure_2400_ac_efficientie_import_24u_gemiddelde": [_history_item("93.7", tijd)],
            "sensor.zendure_2400_ac_efficientie_export_24u_gemiddelde": [_history_item("94.5", tijd)],
        })
        app.args = args
        accu, _, _, bronnen = app._haal_accustatus(datetime.fromisoformat(tijd))
        return accu, bronnen

    def test_standaard_gebruikt_gemeten_vast_verlies_per_unit(self):
        accu, bronnen = self._accu({})
        assert accu.vast_verlies_laden_w == 14.0
        assert accu.vast_verlies_ontladen_w == 14.0
        assert accu.unit_max_laad_w == 1000.0
        assert accu.unit_max_ontlaad_w == 800.0
        assert accu.aantal_units == 3
        assert accu.eta_ontlaad_bij(800) == pytest.approx(0.945)
        assert accu.eta_ontlaad_bij(100) < 0.90
        assert bronnen["rendement_per_vermogen"] == "vast_verlies_per_unit"

    def test_nul_vast_verlies_valt_terug_op_constant_rendement(self):
        accu, bronnen = self._accu({
            "rendement_vast_verlies_laden_w": 0,
            "rendement_vast_verlies_ontladen_w": 0,
        })
        assert accu.eta_laad_bij(100) == pytest.approx(0.937)
        assert accu.eta_ontlaad_bij(100) == pytest.approx(0.945)
        assert bronnen["rendement_per_vermogen"] == "constant"

    def test_eigen_waarden_uit_apps_yaml(self):
        accu, _ = self._accu({
            "rendement_vast_verlies_laden_w": "12.5",
            "rendement_vast_verlies_ontladen_w": 16,
            "rendement_unit_max_laad_w": 800,
            "rendement_unit_max_ontlaad_w": 600,
            "rendement_aantal_units": 2,
        })
        assert accu.vast_verlies_laden_w == 12.5
        assert accu.vast_verlies_ontladen_w == 16.0
        assert accu.unit_max_laad_w == 800.0
        assert accu.unit_max_ontlaad_w == 600.0
        assert accu.aantal_units == 2

    def test_ongeldige_waarden_vallen_terug_op_standaard(self):
        accu, _ = self._accu({
            "rendement_vast_verlies_laden_w": "onzin",
            "rendement_vast_verlies_ontladen_w": -3,
            "rendement_aantal_units": 0,
        })
        assert accu.vast_verlies_laden_w == 14.0
        assert accu.vast_verlies_ontladen_w == 14.0
        assert accu.aantal_units == 3
