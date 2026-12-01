import test from "node:test";
import assert from "node:assert/strict";
import { planningNotice, nextTradingSlot } from "../www/zendure-strategy-review-card.mjs";

const stamp = clock => Date.parse(`2026-12-01T${clock}:00+01:00`);
const plan = {
  state: "0",
  attributes: { bijgewerkt: "2026-12-01T09:55:42+01:00", strategie_einde: "2026-12-02T00:00:00+01:00" },
};

test("de berekening heeft van :55 tot de uurgrens om de nieuwe planning te publiceren", () => {
  for (const clock of ["10:30", "10:54", "10:59"]) {
    assert.equal(planningNotice(plan, false, null, stamp(clock)), "");
  }
  assert.match(planningNotice(plan, false, null, stamp("11:00")), /10:55/);
  assert.match(planningNotice(plan, true, null, stamp("11:00")), /wordt opnieuw berekend/);
});

test("een behouden opdracht verbergt het ontbreken van de volgende prijs niet", () => {
  const absent = { state: "geen_data" };
  assert.match(planningNotice(absent, false, { endT: stamp("11:45") }, stamp("11:36")), /11:45/);
  assert.doesNotMatch(planningNotice(absent, false, null, stamp("11:45")), /lopende/);
});

test("volgende transactie schuift mee binnen een aaneengesloten actieblok", () => {
  const slot = (a, b, actie) => ({t:stamp(a), endT:stamp(b), actie});
  const slots = [slot("10:00","10:15","laden"), slot("10:15","10:30","laden"),
    slot("10:30","10:45","rust"), slot("10:45","11:00","ontladen")];
  assert.equal(nextTradingSlot(slots, stamp("10:04")), slots[3]);
  assert.equal(nextTradingSlot(slots, stamp("10:45")), null);
  assert.equal(nextTradingSlot([slots[0],slot("10:30","10:45","laden")], stamp("10:10")).t, stamp("10:30"));
});
