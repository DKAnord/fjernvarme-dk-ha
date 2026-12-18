// Node harness: Tier 0/1/2/3 frontend upgrades (rollover, modal shell, dark mode,
// caching, timer cleanup, WS contract, XSS escaping, i18n, benchmark, motivation,
// compact layout, more-info, and KmdEasyEnergyCardEditor).
"use strict";

const assert = require("assert");
const { loadCardEnv, MANIFEST_VERSION } = require("./harness");

const env = loadCardEnv({ fakeIntervals: true, fakeTimeouts: true });
const { Card, CardEditor, ForbrugCard, intervals, timeouts } = env;

const ALL_KMD = [
  "benchmark", "billing", "cooling", "cost", "daily", "forecast",
  "forward_temp", "hourly", "mitid", "monthly", "reminder", "settlement",
  "temperatures", "volume",
];

function mkOverviewHass(attrs = {}, extra = {}) {
  const states = Object.assign({
    "sensor.kredslob_overview": {
      entity_id: "sensor.kredslob_overview",
      state: "1234",
      attributes: Object.assign({
        utility_id: "kredslob",
        utility: "Kredsløb",
        entry_id: "e1",
        portal_url: "https://minvarme.kredslob.dk/",
        initial_setup_complete: true,
        capabilities: ALL_KMD,
        annual: { "2026": 1234, "2025": 11500 },
        monthly: { "2026": { Jan: 600, Feb: 634 }, "2025": { Jan: 550, Feb: 580 } },
        daily: { days: { "1": 20, "2": 22 }, month: "Februar 2026", total: 42, gennemsnit: 21, latest_complete: true, latest_date: "2026-02-02" },
        hourly: { kwh: Array.from({ length: 24 }, (_, i) => (i === 7 ? 3.2 : 0.8)), ret_temp: Array(24).fill(31.5), period: "2026 MTD", days_averaged: 10 },
        return_temp: { annual: { "2026": 29.4 }, monthly_2026: { Jan: 29.1, Feb: 29.7 }, forward_monthly_2026: { Jan: 65, Feb: 64 } },
        cooling: { annual: { "2026": 35.1 }, monthly_2026: { Jan: 35.9, Feb: 34.3 }, latest: 35.1 },
        billing: { total_2026_kr: 8500, saldo_kr: -120 },
        forecast: { expected_kwh: 12000, budget_kwh: 13000 },
        cost_estimate: { latest_day_kwh: 22, latest_day_dkk: 18, current_month_kwh: 634, current_month_dkk: 450, ytd_dkk: 900, forecast_annual_dkk: 8400, effective_price_dkk_per_kwh: 0.705 },
        insights: { kwh_per_hdd: { "2025": 3.9, "2026": 3.7 }, temp_r2_pct: 89, temp_r2_reliable: true, baseload_kwh_mo: 180 },
      }, attrs),
    },
  }, extra.states || {});
  return Object.assign({
    states,
    services: { notify: {} },
    language: "da",
    themes: { darkMode: false },
    user: { id: "u1", is_admin: true },
    connection: { subscribeMessage: () => Promise.resolve(() => {}) },
    callService: async () => {},
  }, extra, { states });
}

