/* Zendure strategy comparison dashboard. Uses ApexCharts exposed by apexcharts-card 2.2.3.
 * No dependency downloads, backend writes or control commands during rendering.
 */
export const ENTITIES = {
  plan: "sensor.dynamisch_handelsstrategie",
  economic: "sensor.dynamisch_handelsstrategie_economisch",
  after: "sensor.dynamisch_handelsstrategie_na_saldering",
  ledger: "sensor.zendure_2400_ac_kwartieradministratie",
  soc: "sensor.zendure_2400_ac_laadpercentage",
  profitToday: "sensor.dynamisch_winst_vandaag",
  profitTomorrow: "sensor.dynamisch_winst_morgen",
  busy: "input_boolean.dynamisch_handelsstrategie_berekening_bezig",
  calculation: "sensor.dynamisch_handelsstrategie_berekening_duur",
  price: "input_text.dynamisch_nordpool_sensor",
  advice: "sensor.dynamisch_strategie_advies",
};
const COLORS = {
  plan: "#008577",
  economic: "#5376c5",
  after: "#8759a8",
  price: "#bd7917",
  discharge: "#5376c5",
  loss: "#c64045",
};
const HOUR = 3600000;
const QUARTER = HOUR / 4;
const HISTORY = 8 * HOUR;
const AMSTERDAM = "Europe/Amsterdam";
export const numeric = (value) =>
  value === null ||
  value === undefined ||
  value === "" ||
  !Number.isFinite(Number(value))
    ? null
    : Number(value);
export const escapeHTML = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
export const fmt = (value, digits = 1, unit = "") =>
  numeric(value) === null
    ? "—"
    : `${Number(value).toLocaleString("nl-NL", { minimumFractionDigits: digits, maximumFractionDigits: digits })}${unit ? ` ${unit}` : ""}`;
const euros = (value) =>
  numeric(value) === null
    ? "—"
    : Number(value).toLocaleString("nl-NL", {
        style: "currency",
        currency: "EUR",
      });
const time = (value, options = {}) =>
  value !== null &&
  value !== undefined &&
  value !== "" &&
  Number.isFinite(new Date(value).getTime())
    ? new Date(value).toLocaleString("nl-NL", {
        timeZone: AMSTERDAM,
        hour: "2-digit",
        minute: "2-digit",
        ...options,
      })
    : "—";
const day = (value) =>
  time(value, {
    day: "numeric",
    month: "short",
    hour: undefined,
    minute: undefined,
  });
const datetime = (value) => time(value, { day: "numeric", month: "short" });
export const slotClock = (value, options = {}) => {
  const clock = time(value);
  const repeated = time(value - HOUR) === clock || time(value + HOUR) === clock;
  return time(value, repeated ? { ...options, timeZoneName: "shortOffset" } : options);
};
const action = (value) =>
  ({ laden: "Laden", ontladen: "Ontladen", rust: "Rust" })[value] || "Onbekend";
export function planningNotice(plan, busy, current, now) {
  if (!plan || ["unknown", "unavailable"].includes(plan.state)) return "De strategiesensor is niet beschikbaar.";
  if (plan.state === "geen_data") {
    return "Er is geen gepubliceerde prijs voor het volgende planningskwartier."
      + (current ? ` De lopende opdracht blijft geldig tot ${time(current.endT)}.` : "");
  }
  if (busy) return "De strategie wordt opnieuw berekend. Je ziet het laatst gepubliceerde plan.";
  if (!(Date.parse(plan.attributes?.strategie_einde) > now)) return "Het vorige plan is afgelopen. Er is nog geen nieuw plan beschikbaar.";
  // De run om :55 plant vanaf het volgende hele uur. Geef de lopende run dat venster.
  const due = Math.floor(now / HOUR) * HOUR - 5 * 60000;
  if (Date.parse(plan.attributes.bijgewerkt) < due) return "De geplande herberekening om " + time(due) + " heeft nog geen nieuw schema opgeleverd.";
  return "";
}

export function nextTradingSlot(slots, now) {
  let previous = slotAt(slots, now);
  for (const slot of slots) {
    if (slot.t <= now) continue;
    if (["laden", "ontladen"].includes(slot.actie)
        && (previous?.actie !== slot.actie || previous.endT !== slot.t)) return slot;
    previous = slot;
  }
  return null;
}

export function normaliseSlots(slots = []) {
  return (Array.isArray(slots) ? slots : [])
    .filter((s) => s && typeof s === "object")
    .map((s) => ({ ...s, t: Date.parse(s.start), endT: Date.parse(s.end) }))
    .filter((s) => Number.isFinite(s.t) && s.endT > s.t)
    .sort((a, b) => a.t - b.t);
}
export function slotAt(slots, timestamp) {
  // End is exclusive. An ending SoC point is not a new action slot.
  return slots.find((s) => s.t <= timestamp && timestamp < s.endT) || null;
}
export function windowFor(slots, hours, now = Date.now()) {
  const end = Math.max(now, slots.at(-1)?.endT ?? now);
  return {
    min: now - HISTORY,
    max: hours === "all" ? end : Math.min(end, now + Number(hours) * HOUR),
  };
}
export function planningPeriods(slots, now = Date.now()) {
  const duration = (slots.at(-1)?.endT ?? now) - now;
  return [
    ...(duration > 24 * HOUR ? [["24", "Komende 24 uur"]] : []),
    ...(duration > 48 * HOUR ? [["48", "Komende 48 uur"]] : []),
    ["all", "Hele planning"],
  ];
}
export function timelineSlots(attributes = {}, now = Date.now()) {
  const horizon = Date.parse(attributes.strategie_einde);
  const validFrom = Date.parse(attributes.planning_geldig_vanaf);
  const declaredPrices = attributes.planning_resolutie;
  const publishedPlan = !declaredPrices || String(declaredPrices).startsWith("gepubliceerde kwartierprijzen");
  const from = now - HISTORY;
  const plan = normaliseSlots(attributes.slots).filter(s => {
    if (s.endT <= from) return false;
    if (s.endT <= now) return true;
    if (Number.isFinite(horizon) && s.endT > horizon) return false;
    if (s.behouden_tot_kwartiergrens && s.t <= now) return true;
    return publishedPlan && !s.prijs_is_forecast && !s.prijs_is_fallback &&
      s.endT - s.t === QUARTER &&
      (!Number.isFinite(validFrom) || s.t >= validFrom);
  });
  // Graph history can describe elapsed intervals only, even after a source outage.
  const slots = new Map();
  for (const s of normaliseSlots(attributes.slots_grafiek)) {
    if (s.endT <= now && s.endT > from && !plan.some(p => p.t < s.endT && p.endT > s.t))
      slots.set(s.t, s);
  }
  for (const s of plan) slots.set(s.t, s);
  return [...slots.values()].sort((a, b) => a.t - b.t);
}
export function actionBlocks(slots, range) {
  const blocks = [];
  for (const s of slots.filter(s => s.endT > range.min && s.t < range.max)) {
    const last = blocks.at(-1);
    if (last && last.endT === s.t && last.actie === s.actie) {
      last.endT = s.endT;
      last.slots.push(s);
    } else blocks.push({ t: s.t, endT: s.endT, actie: s.actie, slots: [s] });
  }
  return blocks;
}
export function valueRange(slots, key, digits = 1, unit = "") {
  const values = slots.map(s => numeric(typeof key === "function" ? key(s) : s[key]));
  if (!values.length || values.some(v => v === null)) return "—";
  const min = Math.min(...values), max = Math.max(...values);
  return min === max ? fmt(min, digits, unit) : `${fmt(min, digits)}–${fmt(max, digits, unit)}`;
}
export function blockTotal(slots, key) {
  const values = slots.map(s => numeric(typeof key === "function" ? key(s) : s[key]));
  return !values.length || values.some(v => v === null) ? null : values.reduce((a, b) => a + b, 0);
}
export function points(slots, key, endKey) {
  const result = [];
  slots.forEach((slot, i) => {
    if (i && slots[i - 1].endT < slot.t)
      result.push({ x: slots[i - 1].endT, y: null });
    result.push({
      x: slot.t,
      y: numeric(typeof key === "function" ? key(slot) : slot[key]),
    });
  });
  if (endKey && slots.length)
    result.push({
      x: slots.at(-1).endT,
      y: numeric(
        typeof endKey === "function"
          ? endKey(slots.at(-1))
          : slots.at(-1)[endKey],
      ),
    });
  return result;
}
export function power(slot, field = "vermogen_w") {
  if (slot?.actie === "rust") return 0;
  const value = numeric(slot?.[field]);
  return value === null ? null : slot.actie === "ontladen" ? -value : value;
}
const expectedPower = slot => power(slot, "verwacht_vermogen_w");
const coldChargeLimit = slot => slot.actie === "laden" ? numeric(slot.koude_laadlimiet_w) : null;
const cashflow = slot => numeric(slot?.winst_eur) ?? (slot?.actie === "rust" ? 0 : null);
const expectedPowerLabel = action =>
  ({ laden: "Verwachte AC-opname", ontladen: "Verwachte AC-afgifte" })[action] || "Verwacht AC-vermogen";
const isOfficialPlanSlot = (slot, attributes) =>
  !slot.prijs_is_forecast && !slot.prijs_is_fallback &&
  String(attributes.planning_resolutie).startsWith("gepubliceerde kwartierprijzen") &&
  slot.endT - slot.t === QUARTER &&
  slot.t >= Date.parse(attributes.planning_geldig_vanaf) &&
  slot.endT <= Date.parse(attributes.strategie_einde);

