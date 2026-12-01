import test from "node:test";
import assert from "node:assert/strict";
import {
  isChartTap,
  scrubTime,
  scrubKeyTime,
  touchPopoverPlacement,
  tooltipPlacement,
  historyWindow,
  clockTicks,
  normaliseSlots,
  slotAt,
  slotClock,
  windowFor,
  planningPeriods,
  slotPrice,
  points,
  power,
  numeric,
  priceSource,
  validateSetting,
  escapeHTML,
  ZendureStrategyReviewCard,
} from "../www/zendure-strategy-review-card.mjs";
const HOUR = 3600000;
test("calendar profit shows inventory corrections and distinguishes measured from future cash", () => {
  const sensors = {
    plan: {state:"0",attributes:{strategie_einde:"2026-12-02T00:00:00+01:00",slots:[
      {start:"2026-12-01T12:00:00+01:00",end:"2026-12-02T00:00:00+01:00"},
    ]}},
    profitToday: {state:"0.0138",attributes:{datum:"2026-12-01",gerealiseerde_kasstroom_eur:-.04,verwachte_kasstroom_eur:0,voorraadcorrectie_eur:.0538}},
    profitTomorrow: {state:"unavailable",attributes:{reden:"Planning ontbreekt <test>"}},
  };
  const card={_state:key=>sensors[key],_metric:ZendureStrategyReviewCard.prototype._metric};
  const html=ZendureStrategyReviewCard.prototype._calendarHtml.call(card, Date.parse("2026-12-01T12:00:00+01:00"));
  assert.match(html,/Verwachte winst vandaag/);
  assert.match(html,/Verwachte winst morgen/);
  assert.match(html,/Gerealiseerde kasstroom/);
  assert.match(html,/Voorraadcorrectie/);
  assert.match(html,/Planning ontbreekt &lt;test&gt;/);
  assert.doesNotMatch(html,/NaN/);
});
const slot = (start, end, extra = {}) => ({ start, end, ...extra });
const times = normaliseSlots([
  slot("2026-10-02T12:00:00+02:00", "2026-10-02T12:15:00+02:00", {
    actie: "laden",
    vermogen_w: 1200,
    soc_voor_pct: 42,
    soc_na_pct: 45,
    prijs_ct: 20,
  }),
  slot("2026-10-02T12:15:00+02:00", "2026-10-02T13:15:00+02:00", {
    actie: "ontladen",
    vermogen_w: 600,
    soc_voor_pct: 45,
    soc_na_pct: 35,
    prijs_ct: 30,
  }),
]);
test("mixed-duration slots use end-exclusive timestamp lookup, including gaps", () => {
  assert.equal(slotAt(times, times[0].endT).actie, "ontladen");
  assert.equal(slotAt(times, times[1].endT), null);
  assert.equal(slotAt(times, times[0].t - 1), null);
  assert.equal(slotAt(times, times[1].t + 30 * 60000).vermogen_w, 600);
  const sparse = normaliseSlots([
    slot("2026-10-02T11:00:00Z", "2026-10-02T11:15:00Z"),
    slot("2026-10-02T11:30:00Z", "2026-10-02T11:45:00Z"),
  ]);
  assert.equal(slotAt(sparse, Date.parse("2026-10-02T11:20:00Z")), null);
});
test("normalisation tolerates unavailable, malformed, unsorted and zero-duration data", () => {
  assert.deepEqual(normaliseSlots(null), []);
  assert.deepEqual(normaliseSlots({}), []);
  assert.equal(
    normaliseSlots([null, slot("bad", "bad"), slot("2026-10-02", "2026-10-02")])
      .length,
    0,
  );
  assert.equal(normaliseSlots([times[1], times[0]])[0].t, times[0].t);
});
test("DST repeated wall-clock hours are distinct UTC intervals", () => {
  const dst = normaliseSlots([
    slot("2026-10-25T02:00:00+02:00", "2026-10-25T02:00:00+01:00"),
    slot("2026-10-25T02:00:00+01:00", "2026-10-25T03:00:00+01:00"),
  ]);
  assert.equal(dst[1].t - dst[0].t, HOUR);
  assert.equal(slotAt(dst, dst[1].t).t, dst[1].t);
  assert.notEqual(slotClock(dst[0].t), slotClock(dst[1].t));
  assert.match(slotClock(dst[0].t), /02:00/);
  assert.match(slotClock(dst[1].t), /02:00/);
});
test("window starts eight physical hours back and ends at the earlier of the selected span and publication", () => {
  const long = normaliseSlots([
    slot("2026-10-02T12:00:00Z", "2026-10-05T12:00:00Z"),
  ]);
  assert.equal(
    windowFor(long, "24", long[0].t + 100).max,
    long[0].t + 100 + 24 * HOUR,
  );
  assert.equal(
    windowFor(long, "48", long[0].t + 100).max,
    long[0].t + 100 + 48 * HOUR,
  );
  assert.equal(windowFor(long, "all", long[0].t).max, long[0].endT);
  assert.equal(windowFor(times, "24", times[0].t).max, times[1].endT);
  assert.deepEqual(windowFor([], "all", times[0].t), {
    min: times[0].t - 8 * HOUR, max: times[0].t,
  });
  assert.deepEqual(planningPeriods(times, times[0].t).map(([v]) => v), ["all"]);
  assert.deepEqual(planningPeriods([{endT: times[0].t + 47 * HOUR}], times[0].t).map(([v]) => v), ["24", "all"]);
  assert.deepEqual(planningPeriods(long, long[0].t).map(([v]) => v), ["24", "48", "all"]);
});
test("missing sensor values stay null and discharge keeps its negative sign", () => {
  assert.equal(numeric(null), null);
  assert.equal(numeric("unavailable"), null);
  assert.equal(power(times[1]), -600);
  assert.equal(power({ actie: "rust" }), 0);
  assert.equal(power({ actie: "laden" }), null);
  const p = points(times, "soc_voor_pct", "soc_na_pct");
  assert.deepEqual(p.at(-1), { x: times[1].endT, y: 35 });
  assert.equal(points(times, "absent")[0].y, null);
});
test("earlier prices require matching quarter and amount; legacy forecast totals do not label a slot", () => {
  const raw = {
    raw_today: [{ start: times[0].start, end: times[0].end, value: 0.2 }],
  };
  assert.equal(priceSource(times[0], raw), "Gepubliceerde prijs");
  assert.equal(
    priceSource(times[0], { raw_today: [{ start: times[0].t / 1000, value: 0.2 }] }),
    "Gepubliceerde prijs",
  );
  assert.equal(
    priceSource({ ...times[0], prijs_ct: 21 }, raw),
    "Prijs uit eerdere planning",
  );
  assert.equal(
    priceSource({ ...times[0], prijs_is_fallback: true }, raw),
    "Eerdere prijsinschatting",
  );
  assert.equal(
    priceSource({ ...times[0], prijs_is_forecast: true }, raw),
    "Eerdere prijsinschatting",
  );
  assert.equal(
    priceSource(times[1], {}, { forecast_prijsslots: 47 }),
    "Prijs uit eerdere planning",
  );
  assert.equal(
    priceSource(
      times[1],
      {},
      { forecast_prijsslots: 47, fallback_prijsslots: 0 },
    ),
    "Prijs uit eerdere planning",
  );
  assert.equal(priceSource(times[0], { raw_today: [{ start: times[0].start, end: times[1].end, value: 0.2 }] }),
    "Prijs uit eerdere planning");
  assert.equal(priceSource(times[0], { raw_tomorrow: raw.raw_today, tomorrow_valid: false }),
    "Prijs uit eerdere planning");
});
test("sale uses its own tariff and zero survives the Home Assistant payload", () => {
  const current = {
    planning_resolutie: "gepubliceerde kwartierprijzen",
    planning_geldig_vanaf: times[0].start,
    strategie_einde: times[0].end,
  };
  const complete = { ...times[0], inkoop_prijs_ct: 22.31, verkoop_prijs_ct: 14.51 };
  assert.equal(slotPrice(complete, "buy", {}, current), 22.31);
  assert.equal(slotPrice(complete, "sell", {}, current), 14.51);
  assert.equal(priceSource(complete, {}, current), "Gepubliceerde prijs");
  assert.equal(slotPrice({ ...complete, verkoop_prijs_ct: 0 }, "sell", {}, current), 0);
  assert.equal(slotPrice({ ...complete, verkoop_prijs_ct: undefined }, "sell", {}, current), 0);
  const onlyTiming = { t: times[0].t, endT: times[0].endT };
  assert.equal(slotPrice(onlyTiming, "buy", {}, current), 0);
  assert.equal(slotPrice(onlyTiming, "buy"), null);
  assert.equal(slotPrice(onlyTiming, "sell", {
    mega_voorwaarden: {}, raw_today: [{ start: onlyTiming.t / 1000, value: .22 }],
  }), 0);
});
test("SoC tooltip compares timestamp even if the economic series has a different index", () => {
  const context = {
    _slots: times,
    _economic: [times[1]],
    _source: () => "",
    _tooltipRows: ZendureStrategyReviewCard.prototype._tooltipRows,
  };
  const tip = ZendureStrategyReviewCard.prototype._tip.call(
    context,
    "soc",
    times[1].t,
  );
  assert.match(tip, /45,0 → 35,0 %/);
  assert.match(tip, /Economische vergelijking/);
  assert.match(
    ZendureStrategyReviewCard.prototype._tip.call(
      context,
      "soc",
      times[1].endT,
    ),
    /Einde planning/,
  );
});
test("both daily and cumulative tooltips show both results plus cost components", () => {
  const context = {
    _days: [
      {
        t: times[0].t,
        netto_eur: 1.34,
        cumulatief_eur: 141.94,
        importkosten_eur: 2.22,
        exportopbrengst_eur: 3.56,
      },
    ],
  };
  for (const kind of ["daily", "total"]) {
    const tip = ZendureStrategyReviewCard.prototype._tip.call(
      context,
      kind,
      times[0].t,
    );
    for (const text of [
      "Kasstroom per dag",
      "Cumulatief",
      "1,34",
      "141,94",
      "Laadkosten",
      "Ontlaadwaarde",
    ])
      assert.ok(tip.includes(text));
  }
});
test("settings reject invalid ranges and steps before any service call", () => {
  const a = { min: 0, max: 3000, step: 25 };
  assert.equal(validateSetting("2150", a), null);
  assert.ok(validateSetting("2151", a));
  assert.ok(validateSetting("4000", a));
  assert.ok(validateSetting("", a));
  assert.ok(validateSetting("NaN", a));
  assert.equal(validateSetting("", { min: 0, max: 255 }, false), null);
});
test("tooltip HTML escapes external labels", () => {
  assert.equal(escapeHTML('<script>"&'), "&lt;script&gt;&quot;&amp;");
});

