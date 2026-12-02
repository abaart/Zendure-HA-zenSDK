from datetime import datetime, timedelta, timezone
import sys
from pathlib import Path
from copy import deepcopy
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "appdaemon/apps"))
from strategie_dp import Accustatus
from strategie_kalender import (
    behoud_lopend_slot, volgende_kwartiergrens, projecteer_energie,
    kalenderdagresultaten, geplande_kasstroom,
)

TZ = ZoneInfo("Europe/Amsterdam")

def slot(start, end, action="rust", power=0, before=50, after=50):
    return dict(start=start.isoformat(), end=end.isoformat(), actie=action,
        vermogen_w=power, verwacht_vermogen_w=power, prijs_ct=40,
        inkoop_prijs_ct=40, verkoop_prijs_ct=40, soc_voor_pct=before,
        soc_na_pct=after, winst_eur=power/1000*(end.timestamp()-start.timestamp())/3600*.4*(-1 if action=="laden" else 1),
        stop_soc_pct=100 if action=="laden" else 10, volledige_slots=True)

@pytest.mark.parametrize("stamp,expected", [
    ("2026-11-01T19:55:56+01:00", "2026-11-01T19:00:00+00:00"),
    ("2026-11-01T20:00:00+01:00", "2026-11-01T19:15:00+00:00"),
    ("2026-10-25T02:55:00+02:00", "2026-10-25T01:00:00+00:00"),
    ("2026-03-29T01:55:00+01:00", "2026-03-29T01:00:00+00:00"),
])
def test_future_quarter_including_both_clock_changes(stamp, expected):
    assert volgende_kwartiergrens(datetime.fromisoformat(stamp)).isoformat()==expected

def test_frozen_current_command_keeps_power_direction_and_soc_stop():
    start=datetime(2026,11,1,19,45,tzinfo=TZ)
    original=slot(start,start+timedelta(minutes=15),"laden",600)
    saved=deepcopy(original)
    frozen=behoud_lopend_slot([original],start+timedelta(minutes=11),start+timedelta(minutes=15))[0]
    assert (frozen['actie'],frozen['vermogen_w'],frozen['stop_soc_pct'])==('laden',600,100)
    assert original==saved
    assert frozen['behouden_tot_kwartiergrens'] is True

def test_project_only_remaining_minutes_from_current_measurement():
    now=datetime(2026,11,1,19,56,tzinfo=TZ)
    accu=Accustatus(1,5,.9,.95,3000,2400)
    assert projecteer_energie(accu,dict(actie='ontladen',vermogen_w=600),now,volgende_kwartiergrens(now),15.5)==pytest.approx(1-.6*(4/60)/.95-.0155*(4/60))
    assert accu.huidig_kwh==1

def test_projectie_gebruikt_rendement_bij_het_lopende_vermogen():
    now=datetime(2026,11,1,19,56,tzinfo=TZ)
    grens=volgende_kwartiergrens(now)
    accu=Accustatus(1,5,.9,.95,3000,2400,vast_verlies_laden_w=14,vast_verlies_ontladen_w=14)
    ontladen=projecteer_energie(accu,dict(actie='ontladen',vermogen_w=100),now,grens,0)
    assert ontladen==pytest.approx(1-.1*(4/60)/accu.eta_ontlaad_bij(100))
    assert ontladen<1-.1*(4/60)/.95
    laden=projecteer_energie(accu,dict(actie='laden',vermogen_w=100),now,grens,0)
    assert laden==pytest.approx(1+.1*(4/60)*accu.eta_laad_bij(100))
    assert laden<1+.1*(4/60)*.9

def day_fixture(date):
    begin=datetime.fromisoformat(date).replace(tzinfo=TZ)
    after=begin+timedelta(days=2)
    rows=[]
    t=begin.timestamp()
    while t<after.timestamp():
        rows.append(dict(quarter_start=int(t),price_eur_kwh=.4))
        t+=900
    # One long idle slot makes coverage test independent of quarter generation.
    schema=[slot(begin,after,before=50,after=40)]
    return begin,after,rows,schema