async function run() {
  // -------------------------------------------------------------------------
  // 1) KmdEasyEnergyCardEditor emits clean config-changed patches
  // -------------------------------------------------------------------------
  const editor = new CardEditor();
  editor.setConfig({ language: "da", show_sync_bar: true, bonus_temp: 30 });
  editor.hass = mkOverviewHass();
  assert.ok(editor.shadowRoot.innerHTML.includes('id="layout"'), "editor includes layout selector");
  editor.shadowRoot.getElementById("language").listeners.change({ target: { value: "en" } });
  editor.shadowRoot.getElementById("layout").listeners.change({ target: { value: "compact" } });
  editor.shadowRoot.getElementById("bonus_temp").listeners.change({ target: { value: "" } });
  editor.shadowRoot.getElementById("penalty_temp").listeners.change({ target: { value: "38.5" } });
  editor.shadowRoot.getElementById("show_sync_bar").listeners.change({ target: { checked: false } });
  editor.shadowRoot.getElementById("hide_manual_hints").listeners.change({ target: { checked: true } });
  assert.strictEqual(editor._events.length, 6, "editor emitted 6 config-changed events");
  const edCfg = editor._events[5].detail.config;
  assert.strictEqual(edCfg.language, "en");
  assert.strictEqual(edCfg.layout, "compact");
  assert.ok(!("bonus_temp" in edCfg), "empty bonus_temp removed");
  assert.strictEqual(edCfg.penalty_temp, 38.5);
  assert.strictEqual(edCfg.show_sync_bar, false);
  assert.strictEqual(edCfg.hide_manual_hints, true);

  // -------------------------------------------------------------------------
  // 2) Tier 0: Jan 1, 2027 rollover — never mislabel 2026 figures as 2027
  // -------------------------------------------------------------------------
  const RealDate = global.Date;
  const FIXED_2027_MS = RealDate.UTC(2027, 0, 1, 10, 0, 0);
  class FakeDate2027 extends RealDate {
    constructor(...args) {
      super(...(args.length ? args : [FIXED_2027_MS]));
    }
    static now() { return FIXED_2027_MS; }
  }
  global.Date = FakeDate2027;
  try {
    // 2a) KmdEasyEnergyCard: only 2026 data present on Jan 1, 2027
    const c27 = new Card();
    c27.setConfig({});
    c27.hass = mkOverviewHass({
      annual: { "2026": 12450, "2025": 11900 },
      monthly: { "2026": { Jan: 2100, Dec: 1950 }, "2025": { Jan: 2000 } },
      return_temp: { annual: { "2026": 31.4 }, monthly_2026: { Jan: 31.4, Dec: 31.0 } },
      cooling: { annual: { "2026": 34.2 }, monthly_2026: { Jan: 34.2 } },
      billing: { total_2026_kr: 8500, saldo_kr: -50 },
    });
    const html27 = c27.shadowRoot.innerHTML;
    assert.ok(html27.includes("Forbrug 2026 (ÅTD)"), "YTD KPI displays actual 2026 year on Jan 1 2027");
    assert.ok(!html27.includes("Forbrug 2027"), "2026 consumption not mislabelled as 2027");
    assert.ok(html27.includes("Returtemperatur 2026"), "return temp KPI & chart display 2026");
    assert.ok(html27.includes("Regninger 2026"), "billing KPI displays 2026");
    assert.ok(html27.includes("Månedligt forbrug: 2026 vs. 2025"), "monthly chart compares 2026 vs 2025");

    // 2b) Mixed rollover: 2027 annual exists, billing still only has 2026
    const cMix = new Card();
    cMix.setConfig({});
    cMix.hass = mkOverviewHass({
      annual: { "2027": 85, "2026": 12450 },
      monthly: { "2027": { Jan: 85 }, "2026": { Jan: 2100 } },
      billing: { total_2026_kr: 8500 },
    });
    const htmlMix = cMix.shadowRoot.innerHTML;
    assert.ok(htmlMix.includes("Forbrug 2027 (ÅTD)"), "2027 YTD shown once 2027 data arrives");
    assert.ok(htmlMix.includes("Regninger 2026"), "2026 billing total still labelled 2026");
    assert.ok(!htmlMix.includes("Regninger 2027"), "2026 billing total not mislabelled as 2027");

    // 2c) DanskForbrugCard on Jan 1, 2027 with state="unknown" & 2026 cached data
    const df27 = new ForbrugCard();
    df27.setConfig({ entity: "sensor.kredslob_overview" });
    df27.hass = mkOverviewHass(
      {
        annual: { "2026": 12450 },
        return_temp: { annual: { "2026": 31.4 }, monthly_2026: { Jan: 31.4 } },
        billing: { total_2026_kr: 8500 },
        insights: { kwh_per_hdd: { "2026": 3.7 } },
      },
      {
        callWS: async () => ({}),
        states: {
          "sensor.kredslob_overview": {
            entity_id: "sensor.kredslob_overview",
            state: "unknown",
            attributes: {
              utility: "Kredsløb",
              utility_id: "kredslob",
              capabilities: ["cost", "daily", "monthly", "temperatures", "billing"],
              annual: { "2026": 12450 },
              daily: { days: { "30": 40, "31": 42 }, gennemsnit: 41 },
              return_temp: { annual: { "2026": 31.4 }, monthly_2026: { Jan: 31.4 } },
              billing: { total_2026_kr: 8500 },
              insights: { kwh_per_hdd: { "2026": 3.7 } },
              cost_estimate: { ytd_dkk: 8700, effective_price_dkk_per_kwh: 0.7 },
            },
          },
        },
      }
    );
    const dfHtml27 = df27.shadowRoot.innerHTML;
    assert.ok(dfHtml27.includes("2026 ÅTD"), "DanskForbrugCard shows actual 2026 YTD label on Jan 1 2027");
    assert.ok(!dfHtml27.includes("2027 ÅTD"), "DanskForbrugCard does not mislabel 2026 YTD as 2027");
    assert.ok(dfHtml27.includes("2026 variabelt / regninger:"), "DanskForbrugCard shows 2026 billing label");
  } finally {
    global.Date = RealDate;
  }

  // -------------------------------------------------------------------------
  // 3) HA Dark/Light Theme (:host([dark])), CSS vars & WCAG AA contrast
  // -------------------------------------------------------------------------
  const cTheme = new Card();
  cTheme.setConfig({});
  cTheme.hass = mkOverviewHass({}, { themes: { darkMode: false } });
  assert.strictEqual(cTheme.hasAttribute("dark"), false, "light mode removes dark attribute");
  const lightHtml = cTheme.shadowRoot.innerHTML;
  assert.ok(lightHtml.includes(":host([dark])"), "card uses :host([dark]) selector");
  assert.ok(!lightHtml.includes("prefers-color-scheme: dark"), "no OS prefers-color-scheme media query");
  assert.ok(lightHtml.includes("--ha-card-background"), "respects --ha-card-background");
  assert.ok(lightHtml.includes("--ha-card-border-radius"), "respects --ha-card-border-radius");
  const sigBeforeDark = cTheme._lastSig;
  cTheme.hass = mkOverviewHass({}, { themes: { darkMode: true } });
  assert.strictEqual(cTheme.hasAttribute("dark"), true, "dark mode sets dark host attribute");
  assert.notStrictEqual(cTheme._lastSig, sigBeforeDark, "darkMode change invalidates memoization sig");

  const dfTheme = new ForbrugCard();
  dfTheme.setConfig({});
  dfTheme.hass = mkOverviewHass({}, { themes: { darkMode: true }, callWS: async () => ({}) });
  assert.strictEqual(dfTheme.hasAttribute("dark"), true, "DanskForbrugCard sets dark host attribute");
  const dfStyleHtml = dfTheme.shadowRoot.innerHTML;
  assert.ok(dfStyleHtml.includes(":host([dark])"), "DanskForbrugCard uses :host([dark])");
  assert.ok(!dfStyleHtml.includes("prefers-color-scheme: dark"), "DanskForbrugCard drops prefers-color-scheme");
  assert.ok(dfStyleHtml.includes("@container (max-width: 1080px)"), "DanskForbrugCard uses @container for .cols");
  assert.ok(dfStyleHtml.includes("@container (max-width: 680px)"), "DanskForbrugCard uses @container for .mkpis");
  assert.ok(!dfStyleHtml.includes("@media (max-width"), "DanskForbrugCard drops viewport @media width queries");

  // -------------------------------------------------------------------------
  // 4) DanskForbrugCard persistent #dfMain / #dfModalRoot prevents modal teardown
  // -------------------------------------------------------------------------
  let modalSubCb = null;
  const dfModal = new ForbrugCard();
  dfModal.setConfig({ entity: "sensor.kredslob_overview", el_entity: "sensor.grid_el" });
  const makeDfHass = (elState) => ({
    language: "da",
    themes: { darkMode: false },
    user: { id: "u1", is_admin: true },
    services: { notify: {} },
    connection: {
      subscribeMessage: (cb) => { modalSubCb = cb; return Promise.resolve(() => {}); },
    },
    callWS: async () => ({}),
    callService: async () => {},
    states: {
      "sensor.kredslob_overview": {
        entity_id: "sensor.kredslob_overview",
        state: "1234",
        attributes: {
          utility: "Kredsløb",
          utility_id: "kredslob",
          entry_id: "e1",
          portal_url: "https://minvarme.kredslob.dk/",
          initial_setup_complete: true,
          capabilities: ALL_KMD,
          annual: { "2026": 1234 },
          daily: { days: { "1": 20, "2": 21 }, gennemsnit: 20.5 },
          cost_estimate: { ytd_dkk: 900, current_month_kwh: 400, current_month_dkk: 280 },
        },
      },
      "sensor.grid_el": {
        entity_id: "sensor.grid_el",
        state: String(elState),
        attributes: { unit_of_measurement: "kWh" },
      },
    },
  });
  dfModal.hass = makeDfHass(100);
  const heatBtn = dfModal.shadowRoot.querySelectorAll("[data-detail]").find((n) => n.dataset.detail === "heat");
  assert.ok(heatBtn, "heat detail trigger exists");
  heatBtn.listeners.click();
  assert.strictEqual(dfModal._activeDetail, "heat");
  const embedded = dfModal._embeddedHeatCard;
  assert.ok(embedded, "embedded KmdEasyEnergyCard created");

  // Start a live MitID QR session inside the embedded card
  const qr1 = '<svg viewBox="0 0 2 2"><rect width="1" height="1"/></svg>';
  const qr2 = '<svg viewBox="0 0 2 2"><rect x="1" width="1" height="1"/></svg>';
  assert.ok(typeof modalSubCb === "function", "embedded card subscribed to MitID WS");
  modalSubCb({ entry_id: "e1", sync_state: "qr_ready", otp_code: null, qr_frames: [qr1, qr2] });
  assert.ok(embedded.shadowRoot.innerHTML.includes('id="mitidQrImg"'), "live QR active inside modal");
  const intervalsBeforeTick = intervals.length;
  assert.ok(intervalsBeforeTick >= 1, "QR animation interval running");

  const modalRoot = dfModal.shadowRoot.getElementById("dfModalRoot");
  const mainEl = dfModal.shadowRoot.getElementById("dfMain");
  const modalSetsBefore = modalRoot.innerHTMLSetCount;
  const mainSetsBefore = mainEl.innerHTMLSetCount;

  // Tick grid electricity sensor 3 times while heat modal + MitID QR are open!
  dfModal.hass = makeDfHass(101);
  dfModal.hass = makeDfHass(102);
  dfModal.hass = makeDfHass(103);

  assert.strictEqual(mainEl.innerHTMLSetCount, mainSetsBefore + 3, "#dfMain patched on grid entity ticks");
  assert.strictEqual(modalRoot.innerHTMLSetCount, modalSetsBefore, "#dfModalRoot NOT rewritten during grid entity ticks");
  assert.strictEqual(dfModal._embeddedHeatCard, embedded, "embedded heat card instance preserved");
  assert.ok(embedded.shadowRoot.innerHTML.includes('id="mitidQrImg"'), "live MitID QR survived grid ticks");
  assert.strictEqual(intervals.length, intervalsBeforeTick, "QR animation timer survived grid ticks");

  // Clean up embedded card timer
  embedded.disconnectedCallback();
  dfModal.disconnectedCallback();

  // -------------------------------------------------------------------------
  // 5) _resolvedEntityId O(1) caching + self-healing when entity disappears
  // -------------------------------------------------------------------------
  const cCache = new Card();
  cCache.setConfig({});
  const origValues = Object.values;
  let scanCount = 0;
  Object.values = (obj) => {
    if (obj && obj["sensor.kredslob_overview"]) scanCount += 1;
    return origValues(obj);
  };
  try {
    cCache.hass = mkOverviewHass();
    assert.strictEqual(cCache._resolvedEntityId, "sensor.kredslob_overview", "cached resolved entity id");
    const afterFirst = scanCount;
    cCache.hass = mkOverviewHass({ updated: "2026-02-03T10:00:00Z" });
    cCache.hass = mkOverviewHass({ updated: "2026-02-03T11:00:00Z" });
    assert.strictEqual(scanCount, afterFirst, "subsequent hass ticks use O(1) _resolvedEntityId without re-scanning states");
    // If cached entity disappears, it re-scans cleanly
    cCache.hass = {
      states: {
        "sensor.ny_overview": {
          entity_id: "sensor.ny_overview",
          state: "500",
          attributes: { utility_id: "kredslob", entry_id: "e2", initial_setup_complete: true, annual: { "2026": 500 } },
        },
      },
      services: { notify: {} },
      language: "da",
      themes: { darkMode: false },
      user: { id: "u1", is_admin: true },
      connection: { subscribeMessage: () => Promise.resolve(() => {}) },
      callService: async () => {},
    };
    assert.strictEqual(cCache._resolvedEntityId, "sensor.ny_overview", "self-heals when cached entity disappears");
  } finally {
    Object.values = origValues;
  }

  // -------------------------------------------------------------------------
  // 6) Pending setTimeout cleanup in disconnectedCallback()
  // -------------------------------------------------------------------------
  timeouts.length = 0;
  const cTimer = new Card();
  cTimer.setConfig({});
  cTimer.hass = mkOverviewHass({ utility_id: "egedal-fjernvarme", utility_status: "pending_test" });
  cTimer.shadowRoot.getElementById("fbCopyBtn").listeners.click();
  await Promise.resolve();
  assert.strictEqual(timeouts.length, 1, "tracked 3s feedback copy timeout");
  cTimer.disconnectedCallback();
  assert.strictEqual(timeouts.length, 0, "disconnectedCallback cleared pending setTimeout");

  // -------------------------------------------------------------------------
  // 7) WebSocket contract: configure_utility & update_token + fallback
  // -------------------------------------------------------------------------
  const wsCalls = [];
  const svcCalls = [];
  const cWs = new Card();
  cWs.setConfig({});
  cWs.hass = mkOverviewHass(
    { initial_setup_complete: false, backend: "kmd", annual: {}, monthly: {}, daily: {} },
    {
      callWS: async (msg) => { wsCalls.push(msg); return { ok: true }; },
      callService: async (d, s, data) => { svcCalls.push([d, s, data]); },
    }
  );
  cWs.shadowRoot.getElementById("manualTokenInput").value = "tok-secret-123";
  await cWs.shadowRoot.getElementById("saveTokenBtn").listeners.click();
  assert.strictEqual(wsCalls.length, 2, "used callWS for configure_utility + update_token");
  assert.strictEqual(wsCalls[0].type, "kmd_easy_energy/configure_utility");
  assert.strictEqual(wsCalls[0].entry_id, "e1");
  assert.strictEqual(wsCalls[1].type, "kmd_easy_energy/update_token");
  assert.strictEqual(wsCalls[1].entry_id, "e1");
  assert.strictEqual(wsCalls[1].access_token, "tok-secret-123");
  assert.strictEqual(svcCalls.length, 0, "did not callService when callWS succeeded");

  // Fallback when WS command not found on older backend
  const cFallback = new Card();
  cFallback.setConfig({});
  cFallback.hass = mkOverviewHass(
    { initial_setup_complete: false, backend: "eforsyning", capabilities: ["daily", "monthly", "cost"] },
    {
      callWS: async () => { const e = new Error("unknown"); e.code = "unknown_command"; throw e; },
      callService: async (d, s, data) => { svcCalls.push([d, s, data]); },
    }
  );
  cFallback.shadowRoot.getElementById("saveTariffBtn").listeners.click();
  await Promise.resolve();
  await Promise.resolve();
  assert.strictEqual(svcCalls.length, 1, "fell back to callService on unknown_command");
  assert.strictEqual(svcCalls[0][1], "configure_utility");

  // -------------------------------------------------------------------------
  // 8) XSS escaping for k, ld.date, and dailyCorr.days
  // -------------------------------------------------------------------------
  const cXss = new Card();
  cXss.setConfig({});
  const pts10 = Array.from({ length: 10 }, (_, i) => [`2026-01-${String(i + 1).padStart(2, "0")}`, i, 50 - i * 2]);
  cXss.hass = mkOverviewHass({
    return_temp: {
      annual: { "2026": 31 },
      daily_forward: { "<script>x</script>": 65, "2": 66 },
      daily_return: { "<script>x</script>": 31, "2": 32 },
    },
    insights: {
      temp_r2_pct: 84,
      daily_temp_corr: {
        days: "<svg onload=alert(1)>",
        reliable: true,
        slope_kwh_per_c: 2.5,
        r2_pct: 84,
        points: pts10,
        fit_line: [[0, 50], [10, 25]],
        latest_day: { date: "<img src=x onerror=1>", temp_c: 3.1, kwh: 42, expected_kwh: 40, diff_pct: 5 },
      },
    },
  });
  const xssHtml = cXss.shadowRoot.innerHTML;
  assert.ok(!xssHtml.includes("<script>x</script>"), "SVG k label escaped");
  assert.ok(!xssHtml.includes("<img src=x onerror=1>"), "ld.date escaped");
  assert.ok(!xssHtml.includes("<svg onload=alert(1)>"), "dailyCorr.days escaped");
  assert.ok(xssHtml.includes("&lt;img src=x onerror=1&gt;"), "escaped ld.date rendered safely");
  assert.ok(xssHtml.includes("&lt;svg onload=alert(1)&gt;"), "escaped dailyCorr.days rendered safely");

  // -------------------------------------------------------------------------
  // 9) Full language: "en" localization
  // -------------------------------------------------------------------------
  const cEn = new Card();
  cEn.setConfig({ language: "en" });
  cEn.hass = mkOverviewHass({
    last_sync: "2026-02-02T09:30:00Z",
    benchmark: { year: 2025, unit: "kWh/m²", normtal_kwh_per_m2: 110, realiseret_kwh_per_m2: 99, area_m2: 140 },
  });
  const enHtml = cEn.shadowRoot.innerHTML;
  assert.ok(enHtml.includes("Sync district heating"), "English banner title");
  assert.ok(enHtml.includes("Tap to sync"), "English banner subtitle");
  assert.ok(enHtml.includes("Consumption 2026 (YTD)"), "English YTD KPI");
  assert.ok(enHtml.includes("Monthly consumption: 2026 vs. 2025"), "English monthly chart heading");
  assert.ok(enHtml.includes("Hourly profile"), "English hourly chart heading");
  assert.ok(enHtml.includes("Daily consumption: Month-to-date (MTD) vs. Year-to-date (YTD)"), "English MTD/YTD heading");
  assert.ok(enHtml.includes("Insights &amp; Trends"), "English insights heading");
  assert.ok(enHtml.includes("Daily rhythm"), "English hourly insight");
  assert.ok(enHtml.includes("Return temperature &amp; Cooling"), "English return temp insight");
  assert.ok(enHtml.includes("Efficiency per degree-day"), "English HDD insight");
  assert.ok(enHtml.includes("Property benchmark (2025)"), "English benchmark tile");

  // -------------------------------------------------------------------------
  // 10) Benchmark (normtal), Motivation DKK/margin, Compact layout, getGridOptions, More-Info
  // -------------------------------------------------------------------------
  const cBm = new Card();
  cBm.setConfig({ language: "da" });
  cBm.hass = mkOverviewHass({
    benchmark: { year: 2025, unit: "kWh/m²", normtal_kwh_per_m2: 110, realiseret_kwh_per_m2: 99, area_m2: 140 },
    cost_estimate: {
      ytd_dkk: 900,
      effective_price_dkk_per_kwh: 0.705,
      est_annual_bonus_penalty_kr: -420,
      margin_to_threshold_c: 2.4,
    },
  }, {
    states: {
      "sensor.kredslob_return_temp": { entity_id: "sensor.kredslob_return_temp", state: "29.4", attributes: {} },
    },
  });
  const bmHtml = cBm.shadowRoot.innerHTML;
  assert.ok(bmHtml.includes('data-section="ins-benchmark"'), "benchmark insight tile shown when capability present");
  assert.ok(bmHtml.includes("Normtal / Sammenligning (2025)"), "Danish benchmark heading");
  assert.ok(bmHtml.includes("110,0 kWh/m²") && bmHtml.includes("99,0 kWh/m²") && bmHtml.includes("-10%"), "benchmark figures & diff shown");
  assert.ok(bmHtml.includes('data-kpi="motivation-estimate"'), "motivation DKK KPI tile rendered");
  assert.ok(bmHtml.includes("-420 kr."), "negative est_annual_bonus_penalty_kr shown as bonus");
  assert.ok(bmHtml.includes("+2,4 °C margin"), "positive margin_to_threshold_c shown");

  // Benchmark hidden when capability missing
  const cNoBm = new Card();
  cNoBm.setConfig({});
  cNoBm.hass = mkOverviewHass({
    capabilities: ["daily", "monthly", "cost"],
    benchmark: { year: 2025, unit: "kWh/m²", normtal_kwh_per_m2: 110 },
  });
  assert.ok(!cNoBm.shadowRoot.innerHTML.includes('data-section="ins-benchmark"'), "benchmark tile gated by capability");

  // Click KPI tile -> dispatches hass-more-info
  const moreNodes = cBm.shadowRoot.querySelectorAll("[data-more-info]");
  assert.ok(moreNodes.length >= 2, "KPI tiles expose data-more-info");
  const rtNode = moreNodes.find((n) => n.dataset.moreInfo === "sensor.kredslob_return_temp");
  assert.ok(rtNode, "return-temp KPI resolves sibling sensor.kredslob_return_temp");
  rtNode.listeners.click();
  assert.strictEqual(cBm._events.length, 1, "dispatched hass-more-info event");
  assert.strictEqual(cBm._events[0].type, "hass-more-info");
  assert.strictEqual(cBm._events[0].detail.entityId, "sensor.kredslob_return_temp");

  // Compact layout + getGridOptions on both cards
  const cCompact = new Card();
  cCompact.setConfig({ layout: "compact" });
  cCompact.hass = mkOverviewHass();
  assert.ok(cCompact.shadowRoot.innerHTML.includes('data-section="compact-charts"'), "compact layout wraps charts in collapsible details");
  assert.ok(cCompact.shadowRoot.innerHTML.includes('data-section="compact-insights"'), "compact layout wraps insights in collapsible details");
  assert.strictEqual(cCompact.getGridOptions().min_columns, 4, "compact getGridOptions min_columns=4");
  assert.strictEqual(cBm.getGridOptions().columns, "full", "KmdEasyEnergyCard getGridOptions present");
  assert.strictEqual(dfTheme.getGridOptions().columns, "full", "DanskForbrugCard getGridOptions present");
  assert.strictEqual(cBm._attrs["data-kmd-card-version"], MANIFEST_VERSION, "card version matches manifest dynamically");

  env.restoreTimers();
  console.log("card_upgrades.test.js: OK");
}

run().catch((err) => {
  env.restoreTimers();
  console.error(err);
  process.exit(1);
});