test("clock ticks use exact full hours and fewer labels on narrow screens", () => {
  const range = {
    min: Date.parse("2026-10-02T22:30:00+02:00"),
    max: Date.parse("2026-10-03T22:30:00+02:00"),
  };
  const desktop = clockTicks(range),
    mobile = clockTicks(range, true);
  assert.ok(desktop.length > mobile.length);
  for (const t of desktop) {
    assert.equal(new Date(t).getUTCMinutes(), 0);
    assert.ok(t > range.min && t < range.max);
  }
});

test("power step curve extends the final real interval to its end", () => {
  const p = points(times, power, power);
  assert.deepEqual(p.at(-1), { x: times[1].endT, y: -600 });
});

test("tooltip stays inside the chart and leaves the inspected x position unobscured", () => {
  for (const width of [400, 650, 700, 1100, 1450]) {
    for (let x = 0; x <= width; x += 5) {
      const tip = tooltipPlacement(x, width);
      assert.ok(tip.left >= 0 && tip.left + tip.width <= width);
      assert.ok(x <= tip.left - 20 || x >= tip.left + tip.width + 20);
    }
  }
});
test("history period changes update existing charts without rendering the page", async () => {
  const calls = [];
  const days = [{ t: Date.now(), netto_eur: 2, cumulatief_eur: 7 }];
  const metric = {}, rows = {}, button = {dataset:{days:"7"}, setAttribute:(...args)=>calls.push(args)};
  const card = {
    isConnected: true, _days: days, _historyDays: "7",
    _closeTouch: ZendureStrategyReviewCard.prototype._closeTouch,
    shadowRoot: {
      querySelectorAll: () => [button],
      querySelector: selector => selector.includes("history-total") ? metric : rows,
    },
    _charts: new Map(["daily", "total", "price"].map(kind => [kind, {
      updateOptions: async (...args) => calls.push([kind, ...args]),
      destroy: () => assert.fail("Charts must remain mounted"),
    }])),
  };
  await ZendureStrategyReviewCard.prototype._updateHistory.call(card);
  assert.match(metric.textContent, /2,00/);
  assert.match(rows.innerHTML, /7,00/);
  assert.deepEqual(calls.map(c => c[0]), ["aria-pressed", "daily", "total"]);
  assert.equal(calls[1][1].xaxis.max, calls[2][1].xaxis.max);
  assert.deepEqual(calls[1].slice(2), [false,false,false]);
});
test("history windows include whole calendar days and exclude future ledger entries", () => {
  const now = Date.parse("2026-10-26T12:00:00+01:00");
  const { range } = historyWindow([], "7", now);
  const days = [range.min - 1, range.min, range.max - 1, range.max].map(t => ({t, netto_eur:1}));
  assert.deepEqual(historyWindow(days, "7", now).shown.map(d => d.t), [range.min, range.max-1]);
  assert.equal(new Date(range.min).toISOString(), "2026-10-19T22:00:00.000Z");
  assert.equal(new Date(range.max).toISOString(), "2026-10-26T23:00:00.000Z");
  const summerDay = historyWindow([], "1", Date.parse("2026-03-29T12:00:00+02:00")).range;
  assert.equal(summerDay.max - summerDay.min, 23 * HOUR);
  const winterDay = historyWindow([], "1", Date.parse("2026-10-25T12:00:00+01:00")).range;
  assert.equal(winterDay.max - winterDay.min, 25 * HOUR);
});
test("sensor refresh preserves scroll offset and restores temporary layout styles", async () => {
  const parent = { scrollHeight:3000, clientHeight:800, scrollTop:1900,
    style:{overflowAnchor:"auto"}, getRootNode:()=>({}) };
  const card = {
    scrollHeight:2500, clientHeight:2500, style:{minHeight:""}, parentElement:parent,
    getBoundingClientRect:()=>({height:2500}),
    async _renderContents() {
      assert.equal(parent.style.overflowAnchor,"none");
      assert.equal(this.style.minHeight,"2500px");
      parent.scrollTop=700;
    },
  };
  await ZendureStrategyReviewCard.prototype._render.call(card);
  assert.equal(parent.scrollTop,1900);
  assert.equal(parent.style.overflowAnchor,"auto");
  assert.equal(card.style.minHeight,"");
  card._renderContents=async()=>{throw new Error("render failure")};
  await assert.rejects(ZendureStrategyReviewCard.prototype._render.call(card),/render failure/);
  assert.equal(parent.style.overflowAnchor,"auto");
  assert.equal(card.style.minHeight,"");
});

