"""Kwartiergrenzen en kalenderdagresultaten zonder Home Assistant-afhankelijkheid."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

TIJDZONE = ZoneInfo("Europe/Amsterdam")


def tijdstip(value):
    result = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if result.tzinfo is None:
        raise ValueError("Tijdstip heeft geen tijdzone")
    return result.astimezone(timezone.utc)


def volgende_kwartiergrens(nu: datetime) -> datetime:
    epoch = int(tijdstip(nu).timestamp())
    return datetime.fromtimestamp((epoch // 900 + 1) * 900, timezone.utc)


def behoud_lopend_slot(schema: list[dict], nu: datetime, ingang: datetime) -> list[dict]:
    """Behoud de actieve vermogensopdracht en begrens een eventueel uurslot."""
    now, boundary = tijdstip(nu), tijdstip(ingang)
    for original in schema:
        start, end = tijdstip(original["start"]), tijdstip(original["end"])
        if start <= now < end:
            slot = deepcopy(original)
            clipped = min(end, boundary)
            fraction = (clipped - start).total_seconds() / (end - start).total_seconds()
            if fraction < 1:
                for prefix in ("soc",):
                    for unit in ("kwh", "pct"):
                        before, after = f"{prefix}_voor_{unit}", f"{prefix}_na_{unit}"
                        if before in slot and after in slot:
                            slot[after] = slot[before] + (slot[after] - slot[before]) * fraction
                slot["winst_eur"] = float(slot.get("winst_eur", 0)) * fraction
            slot["end"] = clipped.astimezone(TIJDZONE).isoformat()
            slot["slot_duur_min"] = (clipped - start).total_seconds() / 60
            slot["behouden_tot_kwartiergrens"] = True
            return [slot]
    return []


def projecteer_energie(accu, slot: dict, nu: datetime, ingang: datetime, standby_w: float) -> float:
    """Schat de voorraad bij de grens vanuit de actuele voorraad en vaste opdracht."""
    uren = max(0.0, (tijdstip(ingang) - tijdstip(nu)).total_seconds() / 3600)
    power = max(0.0, float(slot.get("verwacht_vermogen_w", slot.get("vermogen_w", 0)) or 0))
    action = slot.get("actie", "rust")
    if action == "laden":
        result = accu.huidig_kwh + power / 1000 * uren * accu.eta_laad_bij(power)
    elif action == "ontladen":
        result = accu.huidig_kwh - power / 1000 * uren / accu.eta_ontlaad_bij(power) - standby_w / 1000 * uren
    else:
        result = accu.huidig_kwh - standby_w / 1000 * uren
    return min(accu.max_kwh, max(0.0, result))


def lees_kwartieren(db_path: str, start: datetime, end: datetime) -> list[dict]:
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True, timeout=5) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(
            "SELECT * FROM zendure_quarters WHERE quarter_start >= ? AND quarter_start < ? ORDER BY quarter_start",
            (int(tijdstip(start).timestamp()), int(tijdstip(end).timestamp())),
        )]


def soc_op_tijd(schema: list[dict], moment: datetime) -> float:
    stamp = tijdstip(moment)
    for slot in schema:
        start, end = tijdstip(slot["start"]), tijdstip(slot["end"])
        if start <= stamp <= end:
            fraction = (stamp - start).total_seconds() / (end - start).total_seconds()
            return float(slot["soc_voor_pct"]) + fraction * (float(slot["soc_na_pct"]) - float(slot["soc_voor_pct"]))
    raise ValueError(f"Geen geplande acculading op {moment.isoformat()}")


def geplande_kasstroom(schema: list[dict], start: datetime, end: datetime,
                       prijzen: dict[int, float],
                       verkoopprijzen: dict[int, float] | None = None) -> dict:
    """Waardeer de geplande energie met leverancierprijzen waar beschikbaar."""
    a, b = tijdstip(start), tijdstip(end)
    covered = cash = cost = revenue = forecast_seconds = 0.0
    for slot in schema:
        s, e = tijdstip(slot["start"]), tijdstip(slot["end"])
        left, right = max(a, s), min(b, e)
        if left >= right:
            continue
        action = slot.get("actie", "rust")
        slotprijzen = verkoopprijzen if action == "ontladen" and verkoopprijzen is not None else prijzen
        model_price = float(slot.get("inkoop_prijs_ct" if action == "laden" else "verkoop_prijs_ct", slot.get("prijs_ct", 0))) / 100
        # Energy follows the chosen full-slot command, including zero/negative prices.
        power = float(slot.get("verwacht_vermogen_w", slot.get("vermogen_w", 0)) or 0)
        cursor = left
        while cursor < right:
            quarter = int(cursor.timestamp()) // 900 * 900
            stop = min(right, datetime.fromtimestamp(quarter + 900, timezone.utc))
            seconds = (stop - cursor).total_seconds()
            price = slotprijzen.get(quarter, model_price)
            energy = power / 1000 * seconds / 3600
            value = energy * price
            if action == "laden":
                cost += value
                cash -= value
            elif action == "ontladen":
                revenue += value
                cash += value
            if quarter not in slotprijzen and slot.get("prijs_is_forecast"):
                forecast_seconds += seconds
            covered += seconds
            cursor = stop
    expected = max(0, (b - a).total_seconds())
    if abs(covered - expected) > 1:
        raise ValueError(f"Planning dekt {covered / 60:.1f} van {expected / 60:.1f} minuten")
    return dict(kasstroom_eur=cash, laadkosten_eur=cost, ontlaadwaarde_eur=revenue,
                prijsprognose_uren=forecast_seconds / 3600)


def kalenderdagresultaten(schema: list[dict], nu: datetime, kwartieren: list[dict],
                         soc_begin_vandaag: float, capaciteit_kwh: float, eta_ontlaad: float,
                         gerealiseerd: dict) -> list[dict]:
    """Combineer kasstromen per dag, met een reden voor een onvolledige planning."""
    local_now = nu.astimezone(TIJDZONE)
    today = datetime.combine(local_now.date(), datetime.min.time(), TIJDZONE)
    tomorrow, after = today + timedelta(days=1), today + timedelta(days=2)
    prices, sell_prices = {}, {}
    for row in kwartieren:
        if row.get("price_eur_kwh") is None:
            continue
        start = int(row["quarter_start"])
        prices[start] = float(row["price_eur_kwh"])
        sell_price = row.get("export_price_eur_kwh")
        sell_prices[start] = prices[start] if sell_price is None else float(sell_price)
    day_prices = [price for start, price in sell_prices.items() if today.timestamp() <= start < tomorrow.timestamp()]
    if len(day_prices) != round((tomorrow.timestamp() - today.timestamp()) / 900):
        raise ValueError("Kwartierprijzen van vandaag zijn onvolledig")
    reference = sum(day_prices) / len(day_prices)
    asset_price = reference * eta_ontlaad
    result = []
    for index, (begin, end) in enumerate(((today, tomorrow), (tomorrow, after))):
        dag = dict(datum=begin.date().isoformat(), dag_uren=(end.timestamp() - begin.timestamp()) / 3600)
        forecast_start = nu if index == 0 else begin
        try:
            future = geplande_kasstroom(schema, forecast_start, end, prices, sell_prices)
            soc_begin = soc_begin_vandaag if index == 0 else soc_op_tijd(schema, begin)
            soc_end = soc_op_tijd(schema, end)
        except ValueError as exc:
            result.append(dict(**dag, reden=str(exc)))
            continue
        realized = gerealiseerd if index == 0 else dict(kasstroom_eur=0, laadkosten_eur=0, ontlaadwaarde_eur=0)
        inventory_kwh = (soc_end - soc_begin) / 100 * capaciteit_kwh
        inventory_value = inventory_kwh * asset_price
        cash = realized["kasstroom_eur"] + future["kasstroom_eur"]
        result.append(dict(
            **dag,
            winst_eur=cash+inventory_value, kasstroom_eur=cash,
            gerealiseerde_kasstroom_eur=realized["kasstroom_eur"], verwachte_kasstroom_eur=future["kasstroom_eur"],
            laadkosten_eur=realized["laadkosten_eur"]+future["laadkosten_eur"],
            ontlaadwaarde_eur=realized["ontlaadwaarde_eur"]+future["ontlaadwaarde_eur"],
            voorraadcorrectie_eur=inventory_value, voorraadverschil_kwh=inventory_kwh,
            soc_begin_pct=soc_begin, soc_eind_pct=soc_end,
            voorraadwaarde_eur_per_kwh=asset_price, referentieprijs_eur_kwh=reference,
            voorraadwaardering="Gemiddelde ontlaadwaarde vandaag maal ontlaadrendement; dezelfde voorraadprijs voor vandaag en morgen",
            prijsprognose_uren=future["prijsprognose_uren"], slijtage_meegenomen=False,
            berekening="Gerealiseerde plus verwachte kasstroom, plus verandering in opgeslagen energie tegen vaste voorraadprijs",
            bijgewerkt=nu.isoformat(),
        ))
    return result