function publishedQuarter(slot, attributes) {
  const series = key => Array.isArray(attributes[key]) ? attributes[key] : [];
  const raw = [
    ...series("raw_today"),
    ...(attributes.tomorrow_valid === false ? [] : series("raw_tomorrow")),
  ];
  return raw.find(p => {
    const start = typeof p?.start === "number" ? p.start * 1000 : Date.parse(p?.start);
    const end = typeof p?.end === "number" ? p.end * 1000
      : p?.end ? Date.parse(p.end)
      : typeof p?.start === "number" ? start + QUARTER : NaN;
    return start === slot.t && end === slot.endT && end - start === QUARTER;
  });
}
export function slotPrice(slot, kind, priceAttributes = {}, planAttributes = {}) {
  const buy = numeric(slot.inkoop_prijs_ct) ?? numeric(slot.prijs_ct);
  const sell = numeric(slot.verkoop_prijs_ct);
  const official = isOfficialPlanSlot(slot, planAttributes);
  const raw = publishedQuarter(slot, priceAttributes);
  const scale = priceAttributes.price_in_cents ? 1 : 100;
  const rawPrice = key => {
    const value = numeric(raw?.[key]);
    if (value !== null) return value * scale;
    return raw && priceAttributes.mega_voorwaarden && !(key in raw) ? 0 : null;
  };
  if (kind === "buy") {
    if (buy !== null) return buy;
    // The DP always emits numeric tariffs; AppDaemon 4.5.13 drops numeric zero.
    if (official) return 0;
    return rawPrice("value");
  }
  if (sell !== null) return sell;
  if (official) return 0;
  if (priceAttributes.mega_voorwaarden)
    return rawPrice("sell_price");
  return buy;
}
export function priceSource(slot, priceAttributes = {}, planAttributes = {}) {
  if (slot.prijs_is_forecast || slot.prijs_is_fallback) return "Eerdere prijsinschatting";
  if (isOfficialPlanSlot(slot, planAttributes)) return "Gepubliceerde prijs";
  const raw = publishedQuarter(slot, priceAttributes);
  const buy = numeric(slot.inkoop_prijs_ct) ?? numeric(slot.prijs_ct);
  const publicBuy = numeric(raw?.value);
  if (buy !== null && publicBuy !== null &&
      Math.abs(publicBuy * (priceAttributes.price_in_cents ? 1 : 100) - buy) < 0.02)
    return "Gepubliceerde prijs";
  return "Prijs uit eerdere planning";
}
export function clockTicks(range, mobile = false) {
  const targetHours = (range.max - range.min) / HOUR / (mobile ? 4 : 8);
  const step = [1, 2, 3, 4, 6, 12, 24].find((n) => n >= targetHours) || 24;
  const hourFormat = new Intl.DateTimeFormat("nl-NL", {
    timeZone: AMSTERDAM,
    hour: "2-digit",
    hourCycle: "h23",
  });
  const ticks = [];
  for (let t = Math.ceil(range.min / HOUR) * HOUR; t < range.max; t += HOUR) {
    if (
      Number(hourFormat.format(t)) % step === 0 &&
      (t - range.min) / (range.max - range.min) > 0.02 &&
      (range.max - t) / (range.max - range.min) > 0.02
    )
      ticks.push(t);
  }
  return ticks;
}
export function validateSetting(
  value, attributes, isNumber = true, priceStates = null, now = Date.now(),
) {
  if (!isNumber) {
    if (priceStates) value = value.trim();
    if (
      value.length < (attributes.min ?? 0) ||
      value.length > (attributes.max ?? 255)
    )
      return "Controleer de lengte van de waarde.";
    if (priceStates) {
      const source = /^sensor\.[a-z0-9_]+$/.test(value) ? priceStates[value] : null;
      if (!source || ["unknown", "unavailable"].includes(source.state))
        return "Kies de entity ID van een beschikbare prijssensor.";
      const raw = source.attributes ?? {};
      const quarter = 15 * 60 * 1000;
      const localDay = new Intl.DateTimeFormat("nl-NL", {
        timeZone: "Europe/Amsterdam", year: "numeric", month: "numeric", day: "numeric",
      });
      const dayNumber = stamp => {
        const parts = Object.fromEntries(localDay.formatToParts(stamp).map(({ type, value }) => [type, Number(value)]));
        return Date.UTC(parts.year, parts.month - 1, parts.day);
      };
      const today = dayNumber(now);
      const tomorrow = today + 24 * HOUR;
      const voorwaarden = raw.mega_voorwaarden ?? {};
      const mega = Object.keys(voorwaarden).length > 0;
      if (mega && ![
        "afnameopslag", "terugleveropslag", "energiebelasting_2026", "energiebelasting_2027",
      ].every(key => Number.isFinite(voorwaarden[key])))
        return "De Mega-tariefvoorwaarden van deze sensor zijn onvolledig.";
      const time = stamp => {
        if (typeof stamp !== "string" ||
            !/^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.0+)?)?(?:Z|[+-]\d{2}(?::?\d{2})?)$/.test(stamp)) return NaN;
        const calendar = stamp.slice(0, 10);
        const date = new Date(`${calendar}T00:00:00Z`);
        if (!Number.isFinite(date.getTime()) || date.toISOString().slice(0, 10) !== calendar) return NaN;
        return Date.parse(stamp.replace(/([+-]\d{2})$/, "$1:00"));
      };
      const valid = (slots, expectedDay) => Array.isArray(slots) && slots.some(slot => {
        if (!slot || typeof slot !== "object") return false;
        const unix = mega && Number.isInteger(slot.start);
        const begin = unix ? slot.start * 1000 : time(slot.start);
        const end = unix && !("end" in slot) ? begin + quarter : time(slot.end);
        const price = mega ? ("spot" in slot ? slot.spot : slot.spot_price) : slot.value;
        const decimal = typeof price === "number" ||
          (typeof price === "string" && /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(price.trim()));
        return begin % quarter === 0 && end === begin + quarter && Number.isFinite(new Date(begin).getTime()) &&
          dayNumber(begin) === expectedDay &&
          decimal && Number.isFinite(Number(price));
      });
      if (!valid(raw.raw_today, today) &&
          !(raw.tomorrow_valid !== false && valid(raw.raw_tomorrow, tomorrow)))
        return "Deze sensor heeft geen geldige, gepubliceerde kwartierprijzen voor vandaag of morgen.";
    }
    return null;
  }
  const n = numeric(typeof value === "string" ? value.trim() : value);
  if (n === null) return "Vul een getal in.";
  const min = numeric(attributes.min), max = numeric(attributes.max);
  if (min === null || max === null || min > max) return "De grenzen van deze instelling zijn niet beschikbaar.";
  if (n < min || n > max) return `Kies een waarde van ${min} tot ${max}.`;
  const step = numeric(attributes.step);
  if (
    step &&
    Math.abs(
      (n - min) / step - Math.round((n - min) / step),
    ) > 1e-6
  )
    return `Gebruik stappen van ${fmt(step, 3)}.`;
  return null;
}
// Keep the tooltip in the opposite half, with a gap around the inspected x position.
export function tooltipPlacement(pointerX, width) {
  const gap = 20;
  const tipWidth = Math.min(302, Math.max(0, width / 2 - gap - 8));
  return { width: tipWidth, left: pointerX <= width / 2 ? width - tipWidth - 8 : 8 };
}
function amsterdamCalendarDate(now) {
  const dateParts = new Intl.DateTimeFormat("nl-NL", {
    timeZone: AMSTERDAM, year: "numeric", month: "numeric", day: "numeric",
  }).formatToParts(now);
  const part = name => Number(dateParts.find(entry => entry.type === name).value);
  return Date.UTC(part("year"), part("month") - 1, part("day"));
}
function amsterdamMidnight(utcDate) {
  const offsetClock = new Intl.DateTimeFormat("en", {
    timeZone: AMSTERDAM, timeZoneName: "longOffset",
  });
  const zone = offsetClock.formatToParts(utcDate).find(entry => entry.type === "timeZoneName").value;
  const offset = /GMT([+-])(\d\d):(\d\d)/.exec(zone);
  if (!offset) return utcDate;
  const [, sign, hours, minutes] = offset;
  return utcDate - (sign === "+" ? 1 : -1) * (Number(hours) * 60 + Number(minutes)) * 60000;
}
export function historyWindow(days, period, now = Date.now()) {
  const date = amsterdamCalendarDate(now);
  const end = date + 24 * HOUR;
  const range = { min: amsterdamMidnight(end - Number(period) * 24 * HOUR), max: amsterdamMidnight(end) };
  const shown = days.filter(d => d.t >= range.min && d.t < range.max);
  const coverage = `${shown.length} van ${period} kalenderdagen met metingen · ${day(range.min)} t/m ${day(range.max - 1)}`;
  return { range, shown, coverage, total: shown.length ? euros(shown.reduce((sum, d) => sum + (numeric(d.netto_eur) ?? 0), 0)) : "—" };
}
const historyRows = days => days.map(d => `<tr><th>${escapeHTML(day(d.t))}</th><td>${euros(d.netto_eur)}</td><td>${euros(d.cumulatief_eur)}</td></tr>`).join("");
export function isChartTap(start, end) {
  return !!start && start.id === end.pointerId &&
    Math.hypot(end.clientX - start.x, end.clientY - start.y) <= 10;
}
export function scrubTime(kind, timestamp, range, days = []) {
  const clamped = Math.max(range.min, Math.min(range.max - 1, timestamp));
  if (!["daily", "total"].includes(kind)) return clamped;
  return days.filter(d => d.t >= range.min && d.t < range.max)
    .reduce((best, d) => best === null || Math.abs(d.t - clamped) < Math.abs(best - clamped) ? d.t : best, null);
}
export function scrubKeyTime(key, timestamp, range, timestamps) {
  const visible = [...new Set(timestamps.filter(t => t >= range.min && t < range.max))].sort((a, b) => a - b);
  if (!visible.length) return null;
  if (key === "Home") return visible[0];
  if (key === "End") return visible.at(-1);
  if (key === "ArrowRight" || key === "ArrowUp") return visible.find(t => t > timestamp) ?? visible.at(-1);
  if (key === "ArrowLeft" || key === "ArrowDown") return visible.findLast(t => t < timestamp) ?? visible[0];
  return null;
}
export function touchPopoverPlacement(grid, viewport, height, contentWidth = 240, selectedX = grid.left) {
  const width = Math.min(contentWidth, 240, viewport.width - 24);
  const gap = 36, topEdge = 64, bottomEdge = viewport.height - 12;
  const left = 12, right = viewport.width - width - 12;
  const fitsLeft = left + width <= selectedX - gap;
  const fitsRight = right >= selectedX + gap;
  // Keep the whole selected time column clear, including every series.
  // Near the centre of a narrow chart, place the values outside the plot.
  if (fitsLeft || fitsRight) {
    const useLeft = fitsLeft && (!fitsRight || selectedX >= viewport.width / 2);
    const maxHeight = Math.max(0, Math.min(grid.bottom - 44, bottomEdge) - topEdge);
    if (maxHeight >= height) return {
      left: useLeft ? left : right,
      top: Math.max(topEdge, Math.min(grid.bottom - 44, bottomEdge) - height),
      width, maxHeight,
    };
  }
  const aboveEnd = Math.min((grid.top ?? grid.bottom - 220) - 16, bottomEdge);
  const belowStart = Math.max(grid.bottom + 44, topEdge);
  const above = Math.max(0, aboveEnd - topEdge);
  const below = Math.max(0, bottomEdge - belowStart);
  const useAbove = above >= height || above >= below;
  const maxHeight = useAbove ? above : below;
  return {
    left: Math.max(left, Math.min(selectedX - width / 2, right)),
    top: useAbove ? Math.max(topEdge, aboveEnd - Math.min(height, maxHeight)) : belowStart,
    width, maxHeight,
  };
}
const table = (rows) =>
  `<table>${rows.map(([label, value]) => `<tr><th scope="row">${escapeHTML(label)}</th><td>${escapeHTML(value)}</td></tr>`).join("")}</table>`;
