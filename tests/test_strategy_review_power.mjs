import test from "node:test";
import assert from "node:assert/strict";
import { ZendureStrategyReviewCard, fmt, power } from "../www/zendure-strategy-review-card.mjs";

const start = Date.parse("2026-12-01T12:00:00+01:00");
const interval = { t: start, endT: start + 900000 };
const cold = { ...interval, actie: "laden", vermogen_w: 2400, verwacht_vermogen_w: 1535, koude_laadlimiet_w: 1535 };
const rows = (kind, slot) => Object.fromEntries(ZendureStrategyReviewCard.prototype._tooltipRows.call({ _economic: [] }, kind, slot));
const euro = value => new Intl.NumberFormat("nl-NL", { style: "currency", currency: "EUR" }).format(value);

function block(slot) {
  return { ...interval, actie: slot.actie, slots: [slot] };
}

function details(slot) {
  const panel = {};
  const button = {};
  const moved = { after() {} };
  const dom = {
    querySelector(selector) {
      if (selector === ".detail-content") return panel;
      if (selector.startsWith("[data-block=")) return moved;
      return button;
    },
    querySelectorAll: () => [],
  };
  const card = Object.create(ZendureStrategyReviewCard.prototype);
  Object.assign(card, { _blocks: [block(slot)], _economic: [], _after: [], _charts: [],
    shadowRoot: dom, _source: () => "Gepubliceerde prijs", _priceForSlot: () => null });
  card._select(start, false);
  return panel.innerHTML;
}

test("power tooltip distinguishes a cold charge command, measured model cap and expected AC", () => {
  const values = rows("power", cold);
  assert.equal(values["Geplande vermogensopdracht"], fmt(2400, 0, "W"));
  assert.equal(values["Verwachte AC-opname"], fmt(1535, 0, "W"));
  assert.equal(values["Koude laadlimiet"], fmt(1535, 0, "W"));
  assert.equal(values["Economische opdracht"], "—");
  const release = rows("power", { ...interval, actie: "ontladen", vermogen_w: 850, verwacht_vermogen_w: 825 });
  assert.equal(release["Geplande vermogensopdracht"], "-850 W");
  assert.equal(release["Verwachte AC-afgifte"], "-825 W");
  assert.ok(!("Koude laadlimiet" in release));
});

test("rest sets missing action values to zero, active slots and gaps stay unknown", () => {
  const rest = { ...interval, actie: "rust" };
  assert.equal(rows("power", rest)["Geplande vermogensopdracht"], "0 W");
  assert.equal(rows("power", rest)["Verwacht AC-vermogen"], "0 W");
  assert.equal(rows("profit", rest)["Gekozen planning"], euro(0));
  const unknown = { ...interval, actie: "laden", vermogen_w: 600 };
  assert.equal(rows("power", unknown)["Verwachte AC-opname"], "—");
  assert.equal(rows("profit", unknown)["Gekozen planning"], "—");
  assert.equal(power(undefined), null);
  const html = details(rest);
  assert.ok(html.includes(`<th scope="row">Geplande kasstroom</th><td>${euro(0)}</td>`));
  assert.ok(details(unknown).includes('<th scope="row">Geplande kasstroom</th><td>—</td>'));
});

test("block summary and quarter details disclose cold charge values from backend", () => {
  const html = ZendureStrategyReviewCard.prototype._blockHtml.call({ _priceForSlot: () => null }, block(cold), start);
  assert.ok(html.includes(`Opdracht ${fmt(2400, 0, "W")}`));
  assert.ok(html.includes(`Verwachte AC-opname ${fmt(1535, 0, "W")}`));
  assert.ok(html.includes(`Koude laadlimiet ${fmt(1535, 0, "W")}`));
  const chosen = details(cold);
  assert.equal((chosen.match(/Verwachte AC-opname/g) || []).length, 2);
  assert.equal((chosen.match(/Koude laadlimiet/g) || []).length, 2);
});
