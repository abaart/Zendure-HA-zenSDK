import test from "node:test";
import assert from "node:assert/strict";
import { ENTITIES, validateSetting, ZendureStrategySettingsCard } from "../www/zendure-strategy-review-card.mjs";

const source = "sensor.nordpool_kwartierprijzen";
const late = Date.parse("2026-12-01T23:59:00+01:00");
const today = { start: "2026-12-01T23:30:00+01:00", end: "2026-12-01T23:45:00+01:00", value: -0.02 };
const tomorrow = { start: "2026-12-02T00:00:00+01:00", end: "2026-12-02T00:15:00+01:00", value: "0" };
const sensor = attributes => ({ state: "0.19", attributes });
const check = (attributes, value = source) =>
  validateSetting(value, { min: 0, max: 250 }, false, { [source]: sensor(attributes) }, late);

test("published quarters for today can validate a price source at 23:59", () => {
  assert.equal(check({ raw_today: [today], raw_tomorrow: [], tomorrow_valid: false }, ` ${source} `), null);
  assert.equal(check({ raw_today: [], raw_tomorrow: [tomorrow], tomorrow_valid: true }), null);
  assert.ok(check({ raw_tomorrow: [tomorrow], tomorrow_valid: false }));
});

test("price sources reject other domains and stale, mislabelled or malformed rows", () => {
  assert.ok(check({ raw_today: [today] }, "input_text.prijs"));
  assert.ok(check({ raw_today: [today] }, "sensor.onbekend"));
  assert.ok(check({ raw_today: [tomorrow] }));
  assert.ok(check({ raw_tomorrow: [today], tomorrow_valid: true }));
  assert.ok(check({ raw_today: [{ ...today, start: "2026-11-30T23:30:00+01:00", end: "2026-11-30T23:45:00+01:00" }] }));
  assert.ok(check({ raw_today: [{ ...today, start: "2026-12-01T23:00:00+01:00" }] }));
  assert.ok(check({ raw_today: [{ ...today, start: "2026-12-01T23:30:00" }] }));
  for (const value of ["", "NaN", "0x10", true, null]) assert.ok(check({ raw_today: [{ ...today, value }] }));
  assert.ok(validateSetting(source, {}, false, { [source]: { ...sensor({ raw_today: [today] }), state: "unavailable" } }, late));
});

test("valid Mega epochs and spot prices pass with the tariff attributes the planner uses", () => {
  const voorwaarden = { afnameopslag: 0.00575, terugleveropslag: 0.012, energiebelasting_2026: 0.09161, energiebelasting_2027: 0.08802 };
  const record = { start: Date.parse(today.start) / 1000, spot_price: 0 };
  assert.equal(check({ raw_today: [record], mega_voorwaarden: voorwaarden }), null);
  assert.ok(check({ raw_today: [record], mega_voorwaarden: { afnameopslag: 0.00575 } }));
  assert.ok(check({ raw_today: [{ ...record, spot: null }], mega_voorwaarden: voorwaarden }));
});

function saveFixture(entity, value, states) {
  const input = { dataset: { entity, dirty: "true" }, value };
  const button = {};
  const feedback = {};
  const calls = [];
  const hass = { states, callService: async (...args) => { calls.push(args); } };
  return { input, button, feedback, calls, hass,
    save: () => ZendureStrategySettingsCard.prototype._saveSetting.call({ _hass: hass }, input, button, feedback) };
}

test("a bad draft and a clean input make no HA service calls", async () => {
  const f = saveFixture(ENTITIES.price, "input_text.not_a_sensor", {
    [ENTITIES.price]: { state: source, attributes: { max: 250 } },
  });
  assert.deepEqual(f.calls, []);
  await f.save();
  assert.match(f.feedback.textContent, /beschikbare prijssensor/);
  assert.equal(f.hass.states[ENTITIES.price].state, source);
  assert.deepEqual(f.calls, []);
  delete f.input.dataset.dirty;
  await f.save();
  assert.deepEqual(f.calls, []);
});

test("explicit Save submits a valid price sensor or numeric spread to the matching helper", async () => {
  const priceCheck = new Date(Date.now() - Date.now() % 900000).toISOString();
  const priceEnd = new Date(Date.parse(priceCheck) + 900000).toISOString();
  const choose = saveFixture(ENTITIES.price, ` ${source} `, {
    [ENTITIES.price]: { state: "sensor.previous", attributes: { max: 250 } },
    [source]: sensor({ raw_today: [{ start: priceCheck, end: priceEnd, value: 0.15 }] }),
  });
  await choose.save();
  assert.deepEqual(choose.calls, [["input_text", "set_value", { entity_id: ENTITIES.price, value: source }]]);
  assert.equal(choose.input.value, source);
  assert.equal(choose.button.disabled, true);

  const spread = "input_number.dynamisch_minimale_spread";
  const f = saveFixture(spread, "0.5", { [spread]: { state: "2", attributes: { min: 0, max: 100, step: 1 } } });
  await f.save();
  assert.deepEqual(f.calls, []);
  assert.match(f.feedback.textContent, /stappen/);
  f.input.value = "0";
  await f.save();
  assert.deepEqual(f.calls, [["input_number", "set_value", { entity_id: spread, value: 0 }]]);
});