const style = `
[data-block-detail]{grid-column:1/-1;padding:12px;border:1px solid var(--divider-color,#444);border-radius:8px}.action-blocks{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,240px),1fr));gap:10px;margin:14px 0}.action-block{text-align:left;border-left:4px solid var(--block-color);padding:12px;line-height:1.5;min-width:0}.action-block strong,.action-block span,.action-block small{display:block}.action-block strong{font-size:16px}.action-block span,.action-block small{font-size:13px}.action-block[aria-pressed=true]{background:var(--secondary-background-color,#eef3f4);color:var(--primary-text-color,#182b35);outline:2px solid var(--block-color);outline-offset:1px}.action-block small{color:var(--secondary-text-color,#52606b)}

:host{display:block;color:var(--primary-text-color,#182b35);font-family:var(--paper-font-body1_-_font-family,Roboto,Arial,sans-serif)}
*{box-sizing:border-box}[hidden]{display:none!important}.page{max-width:1440px;margin:0 auto;padding:22px 24px 48px}h1{font-size:26px;line-height:1.25;margin:0 0 8px;font-weight:600}h2{font-size:18px;margin:0;font-weight:600}h3{font-size:15px;margin:12px 0 6px}p{line-height:1.5;margin:6px 0 12px}.muted,.subtitle{color:var(--secondary-text-color,#52606b);font-size:14px}.top{display:flex;justify-content:space-between;gap:20px;align-items:flex-start;margin-bottom:18px}.top a{color:var(--primary-color,#007b8a);white-space:nowrap;font-size:14px;padding-top:8px}.panel{background:var(--ha-card-background,var(--card-background-color,#fff));border:1px solid var(--divider-color,#dce3e5);border-radius:14px;padding:18px 20px;margin:0 0 16px;min-width:0}.summary{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-bottom:16px}.metric{margin:0;padding:15px 18px}.metric span{font-size:13px;color:var(--secondary-text-color,#52606b);display:block}.metric strong{font-size:23px;font-weight:600;display:block;margin-top:8px}.metric small{display:block;margin-top:6px;color:var(--secondary-text-color,#52606b)}.toolbar{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:16px 0}.toolbar .label{margin-right:8px;font-size:14px}.choice{display:flex;flex-wrap:wrap;gap:6px}button,select,input{font:inherit;color:inherit}button{border:1px solid var(--divider-color,#cad5d9);border-radius:8px;padding:9px 14px;background:var(--ha-card-background,var(--card-background-color,#fff));min-height:42px;cursor:pointer}button[aria-pressed=true],button.primary{background:#007f73;color:#fff;border-color:#007f73}button:disabled{opacity:.5;cursor:default}button:focus-visible,select:focus-visible,input:focus-visible,summary:focus-visible{outline:3px solid #5376c5;outline-offset:3px}.notice{padding:13px 16px;border-radius:9px;background:var(--secondary-background-color,#eef3f4);margin-bottom:14px;font-size:14px;line-height:1.5}.notice.error{border-left:4px solid #c64045}.notice.warn{border-left:4px solid #bd7917}.chart-head{display:flex;justify-content:space-between;align-items:baseline;gap:12px}.chart-head small{font-size:13px;color:var(--secondary-text-color,#52606b)}.plot{min-width:0;margin:4px -8px -8px}.legend{display:flex;flex-wrap:wrap;gap:12px;margin:10px 0 4px;font-size:12px;color:var(--secondary-text-color,#52606b)}.legend span:before{content:'';display:inline-block;width:20px;border-top:3px solid var(--series-color);vertical-align:middle;margin-right:6px}.legend .dashed:before{border-top-style:dashed}.legend .dotted:before{border-top-style:dotted}.detail{scroll-margin-top:72px}.detail-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:24px}.detail select{max-width:100%;padding:9px;border:1px solid var(--divider-color,#cad5d9);border-radius:8px;background:var(--card-background-color,#fff)}table{width:100%;border-collapse:collapse;font-size:14px}th,td{padding:7px 0;border-bottom:1px solid var(--divider-color,#e6ecee);vertical-align:top}th{text-align:left;font-weight:400;color:var(--secondary-text-color,#52606b);padding-right:16px}td{text-align:right;font-variant-numeric:tabular-nums;font-weight:500}details{margin:8px 0}summary{cursor:pointer;padding:9px 0;line-height:1.4}.tip{padding:12px 14px;width:var(--tip-width,300px);max-width:calc(100vw - 64px);background:var(--ha-card-background,var(--card-background-color,#fff));color:var(--primary-text-color,#182b35);font-size:14px}.tip strong{display:block;margin:0 0 6px;font-size:14px}.tip th,.tip td{padding:5px 0}.tip th{padding-right:14px}.apexcharts-tooltip{pointer-events:none!important;left:var(--tip-left,8px)!important;top:8px!important;transform:none!important;transition:none!important;border-radius:10px!important;border-color:var(--divider-color,#dce3e5)!important;box-shadow:0 4px 14px #0002!important}.apexcharts-tooltip table{white-space:normal}.apexcharts-xaxistooltip{display:none!important}.empty{padding:36px 10px;text-align:center;color:var(--secondary-text-color,#52606b)}.settings-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}.setting{border-top:1px solid var(--divider-color,#dce3e5);padding-top:16px;margin-top:16px}.setting label{display:block;font-weight:500;font-size:15px}.setting .help{font-size:13px;line-height:1.5;color:var(--secondary-text-color,#52606b);margin:5px 0 10px}.setting .input-row{display:flex;gap:10px;align-items:center}.setting input{padding:10px;width:150px;min-width:0;background:var(--card-background-color,#fff);border:1px solid var(--divider-color,#cad5d9);border-radius:8px}.setting input[type=text]{flex:1;width:100%}.feedback{font-size:13px;min-height:18px;margin-top:5px}.setting button{margin-left:auto}.actions{display:flex;gap:10px;flex-wrap:wrap}.statusline{font-size:13px;color:var(--secondary-text-color,#52606b);margin:10px 0}.comparison{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}.comparison strong{font-size:20px;display:block;margin-top:5px}.comparison span{font-size:13px}.comparison>div{padding:12px;border-left:3px solid var(--series-color);background:var(--secondary-background-color,#f5f7f8)}
.plot{position:relative}.time-cursor{position:absolute;width:0;border-left:1px dashed #03a9f4;pointer-events:none;z-index:4}.time-scrubber{position:absolute;z-index:5;height:44px;margin:0;padding:0;border:0;background:transparent;appearance:none;-webkit-appearance:none;touch-action:none;cursor:ew-resize}.time-scrubber::-webkit-slider-runnable-track{height:44px;background:transparent;border:0}.time-scrubber::-webkit-slider-thumb{appearance:none;-webkit-appearance:none;box-sizing:border-box;width:44px;height:44px;border:9px solid transparent;border-radius:50%;background:#03a9f4;background-clip:padding-box}.time-scrubber::-moz-range-track{height:44px;background:transparent;border:0}.time-scrubber::-moz-range-thumb{box-sizing:border-box;width:44px;height:44px;border:9px solid transparent;border-radius:50%;background:#03a9f4;background-clip:padding-box}.time-scrubber:focus-visible{outline:2px solid #03a9f4;outline-offset:2px}.touch-popover{position:fixed;z-index:1000;border:1px solid var(--divider-color,#dce3e5);border-radius:6px;background:var(--ha-card-background,var(--card-background-color,#fff));box-shadow:0 2px 8px #0003;max-height:45vh;overflow:auto;width:max-content;max-width:min(240px,calc(100vw - 24px))}.touch-popover .tip{width:auto;max-width:none;padding:6px 8px;font-size:11px;line-height:1.25}.touch-popover .tip strong{padding-right:20px;font-size:11px;font-weight:500;margin-bottom:3px}.touch-popover table{width:auto;font-size:11px;line-height:1.25}.touch-popover .tip th,.touch-popover .tip td{padding:1px 0;border:0}.touch-popover .tip th{padding-right:10px}.touch-popover .tip td{white-space:nowrap}.touch-popover button{position:absolute;top:1px;right:1px;width:26px;min-height:26px;padding:0;margin:0;border:0;background:transparent;font-size:18px;line-height:26px}.touch-active .apexcharts-tooltip{display:none!important}
@media(max-width:700px){.page{padding:16px 10px 32px}h1{font-size:23px}.top{display:block}.top a{display:inline-block;margin-bottom:6px}.summary{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.panel{padding:14px 12px}.metric{padding:13px 12px}.metric strong{font-size:20px}.chart-head{display:block}.chart-head small{display:block;margin-top:5px}.detail-grid,.settings-grid{grid-template-columns:1fr;gap:12px}.comparison{grid-template-columns:1fr}.toolbar{gap:8px}.toolbar .label{width:100%}.plot{margin-left:-10px;margin-right:-10px}.apexcharts-tooltip{display:none!important}.detail .toolbar button{padding:8px 12px}.detail select{width:100%}.setting input{width:125px}th,td{font-size:13px}.settings-grid .panel{margin-bottom:0}}
`;
const ElementBase = globalThis.HTMLElement || class {};
let nextId = 0;
export class ZendureStrategyReviewCard extends ElementBase {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._id = ++nextId;
    this._charts = new Map();
    this._period = "all";
    this._historyDays = "30";
    this._queued = false;
    this._generation = 0;
  }
  setConfig(config) {
    this._config = { mode: "overview", ...config };
    this._fingerprint = null;
    this._queue();
  }
  getCardSize() {
    return 18;
  }
  set hass(value) {
    this._hass = value;
    const ids = [
      ...Object.values(ENTITIES),
      value.states[ENTITIES.price]?.state,
    ];
    const fingerprint = JSON.stringify([
      this._config?.mode,
      value.themes?.darkMode,
      ...ids.map((id) => value.states[id]?.last_updated),
      Math.floor(Date.now() / 60000),
    ]);
    if (fingerprint !== this._fingerprint) {
      this._fingerprint = fingerprint;
      this._queue();
    }
  }
  connectedCallback() {
    this._dismissTouch = event => {
      const path = event.composedPath();
      if (!path.includes(this._touchPopover) && !path.includes(this._touchHost)) this._closeTouch();
    };
    this._scrollTouch = event => {
      if (event.composedPath().includes(this._touchPopover)) return;
      const rect = this._touchHost?.getBoundingClientRect();
      const initial = this._touchContext?.hostRect;
      // A scroll event queued before the tap must not dismiss the new cursor.
      if (rect && initial && (Math.abs(rect.top - initial.top) > 1 || Math.abs(rect.left - initial.left) > 1))
        this._closeTouch();
    };
    this._resizeTouch = () => this._closeTouch();
    document.addEventListener("pointerdown", this._dismissTouch, true);
    document.addEventListener("scroll", this._scrollTouch, true);
    window.addEventListener("resize", this._resizeTouch);
    this._queue();
    this._timer = setInterval(() => this._queue(), 60000);
    this._resize = new ResizeObserver((entries) => {
      const mobile = entries[0].contentRect.width < 700;
      if (this._mobile !== undefined && mobile !== this._mobile) this._queue();
      this._mobile = mobile;
    });
    this._resize.observe(this);
  }
  disconnectedCallback() {
    document.removeEventListener("pointerdown", this._dismissTouch, true);
    document.removeEventListener("scroll", this._scrollTouch, true);
    window.removeEventListener("resize", this._resizeTouch);
    this._closeTouch(false);
    clearInterval(this._timer);
    this._resize?.disconnect();
    this._generation++;
    this._destroy();
  }
  _destroy() {
    this._closeTouch(false);
    for (const chart of this._charts.values()) chart.destroy();
    this._charts.clear();
  }
  _queue() {
    if (this._queued || !this.isConnected || !this._hass || !this._config)
      return;
    // Keep the inspected data and native slider DOM stable during touch reading.
    // The newest HA state is rendered as soon as the inspection is closed.
    if (this._touchHost) {
      this._renderAfterTouch = true;
      return;
    }
    this._queued = true;
    // Serialize asynchronous render/update work; collapse bursts of HA state events.
    this._work = (this._work || Promise.resolve())
      .catch(() => {})
      .then(async () => {
        this._queued = false;
        if (this.isConnected) await this._render();
      })
      .catch((error) => {
        if (this.isConnected) {
          this._destroy();
          this.shadowRoot.innerHTML = `<style>${style}</style><div class="page"><div class="notice error">Grafieken konden niet laden: ${escapeHTML(error.message)}. Open het dashboard opnieuw.</div></div>`;
        }
      });
  }
  _state(key) {
    return this._hass.states[ENTITIES[key]];
  }
  _attrs(key) {
    return this._state(key)?.attributes || {};
  }
  _source(slot) {
    return priceSource(slot, this._priceAttributes(), this._attrs("plan"));
  }
  _priceAttributes() {
    const entity = this._attrs("plan").prijs_bron || this._state("price")?.state;
    return this._hass.states[entity]?.attributes || {};
  }
  _priceForSlot(slot, kind) {
    return slotPrice(slot, kind, this._priceAttributes(), this._attrs("plan"));
  }
  _tooltipRows(kind, slot) {
    const econ = slotAt(this._economic, slot.t);
    if (kind === "price")
      return [
        ["Inkoopprijs", fmt(this._priceForSlot(slot, "buy"), 1, "ct/kWh")],
        ["Verkoopprijs", fmt(this._priceForSlot(slot, "sell"), 1, "ct/kWh")],
        ["Bron", this._source(slot)],
        ["Geplande actie", action(slot.actie)],
      ];
    if (kind === "soc")
      return [
        [
          "Gekozen planning",
          `${fmt(slot.soc_voor_pct, 1)} → ${fmt(slot.soc_na_pct, 1, "%")}`,
        ],
        [
          "Economische vergelijking",
          econ
            ? `${fmt(econ.soc_voor_pct, 1)} → ${fmt(econ.soc_na_pct, 1, "%")}`
            : "—",
        ],
        ["Geplande actie", action(slot.actie)],
      ];
    if (kind === "temperature")
      return [
        [
          "Batterij",
          `${fmt(slot.batterij_temp_voor_c, 1)} → ${fmt(slot.batterij_temp_na_c, 1, "°C")}`,
        ],
        ["Temperatuurgrens", fmt(slot.temp_limiet_c, 1, "°C")],
        ["Buiten", fmt(slot.buiten_temp_c, 1, "°C")],
      ];
    if (kind === "penalty")
      return [
        ["Warmteweging", fmt(slot.warmte_penalty_eur, 3, "€")],
        ["Temperatuurweging", fmt(slot.overtemp_penalty_eur, 3, "€")],
        ["SoC-weging", fmt(slot.soc_verblijf_penalty_eur, 3, "€")],
      ];
    if (kind === "profit")
      return [
        ["Gekozen planning", euros(cashflow(slot))],
        ["Economische vergelijking", euros(cashflow(econ))],
        ["Geplande actie", action(slot.actie)],
      ];
    const coldLimit = coldChargeLimit(slot);
    return [
      ["Geplande actie", action(slot.actie)],
      ["Geplande vermogensopdracht", fmt(power(slot), 0, "W")],
      [expectedPowerLabel(slot.actie), fmt(expectedPower(slot), 0, "W")],
      ...(coldLimit === null ? [] : [["Koude laadlimiet", fmt(coldLimit, 0, "W")]]),
      [
        "Economische opdracht",
        econ ? `${action(econ.actie)} · ${fmt(power(econ), 0, "W")}` : "—",
      ],
      ["Batterij na tijdvak", fmt(slot.soc_na_pct, 1, "%")],
    ];
  }
  _tip(kind, ts) {
    if (kind === "daily" || kind === "total") {
      const d = this._days.find((d) => d.t === ts);
      if (!d) return "";
      return `<div class="tip"><strong>${escapeHTML(day(ts))}${day(ts) === day(Date.now()) ? " · lopende dag" : ""}</strong>${table(
        [
          ["Kasstroom per dag", euros(d.netto_eur)],
          ["Cumulatief", euros(d.cumulatief_eur)],
          ["Laadkosten", euros(d.importkosten_eur)],
          ["Ontlaadwaarde", euros(d.exportopbrengst_eur)],
        ],
      )}</div>`;
    }
    const slot = slotAt(this._slots, ts);
    if (!slot)
      return `<div class="tip">${ts >= (this._slots.at(-1)?.endT ?? Infinity) ? "Einde planning" : "Geen planningsgegevens"} · ${escapeHTML(datetime(ts))}</div>`;
    return `<div class="tip"><strong>${escapeHTML(slotClock(slot.t, { day: "numeric", month: "short" }))}–${escapeHTML(slotClock(slot.endT))}</strong>${table(this._tooltipRows(kind, slot))}</div>`;
  }
  _annotations(range) {
    const result = [];
    // UTC iteration plus Amsterdam formatting handles daylight-saving changes.
    let previous = day(range.min);
    for (let t = Math.ceil(range.min / HOUR) * HOUR; t < range.max; t += HOUR) {
      const next = day(t);
      if (next !== previous) {
        result.push({
          x: t,
          borderColor: "#b4c0c6",
          strokeDashArray: 3,
          label: {
            text: next,
            orientation: "horizontal",
            offsetY: -16,
            style: {
              background: "transparent",
              color: this._text,
              fontSize: "11px",
            },
          },
        });
        previous = next;
      }
    }
    const now = Date.now();
    if (now >= range.min && now <= range.max)
      result.push({
        x: now,
        borderColor: COLORS.plan,
        strokeDashArray: 2,
        label: {
          text: "Nu",
          orientation: "horizontal",
          offsetX: 16,
          style: { background: COLORS.plan, color: "#fff" },
        },
      });
    return result;
  }
  async _chart(
    kind,
    series,
    range,
    unit,
    { height = 220, min, max, colors, dash } = {},
  ) {
    const host = this.shadowRoot.querySelector(`[data-chart="${kind}"]`);
    if (!host || !this.isConnected) return;
    const history = ["daily", "total"].includes(kind),
      mobile = this.getBoundingClientRect().width < 700;
    const click = (event, chart, opts) => {
      if (Date.now() < (this._ignoreClickUntil || 0)) return;
      if (history) return;
      const point = opts?.dataPointIndex,
        index = opts?.seriesIndex;
      let ts = index >= 0 && point >= 0 ? series[index]?.data[point]?.x : null;
      if (ts == null) {
        const grid = host
          .querySelector(".apexcharts-grid")
          ?.getBoundingClientRect();
        if (
          grid &&
          grid.width &&
          event.clientX >= grid.left &&
          event.clientX <= grid.right
        )
          ts =
            range.min +
            ((event.clientX - grid.left) / grid.width) *
              (range.max - range.min);
      }
      const slot = slotAt(this._slots, ts);
      if (slot) {
        this._select(slot.t);

      }
    };
    host.style.minHeight = `${height}px`;
    const positionTooltip = event => {
      const canvas = host.querySelector(".apexcharts-canvas");
      if (!canvas) return;
      const rect = canvas.getBoundingClientRect();
      const position = tooltipPlacement(event.clientX - rect.left, rect.width);
      host.style.setProperty("--tip-left", `${position.left}px`);
      host.style.setProperty("--tip-width", `${Math.max(0, position.width - 2)}px`);
    };
    let touchStart;
    host.addEventListener("pointerdown", event => {
      if (event.pointerType === "mouse" || event.composedPath().includes(this._touchSlider)) return;
      this._ignoreClickUntil = Date.now() + 1500;
      touchStart = {id:event.pointerId, x:event.clientX, y:event.clientY};
    }, {passive:true});
    host.addEventListener("pointercancel", () => { touchStart = null; });
    host.addEventListener("pointermove", event => {
      if (touchStart && !isChartTap(touchStart, event)) touchStart = null;
    }, {passive:true});
    host.addEventListener("pointerup", event => {
      const tapped = isChartTap(touchStart, event);
      touchStart = null;
      if (!tapped) return;
      this._ignoreClickUntil = Date.now() + 1500;
      const grid = host.querySelector(".apexcharts-grid")?.getBoundingClientRect();
      if (!grid?.width || event.clientX < grid.left || event.clientX > grid.right ||
          event.clientY < grid.top || event.clientY > grid.bottom) return;
      const activeRange = history ? historyWindow(this._days, this._historyDays).range : range;
      const ts = activeRange.min + (event.clientX - grid.left) / grid.width * (activeRange.max - activeRange.min);
      this._showTouch(kind, ts, host, activeRange);
    }, {passive:true});
    host.onpointermove = positionTooltip;
    host.onpointerenter = positionTooltip;
    const options = {
      chart: {
        id: `zendure-v2-${this._id}-${kind}`,
        type: "line",
        height,
        background: "transparent",
        foreColor: this._text,
        fontFamily: "inherit",
        animations: { enabled: false },
        toolbar: { show: false },
        zoom: { enabled: false },
        events: { click },
      },
      series,
      colors: colors || [COLORS.plan, COLORS.economic],
      stroke: {
        curve: "stepline",
        width: series.map((s) => (s.type === "column" ? 0 : 2)),
        dashArray: dash || series.map((_, i) => (i === 1 ? 5 : 0)),
      },
      fill: {
        type: "solid",
        opacity: series.map((s) => (s.type === "area" ? 0.12 : 1)),
      },
      dataLabels: { enabled: false },
      legend: { show: false },
      markers: { size: 0, hover: { size: 3 } },
      grid: {
        borderColor: this._border,
        strokeDashArray: 3,
        padding: { left: 8, right: 16, top: 24, bottom: history ? 0 : 24 },
      },
      xaxis: {
        type: "datetime",
        min: range.min,
        max: range.max,
        axisBorder: { show: false },
        axisTicks: { show: false },
        tooltip: { enabled: false },
        labels: {
          show: history,
          datetimeUTC: false,
          hideOverlappingLabels: true,
          rotate: 0,
          style: { fontSize: "12px" },
          formatter: (_, ts) => (history ? day(ts) : time(ts)),
        },
      },
      yaxis: {
        min,
        max,
        forceNiceScale: true,
        tickAmount: 4,
        labels: {
          minWidth: mobile ? 48 : 64,
          maxWidth: mobile ? 48 : 64,
          style: { fontSize: "12px" },
          formatter: (v) =>
            unit === "€"
              ? euros(v)
              : fmt(v, unit === "ct/kWh" ? 0 : unit === "€ / tijdvak" ? 2 : 0),
        },
      },
      tooltip: {
        enabled: !mobile,
        shared: true,
        intersect: false,
        followCursor: false,
        fixed: { enabled: true, position: "topRight", offsetX: -8, offsetY: 2 },
        custom: ({ seriesIndex, dataPointIndex, w }) =>
          this._tip(kind, w.globals.seriesX[seriesIndex]?.[dataPointIndex]),
      },
      plotOptions: {
        bar: {
          columnWidth: history ? "65%" : "85%",
          colors: {
            ranges:
              kind === "daily"
                ? [
                    { from: -1e9, to: -0.000001, color: COLORS.loss },
                    { from: 0, to: 1e9, color: COLORS.plan },
                  ]
                : [],
          },
        },
      },
      annotations: {
        xaxis: history
          ? []
          : [
              ...this._annotations(range),
              ...clockTicks(range, mobile).map((t) => ({
                x: t,
                borderColor: "transparent",
                label: {
                  text: slotClock(t),
                  position: "bottom",
                  orientation: "horizontal",
                  offsetY: 18,
                  borderColor: "transparent",
                  style: {
                    background: "transparent",
                    color: this._text,
                    fontSize: "12px",
                  },
                },
              })),
            ],
        yaxis:
          unit === "W"
            ? [{ y: 0, borderColor: this._text, strokeDashArray: 0 }]
            : [],
      },
      noData: {
        text: "Geen meetgegevens voor deze periode",
        style: { color: this._text },
      },
    };
    const chart = new globalThis.ApexCharts(host, options);
    this._charts.set(kind, chart);
    await chart.render();
    host.setAttribute("role", "img");
    host.setAttribute(
      "aria-label",
      `${host.dataset.title}. Waarden zijn beschikbaar in ${history ? "de tabel met dagresultaten" : "de tijdvakdetails"}.`,
    );
  }
  _closeTouch(refresh = true) {
    this._touchPopover?.remove();
    this._touchSlider?.remove();
    this._touchCursor?.remove();
    this._touchPopover = null;
    this._touchSlider = null;
    this._touchCursor = null;
    this._touchContext = null;
    this._touchHost?.classList.remove("touch-active");
    this._touchHost?.setAttribute("role", "img");
    this._touchHost = null;
    const pending = this._renderAfterTouch;
    this._renderAfterTouch = false;
    if (refresh && pending) this._queue();
  }
  _showTouch(kind, ts, host, range) {
    const pending = this._renderAfterTouch;
    this._closeTouch(false);
    this._renderAfterTouch = pending;
    if (scrubTime(kind, ts, range, this._days) === null) {
      if (pending) this._queue();
      return;
    }
    const popup = document.createElement("div");
    popup.className = "touch-popover";
    popup.setAttribute("role", "dialog");
    popup.setAttribute("aria-label", "Grafiekwaarden");
    popup.innerHTML = '<div class="touch-values"></div><button type="button" aria-label="Sluiten">×</button>';
    popup.querySelector("button").onclick = () => this._closeTouch();
    this.shadowRoot.append(popup);
    const slider = document.createElement("input");
    slider.type = "range";
    slider.className = "time-scrubber";
    slider.min = String(range.min);
    slider.max = String(range.max - 1);
    slider.step = "1";
    slider.setAttribute("aria-label", `${host.dataset.title}: tijdstip`);
    slider.setAttribute("aria-controls", `touch-values-${this._id}`);
    popup.querySelector(".touch-values").id = `touch-values-${this._id}`;
    slider.oninput = () => this._moveTouch(Number(slider.value));
    slider.onpointerdown = () => { this._ignoreClickUntil = Date.now() + 1500; };
    slider.onpointerup = () => { this._ignoreClickUntil = Date.now() + 1500; };
    slider.onkeydown = event => {
      if (event.key === "Escape") { this._closeTouch(); return; }
      const slots = ["daily", "total"].includes(kind) ? this._days : this._slots;
      const next = scrubKeyTime(event.key, this._touchContext.ts, range, slots.map(s => s.t));
      if (next !== null) { event.preventDefault(); this._moveTouch(next); }
    };
    const cursor = document.createElement("div");
    cursor.className = "time-cursor";
    cursor.setAttribute("aria-hidden", "true");
    host.append(cursor, slider);
    this._touchPopover = popup;
    this._touchSlider = slider;
    this._touchCursor = cursor;
    this._touchHost = host;
    this._touchContext = { kind, range, ts, hostRect:host.getBoundingClientRect() };
    host.classList.add("touch-active");
    host.setAttribute("role", "group");
    this._moveTouch(ts);
  }
  _moveTouch(timestamp) {
    const context = this._touchContext;
    const grid = this._touchHost?.querySelector(".apexcharts-grid")?.getBoundingClientRect();
    if (!context || !grid?.width) return;
    const { kind, range } = context;
    const ts = scrubTime(kind, timestamp, range, this._days);
    if (ts === null) return;
    context.ts = ts;
    const host = this._touchHost.getBoundingClientRect();
    const x = grid.left - host.left + (ts - range.min) / (range.max - range.min) * grid.width;
    const slider = this._touchSlider;
    slider.value = String(ts);
    slider.style.left = `${grid.left - host.left - 22}px`;
    slider.style.top = `${grid.bottom - host.top - 22}px`;
    slider.style.width = `${grid.width + 44}px`;
    Object.assign(this._touchCursor.style, {left: `${x}px`, top: `${grid.top - host.top}px`, height: `${grid.height}px`});
    const selected = slotAt(this._slots, ts);
    const point = ["daily", "total"].includes(kind) ? ts : (selected?.t ?? ts);
    if (context.point !== point) {
      this._touchPopover.querySelector(".touch-values").innerHTML = this._tip(kind, ts);
      context.point = point;
    }
    slider.setAttribute("aria-valuetext", this._touchPopover.querySelector(".touch-values").innerText.replace(/\s+/g, " "));
    const placement = touchPopoverPlacement(grid, {width:window.innerWidth, height:window.innerHeight}, this._touchPopover.scrollHeight, this._touchPopover.getBoundingClientRect().width, host.left + x);
    for (const [key, value] of Object.entries(placement)) {
      if (key !== "width") this._touchPopover.style[key] = `${value}px`;
    }
  }
  _chartPanel(kind, title, subtitle, legend = "") {
    return `<section class="panel"><div class="chart-head"><h2>${title}</h2><small>${subtitle}</small></div>${legend}<div class="plot" style="min-height:${({price:210,soc:250,power:230,daily:240,total:230})[kind] || 220}px" data-chart="${kind}" data-title="${title}"></div></section>`;
  }
  _legend(items) {
    return `<div class="legend">${items.map(([name, color, dash]) => `<span class="${dash ? "dashed" : ""}" style="--series-color:${color}">${name}</span>`).join("")}</div>`;
  }
  _metric(label, value, sub = "", key = "") {
    return `<div class="panel metric"><span>${escapeHTML(label)}</span><strong data-metric="${key}">${escapeHTML(value)}</strong><small>${escapeHTML(sub)}</small></div>`;
  }
  _calendarHtml(now = Date.now()) {
    const today = amsterdamCalendarDate(now);
    const tomorrow = today + 24 * HOUR;
    const tomorrowStart = amsterdamMidnight(tomorrow);
    const afterTomorrow = amsterdamMidnight(tomorrow + 24 * HOUR);
    const plan = this._state("plan");
    const slots = normaliseSlots(plan?.attributes?.slots);
    const source = this._priceAttributes?.() || {};
    const covers = (start, end, verifyTomorrow = false) => {
      if (!plan || (numeric(plan.state) === null && plan.state !== "geen_data") ||
          !(Date.parse(plan.attributes?.strategie_einde) >= end)) return false;
      let cursor = start;
      for (const slot of slots) {
        if (slot.endT <= cursor) continue;
        if (slot.t > cursor || slot.prijs_is_forecast || slot.prijs_is_fallback) return false;
        if (verifyTomorrow && Object.hasOwn(source, "raw_tomorrow") &&
            !publishedQuarter(slot, { raw_tomorrow: source.raw_tomorrow })) return false;
        cursor = slot.endT;
        if (cursor >= end) return true;
      }
      return false;
    };
    const cards = [
      ["profitToday", "Verwachte winst vandaag", "Gemeten deel en resterende planning", today, covers(now, tomorrowStart)],
      ["profitTomorrow", "Verwachte winst morgen", "Planning voor de hele kalenderdag", tomorrow,
        plan?.state !== "geen_data" && source.tomorrow_valid !== false && covers(tomorrowStart, afterTomorrow, true)],
    ].map(([key, name, text, date, covered]) => {
      const sensor = this._state(key);
      const attributes = sensor?.attributes || {};
      const currentDate = attributes.datum === new Date(date).toISOString().slice(0, 10);
      const hasAmount = numeric(sensor?.state) !== null;
      const available = hasAmount && currentDate && covered;
      let reason = attributes.reden || "Wacht op de dagberekening.";
      if (key === "profitTomorrow" && ((!covered && hasAmount) || /^Planning dekt /i.test(attributes.reden || ""))) {
        reason = "De dagwinst verschijnt zodra er een plan met alle kwartierprijzen voor morgen is.";
      } else if (hasAmount && !currentDate) {
        reason = "Wacht op de dagberekening voor deze datum.";
      } else if (hasAmount && !covered) {
        reason = "Het actuele plan dekt niet de rest van vandaag.";
      }
      return { key, name, text, attributes, available, reason, state: sensor?.state };
    });

    const metrics = cards.map(({ name, text, attributes, available, reason, state }) =>
      this._metric(name,
        available ? euros(numeric(attributes.winst_eur) ?? numeric(state)) : "Niet beschikbaar",
        available ? text : reason,
      ),
    ).join("");
    const details = cards.filter(({ available }) => available).map(({ key, name, attributes: a }) => {
      const rows = [
        ["Geplande kasstroom", euros(a.verwachte_kasstroom_eur)],
        ["Totale kasstroom", euros(a.kasstroom_eur)],
        ["Laadkosten", euros(a.laadkosten_eur)],
        ["Ontlaadwaarde", euros(a.ontlaadwaarde_eur)],
        ["Voorraadcorrectie", euros(a.voorraadcorrectie_eur)],
        ["Acculading begin → einde", `${fmt(a.soc_begin_pct, 1, "%")} → ${fmt(a.soc_eind_pct, 1, "%")}`],
        ["Voorraadwaarde per opgeslagen kWh", fmt(a.voorraadwaarde_eur_per_kwh, 3, "€/kWh")],
      ];
      if (key === "profitToday") rows.unshift(["Gerealiseerde kasstroom", euros(a.gerealiseerde_kasstroom_eur)]);
      return `<h3>${escapeHTML(name)}</h3>${table(rows)}`;
    }).join("");

    return `<div class="summary" style="grid-template-columns:repeat(2,minmax(0,1fr))">${metrics}</div>${details ? `<section class="panel"><details><summary>Berekening van de kalenderdagwinst</summary><p>De dagwinst is de ontlaadwaarde min laadkosten, plus de verandering in de waarde van de opgeslagen energie. Beide dagen gebruiken als voorraadprijs de gemiddelde terugleverprijs van vandaag maal het ontlaadrendement. De resterende acties komen uit de planning met gepubliceerde kwartierprijzen. Slijtagekosten vallen buiten deze berekening.</p>${details}</details></section>` : ""}`;
  }
  async _render() {
    if (this._touchHost) { this._renderAfterTouch = true; return; }
    // HA sensor events can arrive while a user is reading a lower section.
    // Preserve the scroll container while charts and slot details are rebuilt.
    const ancestors = [];
    for (let el = this; el; el = el.parentElement || el.getRootNode()?.host) {
      if (el.scrollHeight > el.clientHeight && el.scrollTop > 0) {
        ancestors.push({ el, top: el.scrollTop, anchor: el.style.overflowAnchor });
        el.style.overflowAnchor = "none";
      }
    }
    const minHeight = this.style.minHeight;
    this.style.minHeight = `${this.getBoundingClientRect().height}px`;
    try {
      await this._renderContents();
    } finally {
      this.style.minHeight = minHeight;
      for (const { el, top, anchor } of ancestors) {
        el.scrollTop = top;
        el.style.overflowAnchor = anchor;
      }
    }
  }
  async _renderContents() {
    const generation = this._generation;
    if (!globalThis.ApexCharts) {
      await Promise.race([
        customElements.whenDefined("apexcharts-card"),
        new Promise((resolve) => setTimeout(resolve, 8000)),
      ]);
      if (!this.isConnected || generation !== this._generation) return;
      if (!globalThis.ApexCharts)
        throw new Error("De bestaande ApexCharts-resource is niet beschikbaar");
    }
    const now = Date.now(),
      a = this._attrs("plan"),
      analysis = this._config.mode === "analysis";
    const viewSlots = (key) => {
      const entity = this._state(key);
      const slots = timelineSlots(entity?.attributes || {}, now);
      if (!entity || ["unknown", "unavailable"].includes(entity.state)) {
        return slots.filter(slot => slot.endT <= now);
      }
      if (entity.state === "geen_data") return slots.filter(slot => slot.t <= now);
      return slots;
    };
    this._slots = viewSlots("plan");
    this._economic = viewSlots("economic");
    this._after = viewSlots("after");
    this._days = (this._attrs("ledger").dagresultaten || [])
      .map((d) => ({ ...d, t: Date.parse(d.start) }))
      .filter((d) => Number.isFinite(d.t))
      .sort((x, y) => x.t - y.t);
    this._destroy();
    const periods = planningPeriods(this._slots, now);
    if (!periods.some(([value]) => value === this._period)) this._period = "all";
    const current = slotAt(this._slots, now),
      range = windowFor(this._slots, this._period, now);
    this._blocks = actionBlocks(this._slots, range);
    const plan = this._state("plan");
    const valid = this._slots.length > 0;
    const available = !!plan && !["unknown", "unavailable"].includes(plan.state);
    const hasPlan = available && plan.state !== "geen_data" && Date.parse(a.strategie_einde) > now;
    const busy = this._state("busy")?.state === "on";
    const status = planningNotice(plan, busy, current, now);
    const planningLegend = this._legend([
      ["Gekozen planning", COLORS.plan],
      ["Economische vergelijking", COLORS.economic, true],
    ]);
    const next = hasPlan ? nextTradingSlot(this._slots, now) : null;
    const summary = analysis ? "" : `<div class="summary">${[
      this._metric("Batterij nu", fmt(this._state("soc")?.state, 0, "%"), "Actuele meting"),
      this._metric("Lopend kwartier", current ? action(current.actie) : "—",
        current ? `${time(current.t)}–${time(current.endT)} · ${fmt(current.actie === "rust" ? 0 : power(current), 0, "W")}` : "Geen geplande opdracht"),
      this._metric("Volgende laad- of ontlaadactie", next ? action(next.actie) : "—",
        next ? datetime(next.t) : (hasPlan ? "Geen volgende actie in dit prijsvenster" : "Geen vervolgplanning")),
      this._metric("Verwachte kasstroom", euros(hasPlan ? (a.verwachte_kasstroom_eur ?? a.verwachte_winst_eur ?? plan.state) : null),
        "Opbrengst min laadkosten voor de resterende planning"),
    ].join("")}</div>${this._calendarHtml(now)}`;
    const coverage = hasPlan
      ? `${fmt(a.kwartierprijs_slots ?? normaliseSlots(a.slots).filter(s => s.t >= Date.parse(a.planning_geldig_vanaf)).length, 0)} prijskwartieren · ${datetime(a.planning_geldig_vanaf)} – ${datetime(a.strategie_einde)}`
      : "Geen vervolgplanning met gepubliceerde prijzen";
    const plotHtml = valid
      ? analysis
        ? this._chartPanel(
            "temperature",
            "Temperatuur",
            "°C · voorspelde batterijtemperatuur",
            this._legend([
              ["Batterij", COLORS.plan],
              ["Buiten", COLORS.economic, true],
              ["Temperatuurgrens", COLORS.loss, true],
            ]),
          ) +
          this._chartPanel(
            "penalty",
            "Meegewogen kosten",
            "€ / tijdvak · rekenweging, geen afschrijving",
            this._legend([
              ["Warmte", COLORS.price],
              ["Temperatuur", COLORS.loss],
              ["SoC", COLORS.after],
            ]),
          ) +
          this._chartPanel(
            "profit",
            "Verwachte kasstroom per tijdvak",
            "€ / tijdvak · prijs en rendement",
            planningLegend,
          )
        : this._chartPanel(
            "price",
            "Stroomprijs",
            "ct/kWh · tarieven gebruikt in de planning",
            this._legend([
              ["Inkoopprijs", COLORS.price],
              ["Verkoopprijs", COLORS.discharge, true],
            ]),
          ) +
          this._chartPanel(
            "soc",
            "Batterijpercentage",
            "% · gekozen planning en vergelijking",
            planningLegend,
          ) +
          this._chartPanel(
            "power",
            "Laad- en ontlaadvermogen",
            "W · laden (+), ontladen (−)",
            planningLegend,
          )
      : `<div class="panel empty">Planninggrafieken verschijnen zodra een geldige strategie beschikbaar is.</div>`;
    const history = historyWindow(this._days, this._historyDays, now);
    const shownDays = history.shown;
    const last = this._days.at(-1);
    const resultHtml = analysis
      ? ""
      : `<div class="toolbar"><h2>Gemeten kasstromen</h2><div class="choice" aria-label="Resultaatperiode">${["7", "30", "90"].map((d) => `<button data-days="${d}" aria-pressed="${d === this._historyDays}">${d} dagen</button>`).join("")}</div></div><p class="muted">Ontlaadwaarde min laadkosten uit de kwartieradministratie, zonder voorraadcorrectie. Vandaag telt mee tot het laatste verwerkte kwartier. Het cumulatieve saldo bevat ook eerdere dagen.</p><p class="statusline" data-history-coverage aria-live="polite">${escapeHTML(history.coverage)}</p><div class="summary">${this._metric("Vandaag", last && day(last.t) === day(now) ? euros(last.netto_eur) : "—", "Lopende dag")}${this._metric("Geselecteerde periode", history.total, "Som van beschikbare dagresultaten", "history-total")}${this._metric("Cumulatief", euros(last?.cumulatief_eur), "Totaal van de administratie")}</div>${this._chartPanel("daily", "Kasstroom per dag", "€ per dag · eigen schaal")}${this._chartPanel("total", "Cumulatieve kasstroom", "€ totaal · eigen schaal")}<details class="panel"><summary>Dagresultaten als tabel</summary><div style="overflow-x:auto"><table><thead><tr><th>Dag</th><th>Kasstroom per dag</th><th>Cumulatief</th></tr></thead><tbody data-history-rows>${historyRows(shownDays)}</tbody></table></div></details>`;
    const openDetails = new Set(
      [...this.shadowRoot.querySelectorAll("details[open]")].map(
        (el) => el.querySelector("summary")?.textContent,
      ),
    );
    this.shadowRoot.innerHTML = `<style>${style}</style><main class="page"><div class="top"><div><h1>${analysis ? "Analyse van de planning" : "Batterijplanning"}</h1><p class="subtitle">${analysis ? "Bekijk de temperatuur, meegewogen kosten en economische vergelijking." : "Bekijk wanneer de batterij volgens de strategie laadt, ontlaadt en rust."}</p></div><a href="/zendure-strategie/strategie">Open oorspronkelijke dashboard ↗</a></div>${status ? `<div class="notice ${valid ? "warn" : "error"}" role="status">${escapeHTML(status)}</div>` : ""}${summary}<p class="statusline"><strong>${escapeHTML(coverage)}</strong><br>Bijgewerkt om ${escapeHTML(time(a.bijgewerkt))}. Nieuwe berekening elk uur om :55 en zodra nieuwe prijzen binnenkomen.</p>${periods.length > 1 ? `<div class="toolbar"><span class="label">Planningperiode</span><div class="choice" aria-label="Planningperiode">${periods
      .map(
        ([v, l]) =>
          `<button data-period="${v}" aria-pressed="${this._period === v}">${l}</button>`,
      )
      .join(
        "",
      )}</div></div>` : ""}<p class="muted" ${valid ? "" : "hidden"}>${escapeHTML(datetime(range.min))} – ${escapeHTML(datetime(range.max))} · met acht uur terugblik. Het gedeelte vóór Nu toont eerder berekende planningen. Tik op een grafiek en sleep het blauwe bolletje op de tijdas om de waarden te bekijken.</p>${valid ? this._historyNotice(range) : ""}${plotHtml}<section class="panel detail" ${valid ? "" : "hidden"}><h2>Actieblokken</h2><p class="muted">Aansluitende tijdvakken met dezelfde actie vormen één blok. Kies een blok voor de samengevoegde waarden en de afzonderlijke tijdvakken.</p><div class="action-blocks">${this._blocks.map(b => this._blockHtml(b, now)).join("")}<div data-block-detail><div class="toolbar"><button data-step="-1" aria-label="Vorig actieblok">← Vorig blok</button><button data-step="1" aria-label="Volgend actieblok">Volgend blok →</button></div><div class="detail-content" aria-live="polite"></div></div></div></section>${analysis ? this._analysisHtml() : resultHtml}</main>`;
    this._text =
      getComputedStyle(this).getPropertyValue("--primary-text-color").trim() ||
      "#23343e";
    this._border =
      getComputedStyle(this).getPropertyValue("--divider-color").trim() ||
      "#dce3e5";
    this.shadowRoot.querySelectorAll("[data-period]").forEach(
      (b) =>
        (b.onclick = () => {
          this._period = b.dataset.period;
          this._queue();
        }),
    );
    this.shadowRoot.querySelectorAll("[data-days]").forEach(
      (b) =>
        (b.onclick = () => {
          this._historyDays = b.dataset.days;
          this._work = (this._work || Promise.resolve()).then(() => this._updateHistory());
        }),
    );
    this.shadowRoot.querySelectorAll("[data-block]").forEach(b => {
      b.onclick = () => this._select(Number(b.dataset.block));
    });
    this.shadowRoot.querySelectorAll("[data-step]").forEach(b => {
      b.onclick = () => {
        const i = this._blocks.findIndex(block => block.t <= this._selected && this._selected < block.endT);
        const block = this._blocks[i + Number(b.dataset.step)];
        if (block) this._select(block.t);
      };
    });
    if (valid) {
      if (analysis) {
        await this._chart(
          "temperature",
          [
            {
              name: "Batterij",
              type: "line",
              data: points(
                this._slots,
                "batterij_temp_voor_c",
                "batterij_temp_na_c",
              ),
            },
            {
              name: "Buiten",
              type: "line",
              data: points(this._slots, "buiten_temp_c"),
            },
            {
              name: "Temperatuurgrens",
              type: "line",
              data: points(this._slots, "temp_limiet_c"),
            },
          ],
          range,
          "°C",
          {
            colors: [COLORS.plan, COLORS.economic, COLORS.loss],
            dash: [0, 5, 5],
          },
        );
        await this._chart(
          "penalty",
          [
            {
              name: "Warmte",
              type: "column",
              data: points(this._slots, "warmte_penalty_eur"),
            },
            {
              name: "Temperatuur",
              type: "column",
              data: points(this._slots, "overtemp_penalty_eur"),
            },
            {
              name: "SoC",
              type: "column",
              data: points(this._slots, "soc_verblijf_penalty_eur"),
            },
          ],
          range,
          "€ / tijdvak",
          { colors: [COLORS.price, COLORS.loss, COLORS.after] },
        );
        await this._chart(
          "profit",
          [
            {
              name: "Gekozen planning",
              type: "column",
              data: points(this._slots, "winst_eur"),
            },
            {
              name: "Economische vergelijking",
              type: "line",
              data: points(this._economic, "winst_eur"),
            },
          ],
          range,
          "€",
        );
      } else {
        const buy = s => this._priceForSlot(s, "buy");
        const sell = s => this._priceForSlot(s, "sell");
        await this._chart(
          "price",
          [
            { name: "Inkoopprijs", type: "line", data: points(this._slots, buy, buy) },
            { name: "Verkoopprijs", type: "line", data: points(this._slots, sell, sell) },
          ],
          range,
          "ct/kWh",
          { colors: [COLORS.price, COLORS.discharge], height: 210 },
        );
        await this._chart(
          "soc",
          [
            {
              name: "Gekozen planning",
              type: "area",
              data: points(this._slots, "soc_voor_pct", "soc_na_pct"),
            },
            {
              name: "Economische vergelijking",
              type: "line",
              data: points(this._economic, "soc_voor_pct", "soc_na_pct"),
            },
          ],
          range,
          "%",
          { min: 0, max: 100, height: 250 },
        );
        await this._chart(
          "power",
          [
            {
              name: "Gekozen planning",
              type: "area",
              data: points(this._slots, power, power),
            },
            {
              name: "Economische vergelijking",
              type: "line",
              data: points(this._economic, power, power),
            },
          ],
          range,
          "W",
          { height: 230 },
        );
      }
      const selected = this._blocks.find(b => b.t <= this._selected && this._selected < b.endT);
      this._select(selected ? this._selected : (current?.t ?? this._blocks[0]?.t), false);
    }
    if (!analysis) {
      const historyRange = history.range;
      await this._chart(
        "daily",
        [
          {
            name: "Kasstroom per dag",
            type: "column",
            data: this._days.map((d) => ({ x: d.t, y: numeric(d.netto_eur) })),
          },
        ],
        historyRange,
        "€",
        { height: 240 },
      );
      await this._chart(
        "total",
        [
          {
            name: "Cumulatief",
            type: "line",
            data: this._days.map((d) => ({
              x: d.t,
              y: numeric(d.cumulatief_eur),
            })),
          },
        ],
        historyRange,
        "€",
        { height: 230 },
      );
    }
    if (!this.isConnected || generation !== this._generation) this._destroy();
  }
  async _updateHistory() {
    if (!this.isConnected) return;
    this._closeTouch();
    const { range, shown, total, coverage } = historyWindow(this._days, this._historyDays);
    this.shadowRoot.querySelectorAll("[data-days]").forEach(button => {
      button.setAttribute("aria-pressed", String(button.dataset.days === this._historyDays));
    });
    const metric = this.shadowRoot.querySelector('[data-metric="history-total"]');
    if (metric) metric.textContent = total;
    const notice = this.shadowRoot.querySelector('[data-history-coverage]');
    if (notice) notice.textContent = coverage;
    const rows = this.shadowRoot.querySelector('[data-history-rows]');
    if (rows) rows.innerHTML = historyRows(shown);
    // Retain chart hosts and all preceding content: no page-height collapse or focus loss.
    await Promise.all(["daily", "total"].map(kind =>
      this._charts.get(kind)?.updateOptions({ xaxis: range }, false, false, false)
    ));
  }
  _historyNotice(range) {
    const now = Date.now();
    const gaps = [];
    let cursor = range.min;
    for (const s of this._slots.filter(s => s.t < now && s.endT > range.min)) {
      if (s.t > cursor) gaps.push(`${datetime(cursor)}–${time(Math.min(s.t, now))}`);
      cursor = Math.max(cursor, s.endT);
    }
    if (cursor < now) gaps.push(`${datetime(cursor)}–${time(now)}`);
    const comparisonMissing = [this._economic, this._after].some(slots => !slotAt(slots, range.min));
    return gaps.length || comparisonMissing ? `<p class="notice warn">${gaps.length ? `Historische planning ontbreekt voor ${escapeHTML(gaps.join(", "))}. ` : ""}${comparisonMissing ? "De vergelijking heeft minder dan acht uur historie." : ""} Ontbrekende waarden blijven leeg.</p>` : "";
  }
  _blockHtml(b, now) {
    const first = b.slots[0], last = b.slots.at(-1);
    const color = {laden: COLORS.plan, ontladen: COLORS.discharge, rust: "#758998"}[b.actie] || "#758998";
    const status = b.endT <= now ? "Eerdere planning" : b.t <= now ? "Nu" : "Gepland";
    const cold = b.slots.some(s => coldChargeLimit(s) !== null)
      ? `<span>Koude laadlimiet ${valueRange(b.slots, coldChargeLimit, 0, "W")}</span>`
      : "";
    return `<button class="action-block" data-block="${b.t}" aria-pressed="false" style="--block-color:${color}">
      <strong>${escapeHTML(action(b.actie))} · ${escapeHTML(time(b.t))}–${escapeHTML(day(b.t) === day(b.endT) ? time(b.endT) : datetime(b.endT))}</strong>
      <small>${escapeHTML(day(b.t))} · ${status} · ${fmt((b.endT-b.t)/60000, 0)} min</small>
      <span>Opdracht ${valueRange(b.slots, power, 0, "W")} · batterij ${fmt(first.soc_voor_pct)} → ${fmt(last.soc_na_pct, 1, "%")}</span>
      <span>${expectedPowerLabel(b.actie)} ${valueRange(b.slots, expectedPower, 0, "W")}</span>${cold}
      <span>Inkoop ${valueRange(b.slots, s => this._priceForSlot(s, "buy"), 1, "ct/kWh")} · Verkoop ${valueRange(b.slots, s => this._priceForSlot(s, "sell"), 1, "ct/kWh")}</span></button>`;
  }
  _select(ts, annotate = true) {
    const index = this._blocks.findIndex(b => b.t <= ts && ts < b.endT);
    const b = this._blocks[index];
    if (!b) return;
    this._selected = ts;
    this.shadowRoot.querySelector(`[data-block="${b.t}"]`).after(this.shadowRoot.querySelector("[data-block-detail]"));
    this.shadowRoot.querySelectorAll("[data-block]").forEach(el => el.setAttribute("aria-pressed", String(Number(el.dataset.block) === b.t)));
    this.shadowRoot.querySelector('[data-step="-1"]').disabled = index === 0;
    this.shadowRoot.querySelector('[data-step="1"]').disabled = index === this._blocks.length - 1;
    const first = b.slots[0], last = b.slots.at(-1);
    const comparison = (slots) => {
      const matches = slots.filter(s => s.t >= b.t && s.endT <= b.endT);
      let cursor = b.t;
      for (const s of matches) { if (s.t !== cursor) return "—"; cursor = s.endT; }
      return cursor === b.endT ? [...new Set(matches.map(s => action(s.actie)))].join(" / ") : "—";
    };
    this.shadowRoot.querySelector(".detail-content").innerHTML =
      `<h3>${escapeHTML(action(b.actie))} · ${escapeHTML(datetime(b.t))}–${escapeHTML(datetime(b.endT))}</h3><p class="muted">${fmt((b.endT-b.t)/60000, 0)} minuten · ${b.slots.length} tijdvakken</p><div class="detail-grid"><div>${table([
        ["Geplande vermogensopdracht", valueRange(b.slots, power, 0, "W")],
        [expectedPowerLabel(b.actie), valueRange(b.slots, expectedPower, 0, "W")],
        ...(b.slots.some(s => coldChargeLimit(s) !== null)
          ? [["Koude laadlimiet", valueRange(b.slots, coldChargeLimit, 0, "W")]]
          : []),
        ["Batterij", `${fmt(first.soc_voor_pct)} → ${fmt(last.soc_na_pct, 1, "%")}`],
        ["Inkoopprijs", valueRange(b.slots, s => this._priceForSlot(s, "buy"), 1, "ct/kWh")],
        ["Verkoopprijs", valueRange(b.slots, s => this._priceForSlot(s, "sell"), 1, "ct/kWh")],
        ["Prijsbron", [...new Set(b.slots.map(s => this._source(s)))].join(" / ")],
        ["Geplande kasstroom", euros(blockTotal(b.slots, cashflow))],
      ])}</div><div>${table([
        ["Economische acties", comparison(this._economic)],
        ["Na saldering · acties", comparison(this._after)],
        ["Temperatuur", `${fmt(first.batterij_temp_voor_c)} → ${fmt(last.batterij_temp_na_c, 1, "°C")}`],
        ["Warmteweging", fmt(blockTotal(b.slots, "warmte_penalty_eur"), 4, "€")],
        ["Temperatuurweging", fmt(blockTotal(b.slots, "overtemp_penalty_eur"), 4, "€")],
        ["SoC-weging", fmt(blockTotal(b.slots, "soc_verblijf_penalty_eur"), 4, "€")],
      ])}</div></div><details><summary>Details per tijdvak (${b.slots.length})</summary>${b.slots.map(s => `<details><summary>${escapeHTML(datetime(s.t))}–${escapeHTML(time(s.endT))} · ${fmt(power(s),0,"W")}</summary>${table([
        ["Batterij", `${fmt(s.soc_voor_pct)} → ${fmt(s.soc_na_pct,1,"%")}`],
        ["Inkoopprijs", fmt(this._priceForSlot(s, "buy"), 1, "ct/kWh")],
        ["Verkoopprijs", fmt(this._priceForSlot(s, "sell"), 1, "ct/kWh")],
        ["Temperatuur", `${fmt(s.batterij_temp_voor_c)} → ${fmt(s.batterij_temp_na_c,1,"°C")}`],
        ["Geplande vermogensopdracht", fmt(power(s), 0, "W")],
        [expectedPowerLabel(s.actie), fmt(expectedPower(s), 0, "W")],
        ...(coldChargeLimit(s) === null ? [] : [["Koude laadlimiet", fmt(coldChargeLimit(s), 0, "W")]]),
        ["Geplande kasstroom", euros(cashflow(s))],
        ["Temperatuurgrens", fmt(s.temp_limiet_c,1,"°C")],
        ["Stoppercentage", fmt(s.stop_soc_pct,1,"%")],
        ["Standbyverlies", fmt(s.standby_verlies_wh,1,"Wh")],
        ["Economische opdracht", fmt(power(slotAt(this._economic, s.t)), 0, "W")],
        ["Laadbeperking", s.geen_laden_reden === "spread_te_klein" ? `Prijsverschil te klein; tekort ${fmt(s.spread_tekort_ct,1,"ct/kWh")}` : "—"],
      ])}</details>`).join("")}</details>`;
    if (annotate)
      for (const [kind, chart] of this._charts) {
        if (!["daily", "total"].includes(kind)) {
          chart.removeAnnotation("selected");
          chart.addXaxisAnnotation({ id: "selected", x: b.t, x2: b.endT, fillColor: "#758998", opacity: 0.08, borderColor: "#758998", strokeDashArray: 2 });
        }
      }
  }
  _analysisHtml() {
    const a = this._attrs("plan");
    const advice = this._attrs("advice");
    const calc = this._attrs("calculation");
    const now = Date.now();
    const variants = [
      ["plan", "Gekozen planning", "Met minimale spread en weging van temperatuur en acculading."],
      ["economic", "Economisch scenario", "Dezelfde tarieven en fysieke grenzen, zonder strategiepenalties."],
      ["after", "Scenario zonder saldering", this._attrs("after").aanname || "Teruglevering zonder saldeertegoed."],
    ];
    const comparison = variants.map(([key, name, description]) => {
      const sensor = this._state(key);
      const attrs = sensor?.attributes || {};
      const state = Date.parse(attrs.strategie_einde) <= now ? null : numeric(sensor?.state);
      const cash = state === null
        ? null
        : numeric(attrs.verwachte_kasstroom_eur) ?? numeric(attrs.verwachte_winst_eur) ?? state;
      const endValue = state === null ? null : numeric(attrs.terminale_restwaarde_eur);
      return `<div style="--series-color:${COLORS[key]}"><span>${escapeHTML(name)}</span>
        <strong>${escapeHTML(euros(cash))}</strong><p class="muted">${escapeHTML(description)}</p>
        <span>Eindvoorraad ${escapeHTML(euros(endValue))}</span></div>`;
    }).join("");
    const start = Date.parse(a.planning_geldig_vanaf);
    const end = Date.parse(a.strategie_einde);
    const active = numeric(this._state("plan")?.state) !== null && end > start && end > now;
    const hours = numeric(a.planning_horizon_h) ?? (end > start ? (end - start) / HOUR : null);
    const source = this._hass?.states?.[a.prijs_bron]?.attributes?.friendly_name;
    const sourceLabel = source && a.prijs_bron ? `${source} (${a.prijs_bron})` : a.prijs_bron;
    const busy = this._state("busy")?.state === "on";
    const detailRows = Object.entries(advice)
      .filter(([key, value]) => key.endsWith("_tekst") && typeof value === "string" && key !== "advies_tekst")
      .map(([key, value]) => [key.replace(/_tekst$/, "").replaceAll("_", " "), value]);

    return `<section class="panel"><h2>Kasstroom en eindvoorraad per scenario</h2>
      <p class="muted">De kasstroom is de geplande ontlaadwaarde min laadkosten vanaf nu. De waarde van de energie die bij het planeinde in de accu overblijft staat apart. Op Overzicht telt de kalenderdagwinst de verandering van de voorraad wel mee.</p>
      <div class="comparison">${comparison}</div>
      <details><summary>Rekenwaarden van de gekozen planning</summary>${table([
        ["Weging totaal", euros(a.penalty_totaal_eur)],
        ["Warmte laden", euros(a.warmte_penalty_laden_totaal_eur)],
        ["Warmte ontladen", euros(a.warmte_penalty_ontladen_totaal_eur)],
        ["Temperatuur", euros(a.overtemp_penalty_totaal_eur)],
        ["Hoge SoC", euros(a.hoge_soc_verblijf_penalty_totaal_eur)],
        ["Lage SoC", euros(a.lage_soc_verblijf_penalty_totaal_eur)],
        ["Bruikbare capaciteit", fmt(a.accu_max_kwh, 2, "kWh")],
        ["Laadrendement", fmt(numeric(a.eta) === null ? null : a.eta * 100, 1, "%")],
        ["Ontlaadrendement", fmt(numeric(a.eta_ontlaad) === null ? null : a.eta_ontlaad * 100, 1, "%")],
        ["Maximum laden", fmt(a.max_laad_w, 0, "W")],
        ["Maximum ontladen", fmt(a.max_ontlaad_w, 0, "W")],
        ["Batterijtemperatuurbron", a.batterij_temp_bron || "—"],
        ["Buitentemperatuurbron", a.buiten_temp_bron || "—"],
      ])}</details></section>
      <section class="panel"><h2>Strategieadvies</h2><p>${escapeHTML(advice.advies_tekst || "Er is nog geen advies beschikbaar.")}</p>${table([
        ["Betrouwbaarheid", advice.confidence || "Onbekend"],
        ["Analyseperiode", fmt(advice.analyse_dagen, 0, "dagen")],
      ])}<details><summary>Schattingen, aantallen en onderbouwing</summary>${detailRows.length ? table(detailRows) : "<p>Er zijn nog geen schattingen beschikbaar.</p>"}</details></section>
      <section class="panel"><h2>Berekeningsstatus</h2>${table([
        ["Status berekening", busy ? "Bezig" : calc.status || "Onbekend"],
        ["Laatste berekening", datetime(calc.laatst_bijgewerkt ?? a.bijgewerkt)],
        ["Rekentijd", fmt(this._state("calculation")?.state, 2, "s")],
        ["Actueel plan", active ? "Op basis van gepubliceerde kwartierprijzen" : "Geen actueel plan met gepubliceerde prijzen"],
        ["Prijsbron", active ? sourceLabel || "—" : "—"],
        ["Plan vanaf", active ? datetime(a.planning_geldig_vanaf) : "—"],
        ["Plan tot", active ? datetime(a.strategie_einde) : "—"],
        ["Looptijd", active ? fmt(hours, 2, "uur") : "—"],
        ["Gepubliceerde kwartieren", active ? fmt(a.kwartierprijs_slots, 0) : "—"],
        ["Eindvoorraadprijs gekozen planning", active ? fmt(a.terminale_restwaarde_eur_per_dc_kwh, 3, "€/kWh") : "—"],
        ["Prijsuren voor eindvoorraad", active ? fmt(a.terminale_restwaarde_basis_uren, 2, "uur") : "—"],
      ])}${active ? '<p class="muted">De eindvoorraadprijs is de tijdgewogen middenprijs van inkoop en teruglevering over de laatste maximaal 24 geplande uren met gepubliceerde prijzen, maal het ontlaadrendement.</p>' : ""}</section>`;
  }
}
export class ZendureStrategySettingsCard extends ElementBase {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
  }
  setConfig(config) {
    this._config = config;
    this._render();
  }
  set hass(value) {
    this._hass = value;
    if (!this.shadowRoot.querySelector("main")) this._render();
    else this._sync();
  }
  getCardSize() {
    return 14;
  }
  _sync() {
    for (const input of this.shadowRoot.querySelectorAll("input")) {
      const state = this._hass.states[input.dataset.entity];
      if (!input.dataset.dirty && this.shadowRoot.activeElement !== input)
        input.value = state?.state ?? "";
      input.disabled =
        !!input.dataset.saving || !state || ["unknown", "unavailable"].includes(state.state);
      const save = input.closest(".setting").querySelector("button");
      save.disabled = input.disabled || !input.dataset.dirty;
    }
  }
  async _saveSetting(input, button, feedback) {
    const entity = input.dataset.entity;
    const state = this._hass.states[entity];
    if (!input.dataset.dirty || input.dataset.saving || !state ||
        ["unknown", "unavailable"].includes(state.state)) return;
    const number = entity.startsWith("input_number.");
    const priceSource = entity === ENTITIES.price;
    const draft = priceSource ? input.value.trim() : input.value;
    const error = validateSetting(
      draft, state.attributes ?? {}, number, priceSource ? this._hass.states : null,
    );
    if (error) {
      feedback.textContent = error;
      return;
    }
    input.dataset.saving = "true";
    input.disabled = button.disabled = true;
    try {
      await this._hass.callService(number ? "input_number" : "input_text", "set_value", {
        entity_id: entity, value: number ? Number(draft) : draft,
      });
      input.value = draft;
      delete input.dataset.dirty;
      feedback.textContent = "Opgeslagen";
    } catch (error) {
      feedback.textContent = `Opslaan mislukt: ${error.message}`;
    } finally {
      delete input.dataset.saving;
      const latest = this._hass.states[entity];
      input.disabled = !latest || ["unknown", "unavailable"].includes(latest.state);
      button.disabled = input.disabled || !input.dataset.dirty;
    }
  }
  _render() {
    if (!this._config || !this._hass) return;
    this.shadowRoot.innerHTML = `<style>${style}</style><main class="page"><div class="top"><div><h1>Strategie-instellingen</h1><p class="subtitle">Pas een waarde aan en kies Opslaan bij het betreffende veld.</p></div><a href="/zendure-strategie/strategie">Open oorspronkelijke dashboard ↗</a></div><div class="notice">Beide dashboards gebruiken dezelfde strategie en instellingen. Een opgeslagen wijziging geldt ook voor het oorspronkelijke dashboard en kan een nieuwe berekening starten.</div><div class="settings-grid">${this._config.groups
      .map(
        (g, i) =>
          `<section class="panel"><h2>${escapeHTML(g.title)}</h2>${g.fields
            .map((f, j) => {
              const s = this._hass.states[f.entity],
                a = s?.attributes || {},
                n = f.entity.startsWith("input_number."),
                id = `field-${i}-${j}`;
              return `<div class="setting"><label for="${id}">${escapeHTML(f.name)}${f.unit ? " · " + escapeHTML(f.unit) : ""}</label><p class="help" id="${id}-help">${escapeHTML(f.help)}</p><div class="input-row"><input id="${id}" aria-describedby="${id}-help" data-entity="${escapeHTML(f.entity)}" type="${n ? "number" : "text"}" ${n ? `min="${a.min}" max="${a.max}" step="${a.step}"` : `maxlength="${a.max ?? 255}"`} value="${escapeHTML(s?.state ?? "")}"><button type="button" aria-label="${escapeHTML(f.name)} opslaan" disabled>Opslaan</button></div><div class="feedback" role="status"></div></div>`;
            })
            .join("")}</section>`,
      )
      .join(
        "",
      )}</div><section class="panel" style="margin-top:16px"><h2>Opnieuw berekenen</h2><p class="muted">Gebruik de opgeslagen instellingen om de planning of het advies opnieuw te berekenen.</p><div class="actions"><button data-service="input_button.dynamisch_handelsstrategie_herberekenen">Strategie verversen</button><button data-service="input_button.dynamisch_strategie_advies_herberekenen">Advies verversen</button></div><p class="service-feedback" role="status"></p></section></main>`;
    for (const input of this.shadowRoot.querySelectorAll("input")) {
      const wrapper = input.closest(".setting"),
        button = wrapper.querySelector("button"),
        feedback = wrapper.querySelector(".feedback");
      input.oninput = () => {
        input.dataset.dirty = "true";
        button.disabled = input.disabled;
        feedback.textContent = "Nog niet opgeslagen";
      };
      button.onclick = () => this._saveSetting(input, button, feedback);
    }
    this.shadowRoot.querySelectorAll("[data-service]").forEach(
      (button) =>
        (button.onclick = async () => {
          button.disabled = true;
          const feedback = this.shadowRoot.querySelector(".service-feedback");
          try {
            await this._hass.callService("input_button", "press", {
              entity_id: button.dataset.service,
            });
            feedback.textContent =
              "Berekening aangevraagd. De voortgang staat onder Analyse.";
          } catch (error) {
            feedback.textContent = `Aanvragen mislukt: ${error.message}`;
          } finally {
            button.disabled = false;
          }
        }),
    );
    this._sync();
  }
}
if (globalThis.customElements) {
  if (!customElements.get("zendure-strategy-review-card"))
    customElements.define(
      "zendure-strategy-review-card",
      ZendureStrategyReviewCard,
    );
  if (!customElements.get("zendure-strategy-settings-card"))
    customElements.define(
      "zendure-strategy-settings-card",
      ZendureStrategySettingsCard,
    );
}
