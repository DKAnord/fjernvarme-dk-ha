// Node regression tests for Harness² QA fixes (kmd-easy-energy-card & dansk-forbrug-card).
"use strict";
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const { CARD_PATH, loadCardEnv } = require("./harness");

async function run() {
  // 1) Independent customElements.define guards + deduplicated window.customCards.push
  const src = fs.readFileSync(CARD_PATH, "utf8");
  for (const predefTag of [
    "kmd-easy-energy-card",
    "kmd-easy-energy-card-editor",
    "dansk-forbrug-card",
    "dansk-forbrug-card-editor",
  ]) {
    const registry = { [predefTag]: class Preexisting {} };
    const ctx = {
      console: { info() {}, warn() {}, error() {} },
      HTMLElement: class {},
      CustomEvent: class {},
      customElements: {
        get: (n) => registry[n],
        define: (n, c) => {
          if (registry[n]) throw new Error(`NotSupportedError: ${n} already defined`);
          registry[n] = c;
        },
      },
      window: null,
      document: { createElement: () => ({}) },
      setInterval: () => 0,
      clearInterval: () => {},
      setTimeout: () => 0,
      clearTimeout: () => {},
      Intl,
      Date,
      Math,
      Number,
      String,
      Object,
      Array,
      Set,
      Map,
      RegExp,
      JSON,
      Promise,
      URL,
      encodeURIComponent,
      parseInt,
      parseFloat,
      isNaN,
      isFinite,
    };
    ctx.window = ctx;
    ctx.window.customCards = [];
    vm.runInNewContext(src, ctx, { filename: CARD_PATH });
    vm.runInNewContext(src, ctx, { filename: CARD_PATH });
    for (const tag of [
      "kmd-easy-energy-card",
      "kmd-easy-energy-card-editor",
      "dansk-forbrug-card",
      "dansk-forbrug-card-editor",
    ]) {
      assert.ok(registry[tag], `pre-defining ${predefTag} still registers ${tag}`);
    }
    assert.strictEqual(ctx.window.customCards.length, 2, `no duplicate customCards when pre-defining ${predefTag}`);
  }

  // 2) Lifecycle isConnected === false guards (MitID subscribe, late frame, setInterval, set hass, saveTokenBtn, _callAdminCommand)
  const env = loadCardEnv();
  const { Card, CardEditor, ForbrugCard, ForbrugEditor, intervals } = env;

  let subCb = null;
  let subCount = 0;
  let unsubCount = 0;
  const wsCalls = [];
  const svcCalls = [];
  const kmd = new Card();
  kmd.isConnected = false;
  kmd.setConfig({ entity: "sensor.a" });
  const makeHass = (extra = {}) => Object.assign({
    states: {
      "sensor.a": {
        entity_id: "sensor.a",
        state: "5000",
        attributes: {
          utility: "Kredsløb",
          utility_id: "kredslob",
          entry_id: "e1",
          initial_setup_complete: true,
          capabilities: ["daily", "monthly", "mitid"],
          annual: { "2026": 5000 },
          daily: { month: "Nov 2026", days: { "1": 20, "2": 22 }, gennemsnit: 21, latest_complete: true },
        },
      },
      "sensor.b": {
        entity_id: "sensor.b",
        state: "3000",
        attributes: {
          utility: "E|Forsyning",
          utility_id: "soroe-fjernvarme",
          backend: "eforsyning",
          entry_id: "e2",
          initial_setup_complete: true,
          annual: { "2026": 3000 },
        },
      },
    },
    services: { notify: {} },
    user: { is_admin: true },
    connection: {
      subscribeMessage: (cb) => {
        subCount += 1;
        subCb = cb;
        return Promise.resolve(() => { unsubCount += 1; });
      },
    },
    callWS: async (msg) => { wsCalls.push(msg); return { ok: true }; },
    callService: async (d, s, data) => { svcCalls.push([d, s, data]); return { ok: true }; },
  }, extra);

  kmd.hass = makeHass();
  assert.strictEqual(subCount, 0, "detached set hass does not subscribe MitID");

  kmd.isConnected = true;
  kmd.connectedCallback();
  assert.strictEqual(subCount, 1, "connectedCallback subscribes MitID");

  // Detach and simulate late 2-frame QR message
  kmd.isConnected = false;
  kmd.disconnectedCallback();
  await Promise.resolve();
  assert.strictEqual(unsubCount, 1, "disconnect unsubscribes MitID");
  subCb({ entry_id: "e1", qr_frames: ["<svg>1</svg>", "<svg>2</svg>"] });
  assert.strictEqual(intervals.length, 0, "late QR frame after detach does not leak setInterval");

  // _callAdminCommand post-await detach skips fallback callService
  kmd.isConnected = true;
  kmd.hass = makeHass({
    callWS: async () => {
      kmd.isConnected = false;
      throw Object.assign(new Error("unknown_command"), { code: "unknown_command" });
    },
  });
  await kmd._callAdminCommand("configure_utility", { entry_id: "e1" });
  assert.strictEqual(svcCalls.length, 0, "_callAdminCommand skips fallback callService when detached");

  // saveTokenBtn post-await detach skips update_token & handles errors without throwing
  kmd.isConnected = true;
  wsCalls.length = 0;
  kmd.hass = makeHass({
    callWS: async (msg) => {
      wsCalls.push(msg);
      if (msg.type === "kmd_easy_energy/configure_utility") {
        kmd.isConnected = false;
      }
      return { ok: true };
    },
  });
  kmd.shadowRoot.getElementById("openSetupBtn").click();
  kmd.shadowRoot.getElementById("manualTokenInput").value = "tok123";
  await kmd.shadowRoot.getElementById("saveTokenBtn").listeners.click();
  assert.deepStrictEqual(wsCalls.map((m) => m.type), ["kmd_easy_energy/configure_utility"], "saveTokenBtn skips update_token after detach");

  // 3) KmdEasyEnergyCard.setConfig resets stale modal/wizard/MitID state & unsubscribes on entity switch
  kmd.isConnected = true;
  kmd.hass = makeHass();
  kmd.connectedCallback();
  kmd._setupOpen = true;
  kmd._selectedUtilId = "custom";
  kmd._wizLocation = "DraftCity";
  kmd._mitidOtp = "1234";
  kmd._mitidQr = "<svg/>";
  kmd._mitidQrFrames = ["<svg>1</svg>"];
  kmd._mitidErr = "err";
  kmd._startingSync = true;
  kmd.setConfig({ entity: "sensor.b" });
  assert.strictEqual(kmd._setupOpen, false, "setConfig closes _setupOpen");
  assert.strictEqual(kmd._selectedUtilId, null, "setConfig resets _selectedUtilId");
  assert.strictEqual(kmd._wizLocation, undefined, "setConfig resets _wiz*");
  assert.strictEqual(kmd._mitidOtp, "", "setConfig resets _mitidOtp");
  assert.strictEqual(kmd._mitidQr, "", "setConfig resets _mitidQr");
  assert.deepStrictEqual(kmd._mitidQrFrames, [], "setConfig resets _mitidQrFrames");
  assert.strictEqual(kmd._mitidErr, "", "setConfig resets _mitidErr");
  assert.strictEqual(kmd._startingSync, false, "setConfig resets _startingSync");
  kmd.disconnectedCallback();

  // 4) _resolveEntity does NOT fall back to unrelated sensor when config.entity is explicitly set and missing
  const missing = new Card();
  missing.setConfig({ entity: "sensor.does_not_exist" });
  missing.hass = makeHass();
  assert.strictEqual(missing._resolveEntity(), null, "explicit missing entity returns null");

  // 5) showTempCorrChart / showInsTempCorr respect daily/monthly capability gates
  const corrAttrs = {
    utility: "Kredsløb",
    utility_id: "kredslob",
    entry_id: "e1",
    initial_setup_complete: true,
    annual: { "2026": 5000 },
    insights: {
      temp_r2_pct: 88,
      baseload_kwh_mo: 120,
      daily_temp_corr: {
        days: 15,
        reliable: true,
        slope_kwh_per_c: 2.1,
        r2_pct: 90,
        fit_line: [[-20, 200], [40, 0]],
        points: Array.from({ length: 15 }, (_, i) => [`2026-10-${String(i + 1).padStart(2, "0")}`, i, 50 - 2 * i]),
      },
    },
  };
  const noDailyMonthly = new Card();
  noDailyMonthly.setConfig({});
  noDailyMonthly.hass = makeHass({
    states: { "sensor.a": { entity_id: "sensor.a", state: "5000", attributes: { ...corrAttrs, capabilities: ["cost"] } } },
  });
  const ndmHtml = noDailyMonthly.shadowRoot.innerHTML;
  assert.ok(!ndmHtml.includes('data-section="temp-correlation"'), "temp-correlation hidden without daily capability");
  assert.ok(!ndmHtml.includes('data-section="ins-temp-corr"'), "ins-temp-corr hidden without daily/monthly capabilities");

  // fit_line clipping keeps trendline coordinates inside plot box [pad.l=46..W-pad.r=522, pad.t=26..H-pad.b=194]
  const withCorr = new Card();
  withCorr.setConfig({ language: "en" });
  withCorr.hass = makeHass({
    states: { "sensor.a": { entity_id: "sensor.a", state: "5000", attributes: { ...corrAttrs, capabilities: ["daily", "monthly"] } } },
  });
  const wcHtml = withCorr.shadowRoot.innerHTML;
  assert.ok(wcHtml.includes('clip-path="url(#kmdTempCorrClip)"'), "temp-correlation trendline uses SVG clipPath");
  const dMatch = wcHtml.match(/<path d="([^"]+)"[^>]*data-role="temp-corr-line"/);
  assert.ok(dMatch, "clipped trendline path rendered");
  const nums = dMatch[1].match(/-?\d+(?:\.\d+)?/g).map(Number);
  for (let i = 0; i < nums.length; i += 2) {
    assert.ok(nums[i] >= 45.9 && nums[i] <= 522.1, `clipped X ${nums[i]} in bounds`);
    assert.ok(nums[i + 1] >= 25.9 && nums[i + 1] <= 194.1, `clipped Y ${nums[i + 1]} in bounds`);
  }
  assert.ok(wcHtml.includes("5,000 kWh"), "English language uses comma thousands separator");
  assert.ok(wcHtml.includes("+2.1 kWh/day"), "English language uses dot decimal separator");
  const enMtdBars = withCorr._computeMtdYtdBars(
    { "2026": 8420, "2025": 9500 },
    { Dec: 1850 },
    { month: "Dec 2026", days: { "1": 30, "2": 32 }, latest_date: "2026-12-02", latest_complete: true, gennemsnit: 31 },
    2026,
    2025,
    true
  );
  assert.strictEqual(enMtdBars[1].sub, "1,850 kWh", "_computeMtdYtdBars localizes prev-year monthly total for EN");
  const daMtdBars = withCorr._computeMtdYtdBars(
    { "2026": 8420, "2025": 9500 },
    { Dec: 1850 },
    { month: "Dec 2026", days: { "1": 30, "2": 32 }, latest_date: "2026-12-02", latest_complete: true, gennemsnit: 31 },
    2026,
    2025,
    false
  );
  assert.strictEqual(daMtdBars[1].sub, "1.850 kWh", "_computeMtdYtdBars keeps Danish separator for DA");

  // 6) unavailable / unknown sensor masking fixed on both cards
  const unavailCard = new Card();
  unavailCard.setConfig({});
  unavailCard.hass = makeHass({
    states: {
      "sensor.a": {
        entity_id: "sensor.a",
        state: "unavailable",
        attributes: {
          utility: "Kredsløb",
          utility_id: "kredslob",
          entry_id: "e1",
          initial_setup_complete: true,
          last_sync: new Date().toISOString(),
          annual: { "2026": 8420 },
          daily: { month: "Dec 2026", days: { "1": 30 }, gennemsnit: 30, latest_complete: true },
        },
      },
    },
  });
  const uHtml = unavailCard.shadowRoot.innerHTML;
  assert.ok(uHtml.includes("Sensor utilgængelig"), "KMD banner surfaces unavailable sensor state");
  assert.ok(!uHtml.includes("Synkroniseret i dag"), "KMD banner does not show Synced today when unavailable");
  assert.ok(!uHtml.includes('class="fresh-pill today"'), "KMD fresh pill not green when unavailable");

  const dfUnavail = new ForbrugCard();
  dfUnavail.setConfig({ entity: "sensor.a" });
  dfUnavail.hass = makeHass({
    states: {
      "sensor.a": {
        entity_id: "sensor.a",
        state: "unavailable",
        attributes: {
          utility: "Kredsløb",
          utility_id: "kredslob",
          capabilities: ["daily", "temperatures"],
          annual: { "2026": 8420 },
          return_temp: { annual: { "2026": 29.0 } },
        },
      },
    },
  });
  const dfUHtml = dfUnavail.shadowRoot.innerHTML;
  assert.ok(dfUHtml.includes("Utilgængelig"), "DanskForbrugCard pill surfaces unavailable state");
  assert.ok(dfUHtml.includes("pill-warn"), "DanskForbrugCard uses warning pill tone when unavailable");

  // 7) DanskForbrugCard._fetchStatsIfNeeded post-detach resolve does not attach/subscribe _embeddedHeatCard
  let resolveStats = null;
  const dfRace = new ForbrugCard();
  dfRace.isConnected = true;
  dfRace.setConfig({ entity: "sensor.a", el_entity: "sensor.el" });
  let heatSubCount = 0;
  dfRace.hass = makeHass({
    callWS: () => new Promise((r) => { resolveStats = r; }),
    connection: {
      subscribeMessage: () => { heatSubCount += 1; return Promise.resolve(() => {}); },
    },
  });
  dfRace._activeDetail = "heat";
  dfRace.isConnected = false;
  dfRace.disconnectedCallback();
  assert.strictEqual(dfRace._statsInFlightKey, null, "disconnect clears _statsInFlightKey");
  resolveStats({});
  await Promise.resolve();
  await Promise.resolve();
  assert.strictEqual(dfRace._embeddedHeatCard, null, "detached stats resolve does not recreate _embeddedHeatCard");
  assert.strictEqual(heatSubCount, 0, "detached stats resolve does not subscribe embedded card");

  // 8) dfNavigate blocks unsafe schemes/origins/protocol-relative paths
  const pushed = [];
  global.history = { pushState: (_s, _t, u) => pushed.push(u) };
  global.location = { pathname: "/" };
  const dfNav = new ForbrugCard();
  dfNav.setConfig({
    entity: "sensor.a",
    el_entity: "sensor.el",
    el_link: "https://evil.example/x",
    nav_links: [
      { path: "javascript:alert(1)", label: "BadJS" },
      { path: "//evil.example/y", label: "BadProto" },
      { path: "/safe\npath", label: "BadCtrl" },
      { path: "/energy", label: "SafeEnergy" },
    ],
  });
  dfNav.hass = makeHass();
  const navHtml = dfNav.shadowRoot.innerHTML;
  assert.ok(!navHtml.includes("evil.example"), "unsafe el_link/proto-rel link omitted");
  assert.ok(!navHtml.includes("javascript:"), "javascript: nav link omitted");
  assert.ok(!navHtml.includes("BadCtrl"), "control-char nav link omitted");
  assert.ok(navHtml.includes('data-href="/energy"'), "safe relative path rendered");
  delete global.history;
  delete global.location;

  // 9) Both editors preserve DOM on setConfig echo; KmdEasyEnergyCardEditor deletes "" keys
  const ed = new CardEditor();
  ed.setConfig({ entity: "sensor.a", location: "Aarhus" });
  const edHtmlCount1 = ed.shadowRoot.innerHTMLSetCount;
  ed.shadowRoot.getElementById("entity").listeners.change({ target: { value: "" } });
  const lastCfg = ed._events[ed._events.length - 1].detail.config;
  assert.ok(!("entity" in lastCfg), "KmdEasyEnergyCardEditor._emit deletes empty string keys");
  ed.setConfig({ location: "Odense" });
  assert.strictEqual(ed.shadowRoot.innerHTMLSetCount, edHtmlCount1, "KmdEasyEnergyCardEditor.setConfig updates in place without replacing shadowRoot.innerHTML");
  assert.strictEqual(ed.shadowRoot.getElementById("location").value, "Odense", "KmdEasyEnergyCardEditor syncs value in place");

  const dfEd = new ForbrugEditor();
  dfEd.setConfig({ title: "Old" });
  const dfEdCount1 = dfEd.shadowRoot.innerHTMLSetCount;
  dfEd.setConfig({ title: "New" });
  assert.strictEqual(dfEd.shadowRoot.innerHTMLSetCount, dfEdCount1, "DanskForbrugCardEditor.setConfig updates in place without replacing shadowRoot.innerHTML");
  assert.strictEqual(dfEd.shadowRoot.getElementById("df_title").value, "New", "DanskForbrugCardEditor syncs value in place");

  // 10) Security hardening: _callAdminCommand falls back ONLY on code === "unknown_command"
  //     (never leaks access_token / mitid_username to callService/Recorder on WS failure)
  //     and _subscribeMitid skips empty/whitespace entry_id.
  const secSvcCalls = [];
  const secCard = new Card();
  secCard.isConnected = true;
  secCard.setConfig({ entity: "sensor.a" });
  for (const wsErr of [
    Object.assign(new Error("Token expired"), { code: "sync_failed" }),
    Object.assign(new Error("Bad format"), { code: "invalid_format" }),
    Object.assign(new Error("Forbidden"), { code: "unauthorized" }),
    new Error("WebSocket disconnected"),
  ]) {
    secCard.hass = makeHass({
      callWS: async () => { throw wsErr; },
      callService: async (d, s, data) => { secSvcCalls.push([d, s, data]); },
    });
    let caught = null;
    try {
      await secCard._callAdminCommand("update_token", { entry_id: "e1", access_token: "secret-jwt" });
    } catch (e) {
      caught = e;
    }
    assert.strictEqual(caught, wsErr, `_callAdminCommand rethrows ${wsErr.code || "no-code"} error`);
    assert.strictEqual(secSvcCalls.length, 0, `_callAdminCommand must never fall back to callService on ${wsErr.code || "no-code"}`);
  }

  // Legacy backend without WS command (code === "unknown_command") still falls back cleanly
  secCard.hass = makeHass({
    callWS: async () => { throw Object.assign(new Error("Unknown command"), { code: "unknown_command" }); },
    callService: async (d, s, data) => { secSvcCalls.push([d, s, data]); },
  });
  await secCard._callAdminCommand("configure_utility", { entry_id: "e1", heated_area_m2: 140 });
  assert.strictEqual(secSvcCalls.length, 1, "_callAdminCommand falls back to callService on code === unknown_command");
  assert.strictEqual(secSvcCalls[0][1], "configure_utility");

  // _subscribeMitid skips empty / whitespace entry_id and subscribes once entry_id is populated
  let emptySubCount = 0;
  let lastSubPayload = null;
  const noEntryCard = new Card();
  noEntryCard.isConnected = true;
  noEntryCard.setConfig({ entity: "sensor.no_entry" });
  noEntryCard.hass = makeHass({
    states: {
      "sensor.no_entry": {
        entity_id: "sensor.no_entry",
        state: "0",
        attributes: { utility: "Kredsløb", utility_id: "kredslob", entry_id: "   ", initial_setup_complete: false },
      },
    },
    connection: {
      subscribeMessage: (_cb, payload) => {
        emptySubCount += 1;
        lastSubPayload = payload;
        return Promise.resolve(() => {});
      },
    },
  });
  assert.strictEqual(emptySubCount, 0, "_subscribeMitid skips empty/whitespace entry_id");
  noEntryCard.hass = makeHass({
    states: {
      "sensor.no_entry": {
        entity_id: "sensor.no_entry",
        state: "100",
        attributes: { utility: "Kredsløb", utility_id: "kredslob", entry_id: "entry-live-1", initial_setup_complete: true, annual: { "2026": 100 } },
      },
    },
    connection: {
      subscribeMessage: (_cb, payload) => {
        emptySubCount += 1;
        lastSubPayload = payload;
        return Promise.resolve(() => {});
      },
    },
  });
  assert.strictEqual(emptySubCount, 1, "_subscribeMitid subscribes once valid entry_id arrives");
  assert.deepStrictEqual(lastSubPayload, { type: "kmd_easy_energy/mitid/subscribe", entry_id: "entry-live-1" });

  // 11) Structured tariff.motivation_mode === "cooling" unlocks ΔT headroom targets even without cooling.low_limit
  const dtCard = new Card();
  dtCard.setConfig({ entity: "sensor.dt" });
  dtCard.hass = makeHass({
    states: {
      "sensor.dt": {
        entity_id: "sensor.dt",
        state: "6400",
        attributes: {
          utility: "Glostrup Forsyning",
          utility_id: "glostrup-forsyning",
          entry_id: "e_dt",
          initial_setup_complete: true,
          bonus_temp: null,
          penalty_temp: null,
          capabilities: ["cooling", "cost", "daily", "monthly", "temperatures"],
          annual: { "2026": 6400 },
          return_temp: { annual: { "2026": 38.0 } },
          cooling: { latest: 29.0, annual: { "2026": 29.0 } },
          tariff: {
            price_dkk_per_kwh: 0.4338,
            motivation_mode: "cooling",
            cooling_min_temp: 26.0,
            cooling_bonus_temp: 32.0,
            motivation_bonus: true,
          },
          cost_estimate: {
            effective_price_dkk_per_kwh: 0.4338,
            margin_to_threshold_c: 3.0,
            est_annual_bonus_penalty_kr: 0,
          },
        },
      },
    },
  });
  const dtHtml = dtCard.shadowRoot.innerHTML;
  assert.ok(dtHtml.includes("🟡 I mål (26–32 °C) · +3,0 °C margin"), "ΔT tariff thresholds unlock cooling headroom KPI");

  console.log("card_qa_regressions.test.js: OK");
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