@pytest.mark.parametrize('date,hours', [('2026-11-01',24),('2026-10-25',25),('2026-03-29',23)])
def test_calendar_days_have_actual_duration_and_inventory_cancels_between_days(date,hours):
    begin,after,rows,schema=day_fixture(date)
    now=begin+timedelta(hours=1)
    realized=dict(kasstroom_eur=.1,laadkosten_eur=.2,ontlaadwaarde_eur=.3)
    results=kalenderdagresultaten(schema,now,rows,50,5,.9,realized)
    assert results[0]['dag_uren']==hours
    assert results[0]['gerealiseerde_kasstroom_eur']==.1
    assert results[1]['gerealiseerde_kasstroom_eur']==0
    assert results[0]['voorraadwaarde_eur_per_kwh']==pytest.approx(.36)
    assert sum(r['voorraadcorrectie_eur'] for r in results)==pytest.approx(-.5*.36)

def test_owned_energy_sale_is_not_reported_as_new_profit():
    begin,after,rows,_=day_fixture('2026-11-01')
    tomorrow=begin+timedelta(days=1)
    schema=[slot(begin,tomorrow,'ontladen',1000/24,before=50,after=30),slot(tomorrow,after,before=30,after=30)]
    actual=dict(kasstroom_eur=0,laadkosten_eur=0,ontlaadwaarde_eur=0)
    today,_=kalenderdagresultaten(schema,begin,rows,50,5,1,actual)
    assert today['kasstroom_eur']==pytest.approx(.4)
    assert today['voorraadcorrectie_eur']==pytest.approx(-.4)
    assert today['winst_eur']==pytest.approx(0)

def test_calendar_uses_directional_prices_and_values_inventory_at_export_price():
    begin, after, rows, _ = day_fixture('2027-01-01')
    tomorrow = begin + timedelta(days=1)
    quarter = timedelta(minutes=15)
    for row in rows:
        row['export_price_eur_kwh'] = 0.12
    rows[1]['export_price_eur_kwh'] = 0.0
    rows[2]['export_price_eur_kwh'] = -0.08
    schema = [
        slot(begin, begin + quarter, 'laden', 2000, before=50, after=60),
        slot(begin + quarter, begin + 3 * quarter, 'ontladen', 2000, before=60, after=40),
        slot(begin + 3 * quarter, tomorrow, before=40, after=40),
        slot(tomorrow, after, before=40, after=40),
    ]
    actual = dict(kasstroom_eur=0, laadkosten_eur=0, ontlaadwaarde_eur=0)
    today, next_day = kalenderdagresultaten(schema, begin, rows, 50, 5, 0.9, actual)
    assert today['laadkosten_eur'] == pytest.approx(0.20)
    assert today['ontlaadwaarde_eur'] == pytest.approx(-0.04)
    assert today['kasstroom_eur'] == pytest.approx(-0.24)
    reference = (94 * 0.12 - 0.08) / 96
    assert today['referentieprijs_eur_kwh'] == pytest.approx(reference)
    assert today['voorraadcorrectie_eur'] == pytest.approx(-0.5 * reference * 0.9)
    assert next_day['voorraadwaarde_eur_per_kwh'] == today['voorraadwaarde_eur_per_kwh']


def test_missing_future_interval_is_unavailable_instead_of_zero_profit():
    begin,after,rows,schema=day_fixture('2026-11-01')
    schema[0]['start']=(begin+timedelta(hours=1)).isoformat()
    with pytest.raises(ValueError,match='Planning dekt'):
        geplande_kasstroom(schema,begin,after,{})

def test_negative_price_charge_and_partial_current_quarter():
    begin=datetime(2026,11,1,12,tzinfo=TZ)
    schema=[slot(begin,begin+timedelta(minutes=15),'laden',600)]
    cash=geplande_kasstroom(schema,begin+timedelta(minutes=10),begin+timedelta(minutes=15),{int(begin.timestamp()):-.1})
    assert cash['kasstroom_eur']==pytest.approx(.005)

def test_separate_conversion_efficiencies_and_fallback():
    from test_dynamisch_handelen import _maak_app
    values={'sensor.zendure_2400_ac_indicatie_beschikbare_energie':'1.9',
            'sensor.zendure_2400_ac_indicatie_benodigde_energie':'2',
            'sensor.zendure_2400_ac_rte_totaal':'81',
            'sensor.zendure_2400_ac_efficientie_import_24u_gemiddelde':'92',
            'sensor.zendure_2400_ac_efficientie_export_24u_gemiddelde':'95'}
    app=_maak_app(states=values)
    accu,_,_,sources=app._haal_accustatus()
    assert accu.eta_laad==.92 and accu.eta_ontlaad==.95
    assert accu.huidig_kwh==pytest.approx(2)
    assert accu.max_kwh==pytest.approx(3.84)
    assert sources['rendement_laden'].startswith('ac_dc_24u:')
    values['sensor.zendure_2400_ac_efficientie_import_24u_gemiddelde']='unavailable'
    accu,_,_,sources=app._haal_accustatus()
    assert accu.eta_laad==.9 and accu.eta_ontlaad==.95
    assert sources['rendement_laden']=='fallback_cumulatieve_rte'