test("touch taps accept a stationary pointer and reject scrolling, cancellation and other fingers", () => {
  const start = {id:1, x:100, y:300};
  assert.equal(isChartTap(start, {pointerId:1, clientX:104, clientY:302}),true);
  assert.equal(isChartTap(start, {pointerId:1, clientX:100, clientY:330}),false);
  assert.equal(isChartTap(start, {pointerId:2, clientX:100, clientY:300}),false);
  assert.equal(isChartTap(null, {pointerId:1, clientX:100, clientY:300}),false);
});

test("every planning window includes eight real hours back while retaining the future horizon", () => {
  const now = Date.parse("2026-10-25T03:00:00+01:00");
  const slots = normaliseSlots([slot(new Date(now).toISOString(), new Date(now + 72 * HOUR).toISOString())]);
  for (const hours of ["24", "48", "all"]) {
    const range = windowFor(slots, hours, now);
    assert.equal(now - range.min, 8 * HOUR);
    assert.equal(range.max - now, (hours === "all" ? 72 : Number(hours)) * HOUR);
  }
});

test("action blocks merge equal adjacent actions across power changes but preserve gaps and action changes", async () => {
  const {actionBlocks, valueRange, blockTotal} = await import("../www/zendure-strategy-review-card.mjs");
  const start = times[0].t;
  const slots = [
    {t:start,endT:start+HOUR,actie:"laden",vermogen_w:600,winst_eur:1},
    {t:start+HOUR,endT:start+2*HOUR,actie:"laden",vermogen_w:1200,winst_eur:2},
    {t:start+2*HOUR,endT:start+3*HOUR,actie:"rust"},
    {t:start+4*HOUR,endT:start+5*HOUR,actie:"rust"},
  ];
  const blocks=actionBlocks(slots,{min:start,max:start+5*HOUR});
  assert.deepEqual(blocks.map(b=>b.slots.length),[2,1,1]);
  assert.equal(blocks[0].endT,start+2*HOUR);
  assert.equal(valueRange(blocks[0].slots,power,0,"W"),"600–1.200 W");
  assert.equal(blockTotal(blocks[0].slots,"winst_eur"),3);
  assert.equal(blockTotal(blocks[1].slots,"winst_eur"),null);
  assert.equal(actionBlocks(slots,{min:start+3*HOUR,max:start+4*HOUR}).length,0);
});

