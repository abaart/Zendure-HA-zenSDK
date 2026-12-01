import test from "node:test";
import assert from "node:assert/strict";
import { ZendureStrategyReviewCard } from "../www/zendure-strategy-review-card.mjs";

const euro = (value) => new Intl.NumberFormat("nl-NL", { style: "currency", currency: "EUR" }).format(value);
const card = (sensors) => ({
  _state: (key) => sensors[key],
  _attrs: (key) => sensors[key]?.attributes || {},
  _metric: ZendureStrategyReviewCard.prototype._metric,
  _priceAttributes: () => sensors.market || {},
});
const calendar = (sensors, now = "2026-12-01T12:00:00+01:00") =>
  ZendureStrategyReviewCard.prototype._calendarHtml.call(card(sensors), Date.parse(now));
const analysis = (sensors) => ZendureStrategyReviewCard.prototype._analysisHtml.call(card(sensors));

test("calendar dates distinguish numeric zero from a missing day and ignore stale values", () => {
  const html = calendar({
    plan: { state: "0", attributes: { strategie_einde: "2026-12-02T00:00:00+01:00",
      slots: [{ start: "2026-12-01T12:00:00+01:00", end: "2026-12-02T00:00:00+01:00" }] } },
    profitToday: { state: "0.0", attributes: {
      datum: "2026-12-01",
      gerealiseerde_kasstroom_eur: -0.5,
      verwachte_kasstroom_eur: 1.0,
      kasstroom_eur: 0.5,
      voorraadcorrectie_eur: -0.5,
    } },
    profitTomorrow: { state: "unavailable", attributes: {
      reden: "Planning dekt 0.0 van 1440.0 minuten",
      winst_eur: 95,
    } },
  });
  assert.ok(html.includes(euro(0)));
  assert.match(html, /Niet beschikbaar/);
  assert.match(html, /alle kwartierprijzen voor morgen is/);
  assert.match(html, /Gerealiseerde kasstroom/);
  assert.match(html, /Voorraadcorrectie/);
  assert.ok(!html.includes(euro(95)));
  assert.doesNotMatch(html, /1440|Uren met voorspelde prijzen/);
});

test("analysis uses each scenario's cash and terminal stock, and names the actual plan", () => {
  const html = analysis({
    plan: { state: "1.20", attributes: {
      verwachte_kasstroom_eur: 1.23,
      verwachte_winst_eur: 9.99,
      terminale_restwaarde_eur: "0.0",
      terminale_restwaarde_eur_per_dc_kwh: 0.34009,
      terminale_restwaarde_basis_uren: 12.5,
      planning_geldig_vanaf: "2099-12-01T11:30:00+01:00",
      strategie_einde: "2099-12-02T00:00:00+01:00",
      planning_horizon_h: 12.5,
      kwartierprijs_slots: 50,
      prijs_bron: "sensor.mega_stroom_afnameprijs",
    } },
    economic: { state: "1.40", attributes: { verwachte_winst_eur: 1.45 } },
    after: { state: "0.0", attributes: { terminale_restwaarde_eur: 1.248881, aanname: "Zonder <tegoed>" } },
    calculation: { state: "14.3", attributes: { status: "voltooid" } },
    forecast: { state: "Oude pollstatus", attributes: { volgende_poging: "oud" } },
  });
  for (const amount of [euro(1.23), euro(1.45), euro(0), euro(1.248881)]) assert.ok(html.includes(amount));
  assert.ok(html.includes(`<strong>${euro(0)}</strong><p class="muted">Zonder &lt;tegoed&gt;</p>`));
  assert.ok(!html.includes(euro(9.99)));
  assert.match(html, /Eindvoorraad —/);
  assert.match(html, /Zonder &lt;tegoed&gt;/);
  assert.match(html, /gepubliceerde kwartierprijzen/);
  assert.match(html, /sensor\.mega_stroom_afnameprijs/);
  assert.match(html, /Plan vanaf/);
  assert.match(html, /Plan tot/);
  assert.match(html, /50<\/td>/);
  assert.match(html, /12,50 uur/);
  assert.match(html, /voltooid/);
  assert.doesNotMatch(html, /Oude pollstatus|Volgende prijsophaling|WattWanneer/);
});