@pytest.mark.parametrize('cross_boundary',[False,True])
def test_publication_keeps_current_command_and_discards_a_late_calculation(monkeypatch,cross_boundary):
    from test_dynamisch_handelen import _maak_app
    import dynamisch_handelen as module
    now=datetime(2026,11,2,10,7,tzinfo=TZ)
    boundary=volgende_kwartiergrens(now)
    calls=[]
    class Clock(datetime):
        count=0
        @classmethod
        def now(cls,tz=None):
            cls.count+=1
            stamp=now+timedelta(minutes=9) if cross_boundary and cls.count>1 else now
            return stamp.astimezone(tz) if tz else stamp
    monkeypatch.setattr(module,'datetime',Clock)
    current=slot(now.replace(minute=0),now.replace(minute=15),'laden',600)
    entities = (
        'sensor.dynamisch_handelsstrategie',
        module.ECONOMISCHE_STRATEGIE_ENTITY,
        module.NA_SALDERING_STRATEGIE_ENTITY,
    )
    states = {entity: {'state': '1', 'attributes': {'oude_voorspelstatus': 'verouderd'}} for entity in entities}
    states[entities[0]]['attributes']['slots'] = [current]
    app=_maak_app(states=states)
    app._berekening_generatie=1
    app._herberekening_gepland=False
    price_slot={'start':boundary,'end':boundary+timedelta(minutes=15),'price':.4,'duration_h':.25,'resolutie':'kwartierprijs'}
    app._haal_prijsslots=lambda **kw:[price_slot]
    app._haal_accustatus=lambda *args:(Accustatus(2,5,.9,.95,3000,2400),10,100,{})
    therm=dict(batterij_temp_start_c=None,batterij_temp_bron='huidig',buiten_temp_huidig_c=10,
        buiten_temp_bron='huidig',weather_entity='weather.test',forecast_bron='test',forecast_punten=0,
        warmte_afkoeling_halveringstijd_h=7.5,warmte_stijging_laden_c_per_c2h=45,
        warmte_stijging_ontladen_c_per_c2h=26,temp_limiet_c=33,temp_limiet_lage_soc_c=45,
        temp_penalty_factor=.06,temp_penalty_100_soc_factor=2,hoge_soc_verblijf_penalty_factor=1,
        lage_soc_verblijf_penalty_factor=2)
    app._haal_thermische_config=lambda *args:therm
    app._haal_history_items=lambda *args,**kw:[]
    app._ververs_dagwinst=lambda *args:None
    def optimizer(slots,accu,**kw):
        calls.append(accu.huidig_kwh)
        s=slot(slots[0]['start'],slots[0]['end'],'ontladen',1000,before=40,after=35)
        s.update(soc_voor_kwh=2,soc_na_kwh=1.75)
        return [s]
    monkeypatch.setattr(module,'los_dp_op',optimizer)
    published=[]
    def publish(entity, state, attributes, replace=False):
        published.append(entity)
        if not replace:
            attributes = {**states[entity]['attributes'], **attributes}
        states[entity] = {'state': state, 'attributes': attributes}
    app.set_state=publish
    if cross_boundary:
        with pytest.raises(module.StrategieBerekeningGeannuleerd):
            app._bereken_strategie_impl({},1)
        assert not published
        assert app._herberekening_gepland is True
    else:
        app._bereken_strategie_impl({},1)
        assert set(published) == set(entities)
        for entity in entities:
            attrs = states[entity]['attributes']
            assert 'oude_voorspelstatus' not in attrs
            assert attrs['friendly_name']
            assert attrs['unit_of_measurement'] == 'EUR'
            assert attrs['device_class'] == 'monetary'
        a=states['sensor.dynamisch_handelsstrategie']['attributes']
        assert a['planning_geldig_vanaf']==boundary.isoformat()
        assert a['slots'][0]['actie']=='laden' and a['slots'][0]['vermogen_w']==600
        assert a['slots'][0]['stop_soc_pct']==100
        assert a['slots'][1]['actie']=='ontladen'
        assert calls==pytest.approx([2+.6*(8/60)*.9]*3)