test("historical and current slots combine without overwriting current planning or fabricating missing history", async () => {
  const {timelineSlots} = await import("../www/zendure-strategy-review-card.mjs");
  const now=times[1].t;
  const iso = t => new Date(t).toISOString();
  const old=slot(new Date(now-9*HOUR).toISOString(),new Date(now-8*HOUR).toISOString());
  const scanned = slot(iso(now - 60000), iso(now + 60000), { vermogen_w: 5 });
  const current = slot(iso(now), iso(now + HOUR/4), { vermogen_w: 600 });
  const future = slot(iso(now + HOUR/4), iso(now + HOUR/2), { vermogen_w: 1200 });
  const publishedPlan = {
    planning_resolutie: "gepubliceerde kwartierprijzen",
    planning_geldig_vanaf: current.start,
    strategie_einde: current.end,
    slots_grafiek: [old, times[0], scanned, future],
    slots: [current, future],
  };
  const list=timelineSlots(publishedPlan,now);
  assert.equal(list.length,2);
  assert.equal(list[1].vermogen_w,600);
  assert.equal(list[0].t,times[0].t);
  assert.equal(windowFor(list, "all", now).max, Date.parse(current.end));
  assert.deepEqual(timelineSlots({...publishedPlan, slots: []}, now).map(s => s.t), [times[0].t]);
  assert.deepEqual(timelineSlots({...publishedPlan, planning_resolutie: "uurprijzen met fallback"}, now).map(s => s.t), [times[0].t]);
  assert.deepEqual(timelineSlots({},now),[]);
});