test("analysis does not turn an unavailable plan into cash, stock or a current source", () => {
  const expired = { state: "geen_data", attributes: {
    verwachte_kasstroom_eur: 777,
    terminale_restwaarde_eur: 778,
    prijs_bron: "sensor.verouderd",
  } };
  const html = analysis({ plan: expired, economic: expired, busy: { state: "on" }, after: {
    state: "777",
    attributes: { ...expired.attributes, strategie_einde: "2001-01-02T00:00:00+01:00" },
  } });
  assert.match(html, /Geen actueel plan met gepubliceerde prijzen/);
  assert.match(html, /Status berekening<\/th><td>Bezig/);
  assert.doesNotMatch(html, /777|778|sensor\.verouderd/);
  assert.ok(!html.includes(euro(0)));
});

function tomorrowCase(start, end, datum) {
  const first = Date.parse(start), last = Date.parse(end), quarter = 900000;
  const slots = Array.from({ length: (last - first) / quarter }, (_, i) => ({
    start: new Date(first + i * quarter).toISOString(),
    end: new Date(first + (i + 1) * quarter).toISOString(),
  }));
  return {
    plan: { state: "0", attributes: { strategie_einde: end, slots } },
    market: { raw_tomorrow: slots.map(s => ({ ...s, value: 0 })) },
    profitTomorrow: { state: "0", attributes: { datum } },
  };
}

test("a stale numeric tomorrow state is suppressed when the current plan ends before tomorrow", () => {
  const sensors = tomorrowCase("2026-12-02T00:00:00+01:00", "2026-12-03T00:00:00+01:00", "2026-12-02");
  sensors.plan.attributes = { strategie_einde: "2026-12-02T00:00:00+01:00",
    slots: [{ start: "2026-12-01T12:00:00+01:00", end: "2026-12-02T00:00:00+01:00" }] };
  sensors.market = { raw_tomorrow: [], tomorrow_valid: false };
  const html = calendar(sensors);
  assert.match(html, /alle kwartierprijzen voor morgen is/);
  assert.ok(!html.includes(euro(0)));
});

test("tomorrow requires the correct date, a contiguous plan, and a noncontradictory market source", () => {
  const complete = tomorrowCase("2026-12-02T00:00:00+01:00", "2026-12-03T00:00:00+01:00", "2026-12-02");
  assert.ok(calendar(complete).includes(euro(0)));

  const staleDate = { ...complete, profitTomorrow: { state: "0", attributes: { datum: "2026-12-01" } } };
  assert.match(calendar(staleDate), /dagberekening voor deze datum/);
  assert.ok(!calendar(staleDate).includes(euro(0)));

  for (const market of [
    { raw_tomorrow: [] },
    { raw_tomorrow: complete.market.raw_tomorrow.slice(1) },
    { ...complete.market, tomorrow_valid: false },
  ]) assert.ok(!calendar({ ...complete, market }).includes(euro(0)));

  complete.plan.attributes.slots.splice(20, 1);
  assert.ok(!calendar(complete).includes(euro(0)));
});

test("a legitimate Amsterdam calendar zero covers both 23 and 25 hour days", () => {
  for (const [now, start, end, datum] of [
    ["2026-03-28T22:30:00Z", "2026-03-29T00:00:00+01:00", "2026-03-30T00:00:00+02:00", "2026-03-29"],
    ["2026-10-24T21:30:00Z", "2026-10-25T00:00:00+02:00", "2026-10-26T00:00:00+01:00", "2026-10-25"],
  ]) {
    const complete = tomorrowCase(start, end, datum);
    assert.ok(calendar(complete, now).includes(euro(0)));
  }
});