test("time cursor clamps at both planning edges and keeps gaps distinct from the end", () => {
  const range = {min:times[0].t-HOUR,max:times.at(-1).endT};
  assert.equal(scrubTime("power",range.min-HOUR,range),range.min);
  assert.equal(scrubTime("power",range.max+HOUR,range),range.max-1);
  const card={_slots:times};
  const gap=ZendureStrategyReviewCard.prototype._tip.call(card,"power",range.min);
  assert.match(gap,/Geen planningsgegevens/);
  assert.doesNotMatch(gap,/Einde planning/);
});

test("daily and cumulative cursors select the nearest available day inside the current period", () => {
  const days=[{t:0},{t:10},{t:20},{t:30}];
  for(const kind of ["daily","total"]) {
    assert.equal(scrubTime(kind,17,{min:10,max:30},days),20);
    assert.equal(scrubTime(kind,0,{min:10,max:30},days),10);
    assert.equal(scrubTime(kind,40,{min:10,max:30},days),20);
    assert.equal(scrubTime(kind,17,{min:10,max:30},[]),null);
  }
});

test("keyboard cursor navigation visits real intervals and excludes the terminal SoC point", () => {
  const range={min:100,max:500}, timestamps=[100,115,200,400,500];
  assert.equal(scrubKeyTime("ArrowRight",120,range,timestamps),200);
  assert.equal(scrubKeyTime("ArrowLeft",200,range,timestamps),115);
  assert.equal(scrubKeyTime("Home",200,range,timestamps),100);
  assert.equal(scrubKeyTime("End",200,range,timestamps),400);
  assert.equal(scrubKeyTime("ArrowRight",400,range,timestamps),400);
  assert.equal(scrubKeyTime("Tab",200,range,timestamps),null);
});

test("popover keeps the selected time column clear or moves outside the plot", () => {
  for (const width of [320,390,1024]) for (const top of [80,300,550]) {
    const grid = {left:45,top,bottom:top+170};
    for (const x of [60,width/2,width-30]) {
      const p = touchPopoverPlacement(grid,{width,height:844},100,220,x);
      const bottom = p.top + Math.min(100,p.maxHeight);
      assert.ok(p.left>=12 && p.left+p.width<=width-12);
      assert.ok(p.top>=64 && bottom<=832);
      assert.ok(p.maxHeight>=100);
      assert.ok(p.left+p.width<=x-36 || p.left>=x+36 || bottom<=grid.top-16 || p.top>=grid.bottom+44);
    }
  }
  const grid={left:45,top:300,bottom:500};
  assert.equal(touchPopoverPlacement(grid,{width:390,height:844},80,200,60).left,178);
  assert.equal(touchPopoverPlacement(grid,{width:390,height:844},80,200,350).left,12);
});

test("sensor refresh waits while the cursor is open and resumes once the reader closes it", async () => {
  const card={isConnected:true,_hass:{},_config:{},_touchHost:{classList:{remove(){}},setAttribute(){}},
    _queue:ZendureStrategyReviewCard.prototype._queue,
    _render:async()=>{card.renders=(card.renders||0)+1;}};
  card._queue();card._queue();
  assert.equal(card.renders,undefined);
  assert.equal(card._renderAfterTouch,true);
  ZendureStrategyReviewCard.prototype._closeTouch.call(card);
  await card._work;
  assert.equal(card.renders,1);
  assert.equal(card._touchHost,null);
});

test("90-dagenweergave vermeldt het aantal dagen met metingen binnen de gekozen periode", () => {
  const localDay = date => Date.parse(date + "T00:00:00+01:00");
  const now = localDay("2026-12-01") + 12 * 3600000;
  const rows = ["2026-11-01", "2026-11-30", "2026-12-01"]
    .map(date => ({t: localDay(date), netto_eur: 1}));
  assert.match(historyWindow(rows, "90", now).coverage, /3 van 90 kalenderdagen.*3 sep.*1 dec/);
  assert.match(historyWindow(rows, "7", now).coverage, /2 van 7 kalenderdagen/);
});
