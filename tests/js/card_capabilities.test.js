// Node harness: capability-driven rendering + E|Forsyning / Watts On backends (no real HA / network).
"use strict";
const assert = require("assert");
const { loadCardEnv } = require("./harness");

const { Card, defined } = loadCardEnv();

function mkHass(attrs, calls) {
  return {
    states: {
      "sensor.kredslob_overview": {
        entity_id: "sensor.kredslob_overview", state: "1234",
        attributes: Object.assign({
          utility_id: "kredslob", entry_id: "e1", portal_url: "https://minvarme.kredslob.dk/",
          initial_setup_complete: true,
          annual: { "2026": 1234 }, monthly: { "2026": { Jan: 100 } }, daily: { days: { "1": 10, "2": 11 }, month: "November 2026", total: 21, gennemsnit: 10.5 },
        }, attrs),
      },
    },
    services: { notify: {} },
    language: "da",
    connection: { subscribeMessage: () => Promise.resolve(() => {}) },
    callService: async (d, s, data) => { calls.push([d, s, data]); },
  };
}


const ALL_KMD = ["billing", "cost", "daily", "forecast", "hourly", "mitid", "monthly", "reminder", "temperatures", "volume"];
const KMD_FULL_DATA = {
  hourly: { kwh: Array(24).fill(1), ret_temp: Array(24).fill(33) },
  return_temp: { annual: { "2026": 34.5 }, monthly_2026: { Jan: 34.5 } },
  billing: { total_2026_kr: 8500, saldo_kr: -120 },
  forecast: { expected_kwh: 12000, budget_kwh: 13000 },
};
const EF_ATTRS = {
  backend: "eforsyning", data_source: "E|Forsyning", utility: "Egedal Fjernvarme A/S",
  utility_id: "egedal-fjernvarme", portal_url: "https://www.egedalfjernvarme.dk/eforsyning/",
  auto_sync: true, auto_sync_hour: 6, hourly: {}, billing: {}, forecast: {},
  return_temp: { annual: { "2026": 31.2 }, monthly_2026: { Nov: 31.2 } },
  capabilities: ["auto_sync", "cost", "daily", "monthly", "temperatures", "volume"],
};
const render = (attrs, calls) => { const c = new Card(); c.setConfig({}); c.hass = mkHass(attrs, calls); return c; };
const sections = (html) => (html.match(/data-section="([^"]+)"/g) || []).map((m) => m.slice(14, -1));

// 1) KMD with all capabilities: every section present, MitID wording available.
let calls = [];
let card = render(Object.assign({ capabilities: ALL_KMD, backend: "kmd" }, KMD_FULL_DATA), calls);
let html = card.shadowRoot.innerHTML;
for (const s of ["monthly", "return-temp", "hourly", "mtd-ytd", "daily", "ins-hourly", "ins-temp"]) {
  assert.ok(sections(html).includes(s), `KMD shows ${s}`);
}
assert.ok(html.includes("Afregning") || html.includes("kr."), "billing tile shown for KMD");
assert.ok(!html.includes('class="src-note"'), "no data-source note for KMD");

// 2) E|Forsyning: no hourly graph/insight, no billing/forecast tiles, note shown, no MitID.
calls = [];
card = render(EF_ATTRS, calls);
html = card.shadowRoot.innerHTML;
const secs = sections(html);
assert.ok(!secs.includes("hourly") && !secs.includes("ins-hourly"), "no hourly sections without hourly data");
assert.ok(secs.includes("daily") && secs.includes("monthly") && secs.includes("return-temp"), "daily/monthly/temp shown");
assert.ok(!html.includes("Saldo"), "no billing tile");
assert.ok(!/budget/.test(html), "no forecast tile");
assert.ok(html.includes("Data fra E|Forsyning"), "data-source note");
assert.ok(html.includes("daglige aflæsninger"), "granularity note");
assert.ok(!/MitID/.test(html), "no MitID UI or wording for E|Forsyning");
assert.ok(html.includes("Egedal Fjernvarme A/S"), "utility name from integration");
card.shadowRoot.getElementById("syncBtn").listeners.click();
assert.deepStrictEqual(calls.pop(), ["kmd_easy_energy", "sync", { entry_id: "e1" }], "sync service, not start_mitid_sync");

// 3) No temperatures capability -> no temp KPI, panel or insight.
calls = [];
card = render(Object.assign({}, EF_ATTRS, { capabilities: ["daily", "monthly"] }), calls);
html = card.shadowRoot.innerHTML;
assert.ok(!sections(html).includes("return-temp") && !sections(html).includes("ins-temp"), "temp sections hidden");
assert.ok(!html.includes("Bonus-zone") && !html.includes("Grænser:"), "temp KPI hidden");

// 4) E|Forsyning first-time setup: simple onboarding, no MitID wizard, optional tariff section collapsed.
calls = [];
card = render(Object.assign({}, EF_ATTRS, { initial_setup_complete: false, annual: {}, monthly: {}, daily: {} }), calls);
html = card.shadowRoot.innerHTML;
assert.ok(html.includes('id="efSyncBtn"'), "E|Forsyning onboarding button");
assert.ok(!html.includes('id="mitidUserInput"') && !html.includes("startMitidBtn"), "no MitID wizard");
assert.ok(html.includes('<details class="ob-manual" >') || html.includes('<details class="ob-manual">'), "optional tariff fields collapsed for casual onboarding");
assert.ok(!html.includes('<details class="ob-manual" open>'), "not expanded during initial onboarding");
card.shadowRoot.getElementById("efSyncBtn").listeners.click();
assert.deepStrictEqual(calls.pop()[1], "sync");

// 5) Legacy attributes without capabilities -> everything shown (backwards compatible).
calls = [];
card = render(Object.assign({}, KMD_FULL_DATA), calls);
html = card.shadowRoot.innerHTML;
assert.ok(sections(html).includes("hourly") && html.includes("Saldo"), "legacy: all sections");
card.shadowRoot.getElementById("syncBtn").listeners.click();
assert.strictEqual(calls.pop()[1], "sync");

// 6) MitID wizard utility list only offers KMD utilities.
calls = [];
card = render({ capabilities: ALL_KMD, initial_setup_complete: false, annual: {}, monthly: {}, daily: {} }, calls);
html = card.shadowRoot.innerHTML;
assert.ok(html.includes('id="mitidUserInput"'), "KMD wizard");
assert.ok(!html.includes('value="hjorring-varmeforsyning"'), "E|Forsyning utility not in MitID wizard");
assert.ok(!html.includes('value="soroe-fjernvarme"'), "Sorø E|Forsyning utility not in MitID wizard");

// 7) Watts On (Aalborg): hourly data detected -> hourly sections shown, no MitID,
//    no "daglige aflæsninger", data-source note, sync service.
const W_ATTRS = {
  backend: "wattson", data_source: "Watts On", utility: "Aalborg Forsyning",
  utility_id: "aalborg-forsyning", portal_url: "https://aalborgforsyning.dk/services/forbrug/watts-on/",
  auto_sync: true, auto_sync_hour: 6, hourly: { kwh: Array(24).fill(2), period: "nov-2026 MTD (3 dage)" },
  billing: {}, forecast: {}, return_temp: { annual: { "2026": 32 }, monthly_2026: { Nov: 32 } },
  capabilities: ["auto_sync", "daily", "hourly", "monthly", "temperatures", "volume"],
};
calls = [];
card = render(W_ATTRS, calls);
html = card.shadowRoot.innerHTML;
assert.ok(sections(html).includes("hourly") && sections(html).includes("daily"), "Watts On hourly + daily shown");
assert.ok(html.includes("Data fra Watts On") && !html.includes("daglige aflæsninger"), "Watts On note, hourly");
assert.ok(!/MitID/.test(html) && !html.includes("Saldo"), "no MitID / billing for Watts On");
card.shadowRoot.getElementById("syncBtn").listeners.click();
assert.deepStrictEqual(calls.pop(), ["kmd_easy_energy", "sync", { entry_id: "e1" }], "Watts On uses sync service");

// 8) Watts On where heat field names were not recognised: only energy -> temps/volume/hourly hidden.
calls = [];
card = render(Object.assign({}, W_ATTRS, { hourly: {}, return_temp: {}, capabilities: ["auto_sync", "daily", "monthly"] }), calls);
html = card.shadowRoot.innerHTML;
const wsecs = sections(html);
assert.ok(!wsecs.includes("hourly") && !wsecs.includes("return-temp") && !wsecs.includes("ins-temp"), "unknown fields hidden");
assert.ok(wsecs.includes("daily") && wsecs.includes("monthly"), "energy still shown");

// 9) Watts On onboarding mentions the Watts On login (not forbrugernummer), no MitID wizard.
calls = [];
card = render(Object.assign({}, W_ATTRS, { initial_setup_complete: false, annual: {}, monthly: {}, daily: {} }), calls);
html = card.shadowRoot.innerHTML;
assert.ok(html.includes('id="efSyncBtn"') && html.includes("Watts On-konto"), "Watts On onboarding");
assert.ok(!html.includes("forbrugernummer") && !html.includes('id="mitidUserInput"'), "no E|Forsyning/MitID wording");
card = render({ capabilities: ALL_KMD, initial_setup_complete: false, annual: {}, monthly: {}, daily: {} }, []);
assert.ok(!card.shadowRoot.innerHTML.includes('value="aalborg-forsyning"'), "Aalborg not in MitID wizard");

// 10) E|Forsyning without cost capability shows calm price hint, ⚙️ panel saves price/expected return without MitID,
//     and single-target return temp (37/37) renders "Forventet retur (37°)".
calls = [];
card = render(Object.assign({}, EF_ATTRS, {
  utility_id: "middelfart-fjernvarme",
  utility: "Middelfart Fjernvarme",
  bonus_temp: 37,
  penalty_temp: 37,
  expected_return_temp: 37,
  capabilities: ["auto_sync", "daily", "monthly", "temperatures", "volume"],
}), calls);
html = card.shadowRoot.innerHTML;
assert.ok(html.includes('id="costHintSetupBtn"'), "shows price & expected return hint when cost capability absent");
assert.ok(html.includes("Forventet retur (37°)"), "single-target return temp chart title");
assert.ok(!html.includes('data-role="expected-return-curve"'), "no curve when expected_monthly data is absent");
assert.ok(!/MitID/.test(html), "no MitID wording on E|Forsyning view");
card.shadowRoot.getElementById("costHintSetupBtn").listeners.click();
html = card.shadowRoot.innerHTML;
assert.ok(html.includes('<details class="ob-manual" open>'), "settings details auto-opens when user clicks customize");
assert.ok(html.includes('id="efPriceInput"') && html.includes('id="efBonusInput"') && html.includes('id="efMotivPctInput"') && html.includes('id="saveTariffBtn"'), "shows quick price & expected return form");
assert.ok(!/MitID/.test(html), "no MitID wording in E|Forsyning settings panel");
card.shadowRoot.getElementById("efPriceInput").value = "0.705";
card.shadowRoot.getElementById("efBonusInput").value = "37";
card.shadowRoot.getElementById("efMotivPctInput").value = "1";
card.shadowRoot.getElementById("saveTariffBtn").listeners.click();
assert.deepStrictEqual(calls.pop(), [
  "kmd_easy_energy",
  "configure_utility",
  {
    complete_setup: true,
    entry_id: "e1",
    price_dkk_per_kwh: 0.705,
    motivation_pct_per_k: 1,
    bonus_temp: 37,
    penalty_temp: 37,
  },
]);

// 11) Multi-month Forv_Retur curve renders ONLY when expected_monthly data exists and user hasn't overridden thresholds.
calls = [];
card = render(Object.assign({}, EF_ATTRS, {
  utility_id: "middelfart-fjernvarme",
  utility: "Middelfart Fjernvarme",
  bonus_temp: 35,
  penalty_temp: 35,
  expected_return_temp: 35,
  expected_return_auto: true,
  return_temp: {
    annual: { "2026": 34.0 },
    monthly_2026: { Jan: 32.0, Feb: 35.0, Nov: 38.0 },
    expected_monthly_2026: { Jan: 33.0, Feb: 34.0, Nov: 37.0 },
  },
}), calls);
html = card.shadowRoot.innerHTML;
assert.ok(html.includes('data-role="expected-return-curve"'), "draws monthly Forv_Retur curve when data exists");
assert.ok(html.includes("33–37°"), "title shows Forv_Retur range");
assert.ok(html.includes("krav 37,0 °C"), "bar tooltip includes monthly expected return target");

// Advanced user override in card config hides the auto curve.
const cardOverride = new Card();
cardOverride.setConfig({ bonus_temp: 35, penalty_temp: 35 });
cardOverride.hass = mkHass(Object.assign({}, EF_ATTRS, {
  expected_return_auto: true,
  return_temp: {
    annual: { "2026": 34.0 },
    monthly_2026: { Jan: 32.0, Feb: 35.0, Nov: 38.0 },
    expected_monthly_2026: { Jan: 33.0, Feb: 34.0, Nov: 37.0 },
  },
}), []);
assert.ok(!cardOverride.shadowRoot.innerHTML.includes('data-role="expected-return-curve"'), "curve hidden when user explicitly overrides thresholds");

// 12) Auto-detection finds Danish *_overblik and suffixed *_overview_2 sensors instead of falling back to Kredsløb.
for (const entityId of ["sensor.hadsund_fjernvarme_overblik", "sensor.hadsund_fjernvarme_overview_2", "sensor.varme_hadsund"]) {
  const c = new Card();
  c.setConfig({});
  c.hass = {
    states: {
      [entityId]: {
        entity_id: entityId,
        state: "1234",
        attributes: Object.assign({}, EF_ATTRS, {
          utility: "Hadsund Fjernvarme",
          utility_id: "hadsund-fjernvarme",
          portal_url: "https://eforsyning.dk/hadsundfjernvarme/",
          initial_setup_complete: true,
          annual: { "2026": 1234 },
          monthly: { "2026": { Jan: 100 } },
          daily: { days: { "1": 10, "2": 11 }, month: "November 2026", total: 21, gennemsnit: 10.5 },
        }),
      },
    },
    services: { notify: {} },
    language: "da",
    connection: { subscribeMessage: () => Promise.resolve(() => {}) },
    callService: async () => {},
  };
  const out = c.shadowRoot.innerHTML;
  assert.strictEqual(c._resolveEntity()?.entity_id, entityId, `auto-detects ${entityId}`);
  assert.ok(out.includes("Data fra E|Forsyning"), `renders E|Forsyning dashboard for ${entityId}`);
  assert.ok(!out.includes("Førstegangsopsætning"), `does not fall back to Kredsløb wizard for ${entityId}`);
}

// 13) Desktop layout proportions, unified chart grid, theme contrast, and keyboard accessibility.
calls = [];
const kmdWide = render(Object.assign({ capabilities: ALL_KMD, backend: "kmd" }, KMD_FULL_DATA), calls);
const kmdHtml = kmdWide.shadowRoot.innerHTML;
assert.strictEqual((kmdHtml.match(/<div class="grid2">/g) || []).length, 1, "all chart panels share a single .grid2 container");
assert.ok(kmdHtml.includes('data-section="daily"') && kmdHtml.includes('viewBox="0 0 960 220"'), "5-chart desktop daily chart uses wide 960x220 viewBox");
assert.ok(kmdHtml.includes('id="syncTap" role="button" tabindex="0"'), "sync banner trigger is keyboard accessible");
assert.ok(kmdHtml.includes('tabindex="0" data-tip='), "SVG chart elements are keyboard focusable");
assert.ok(kmdHtml.includes('id="floatTip" role="tooltip"'), "floating tooltip container rendered");

// Enter key on syncTap triggers sync.
kmdWide.shadowRoot.getElementById("syncTap").listeners.keydown({ key: "Enter", preventDefault() {} });
assert.deepStrictEqual(calls.pop(), ["kmd_easy_energy", "sync", { entry_id: "e1" }], "Enter on syncTap triggers sync");

// Narrow viewport switches daily chart back to compact 540x220 viewBox.
const kmdNarrow = new Card();
kmdNarrow.clientWidth = 390;
kmdNarrow.setConfig({});
kmdNarrow.hass = mkHass(Object.assign({ capabilities: ALL_KMD, backend: "kmd" }, KMD_FULL_DATA), []);
assert.ok(kmdNarrow.shadowRoot.innerHTML.includes('viewBox="0 0 540 220"') && !kmdNarrow.shadowRoot.innerHTML.includes('viewBox="0 0 960 220"'), "narrow viewport keeps 540x220 daily viewBox");

// 4-chart E|Forsyning layout uses 2x2 grid (540x220 daily chart even on desktop).
const efDesktop = render(EF_ATTRS, []);
const efHtml = efDesktop.shadowRoot.innerHTML;
assert.strictEqual((efHtml.match(/<div class="grid2">/g) || []).length, 1, "E|Forsyning uses unified .grid2");
assert.ok(!efHtml.includes('viewBox="0 0 960 220"'), "4-chart 2x2 grid uses standard 540x220 daily viewBox");

// Settings dialog: separate notify label, .ob-pair without width:50% overflow, and Escape closes when setup complete.
kmdWide.shadowRoot.getElementById("openSetupBtn").listeners.click();
kmdWide._wizNotifyCustom = true;
kmdWide._render();
const wizHtml = kmdWide.shadowRoot.innerHTML;
assert.ok(wizHtml.includes('<label for="notifySel">'), "notifySel has explicit for= label");
assert.ok(!wizHtml.includes('style="width:50%"'), "paired inputs use CSS grid .ob-pair instead of overflowing width:50%");
assert.ok(wizHtml.includes('class="ob-pair"'), ".ob-pair class rendered");
kmdWide.shadowRoot.getElementById("onboardCard").listeners.keydown({ key: "Escape", preventDefault() {} });
assert.strictEqual(kmdWide._setupOpen, false, "Escape closes settings dialog");

// 14) Legacy eforsyning-custom entry with Hadsund portal URL upgrades to confirmed preset and infers discovered units in feedback.
const customHadsund = render({
  backend: "eforsyning",
  data_source: "E|Forsyning",
  utility: "Hadsund Fjernvarme a.m.b.a.",
  utility_id: "eforsyning-custom",
  utility_status: "pending_test",
  portal_url: "https://eforsyning.dk/hadsundfjernvarme/",
  available_units: [],
  capabilities: ["auto_sync", "cost", "daily", "monthly", "temperatures", "volume"],
  return_temp: { annual: { "2026": 31.2 }, monthly_2026: { Nov: 31.2 } },
}, []);
const chHtml = customHadsund.shadowRoot.innerHTML;
assert.ok(chHtml.includes("✅ Bekræftet"), "eforsyning-custom with Hadsund portal URL resolves to confirmed badge");
assert.ok(!chHtml.includes('id="fbGithubBtn"'), "unconfirmed feedback bar is hidden once upgraded to confirmed");
customHadsund.shadowRoot.getElementById("openSetupBtn").listeners.click();
let openedIssueUrl = "";
const prevOpen = global.window.open;
global.window.open = (u) => { openedIssueUrl = u; };
customHadsund.shadowRoot.getElementById("obFbGithubBtn").listeners.click();
global.window.open = prevOpen;
const decodedIssue = decodeURIComponent(openedIssueUrl);
assert.ok(decodedIssue.includes("Utility ID:** `hadsund-fjernvarme`"), "feedback report upgrades eforsyning-custom ID to hadsund-fjernvarme");
assert.ok(decodedIssue.includes("Discovered Units:** kWh, m3, °C"), "feedback report infers units when available_units is empty");

// 15) Hillerød Forsyning dynamic supply-temp penalty-only tariff: no 0° line/axis, no bonus text, and manual forward_temp input.
calls = [];
const hillerodCard = render({
  backend: "wattson",
  data_source: "Watts On",
  utility: "Hillerød Forsyning",
  utility_id: "hillerod-forsyning",
  utility_status: "confirmed",
  bonus_temp: 0,
  penalty_temp: 45,
  expected_return_temp: 45,
  expected_return_auto: true,
  forward_temp: 60.0,
  forward_temp_source: "meter",
  tariff: {
    price_dkk_per_kwh: 0.67,
    motivation_pct_per_k: 1.0,
    motivation_bonus: false,
    bonus_temp: 0,
    penalty_temp: 45,
    expected_return_by_forward_temp: [[58, 47], [68, 37]],
    forward_temp: 60.0,
    forward_temp_source: "meter",
  },
  capabilities: ["auto_sync", "cost", "daily", "hourly", "monthly", "temperatures", "volume"],
  annual: { "2026": 8000 },
  monthly: { "2026": { Jan: 1200, Jul: 200 } },
  daily: { month: "Nov 2026", days: { "24": 30 }, gennemsnit: 30, latest_complete: true, latest_date: "2026-11-24" },
  hourly: { period: "nov-2026 MTD", kwh: Array(24).fill(1.2), ret_temp: Array(24).fill(39.0) },
  return_temp: {
    annual: { "2026": 39.5 },
    monthly_2026: { Jan: 39.0, Jul: 41.0 },
    expected_monthly_2026: { Jan: 37.0, Jul: 47.0 },
  },
  cost_estimate: { effective_price_dkk_per_kwh: 0.67, base_price_dkk_per_kwh: 0.67, adjustment_pct: 0, current_month_dkk: 500, ytd_dkk: 5360 },
}, calls);
const hilHtml = hillerodCard.shadowRoot.innerHTML;
assert.ok(hilHtml.includes("Afkølingskrav (37–47°) · Dynamisk (fremløb)"), "shows dynamic cooling requirement range");
assert.ok(hilHtml.includes("OK (≤ krav)") && !hilHtml.includes("Under krav (bonus)"), "uses penalty-only legend");
assert.ok(hilHtml.includes("frem 60,0 °C"), "KPI shows current supply temperature");
assert.ok(!hilHtml.includes('class="ax-bonus">0°'), "does not render 0° bonus reference line when bonus_temp is 0");
const retSection = hilHtml.split('data-section="return-temp"')[1].split("</svg>")[0];
assert.ok(!retSection.includes(">0°</text>"), "return-temp chart has no 0° axis tick");
assert.ok(hilHtml.includes("krav ≤47,0 °C (OK — intet gebyr)"), "bar tooltip reflects penalty-only requirement");
hillerodCard.shadowRoot.getElementById("openSetupBtn").listeners.click();
const hilSetupHtml = hillerodCard.shadowRoot.innerHTML;
assert.ok(hilSetupHtml.includes('id="efForwardInput"'), "settings panel renders manual forward_temp input");
hillerodCard.shadowRoot.getElementById("efForwardInput").value = "70";
hillerodCard.shadowRoot.getElementById("saveTariffBtn").listeners.click();
assert.deepStrictEqual(calls.pop(), [
  "kmd_easy_energy",
  "configure_utility",
  {
    complete_setup: true,
    entry_id: "e1",
    forward_temp: 70,
  },
]);

// 16) Optional subscription / fixed fee fields and Expected annual cost KPI.
calls = [];
const feeCard = render({
  backend: "eforsyning",
  data_source: "E|Forsyning",
  utility: "Hedensted Fjernvarme",
  utility_id: "hedensted-fjernvarme",
  utility_status: "confirmed",
  tariff: {
    price_dkk_per_kwh: 0.93125,
    motivation_pct_per_k: 2.0,
    bonus_temp: 40,
    penalty_temp: 40,
    fixed_fee_dkk_per_m2_year: 41.5625,
    heated_area_m2: 162,
    fixed_fee_dkk_per_year: 787.5,
    annual_fixed_fee_dkk: 7520.62,
  },
  capabilities: ["auto_sync", "cost", "daily", "monthly", "temperatures", "volume"],
  cost_estimate: {
    base_price_dkk_per_kwh: 0.93125,
    effective_price_dkk_per_kwh: 0.93125,
    adjustment_pct: 0,
    latest_day_dkk: 58,
    latest_day_kwh: 40,
    latest_day_label: "24. Nov",
    current_month_dkk: 1239,
    current_month_kwh: 800,
    current_month_fixed_dkk: 494,
    ytd_dkk: 10500,
    ytd_fixed_dkk: 6700,
    annual_fixed_fee_dkk: 7520.62,
    forecast_annual_kwh: 12000,
    forecast_annual_dkk: 18696,
    excludes_fixed_fees: false,
  },
}, calls);
const feeHtml = feeCard.shadowRoot.innerHTML;
assert.ok(feeHtml.includes("💰 Estimeret udgift (2026)"), "title switches to Estimeret udgift when fixed fee is active");
assert.ok(feeHtml.includes("Inkl. fast bidrag (7.521 kr./år)"), "legend shows annual fixed fee");
assert.ok(feeHtml.includes("Forventet årsudgift"), "renders Expected annual cost KPI");
assert.ok(feeHtml.includes("~18.696 kr."), "renders expected annual cost value");
assert.ok(feeHtml.includes("12.000 kWh · inkl. 7.521 kr. fast"), "renders expected annual cost subtitle");
feeCard.shadowRoot.getElementById("openSetupBtn").listeners.click();
const feeSetupHtml = feeCard.shadowRoot.innerHTML;
assert.ok(feeSetupHtml.includes('id="efFixedM2Input"') && feeSetupHtml.includes('id="efAreaM2Input"') && feeSetupHtml.includes('id="efFixedYearInput"'), "renders fixed fee inputs in settings");
feeCard.shadowRoot.getElementById("efFixedM2Input").value = "33.75";
feeCard.shadowRoot.getElementById("efAreaM2Input").value = "162";
feeCard.shadowRoot.getElementById("efFixedYearInput").value = "787.5";
feeCard.shadowRoot.getElementById("saveTariffBtn").listeners.click();
assert.deepStrictEqual(calls.pop(), [
  "kmd_easy_energy",
  "configure_utility",
  {
    complete_setup: true,
    entry_id: "e1",
    fixed_fee_dkk_per_m2_year: 33.75,
    heated_area_m2: 162,
    fixed_fee_dkk_per_year: 787.5,
  },
]);

// 17) Strict zero-blank-cards: empty/missing data hides KPIs, charts & insights even if stale capabilities list them.
calls = [];
const emptyRichCard = render({
  capabilities: ALL_KMD,
  backend: "kmd",
  annual: { "2026": 1200 },
  monthly: { "2026": { Jan: 1200 } },
  return_temp: {},
  hourly: {},
  daily: {},
  billing: {},
  forecast: {},
  insights: {},
  weather: {},
  cost_estimate: {},
}, calls);
const emptyHtml = emptyRichCard.shadowRoot.innerHTML;
const emptySecs = sections(emptyHtml);
assert.ok(emptySecs.includes("monthly"), "monthly chart with real Jan value renders");
for (const hiddenSec of ["return-temp", "hourly", "daily", "mtd-ytd", "insights", "cost-estimate"]) {
  assert.ok(!emptySecs.includes(hiddenSec), `zero blank panels: ${hiddenSec} hidden without data`);
}
assert.ok(!emptyHtml.includes("– °C") && !emptyHtml.includes("– kWh"), "no placeholder dash KPIs rendered");
assert.ok(!emptyHtml.includes("0 kr."), "no fake 0 kr. billing KPI rendered");
assert.ok(!emptyHtml.includes("kl. 00:00") && !emptyHtml.includes("0,00 kWh"), "no empty peak hour insight rendered");
assert.ok(!emptyHtml.includes("Ude °C"), "monthly chart hides outdoor temperature legend when monthly_temp is missing");

// Saldo-only billing shows actual Saldo instead of fake 0 kr.
const saldoOnlyCard = render({
  capabilities: ["monthly", "billing", "mitid"],
  backend: "kmd",
  annual: { "2026": 1200 },
  monthly: { "2026": { Jan: 1200 } },
  billing: { saldo_kr: -345.5 },
}, []);
const saldoHtml = saldoOnlyCard.shadowRoot.innerHTML;
assert.ok(saldoHtml.includes("-345,50 kr.") && saldoHtml.includes("Aktuel saldo"), "Saldo-only billing shows Saldo");
assert.ok(!saldoHtml.includes(">0 kr.<"), "Saldo-only billing does not render fake 0 kr.");

// Hourly kWh without ret_temp hides Retur °C legend on hourly chart.
const hourlyNoRetCard = render({
  capabilities: ["hourly", "monthly", "mitid"],
  backend: "kmd",
  annual: { "2026": 1200 },
  monthly: { "2026": { Jan: 1200 } },
  hourly: { kwh: Array(24).fill(1.5), period: "nov-2026 MTD" },
}, []);
const hourlySectionHtml = hourlyNoRetCard.shadowRoot.innerHTML.split('data-section="hourly"')[1].split("</svg>")[0];
assert.ok(!hourlySectionHtml.includes("Retur °C"), "hourly chart hides Retur °C legend when hourly ret_temp is missing");
assert.ok(hourlySectionHtml.includes(">kWh</text>"), "hourly chart uses kWh unit on Y-axis");
assert.ok(!hourlyNoRetCard.shadowRoot.innerHTML.includes("kWh/t"), "hourly card never renders kWh/t");

// 18) Dismissible manual-entry note + localStorage persistence + editor opt-out + non-admin visibility.
const prevLocalStorage = global.localStorage;
const lsStore = new Map();
global.localStorage = {
  getItem: (k) => (lsStore.has(k) ? lsStore.get(k) : null),
  setItem: (k, v) => { lsStore.set(k, String(v)); },
  removeItem: (k) => { lsStore.delete(k); },
};
try {
  // Case A: cost hint -> open settings & dismiss + persist across fresh Card instances
  const cardCostA = render({
    entry_id: "e-hint-a",
    utility_id: "custom-a",
    capabilities: ["daily", "monthly", "mitid"],
    cost_estimate: {},
  }, []);
  assert.ok(cardCostA.shadowRoot.innerHTML.includes('data-section="manual-hint" data-hint-key="cost"'), "shows cost manual hint");
  assert.ok(cardCostA.shadowRoot.innerHTML.includes('id="costHintSetupBtn"') && cardCostA.shadowRoot.innerHTML.includes('id="dismissManualHintBtn"'), "shows setup & dismiss buttons");
  cardCostA.shadowRoot.getElementById("costHintSetupBtn").listeners.click();
  assert.strictEqual(cardCostA._setupOpen, true, "costHintSetupBtn opens setup");
  cardCostA._setupOpen = false;
  cardCostA._render();
  cardCostA.shadowRoot.getElementById("dismissManualHintBtn").listeners.click();
  assert.ok(!cardCostA.shadowRoot.innerHTML.includes('data-section="manual-hint"'), "dismiss hides cost hint immediately");

  const cardCostReopened = render({
    entry_id: "e-hint-a",
    utility_id: "custom-a",
    capabilities: ["daily", "monthly", "mitid"],
    cost_estimate: {},
  }, []);
  assert.ok(!cardCostReopened.shadowRoot.innerHTML.includes('data-section="manual-hint"'), "dismissed cost hint persists via localStorage");

  // Case B: Energi Ikast forward_temp hint -> dismissing stays hidden without popping up fixed_fee immediately
  const ikastFwdBase = {
    entry_id: "e-ikast-b",
    utility_id: "energi-ikast",
    utility: "Energi Ikast",
    capabilities: ["cost", "daily", "monthly", "temperatures", "mitid"],
    return_temp: { annual: { "2026": 36.0 }, monthly_2026: { Jan: 36.0 } },
    forward_temp: null,
    tariff: {
      price_dkk_per_kwh: 0.59625,
      fixed_fee_dkk_per_m2_year: 25.0,
      expected_return_by_forward_temp: [[50, 42], [70, 32]],
    },
    cost_estimate: { effective_price_dkk_per_kwh: 0.5962, excludes_fixed_fees: true },
  };
  const cardFwdB = render(ikastFwdBase, []);
  assert.ok(cardFwdB.shadowRoot.innerHTML.includes('data-section="manual-hint" data-hint-key="forward_temp"'), "shows forward_temp manual hint for dynamic curve missing supply temp");
  cardFwdB.shadowRoot.getElementById("dismissManualHintBtn").listeners.click();
  assert.ok(!cardFwdB.shadowRoot.innerHTML.includes('data-section="manual-hint"'), "dismissing forward_temp hint does not immediately show fixed_fee hint");

  // Case C: fixed_fee hint when cost & forward_temp present (or no return temp) and excludes_fixed_fees
  const cardFeeC = render(Object.assign({}, ikastFwdBase, {
    entry_id: "e-ikast-c",
    forward_temp: 62.0,
    forward_temp_source: "meter",
  }), []);
  assert.ok(cardFeeC.shadowRoot.innerHTML.includes('data-section="manual-hint" data-hint-key="fixed_fee"'), "shows fixed_fee manual hint");
  cardFeeC.shadowRoot.getElementById("dismissManualHintBtn").listeners.click();
  assert.ok(!cardFeeC.shadowRoot.innerHTML.includes('data-section="manual-hint"'), "dismiss hides fixed_fee hint");

  // Case D: hide_manual_hints config option hides hint
  const cardOptOut = new Card();
  cardOptOut.setConfig({ hide_manual_hints: true });
  cardOptOut.hass = mkHass({ entry_id: "e-fresh-d", capabilities: ["daily", "monthly", "mitid"], cost_estimate: {} }, []);
  assert.ok(!cardOptOut.shadowRoot.innerHTML.includes('data-section="manual-hint"'), "hide_manual_hints config hides hint");

  // Case E: non-admin hides hint
  const cardNonAdmin = new Card();
  cardNonAdmin.setConfig({});
  const nonAdminHass = mkHass({ entry_id: "e-fresh-e", capabilities: ["daily", "monthly", "mitid"], cost_estimate: {} }, []);
  nonAdminHass.user = { is_admin: false };
  cardNonAdmin.hass = nonAdminHass;
  assert.ok(!cardNonAdmin.shadowRoot.innerHTML.includes('data-section="manual-hint"'), "non-admin hides manual hint");
} finally {
  global.localStorage = prevLocalStorage;
}

// 19) KMD Energi Ikast settings panel: forwardInput, save label, and non-destructive curve save.
calls = [];
const ikastSettingsCard = render({
  backend: "kmd",
  utility: "Energi Ikast",
  utility_id: "energi-ikast",
  portal_url: "https://energi-ikast.dk/",
  initial_setup_complete: true,
  bonus_temp: 0,
  penalty_temp: 37,
  tariff: {
    price_dkk_per_kwh: 0.59625,
    motivation_bonus: false,
    bonus_temp: 0,
    penalty_temp: 37,
    expected_return_by_forward_temp: [[50, 42], [70, 32]],
  },
  capabilities: ["cost", "daily", "monthly", "mitid"],
  cost_estimate: { effective_price_dkk_per_kwh: 0.5962, excludes_fixed_fees: true },
}, calls);
ikastSettingsCard.shadowRoot.getElementById("openSetupBtn").listeners.click();
const ikastWizHtml = ikastSettingsCard.shadowRoot.innerHTML;
assert.ok(ikastWizHtml.includes('id="forwardInput"'), "KMD Energi Ikast settings panel renders forwardInput");
assert.ok(ikastWizHtml.includes('id="completeNowBtn">💾 Gem indstillinger</button>'), "settings panel labels save button Gem indstillinger");
ikastSettingsCard.shadowRoot.getElementById("areaM2Input").value = "140";
ikastSettingsCard.shadowRoot.getElementById("completeNowBtn").listeners.click();
let savedPayload = calls.pop();
assert.strictEqual(savedPayload[0], "kmd_easy_energy");
assert.strictEqual(savedPayload[1], "configure_utility");
assert.strictEqual(savedPayload[2].heated_area_m2, 140);
assert.strictEqual(savedPayload[2].complete_setup, true);
assert.ok(!("bonus_temp" in savedPayload[2]) && !("penalty_temp" in savedPayload[2]), "untouched empty inputs do not overwrite dynamic curve");

// Also verify pre-populated DOM defaults (0 / 37) do not overwrite dynamic curve when untouched.
ikastSettingsCard.shadowRoot.getElementById("openSetupBtn").listeners.click();
ikastSettingsCard.shadowRoot.getElementById("bonusInput").value = "0";
ikastSettingsCard.shadowRoot.getElementById("penaltyInput").value = "37";
ikastSettingsCard.shadowRoot.getElementById("areaM2Input").value = "155";
ikastSettingsCard.shadowRoot.getElementById("completeNowBtn").listeners.click();
savedPayload = calls.pop();
assert.strictEqual(savedPayload[2].heated_area_m2, 155);
assert.ok(!("bonus_temp" in savedPayload[2]) && !("penalty_temp" in savedPayload[2]), "untouched pre-filled bonus/penalty values do not overwrite dynamic curve");

// 20) Suggested annual meter subscription button + placeholder (opt-in helper, E|Forsyning + KMD)
calls = [];
const efStdFeeCard = render({
  backend: "eforsyning",
  utility: "Hedensted Fjernvarme",
  utility_id: "hedensted-fjernvarme",
  initial_setup_complete: true,
  tariff: {
    price_dkk_per_kwh: 0.93125,
    fixed_fee_dkk_per_m2_year: 33.75,
    suggested_fixed_fee_dkk_per_year: 787.5,
    annual_fixed_fee_dkk: 0,
  },
  capabilities: ["cost", "daily", "monthly"],
  cost_estimate: { effective_price_dkk_per_kwh: 0.9312, excludes_fixed_fees: true },
}, calls);
efStdFeeCard.shadowRoot.getElementById("openSetupBtn").listeners.click();
const efFeeHtml = efStdFeeCard.shadowRoot.innerHTML;
assert.ok(efFeeHtml.includes('placeholder="Standard 787,50 kr./år (valgfri)"'), "E|Forsyning fixedYear placeholder shows suggested annual fee");
const useEfBtn = efStdFeeCard.shadowRoot.getElementById("useEfStdFixedYearBtn");
assert.ok(useEfBtn, "shows 1-click button for suggested annual meter fee when unset");
useEfBtn.listeners.click();
assert.strictEqual(efStdFeeCard.shadowRoot.getElementById("efFixedYearInput").value, "787.5");
assert.strictEqual(efStdFeeCard._wizEfFixedYear, "787.5");
efStdFeeCard.shadowRoot.getElementById("saveTariffBtn").listeners.click();
savedPayload = calls.pop();
assert.strictEqual(savedPayload[2].fixed_fee_dkk_per_year, 787.5);

// Already set fixed_fee_dkk_per_year hides the 1-click helper button
const efAlreadySetCard = render({
  backend: "eforsyning",
  utility: "Hedensted Fjernvarme",
  utility_id: "hedensted-fjernvarme",
  initial_setup_complete: true,
  tariff: {
    price_dkk_per_kwh: 0.93125,
    fixed_fee_dkk_per_year: 787.5,
    suggested_fixed_fee_dkk_per_year: 787.5,
    annual_fixed_fee_dkk: 787.5,
  },
  capabilities: ["cost", "daily", "monthly"],
  cost_estimate: { effective_price_dkk_per_kwh: 0.9312 },
}, []);
efAlreadySetCard.shadowRoot.getElementById("openSetupBtn").listeners.click();
assert.strictEqual(efAlreadySetCard.shadowRoot.getElementById("useEfStdFixedYearBtn"), null);

// KMD setup panel also renders #useStdFixedYearBtn + placeholder and saves on click
calls = [];
const kmdStdFeeCard = render({
  backend: "kmd",
  utility: "Brønderslev Forsyning",
  utility_id: "bronderslev-forsyning",
  initial_setup_complete: true,
  tariff: {
    price_dkk_per_kwh: 0.75825,
    fixed_fee_dkk_per_m2_year: 18.35,
    suggested_fixed_fee_dkk_per_year: 918.75,
    annual_fixed_fee_dkk: 0,
  },
  capabilities: ["cost", "daily", "monthly", "mitid"],
  cost_estimate: { effective_price_dkk_per_kwh: 0.7582, excludes_fixed_fees: true },
}, calls);
kmdStdFeeCard.shadowRoot.getElementById("openSetupBtn").listeners.click();
assert.ok(kmdStdFeeCard.shadowRoot.innerHTML.includes('placeholder="Standard 918,75 kr./år (valgfri)"'), "KMD fixedYear placeholder shows suggested annual fee");
kmdStdFeeCard.shadowRoot.getElementById("useStdFixedYearBtn").listeners.click();
assert.strictEqual(kmdStdFeeCard.shadowRoot.getElementById("fixedYearInput").value, "918.75");
assert.strictEqual(kmdStdFeeCard._wizFixedYear, "918.75");
kmdStdFeeCard.shadowRoot.getElementById("completeNowBtn").listeners.click();
savedPayload = calls.pop();
assert.strictEqual(savedPayload[2].fixed_fee_dkk_per_year, 918.75);

// 18) Effective price and Expected annual cost explicitly display YTD return-temp basis (DA & EN)
const ytdBasisBase = {
  backend: "eforsyning",
  data_source: "E|Forsyning",
  utility: "Odder Forsyningsselskab I/S",
  utility_id: "odder-forsyning",
  utility_status: "confirmed",
  capabilities: ["auto_sync", "cost", "daily", "monthly", "temperatures", "volume"],
  cost_estimate: {
    base_price_dkk_per_kwh: 0.8625,
    effective_price_dkk_per_kwh: 0.8729,
    adjustment_pct: 1.2,
    annual_return_temp: 35.4,
    return_temp_basis: "annual",
    annual_fixed_fee_dkk: 5705,
    forecast_annual_kwh: 12000,
    forecast_annual_dkk: 16180,
    excludes_fixed_fees: false,
  },
};
const daBasisHtml = render(ytdBasisBase, []).shadowRoot.innerHTML;
assert.ok(daBasisHtml.includes("ÅTD 35,4 °C"), "DA effective price shows YTD return temp basis");
assert.ok(daBasisHtml.includes("v/ ÅTD 35,4 °C (+1,2 %)"), "DA expected annual cost shows YTD temp & surcharge");

const enCard = new Card();
enCard.setConfig({ language: "en" });
enCard.hass = mkHass(ytdBasisBase, []);
const enBasisHtml = enCard.shadowRoot.innerHTML;
assert.ok(enBasisHtml.includes("YTD 35,4 °C") || enBasisHtml.includes("YTD 35.4 °C"), "EN effective price shows YTD return temp basis");
assert.ok(enBasisHtml.includes("at YTD 35,4 °C (+1,2 %)") || enBasisHtml.includes("at YTD 35.4 °C (+1.2 %)"), "EN expected annual cost shows YTD temp & surcharge");

// 19) E|Forsyning daily chart legend and bar tooltips show usage-day / reading-date clarity (DA & EN)
const efDailyState = {
  backend: "eforsyning",
  data_source: "E|Forsyning",
  utility: "Hornslet Fjernvarme A.m.b.a.",
  utility_id: "hornslet-fjernvarme",
  utility_status: "confirmed",
  capabilities: ["auto_sync", "daily"],
  daily: {
    month: "November 2026",
    latest_date: "2026-11-25",
    latest_complete: true,
    gennemsnit: 96,
    days: { "25": 96, "30": 42 },
  },
};
const efDailyDaHtml = render(efDailyState, []).shadowRoot.innerHTML;
assert.ok(efDailyDaHtml.includes("Forbrugsdøgn (aflæst kl. 00:00 dagen efter)"), "DA eforsyning daily chart legend explains usage day");
assert.ok(efDailyDaHtml.includes("25.: 96 kWh · aflæst 26/11"), "DA eforsyning daily tooltip includes reading date");
assert.ok(efDailyDaHtml.includes("30.: 42 kWh · aflæst 1/12"), "DA eforsyning daily tooltip rolls reading date across month end");

const efDailyEnCard = new Card();
efDailyEnCard.setConfig({ language: "en" });
efDailyEnCard.hass = mkHass(efDailyState, []);
const efDailyEnHtml = efDailyEnCard.shadowRoot.innerHTML;
assert.ok(efDailyEnHtml.includes("Usage day (read 00:00 next day)"), "EN eforsyning daily chart legend explains usage day");
assert.ok(efDailyEnHtml.includes("25.: 96 kWh · read 26/11"), "EN eforsyning daily tooltip includes reading date");

// 20) Panel legend wraps inside card boundaries and grid2 uses @container queries (#77)
assert.ok(
  efDailyDaHtml.includes("white-space: normal;") && efDailyDaHtml.includes("max-width: 100%;"),
  "panel legend spans wrap cleanly inside card boundaries"
);
assert.ok(
  !efDailyDaHtml.includes(".p-leg span { display: inline-flex; align-items: center; white-space: nowrap;"),
  "panel legend spans do not force nowrap overflow"
);
assert.ok(efDailyDaHtml.includes("container-type: inline-size;"), "card wrapper enables CSS container queries");
assert.ok(
  efDailyDaHtml.includes("@container (min-width: 768px)") && !efDailyDaHtml.includes("@media (min-width: 768px)"),
  "grid2 layout responds to card container width instead of viewport width"
);

// 21) Restbeløb vs. aconto KPI tile & aconto inputs across backends
const efStlCreditHtml = render({
  backend: "eforsyning",
  data_source: "E|Forsyning",
  utility: "Sorø Fjernvarme",
  utility_id: "soroe-fjernvarme",
  capabilities: ["auto_sync", "daily", "monthly", "settlement"],
  settlement: {
    remaining_dkk: -1240,
    status: "credit",
    expected_total_dkk: 10760,
    aconto_total_dkk: 12000,
    excludes_fixed_fees: false,
  },
}, []).shadowRoot.innerHTML;
assert.ok(efStlCreditHtml.includes('data-kpi="settlement"'), "renders settlement KPI tile");
assert.ok(efStlCreditHtml.includes('<div class="k-val good">-1.240 kr.</div>'), "negative remaining uses good class");
assert.ok(efStlCreditHtml.includes("🟢 Til gode · regning ~10.760 mod aconto 12.000 kr."), "shows credit summary");
assert.ok(!efStlCreditHtml.includes("ekskl. faste bidrag"), "full E|Forsyning bill does not mark excl. fixed fees");

const kmdStlDebitHtml = render({
  backend: "kmd",
  capabilities: ["daily", "monthly", "cost", "settlement"],
  settlement: {
    remaining_dkk: 850,
    status: "debit",
    expected_total_dkk: 12850,
    aconto_total_dkk: 12000,
    excludes_fixed_fees: true,
  },
}, []).shadowRoot.innerHTML;
assert.ok(kmdStlDebitHtml.includes('<div class="k-val bad">+850 kr.</div>'), "positive remaining uses bad class");
assert.ok(kmdStlDebitHtml.includes("🔴 Efterbetaling") && kmdStlDebitHtml.includes("(ekskl. faste bidrag)"), "shows debit + fixed fee caveat");

const hiddenStlHtml = render({
  backend: "kmd",
  capabilities: ["daily", "monthly", "cost"],
  settlement: { remaining_dkk: -500 },
}, []).shadowRoot.innerHTML;
assert.ok(!hiddenStlHtml.includes('data-kpi="settlement"'), "hidden without settlement capability");

// E|Forsyning onboarding saves efAcontoYearInput
const efCalls = [];
const efSetupCard = render({
  backend: "eforsyning",
  data_source: "E|Forsyning",
  utility: "Sorø Fjernvarme",
  utility_id: "soroe-fjernvarme",
  initial_setup_complete: false,
  annual: {},
  monthly: {},
  daily: {},
  settlement: { aconto_total_dkk: 11500 },
  capabilities: ["auto_sync", "daily"],
}, efCalls);
assert.ok(efSetupCard.shadowRoot.innerHTML.includes("Auto (11.500 kr./år fra E|Forsyning)"), "E|Forsyning aconto placeholder shows detected aconto");
efSetupCard.shadowRoot.getElementById("efAcontoYearInput").value = "13200";
efSetupCard.shadowRoot.getElementById("saveTariffBtn").listeners.click();
assert.strictEqual(efCalls.pop()[2].aconto_dkk_per_year, 13200, "efAcontoYearInput saved via configure_utility");

// Manual aconto on E|Forsyning shows 1-click reset button back to automatic 0
const efManualCard = render({
  backend: "eforsyning",
  data_source: "E|Forsyning",
  utility: "Sorø Fjernvarme",
  utility_id: "soroe-fjernvarme",
  initial_setup_complete: false,
  tariff: { aconto_dkk_per_year: 13200 },
  settlement: { source: "eforsyning_manual_aconto", remaining_dkk: 500, expected_total_dkk: 13700, aconto_total_dkk: 13200 },
  capabilities: ["auto_sync", "daily", "settlement"],
}, []);
const resetAutoBtn = efManualCard.shadowRoot.getElementById("resetEfAutoAcontoBtn");
assert.ok(resetAutoBtn, "shows 1-click reset button when manual aconto overrides E|Forsyning");
resetAutoBtn.listeners.click();
assert.strictEqual(efManualCard.shadowRoot.getElementById("efAcontoYearInput").value, "0", "1-click reset restores 0 (auto)");

// KMD onboarding: no dangerous 1-click billed shortcut; manual aconto saves cleanly + Model B hints & warnings
const kmdCalls = [];
const curYrStr = String(new Date().getFullYear());
const kmdSetupCard = render({
  backend: "kmd",
  initial_setup_complete: false,
  billing: { [`total_${curYrStr}_kr`]: 11400 },
  capabilities: ["mitid", "daily", "billing"],
}, kmdCalls);
assert.strictEqual(kmdSetupCard.shadowRoot.getElementById("useBilledAcontoBtn"), null, "1-click billed aconto shortcut removed for safety");
kmdSetupCard.shadowRoot.getElementById("acontoYearInput").value = "11400";
kmdSetupCard.shadowRoot.getElementById("completeNowBtn").listeners.click();
assert.strictEqual(kmdCalls.pop()[2].aconto_dkk_per_year, 11400, "acontoYearInput saved via completeNowBtn");

// 23) Model B guardrails: blocked hint, manual_aconto calendar note, early_period amber guard, partial fixed fees
const kmdBlockedHtml = render({
  backend: "kmd",
  capabilities: ["daily", "monthly", "cost"],
  cost_estimate: { effective_price_dkk_per_kwh: 0.668, excludes_fixed_fees: true, annual_fixed_fee_dkk: 0 },
  settlement: { source: "manual_aconto_blocked", blocked_reason: "missing_fixed_fees", aconto_total_dkk: 12000 },
  daily: { month: "Nov", days: { "1": 40 } },
}, []).shadowRoot.innerHTML;
assert.ok(kmdBlockedHtml.includes('data-hint-key="settlement_blocked"') && kmdBlockedHtml.includes("Udfyld faste bidrag ⚙️"), "shows Model B blocked fixed-fee hint");
assert.ok(!kmdBlockedHtml.includes('data-kpi="settlement"'), "hides settlement KPI while blocked");

const kmdCalendarStlHtml = render({
  backend: "kmd",
  capabilities: ["daily", "monthly", "cost", "settlement"],
  settlement: {
    remaining_dkk: -350,
    status: "credit",
    expected_total_dkk: 11650,
    aconto_total_dkk: 12000,
    excludes_fixed_fees: false,
    source: "manual_aconto",
    period_basis: "calendar_year",
    subannual_billing_period: "01.10.2026 - 31.12.2026",
  },
}, []).shadowRoot.innerHTML;
assert.ok(kmdCalendarStlHtml.includes("kalenderårs-estimat 1/1–31/12 (værket afregner 01.10.2026 - 31.12.2026)"), "manual aconto shows calendar-year and quarterly caveat");

const efEarlyHtml = render({
  backend: "eforsyning",
  data_source: "E|Forsyning",
  capabilities: ["auto_sync", "daily", "monthly", "settlement"],
  settlement: {
    remaining_dkk: -900,
    status: "credit",
    expected_total_dkk: 9100,
    aconto_total_dkk: 10000,
    excludes_fixed_fees: false,
    early_period: true,
    source: "eforsyning",
  },
}, []).shadowRoot.innerHTML;
assert.ok(efEarlyHtml.includes('<div class="k-val warn">-900 kr.</div>'), "early heating-year credit uses amber warn instead of green");
assert.ok(efEarlyHtml.includes("🟡 Tidligt i varmeåret (usikker prognose)"), "early heating-year shows uncertainty label");
assert.ok(efEarlyHtml.includes("· fra E|Forsyning"), "E|Forsyning settlement KPI notes data source");

const partialFixedHtml = render({
  backend: "eforsyning",
  capabilities: ["auto_sync", "daily", "monthly", "cost"],
  cost_estimate: {
    effective_price_dkk_per_kwh: 0.9312,
    annual_fixed_fee_dkk: 5467.5,
    excludes_fixed_fees: true,
    forecast_annual_dkk: 16642,
    forecast_annual_kwh: 12000,
  },
}, []).shadowRoot.innerHTML;
assert.ok(partialFixedHtml.includes("Inkl. delvist fast bidrag (5.468 kr./år) · mangler måler-/arealbidrag"), "partial fixed fees warn clearly in cost panel legend");

// 22) Forecast KPI renders signed delta and settlement period (#24)
const fcPeriodDaHtml = render({
  backend: "kmd",
  capabilities: ["daily", "monthly", "forecast"],
  forecast: {
    expected_kwh: 1100,
    budget_kwh: 224,
    period: "01.11.2026 - 30.11.2026",
  },
}, []).shadowRoot.innerHTML;
assert.ok(
  fcPeriodDaHtml.includes("+391% mod budget (224 kWh) · 01.11.2026 - 30.11.2026"),
  "shows signed % vs. budget and settlement period on Prognose KPI"
);

const fcEnCard = new Card();
fcEnCard.setConfig({ language: "en" });
fcEnCard.hass = mkHass({
  backend: "kmd",
  capabilities: ["daily", "monthly", "forecast"],
  forecast: {
    expected_kwh: 1100,
    budget_kwh: 224,
    period: "01.11.2026 - 30.11.2026",
  },
}, []);
const fcPeriodEnHtml = fcEnCard.shadowRoot.innerHTML;
assert.ok(
  fcPeriodEnHtml.includes("+391% vs. budget (224 kWh) · 01.11.2026 - 30.11.2026"),
  "shows English vs. budget and settlement period on Forecast KPI"
);
assert.ok(
  !fcPeriodDaHtml.includes("· graddage") && !fcPeriodEnHtml.includes("· degree-days"),
  "does not show degree-days suffix when source is not degree_day"
);

// 22b) Degree-day sourced calendar-year forecast shows graddage / degree-days suffix (#153)
const fcDdDaHtml = render({
  backend: "kmd",
  capabilities: ["daily", "monthly", "forecast"],
  forecast: {
    expected_kwh: 16375,
    budget_kwh: 16000,
    kmd_actual_kwh: 15756,
    period: "01.01.2026 - 31.12.2026",
    source: "degree_day",
  },
}, []).shadowRoot.innerHTML;
assert.ok(
  fcDdDaHtml.includes("+2% mod budget (16.000 kWh) · 01.01.2026 - 31.12.2026 · graddage"),
  "shows Danish degree-days suffix on Prognose KPI when source is degree_day"
);

const fcDdEnCard = new Card();
fcDdEnCard.setConfig({ language: "en" });
fcDdEnCard.hass = mkHass({
  backend: "kmd",
  capabilities: ["daily", "monthly", "forecast"],
  forecast: {
    expected_kwh: 16375,
    budget_kwh: 16000,
    kmd_actual_kwh: 15756,
    period: "01.01.2026 - 31.12.2026",
    source: "degree_day",
  },
}, []);
const fcDdEnHtml = fcDdEnCard.shadowRoot.innerHTML;
assert.ok(
  fcDdEnHtml.includes("+2% vs. budget (16,000 kWh) · 01.01.2026 - 31.12.2026 · degree-days"),
  "shows English degree-days suffix on Forecast KPI when source is degree_day"
);

// 24) KMD EnergyKey / Webtools 3 (Frederiksberg): cooling ΔT KPI/chart/insight + auth label + DanskForbrugCard pill
const wtHtml = render({
  utility: "Frederiksberg Forsyning",
  utility_id: "frederiksberg-forsyning",
  portal_url: "https://webtools.frb-forsyning.dk/",
  backend: "webtools",
  data_source: "KMD EnergyKey / Webtools",
  capabilities: ["auto_sync", "cooling", "cost", "daily", "forecast", "hourly", "monthly"],
  annual: { "2026": 11200 },
  monthly: { "2026": { Jan: 2100, Feb: 1850, Mar: 1500, Nov: 1400 } },
  daily: { month: "Nov 2026", total: 1400, days: { "1": 45, "2": 48, "3": 50 } },
  hourly: { kwh: Array(24).fill(1.9), days_averaged: 14, period: "nov-2026 MTD (14 dage)" },
  forecast: { expected_kwh: 11200, budget_kwh: 12400, period: "01.01.2026 - 01.11.2026" },
  cooling: {
    latest: 20.1,
    latest_date: "2026-11-18",
    annual: { "2026": 20.1 },
    monthly_2026: { Jan: 22.0, Feb: 21.5, Mar: 20.8, Nov: 19.6 },
    low_limit: 26,
    high_limit: 36,
    penalty_type: "Cooling",
    period: "01.01.2026 - 01.11.2026",
  },
  return_temp: {},
  cost_estimate: { effective_price_dkk_per_kwh: 0.62426, ytd_dkk: 6992, current_month_dkk: 874 },
}, []).shadowRoot.innerHTML;
assert.ok(wtHtml.includes('data-kpi="cooling"'), "renders dedicated Cooling ΔT KPI");
assert.ok(wtHtml.includes("❄️ Afkøling 2026") && wtHtml.includes("20,1 °C"), "renders cooling value in Danish");
assert.ok(wtHtml.includes("Under mål (26–36 °C) · ΔT"), "renders cooling below-target warning subtitle");
assert.ok(wtHtml.includes('data-section="cooling"'), "renders cooling monthly SVG panel");
assert.ok(wtHtml.includes('data-section="ins-cooling"'), "renders cooling insight card");
assert.ok(!wtHtml.includes('data-section="return-temp"'), "never renders return-temp chart on cooling-only portal");
assert.ok(!wtHtml.includes("🌡️ Returtemperatur"), "never labels cooling ΔT as Returtemperatur");
assert.ok(!wtHtml.includes('id="mitidFlowBtn"'), "Webtools does not show MitID flow");
const wtUnsyncedHtml = render({
  utility: "Frederiksberg Forsyning",
  utility_id: "frederiksberg-forsyning",
  portal_url: "https://webtools.frb-forsyning.dk/",
  backend: "webtools",
  data_source: "KMD EnergyKey / Webtools",
  capabilities: ["auto_sync"],
  annual: {},
  monthly: {},
  daily: {},
}, []).shadowRoot.innerHTML;
assert.ok(wtUnsyncedHtml.includes("Login med brugernavn og adgangskode fra Webtools (ingen MitID)"), "renders Webtools auth explainer before first sync");

const DanskForbrugCard = defined["dansk-forbrug-card"];
assert.ok(DanskForbrugCard, "dansk-forbrug-card registered");
const dfCool = new DanskForbrugCard();
dfCool.setConfig({
  heat_entity: "sensor.frb_overview",
  language: "da",
});
dfCool.hass = {
  user: { id: "u1", is_admin: true },
  states: {
    "sensor.frb_overview": {
      entity_id: "sensor.frb_overview",
      state: "11200",
      attributes: {
        utility: "Frederiksberg Forsyning",
        utility_id: "frederiksberg-forsyning",
        backend: "webtools",
        data_source: "KMD EnergyKey / Webtools",
        capabilities: ["auto_sync", "cooling", "cost", "daily", "forecast", "hourly", "monthly"],
        annual: { "2026": 11200 },
        daily: { days: { "1": 45, "2": 48 }, latest_date: "2026-11-18", latest_complete: true },
        cooling: {
          latest: 20.1,
          annual: { "2026": 20.1 },
          low_limit: 26,
          high_limit: 36,
        },
        return_temp: {},
        forecast: { expected_kwh: 11200, budget_kwh: 12400 },
        cost_estimate: { effective_price_dkk_per_kwh: 0.62426, ytd_dkk: 6992, current_month_kwh: 1400, current_month_dkk: 874 },
      },
    },
  },
  callWS: async () => ({}),
  callService: async () => {},
};
const dfCoolHtml = dfCool.shadowRoot.innerHTML;
assert.ok(dfCoolHtml.includes("❄️ Afkøling 20,1 °C"), "DanskForbrugCard header shows cooling pill");
assert.ok(dfCoolHtml.includes("pill pill-btn pill-bad"), "below-target cooling renders red pill");
assert.ok(dfCoolHtml.includes("Afkøling (ΔT):"), "DanskForbrugCard insights show Cooling ΔT line");
assert.ok(!dfCoolHtml.includes("🎯 Retur"), "DanskForbrugCard does not mix Retur into Cooling portal");

// 31) E|Forsyning auto expected return temp is NOT frozen on unrelated save, and 0-reset clears both bonus_temp & penalty_temp (#70)
calls = [];
const efAutoRetCard = render(Object.assign({}, EF_ATTRS, {
  utility: "Hornslet Fjernvarme A.m.b.a.",
  utility_id: "hornslet-fjernvarme",
  bonus_temp: 35,
  penalty_temp: 35,
  expected_return_temp: 35,
  expected_return_auto: true,
  return_temp: {
    annual: { "2026": 36.0 },
    monthly_2026: { Jan: 40.3, Jul: 33.3 },
    expected_monthly_2026: { Jan: 33.0, Jul: 39.0 },
  },
}), calls);
efAutoRetCard.shadowRoot.getElementById("openSetupBtn").listeners.click();
const efAutoRetHtml = efAutoRetCard.shadowRoot.innerHTML;
assert.ok(efAutoRetHtml.includes('id="efBonusInput"') && efAutoRetHtml.includes('placeholder="Auto (35,0 °C fra E|Forsyning)"'), "auto mode shows dynamic E|Forsyning placeholder");
assert.strictEqual(efAutoRetCard.shadowRoot.getElementById("efBonusInput").value, "", "auto mode leaves efBonusInput empty");
assert.ok(efAutoRetHtml.includes('id="efBonusInput" type="number" step="0.5" value=""'), "auto mode renders empty value attribute on efBonusInput");
assert.strictEqual(efAutoRetCard.shadowRoot.getElementById("resetEfAutoRetBtn"), null, "auto mode hides resetEfAutoRetBtn");
efAutoRetCard.shadowRoot.getElementById("efAreaM2Input").value = "170";
efAutoRetCard.shadowRoot.getElementById("saveTariffBtn").listeners.click();
let autoSavePayload = calls.pop()[2];
assert.strictEqual(autoSavePayload.heated_area_m2, 170, "saves heated_area_m2");
assert.strictEqual(autoSavePayload.bonus_temp, undefined, "does not freeze bonus_temp when unchanged in auto mode");
assert.strictEqual(autoSavePayload.penalty_temp, undefined, "does not freeze penalty_temp when unchanged in auto mode");

calls = [];
const efOverrideRetCard = render(Object.assign({}, EF_ATTRS, {
  utility: "Hornslet Fjernvarme A.m.b.a.",
  utility_id: "hornslet-fjernvarme",
  bonus_temp: 35.2,
  penalty_temp: 40,
  expected_return_temp: 35,
  expected_return_auto: false,
  return_temp: {
    annual: { "2026": 36.0 },
    monthly_2026: { Jan: 40.3, Jul: 33.3 },
    expected_monthly_2026: { Jan: 33.0, Jul: 39.0 },
  },
}), calls);
efOverrideRetCard.shadowRoot.getElementById("openSetupBtn").listeners.click();
const efOverrideHtml = efOverrideRetCard.shadowRoot.innerHTML;
assert.ok(efOverrideHtml.includes('id="efBonusInput" type="number" step="0.5" value="35.2"'), "override mode shows saved bonus_temp");
assert.ok(efOverrideHtml.includes('id="efPenaltyInput" type="number" step="0.5" value="40"'), "override mode shows saved penalty_temp");
assert.ok(efOverrideHtml.includes('id="resetEfAutoRetBtn"'), "override mode shows 1-click auto reset button");

// Saving unrelated field while pre-filled override values are untouched must not re-send them
efOverrideRetCard.shadowRoot.getElementById("efBonusInput").value = "35.2";
efOverrideRetCard.shadowRoot.getElementById("efPenaltyInput").value = "40";
efOverrideRetCard.shadowRoot.getElementById("efAreaM2Input").value = "175";
efOverrideRetCard.shadowRoot.getElementById("saveTariffBtn").listeners.click();
let overrideUnchangedPayload = calls.pop()[2];
assert.strictEqual(overrideUnchangedPayload.heated_area_m2, 175);
assert.strictEqual(overrideUnchangedPayload.bonus_temp, undefined, "does not re-send untouched bonus_temp");
assert.strictEqual(overrideUnchangedPayload.penalty_temp, undefined, "does not re-send untouched penalty_temp");

// 1-click reset button sends both bonus_temp: 0 and penalty_temp: 0
efOverrideRetCard.shadowRoot.getElementById("openSetupBtn").listeners.click();
efOverrideRetCard.shadowRoot.getElementById("resetEfAutoRetBtn").listeners.click();
assert.strictEqual(efOverrideRetCard.shadowRoot.getElementById("efBonusInput").value, "0");
assert.strictEqual(efOverrideRetCard.shadowRoot.getElementById("efPenaltyInput").value, "0");
efOverrideRetCard.shadowRoot.getElementById("saveTariffBtn").listeners.click();
let resetBtnPayload = calls.pop()[2];
assert.strictEqual(resetBtnPayload.bonus_temp, 0, "1-click reset sends bonus_temp: 0");
assert.strictEqual(resetBtnPayload.penalty_temp, 0, "1-click reset sends penalty_temp: 0");

// Manually typing 0 in both fields when allowBonus === true sends both bonus_temp: 0 and penalty_temp: 0
efOverrideRetCard.shadowRoot.getElementById("openSetupBtn").listeners.click();
efOverrideRetCard.shadowRoot.getElementById("efBonusInput").value = "0";
efOverrideRetCard.shadowRoot.getElementById("efPenaltyInput").value = "0";
efOverrideRetCard.shadowRoot.getElementById("saveTariffBtn").listeners.click();
let manualZeroPayload = calls.pop()[2];
assert.strictEqual(manualZeroPayload.bonus_temp, 0, "manual 0 sends bonus_temp: 0");
assert.strictEqual(manualZeroPayload.penalty_temp, 0, "manual 0 sends penalty_temp: 0");

// 32) Verdo Selvbetjening: MitID onboarding + synced cooling (ΔT), AND Email+Password mode
calls = [];
const vdMitidUnsynced = render({
  backend: "verdo",
  utility: "Verdo Varme (Randers)",
  utility_id: "verdo-randers",
  entry_id: "e_vd",
  portal_url: "https://selvbetjening.verdo.dk/",
  data_source: "Verdo Selvbetjening",
  initial_setup_complete: false,
  capabilities: ["mitid", "reminder"],
  annual: {},
  monthly: {},
  daily: {},
}, calls);
const vdMitidUnsyncedHtml = vdMitidUnsynced.shadowRoot.innerHTML;
assert.ok(vdMitidUnsyncedHtml.includes("Førstegangsopsætning — Verdo Varme (Randers)"), "Verdo MitID shows utility onboarding title");
assert.ok(vdMitidUnsyncedHtml.includes("1. Indtast dit MitID Bruger-ID"), "Verdo MitID step 1 omits KMD utility dropdown heading");
assert.ok(vdMitidUnsyncedHtml.includes('id="mitidUserInput"') && vdMitidUnsyncedHtml.includes('id="startMitidBtn"'), "Verdo MitID renders MitID inputs");
for (const forbidden of ['id="utilSel"', 'id="portalUrlInput"', 'id="manualTokenInput"', 'id="saveTokenBtn"', 'id="bonusInput"', 'id="penaltyInput"']) {
  assert.ok(!vdMitidUnsyncedHtml.includes(forbidden), `Verdo MitID hides ${forbidden}`);
}
const origSetTimeout = global.setTimeout;
global.setTimeout = () => 0;
try {
  vdMitidUnsynced.shadowRoot.getElementById("mitidUserInput").value = "demo-mitid";
  vdMitidUnsynced.shadowRoot.getElementById("startMitidBtn").listeners.click();
} finally {
  global.setTimeout = origSetTimeout;
}
assert.strictEqual(calls.length, 1, "startMitidBtn triggers configure_utility");
assert.strictEqual(calls[0][0], "kmd_easy_energy");
assert.strictEqual(calls[0][1], "configure_utility");
const vdStartPayload = calls[0][2];
assert.strictEqual(vdStartPayload.entry_id, "e_vd", "passes entry_id");
assert.strictEqual(vdStartPayload.mitid_username, "demo-mitid", "passes mitid_username");
assert.strictEqual(vdStartPayload.start_sync, true, "requests start_sync");
assert.strictEqual(vdStartPayload.utility_id, undefined, "does not overwrite utility_id");
assert.strictEqual(vdStartPayload.portal_url, undefined, "does not overwrite portal_url");

const vdMitidSynced = render({
  backend: "verdo",
  utility: "Verdo Varme (Randers)",
  utility_id: "verdo-randers",
  entry_id: "e_vd",
  portal_url: "https://selvbetjening.verdo.dk/",
  data_source: "Verdo Selvbetjening",
  capabilities: ["cooling", "cost", "daily", "hourly", "mitid", "monthly", "reminder", "volume"],
  annual: { "2026": 8200 },
  monthly: { "2026": { Jan: 1400, Nov: 900 } },
  daily: { month: "Nov 2026", total: 900, days: { "1": 30, "2": 32 } },
  hourly: { kwh: Array(24).fill(1.5), days_averaged: 7 },
  cooling: { latest: 33.4, latest_date: "2026-11-30", annual: { "2026": 33.4 }, monthly_2026: { Nov: 33.4 }, low_limit: 25, penalty_type: "cooling" },
  return_temp: {},
  cost_estimate: { effective_price_dkk_per_kwh: 0.5963, ytd_dkk: 4890, current_month_dkk: 537 },
}, []);
const vdMitidSyncedHtml = vdMitidSynced.shadowRoot.innerHTML;
assert.ok(vdMitidSyncedHtml.includes('data-kpi="cooling"'), "Verdo renders cooling KPI");
assert.ok(vdMitidSyncedHtml.includes('data-section="cooling"'), "Verdo renders cooling section");
assert.ok(vdMitidSyncedHtml.includes('data-section="ins-cooling"'), "Verdo renders cooling insight");
assert.ok(vdMitidSyncedHtml.includes('data-section="hourly"'), "Verdo renders hourly section");
assert.ok(vdMitidSyncedHtml.includes("Data fra Verdo Selvbetjening"), "Verdo MitID shows data source note");
assert.ok(!vdMitidSyncedHtml.includes('data-section="return-temp"'), "Verdo never renders return-temp chart");
assert.ok(!vdMitidSyncedHtml.includes("🌡️ Returtemperatur"), "Verdo never renders Returtemperatur heading");
assert.ok(!vdMitidSyncedHtml.includes('id="fbGithubBtn"'), "Confirmed Verdo Randers hides pending feedback button");
const vdMitidPending = render({
  backend: "verdo",
  utility: "Verdo Test",
  utility_id: "verdo-pending-test",
  utility_status: "pending_test",
  entry_id: "e_vd_pending",
  portal_url: "https://selvbetjening.verdo.dk/",
  data_source: "Verdo Selvbetjening",
  capabilities: ["cooling", "cost", "daily", "hourly", "mitid", "monthly", "reminder", "volume"],
  annual: { "2026": 8200 },
}, []);
const origWindowOpen = global.window.open;
let openedUrl = "";
global.window.open = (u) => { openedUrl = u; };
try {
  vdMitidPending.shadowRoot.getElementById("fbGithubBtn").listeners.click();
  assert.ok(decodeURIComponent(openedUrl).includes("Verdo Selvbetjening (MitID)"), "Verdo MitID feedback report shows MitID auth method");
} finally {
  global.window.open = origWindowOpen;
}

const vdPwUnsyncedHtml = render({
  backend: "verdo",
  utility: "Verdo Varme (Herning)",
  utility_id: "verdo-herning",
  entry_id: "e_vd",
  portal_url: "https://selvbetjening.verdo.dk/",
  data_source: "Verdo Selvbetjening",
  capabilities: ["auto_sync"],
  annual: {},
  monthly: {},
  daily: {},
}, []).shadowRoot.innerHTML;
assert.ok(vdPwUnsyncedHtml.includes("Login med e-mail og adgangskode fra Verdo Selvbetjening (ingen MitID)"), "Verdo password unsynced shows non-MitID explainer");
assert.ok(!vdPwUnsyncedHtml.includes('id="mitidUserInput"') && !vdPwUnsyncedHtml.includes('id="startMitidBtn"'), "Verdo password hides MitID wizard");

calls = [];
const vdPwSynced = render({
  backend: "verdo",
  utility: "Verdo Varme (Herning)",
  utility_id: "verdo-herning",
  entry_id: "e_vd",
  portal_url: "https://selvbetjening.verdo.dk/",
  data_source: "Verdo Selvbetjening",
  capabilities: ["auto_sync", "cooling", "cost", "daily", "hourly", "monthly", "volume"],
  annual: { "2026": 8200 },
  monthly: { "2026": { Jan: 1400, Nov: 900 } },
  daily: { month: "Nov 2026", total: 900, days: { "1": 30, "2": 32 } },
  hourly: { kwh: Array(24).fill(1.5), days_averaged: 7 },
  cooling: { latest: 33.4, latest_date: "2026-11-30", annual: { "2026": 33.4 }, monthly_2026: { Nov: 33.4 }, low_limit: 25, penalty_type: "cooling" },
  return_temp: {},
  cost_estimate: { effective_price_dkk_per_kwh: 0.42, ytd_dkk: 3444, current_month_dkk: 378 },
}, calls);
const vdPwSyncedHtml = vdPwSynced.shadowRoot.innerHTML;
assert.ok(vdPwSyncedHtml.includes("Data fra Verdo Selvbetjening"), "Verdo password synced shows data source note");
assert.ok(!vdPwSyncedHtml.includes("MitID"), "Verdo password mode hides all MitID wording");
assert.ok(vdPwSyncedHtml.includes("✅ Bekræftet"), "verdo-herning shows confirmed badge");
assert.strictEqual(vdPwSynced.shadowRoot.getElementById("fbGithubBtn"), null, "confirmed verdo-herning hides pending feedback bar");
vdPwSynced.shadowRoot.getElementById("syncBtn").listeners.click();
assert.deepStrictEqual(calls.pop(), ["kmd_easy_energy", "sync", { entry_id: "e_vd" }], "Verdo password syncBtn calls sync");

const vdRandersPwSynced = render({
  backend: "verdo",
  utility: "Verdo Varme (Randers)",
  utility_id: "verdo-randers",
  entry_id: "e_vd_r",
  portal_url: "https://selvbetjening.verdo.dk/",
  data_source: "Verdo Selvbetjening",
  capabilities: ["auto_sync", "cooling", "cost", "daily", "hourly", "monthly", "volume"],
  annual: { "2026": 8200 },
  monthly: { "2026": { Jan: 1400, Nov: 900 } },
  daily: { month: "Nov 2026", total: 900, days: { "1": 30, "2": 32 } },
  hourly: { kwh: Array(24).fill(1.5), days_averaged: 7 },
  cooling: { latest: 33.4, latest_date: "2026-11-30", annual: { "2026": 33.4 }, monthly_2026: { Nov: 33.4 }, low_limit: 25, penalty_type: "cooling" },
  return_temp: {},
  cost_estimate: { effective_price_dkk_per_kwh: 0.5963, ytd_dkk: 4890, current_month_dkk: 537 },
}, []);
assert.ok(vdRandersPwSynced.shadowRoot.innerHTML.includes("✅ Bekræftet"), "verdo-randers shows confirmed badge");
assert.strictEqual(vdRandersPwSynced.shadowRoot.getElementById("fbGithubBtn"), null, "confirmed verdo-randers hides pending feedback bar");

const vdPwPending = render({
  backend: "verdo",
  utility: "Verdo Test",
  utility_id: "verdo-pending-pw",
  utility_status: "pending_test",
  entry_id: "e_vd_pw_pending",
  portal_url: "https://selvbetjening.verdo.dk/",
  data_source: "Verdo Selvbetjening",
  capabilities: ["auto_sync", "cooling", "cost", "daily", "hourly", "monthly", "volume"],
  annual: { "2026": 8200 },
}, []);
let openedPwUrl = "";
global.window.open = (u) => { openedPwUrl = u; };
try {
  vdPwPending.shadowRoot.getElementById("fbGithubBtn").listeners.click();
  assert.ok(decodeURIComponent(openedPwUrl).includes("Verdo Selvbetjening (E-mail + adgangskode)"), "Verdo password feedback report shows password auth method");
} finally {
  global.window.open = origWindowOpen;
}

// 33) Issue #124: E|Forsyning daily visuals, cooling KPI alongside return temp, expected curves, and daily temp correlation (DA & EN)
const ef124Attrs = {
  backend: "eforsyning",
  data_source: "E|Forsyning",
  utility: "Solrød Fjernvarme",
  utility_id: "eforsyning-custom",
  portal_url: "https://eforsyning.dk/solrodfjernvarme/",
  forward_temp: 69.0,
  forward_temp_source: "meter",
  expected_return_temp: 37.0,
  expected_return_auto: true,
  capabilities: [
    "auto_sync", "cooling", "cost", "daily", "expected_energy",
    "expected_return", "expected_volume", "forward_temp", "monthly",
    "temperatures", "volume",
  ],
  monthly: { "2026": { Jan: 1800, Nov: 950 } },
  daily: {
    month: "November 2026",
    latest_date: "2026-11-04",
    latest_complete: true,
    gennemsnit: 28,
    days: { "1": 25, "2": 30, "3": 29, "4": 28 },
    expected_days: { "1": 27, "2": 29, "3": 31, "4": 30 },
  },
  daily_m3: {
    month: "November 2026",
    latest_date: "2026-11-04",
    total: 2.4,
    days: { "1": 0.6, "2": 0.7, "3": 0.55, "4": 0.55 },
    expected_days: { "1": 0.65, "2": 0.68, "3": 0.6, "4": 0.58 },
  },
  return_temp: {
    annual: { "2026": 32.0 },
    forward_annual: { "2026": 69.0 },
    monthly_2026: { Jan: 33.0, Nov: 31.5 },
    forward_monthly_2026: { Jan: 71.0, Nov: 68.0 },
    expected_monthly_2026: { Jan: 37.0, Nov: 36.5 },
  },
  cooling: {
    latest: 37.0,
    annual: { "2026": 37.0 },
    daily_days: { "1": 38.0, "2": 37.5, "3": 36.5, "4": 37.0 },
  },
  latest_reading: {
    date: "2026-11-04",
    kwh: 28.0,
    m3: 0.55,
    expected_kwh: 30.0,
    expected_m3: 0.58,
    temp_forward: 69.0,
    temp_return: 32.0,
    cooling: 37.0,
  },
  cost_estimate: {
    effective_price_dkk_per_kwh: 0.8,
    latest_day_dkk: 22,
    latest_day_kwh: 28,
    latest_day_label: "4. November 2026",
    current_month_dkk: 90,
    ytd_dkk: 2200,
  },
  insights: {
    baseload_kwh_mo: 150,
    daily_temp_corr: {
      days: 15,
      heating_days: 15,
      r2_pct: 92.4,
      reliable: true,
      slope_kwh_per_c: 2.4,
      dkk_per_deg_c: 1.92,
      intercept_at_0c: 55.0,
      fit_line: [[0.0, 55.0], [10.0, 31.0]],
      latest_day: { date: "2026-11-04", temp_c: 6.5, kwh: 28.0, expected_kwh: 39.4, diff_pct: -28.9 },
      points: Array.from({ length: 15 }, (_, idx) => [`2026-10-${String(idx + 10).padStart(2, "0")}`, idx, 55 - 2.4 * idx]),
    },
  },
};
const ef124DaHtml = render(ef124Attrs, []).shadowRoot.innerHTML;
const ef124Secs = sections(ef124DaHtml);
for (const reqSec of ["temp-profile", "daily-volume", "temp-correlation", "daily", "ins-temp-corr", "ins-temp"]) {
  assert.ok(ef124Secs.includes(reqSec), `issue #124 DA renders ${reqSec}`);
}
assert.ok(!ef124Secs.includes("ins-cooling"), "does not duplicate separate ins-cooling when ins-temp shows forward & ΔT");
assert.ok(ef124DaHtml.includes('data-kpi="cooling"'), "renders Cooling KPI alongside Return Temp KPI");
assert.ok(ef124DaHtml.includes("Fremløb 69,0 °C − Retur 32,0 °C"), "Cooling KPI subtitle shows forward − return");
assert.ok(ef124DaHtml.includes('data-role="forward-temp-line"') && ef124DaHtml.includes('data-role="return-temp-line"'), "temp-profile draws forward and return curves");
assert.ok(ef124DaHtml.includes('data-role="expected-m3-curve"'), "daily-volume draws expected m³ curve");
assert.ok(ef124DaHtml.includes('data-role="expected-kwh-curve"'), "daily chart draws expected kWh curve");
assert.ok(ef124DaHtml.includes('data-role="temp-corr-line"'), "temp-correlation scatter plot draws heating signature trendline");
assert.ok(ef124DaHtml.includes("+2,4 kWh/dag pr. °C koldere (R² 92%)"), "DA daily temp correlation insight headline");
assert.ok(ef124DaHtml.includes("0,55 m³") && ef124DaHtml.includes("forv. 30 kWh"), "latest-day cost KPI shows m³ and expected kWh");

const ef124EnCard = new Card();
ef124EnCard.setConfig({ language: "en" });
ef124EnCard.hass = mkHass(ef124Attrs, []);
const ef124EnHtml = ef124EnCard.shadowRoot.innerHTML;
assert.ok(ef124EnHtml.includes("+2.4 kWh/day per °C colder (R² 92%)") || ef124EnHtml.includes("+2,4 kWh/day per °C colder (R² 92%)"), "EN daily temp correlation insight headline");
assert.ok(ef124EnHtml.includes("Forward 69,0 °C − Return 32,0 °C") || ef124EnHtml.includes("Forward 69.0 °C − Return 32.0 °C"), "EN Cooling KPI subtitle");

// Daily-mode fallback for temp-profile when fewer than 2 months exist
const ef124DailyOnlyTempHtml = render(Object.assign({}, ef124Attrs, {
  return_temp: {
    annual: { "2026": 32.0 },
    monthly_2026: { Nov: 32.0 },
    forward_monthly_2026: { Nov: 69.0 },
    daily_forward: { "1": 70.0, "2": 68.5, "3": 69.0 },
    daily_return: { "1": 31.0, "2": 32.0, "3": 31.5 },
    daily_expected: { "1": 37.0, "2": 36.5, "3": 37.0 },
  },
}), []).shadowRoot.innerHTML;
assert.ok(sections(ef124DailyOnlyTempHtml).includes("temp-profile"), "temp-profile falls back to daily readings when <2 months exist");
assert.ok(ef124DailyOnlyTempHtml.includes('data-role="forward-temp-line"'), "daily temp-profile draws forward line");

// Users WITHOUT #124 data (even legacy without capabilities) must see ZERO extra graphs
const minimalNo124Html = render({
  backend: "kmd",
  annual: { "2026": 5000 },
  monthly: { "2026": { Jan: 900, Nov: 600 } },
  daily: { month: "Nov 2026", days: { "1": 20, "2": 22 }, gennemsnit: 21, latest_complete: true, latest_date: "2026-11-02" },
  return_temp: { annual: { "2026": 33.0 }, monthly_2026: { Jan: 33.0, Nov: 32.0 } },
  insights: { temp_r2_pct: 88, temp_r2_reliable: true },
}, []).shadowRoot.innerHTML;
const minimalSecs = sections(minimalNo124Html);
for (const hidden of ["temp-profile", "daily-volume", "temp-correlation"]) {
  assert.ok(!minimalSecs.includes(hidden), `user without #124 data never sees ${hidden}`);
}
assert.ok(!minimalNo124Html.includes('data-role="expected-kwh-curve"'), "no expected-kwh-curve without expected data");
assert.ok(!minimalNo124Html.includes('data-role="expected-m3-curve"'), "no expected-m3-curve without expected data");
assert.ok(!minimalNo124Html.includes('data-kpi="cooling"'), "no cooling KPI without cooling data");

// 25) Forecast annual cost KPI label clarity + billing sanity-check when fixed fees are missing
{
  const billsExceedState = {
    entry_id: "e-bills-exceed",
    backend: "kmd",
    utility: "Kredsløb",
    utility_id: "kredslob",
    utility_status: "confirmed",
    capabilities: ["billing", "cost", "daily", "monthly"],
    annual: { "2026": 13218 },
    billing: { total_2026_kr: 14780.82, saldo_kr: 0, last_bill_date: "02.11.2026" },
    tariff: { price_dkk_per_kwh: 0.668, annual_fixed_fee_dkk: 0 },
    cost_estimate: {
      base_price_dkk_per_kwh: 0.668,
      effective_price_dkk_per_kwh: 0.668,
      ytd_dkk: 8830,
      forecast_annual_kwh: 14378.2,
      forecast_annual_dkk: 9605,
      annual_fixed_fee_dkk: 0,
      excludes_fixed_fees: true,
    },
  };
  const daWarnHtml = render(billsExceedState, []).shadowRoot.innerHTML;
  assert.ok(daWarnHtml.includes("Forventet varmeudgift (ekskl. faste)"), "DA label clarifies forecast excludes fixed fees");
  assert.ok(daWarnHtml.includes('data-section="manual-hint" data-hint-key="fixed_fee_bills"'), "shows fixed_fee_bills hint when bills exceed variable forecast");
  assert.ok(daWarnHtml.includes("regninger allerede 14.781 kr. — mangler faste bidrag"), "KPI subtitle flags that bills already exceed variable forecast");

  const enWarnCard = new Card();
  enWarnCard.setConfig({ language: "en" });
  enWarnCard.hass = mkHass(billsExceedState, []);
  const enWarnHtml = enWarnCard.shadowRoot.innerHTML;
  assert.ok(enWarnHtml.includes("Expected heat cost (excl. fixed)"), "EN label clarifies forecast excludes fixed fees");
  assert.ok(enWarnHtml.includes('data-section="manual-hint" data-hint-key="fixed_fee_bills"'), "EN shows fixed_fee_bills hint");

  // Partial fixed fee gets partial label
  const partialHtml = render(Object.assign({}, billsExceedState, {
    cost_estimate: Object.assign({}, billsExceedState.cost_estimate, {
      annual_fixed_fee_dkk: 1060,
      forecast_annual_dkk: 10665,
      excludes_fixed_fees: true,
    }),
  }), []).shadowRoot.innerHTML;
  assert.ok(partialHtml.includes("Forventet årsudgift (delvise faste)"), "partial fixed fee uses partial label");

  // Once fixed fees are complete, label switches back to Forventet årsudgift and billing warning disappears
  const completeHtml = render(Object.assign({}, billsExceedState, {
    cost_estimate: Object.assign({}, billsExceedState.cost_estimate, {
      annual_fixed_fee_dkk: 4860,
      forecast_annual_dkk: 14465,
      excludes_fixed_fees: false,
    }),
  }), []).shadowRoot.innerHTML;
  assert.ok(completeHtml.includes("Forventet årsudgift"), "complete fixed fee restores Forventet årsudgift label");
  assert.ok(!completeHtml.includes("fixed_fee_bills"), "complete fixed fee hides fixed_fee_bills hint");
  assert.ok(!completeHtml.includes("mangler faste bidrag"), "complete fixed fee hides inline billing warning");

  // Portal-sourced fixed fees show "fra værket" in legend and keep BBR area in placeholder (not manual input value)
  const portalCard = render({
    entry_id: "e-portal-fixed",
    backend: "eforsyning",
    data_source: "E|Forsyning",
    utility: "Middelfart Fjernvarme",
    utility_id: "middelfart-fjernvarme",
    utility_status: "confirmed",
    capabilities: ["auto_sync", "cost", "daily", "monthly"],
    tariff: {
      price_dkk_per_kwh: 0.705,
      fixed_fee_dkk_per_m2_year: 20.0,
      heated_area_m2: 148.0,
      heated_area_source: "portal",
      annual_fixed_fee_dkk: 3460.0,
      fixed_fee_source: "portal",
    },
    cost_estimate: {
      base_price_dkk_per_kwh: 0.705,
      effective_price_dkk_per_kwh: 0.705,
      forecast_annual_kwh: 12000,
      forecast_annual_dkk: 11920,
      annual_fixed_fee_dkk: 3460.0,
      excludes_fixed_fees: false,
    },
  }, []);
  const portalHtml = portalCard.shadowRoot.innerHTML;
  assert.ok(portalHtml.includes("Inkl. fast bidrag (3.460 kr./år fra værket)"), "portal fixed fee legend attributes utility source");
  portalCard.shadowRoot.getElementById("openSetupBtn").listeners.click();
  const portalSetupHtml = portalCard.shadowRoot.innerHTML;
  assert.ok(portalSetupHtml.includes('placeholder="Auto (148 m² fra værket)"'), "portal BBR area shown as placeholder instead of overwriting manual input");
  assert.strictEqual(portalCard.shadowRoot.getElementById("efAreaM2Input").value, "", "portal BBR area leaves manual input value empty");
}

// 16) Forsyning Online (#155): non-dismissible beta feedback bar in Probe-Mode & Data Mode, hidden once Confirmed.
{
  const foBase = {
    backend: "forsyningonline",
    data_source: "Forsyning Online",
    utility: "Guldborgsund Forsyning",
    utility_id: "guldborgsund-forsyning",
    portal_url: "https://forsyningonline.dk/guldborgsund/login",
    auto_sync: true,
    auto_sync_hour: 6,
  };
  // (a) Probe-Mode (no data yet, probe_only=true)
  const foProbe = render(Object.assign({}, foBase, {
    utility_status: "pending_test",
    initial_setup_complete: false,
    annual: {}, monthly: {}, daily: {}, hourly: {},
    capabilities: ["auto_sync"],
    beta_probe: {
      issue_number: 155,
      probe_only: true,
      requests_last_sync: 4,
      counts: { annual_years: 0, monthly_months: 0, daily_rows: 0, hourly_points: 0 },
      summary_text: "Forsyning Online probe (#155) | mode=probe_only",
    },
  }), []);
  const probeHtml = foProbe.shadowRoot.innerHTML;
  assert.ok(probeHtml.includes('data-section="beta-feedback-required"'), "probe mode renders required beta banner");
  assert.ok(probeHtml.includes('id="betaCopyLogBtn"') && probeHtml.includes('id="betaOpenIssueBtn"'), "probe mode renders copy & open #155 buttons");
  assert.ok(probeHtml.includes("Forsyning Online probe (#155) | mode=probe_only"), "probe mode renders sanitized summary preview");
  assert.ok(!probeHtml.includes("dismissBeta"), "beta banner has no dismiss button");

  // (b) Data Mode (unconfirmed, hasData=true) -> keeps required banner, omits duplicate .fb-bar
  const foData = render(Object.assign({}, foBase, {
    utility_status: "pending_test",
    initial_setup_complete: true,
    annual: { "2026": 4500 },
    monthly: { "2026": { Jan: 600 } },
    daily: { days: { "1": 15 }, month: "Dec 2026", total: 15, gennemsnit: 15 },
    capabilities: ["auto_sync", "daily", "monthly"],
    beta_probe: {
      issue_number: 155,
      probe_only: false,
      requests_last_sync: 7,
      counts: { annual_years: 1, monthly_months: 1, daily_rows: 1, hourly_points: 0 },
      summary_text: "Forsyning Online probe (#155) | mode=data_extracted",
    },
  }), []);
  const dataHtml = foData.shadowRoot.innerHTML;
  assert.ok(dataHtml.includes('data-section="beta-feedback-required"'), "data mode keeps required beta banner");
  assert.ok(!dataHtml.includes('class="fb-bar"'), "duplicate soft fb-bar suppressed when required banner is visible");

  // (c) Confirmed Mode -> hides required banner
  const foConfirmed = render(Object.assign({}, foBase, {
    utility_status: "confirmed",
    initial_setup_complete: true,
    annual: { "2026": 4500 },
    monthly: { "2026": { Jan: 600 } },
    daily: { days: { "1": 15 }, month: "Dec 2026", total: 15, gennemsnit: 15 },
    capabilities: ["auto_sync", "daily", "monthly"],
  }), []);
  assert.ok(!foConfirmed.shadowRoot.innerHTML.includes('data-section="beta-feedback-required"'), "confirmed mode hides required beta banner");
}

// HA 2027.1 Heat Energy Dashboard guide in settings modal (MitID + E|Forsyning)
{
  const origWinAdd = global.window.addEventListener;
  const origWinRemove = global.window.removeEventListener;
  const winKeydowns = new Set();
  try {
    global.window.addEventListener = (ev, fn) => { if (ev === "keydown") winKeydowns.add(fn); };
    global.window.removeEventListener = (ev, fn) => { if (ev === "keydown") winKeydowns.delete(fn); };
    for (const [label, backend, caps] of [
      ["kmd", "kmd", ["mitid", "daily", "monthly", "cost"]],
      ["eforsyning", "eforsyning", ["auto_sync", "daily", "monthly", "cost"]],
    ]) {
      const hass = mkHass({
        backend,
        utility_id: backend === "kmd" ? "kredslob" : "eforsyning-custom",
        utility_status: "confirmed",
        entry_id: "01TESTENTRYID",
        initial_setup_complete: true,
        energy_statistic_id: "kmd_easy_energy:energy_01testentryid",
        cost_statistic_id: "kmd_easy_energy:cost_01testentryid",
        annual: { "2026": 12000 },
        monthly: { "2026": { Jan: 1500 } },
        daily: { days: { "1": 40 }, month: "Dec 2026", total: 40, gennemsnit: 40 },
        capabilities: caps,
      }, []);
      hass.user = { is_admin: true };
      hass.states["sensor.kredslob_monthly_fixed_fee"] = { entity_id: "sensor.kredslob_monthly_fixed_fee", state: "88.33", attributes: { unit_of_measurement: "DKK/month" } };
      hass.states["sensor.kredslob_annual_fixed_fee"] = { entity_id: "sensor.kredslob_annual_fixed_fee", state: "1060.0", attributes: { unit_of_measurement: "DKK/year" } };
      const card = new Card();
      card.setConfig({});
      card.hass = hass;
      card.shadowRoot.getElementById("openSetupBtn")?.click();
      assert.strictEqual(typeof card._onSetupEscKey, "function", `${label}: opening settings attaches Escape listener`);
      assert.ok(winKeydowns.has(card._onSetupEscKey), `${label}: Escape listener registered on window`);
      const html = card.shadowRoot.innerHTML;
      assert.ok(html.includes('data-section="energy-dashboard-guide"'), `${label}: settings shows HA 2027.1 energy guide`);
      assert.ok(html.includes("kmd_easy_energy:energy_01testentryid"), `${label}: guide shows energy statistic id`);
      assert.ok(html.includes("kmd_easy_energy:cost_01testentryid"), `${label}: guide shows cost statistic id`);
      assert.ok(html.includes("sensor.kredslob_monthly_fixed_fee"), `${label}: guide shows monthly fixed fee entity`);
      assert.ok(html.includes("sensor.kredslob_annual_fixed_fee"), `${label}: guide shows annual fixed fee entity`);
      assert.ok(html.includes('data-nav="/energy/heat"'), `${label}: guide links to /energy/heat`);
      assert.ok(html.includes('data-nav="/config/energy"'), `${label}: guide links to /config/energy`);
      assert.ok(html.includes("udfyld boligareal / abonnement ovenfor"), `${label}: zero fixed fee shows inline hint`);
      assert.ok(!html.includes("opacity:.85"), `${label}: no low-opacity span inside muted .ob-note`);

      const navHeatBtn = card.shadowRoot.querySelector('[data-nav="/energy/heat"]');
      assert.ok(navHeatBtn, `${label}: /energy/heat nav button exists`);
      navHeatBtn.click();
      assert.strictEqual(card._setupOpen, false, `${label}: clicking [data-nav] closes settings modal`);
      assert.strictEqual(card._onSetupEscKey, null, `${label}: clicking [data-nav] detaches Escape listener`);
      assert.strictEqual(winKeydowns.size, 0, `${label}: clicking [data-nav] removes Escape listener from window`);
    }
  } finally {
    if (origWinAdd === undefined) delete global.window.addEventListener;
    else global.window.addEventListener = origWinAdd;
    if (origWinRemove === undefined) delete global.window.removeEventListener;
    else global.window.removeEventListener = origWinRemove;
  }

  // Without "cost" capability, cost_statistic_id is omitted; positive fixed fee hides inline hint.
  const noCostHass = mkHass({
    backend: "kmd",
    utility_id: "kredslob",
    utility_status: "confirmed",
    entry_id: "01TESTENTRYID",
    initial_setup_complete: true,
    energy_statistic_id: "kmd_easy_energy:energy_01testentryid",
    cost_statistic_id: "kmd_easy_energy:cost_01testentryid",
    tariff: { annual_fixed_fee_dkk: 1060 },
    annual: { "2026": 12000 },
    monthly: { "2026": { Jan: 1500 } },
    daily: { days: { "1": 40 }, month: "Dec 2026", total: 40, gennemsnit: 40 },
    capabilities: ["mitid", "daily", "monthly"],
  }, []);
  noCostHass.user = { is_admin: true };
  noCostHass.states["sensor.kredslob_monthly_fixed_fee"] = { entity_id: "sensor.kredslob_monthly_fixed_fee", state: "88.33", attributes: { unit_of_measurement: "DKK/month" } };
  const noCostCard = new Card();
  noCostCard.setConfig({});
  noCostCard.hass = noCostHass;
  noCostCard.shadowRoot.getElementById("openSetupBtn")?.click();
  const noCostHtml = noCostCard.shadowRoot.innerHTML;
  assert.ok(!noCostHtml.includes("kmd_easy_energy:cost_01testentryid"), "cost_statistic_id omitted without cost capability");
  assert.ok(!noCostHtml.includes("udfyld boligareal / abonnement ovenfor"), "positive fixed fee hides inline hint");
}

// 34) Egedal Model A (#168): disable_motivation toggle, neutral return-temp rendering, penalty-only clarity, and DanskForbrugCard pill.
{
  calls = [];
  const egedalDisabled = render({
    backend: "eforsyning",
    utility: "Egedal Fjernvarme A/S",
    utility_id: "egedal-fjernvarme",
    portal_url: "https://www.egedalfjernvarme.dk/eforsyning/",
    initial_setup_complete: true,
    bonus_temp: null,
    penalty_temp: null,
    tariff: {
      price_dkk_per_kwh: 0.54625,
      motivation_mode: null,
      motivation_bonus: false,
      disable_motivation: true,
    },
    capabilities: ["cost", "daily", "monthly", "temperatures", "hourly"],
    annual: { "2026": 12000 },
    monthly: { "2026": { Jan: 2000, Feb: 1800 } },
    daily: { days: { "1": 40 }, month: "Dec 2026", total: 40, gennemsnit: 40 },
    hourly: { period: "Dec 2026", kwh: Array(24).fill(1.2), ret_temp: Array(24).fill(45) },
    return_temp: { annual: { "2026": 45.0 }, monthly_2026: { Jan: 45.0, Feb: 44.0 } },
    cost_estimate: { effective_price_dkk_per_kwh: 0.5463, est_annual_bonus_penalty_kr: null, excludes_fixed_fees: true },
  }, calls);
  const disHtml = egedalDisabled.shadowRoot.innerHTML;
  assert.ok(disHtml.includes("Ingen motivationstarif"), "disabled motivation KPI shows neutral subtitle");
  assert.ok(!disHtml.includes("≤40 °C") && !disHtml.includes("over krav"), "disabled motivation omits fake penalty text");
  assert.ok(!disHtml.includes("Afkølingskrav") && !disHtml.includes("Gebyr (&gt; krav)"), "disabled motivation return-temp chart omits threshold legends");
  assert.ok(!disHtml.includes('data-kpi="motivation-estimate"'), "disabled motivation hides motivation-estimate KPI");
  assert.ok(disHtml.includes('fill="#0ea5e9"'), "disabled motivation return-temp bars use neutral blue");
  assert.ok(!disHtml.includes("Bonus-zone") && !disHtml.includes("til bonus"), "disabled motivation omits bonus wording");
  assert.ok(disHtml.includes("(ingen motivationstarif)"), "disabled motivation insight shows neutral wording");
  assert.ok(!disHtml.includes("-2°"), "hourly chart does not stretch axis down for null ref temp");

  egedalDisabled.shadowRoot.getElementById("openSetupBtn").listeners.click();
  const disSetHtml = egedalDisabled.shadowRoot.innerHTML;
  const disChk = egedalDisabled.shadowRoot.getElementById("efDisableMotivInput");
  assert.ok(disChk && disSetHtml.includes('id="efDisableMotivInput" type="checkbox"') && disSetHtml.includes("checked"), "settings drawer renders checked efDisableMotivInput");
  assert.ok(disSetHtml.includes('id="efBonusInput"') && /id="efBonusInput"[^>]*disabled/.test(disSetHtml), "efBonusInput disabled when disable_motivation is checked");
  assert.ok(/id="efPenaltyInput"[^>]*disabled/.test(disSetHtml), "efPenaltyInput disabled when disable_motivation is checked");
  assert.ok(/id="efMotivPctInput"[^>]*disabled/.test(disSetHtml), "efMotivPctInput disabled when disable_motivation is checked");

  // Toggle off and save sends disable_motivation: false
  disChk.listeners.change({ target: { checked: false } });
  egedalDisabled.shadowRoot.getElementById("saveTariffBtn").listeners.click();
  const toggledPayload = calls.pop()[2];
  assert.strictEqual(toggledPayload.disable_motivation, false, "unchecking sends disable_motivation: false");

  // Egedal Model B (penalty-only, disable_motivation=false) clarifies optional Bonus field
  calls = [];
  const egedalModelB = render({
    backend: "eforsyning",
    utility: "Egedal Fjernvarme A/S",
    utility_id: "egedal-fjernvarme",
    portal_url: "https://www.egedalfjernvarme.dk/eforsyning/",
    initial_setup_complete: true,
    bonus_temp: 0,
    penalty_temp: 37,
    tariff: {
      price_dkk_per_kwh: 0.54625,
      motivation_mode: "return_temp",
      motivation_bonus: false,
      disable_motivation: false,
      bonus_temp: 0,
      penalty_temp: 37,
    },
    capabilities: ["cost", "daily", "monthly", "temperatures"],
    annual: { "2026": 12000 },
    monthly: { "2026": { Jan: 2000 } },
    daily: { days: { "1": 40 }, month: "Dec 2026", total: 40, gennemsnit: 40 },
    return_temp: { annual: { "2026": 40.0 }, monthly_2026: { Jan: 40.0 } },
    cost_estimate: { effective_price_dkk_per_kwh: 0.577, excludes_fixed_fees: true },
  }, calls);
  egedalModelB.shadowRoot.getElementById("openSetupBtn").listeners.click();
  const bHtml = egedalModelB.shadowRoot.innerHTML;
  assert.ok(bHtml.includes("Bonusgrænse (°C — valgfrit, værket giver ikke bonus)"), "Model B labels Bonus field clearly");
  assert.ok(bHtml.includes('placeholder="Ingen bonus (lad stå tom)"'), "Model B uses clear no-bonus placeholder");
  assert.ok(bHtml.includes('placeholder="Auto (37 °C)"'), "Model B penalty placeholder shows static threshold instead of Auto fra fremløb");
  egedalModelB.shadowRoot.getElementById("efDisableMotivInput").listeners.change({ target: { checked: true } });
  egedalModelB.shadowRoot.getElementById("saveTariffBtn").listeners.click();
  const enableDisPayload = calls.pop()[2];
  assert.strictEqual(enableDisPayload.disable_motivation, true, "checking sends disable_motivation: true");
  assert.strictEqual(enableDisPayload.bonus_temp, undefined, "checking disable_motivation skips bonus_temp overwrite");

  // DanskForbrugCard uses pill-muted when disable_motivation is true
  const dfDis = new DanskForbrugCard();
  dfDis.setConfig({ heat_entity: "sensor.egedal_overview" });
  dfDis.hass = {
    states: {
      "sensor.egedal_overview": {
        entity_id: "sensor.egedal_overview",
        state: "12000",
        attributes: {
          data_source: "E|Forsyning",
          utility: "Egedal Fjernvarme A/S",
          utility_id: "egedal-fjernvarme",
          capabilities: ["cost", "daily", "monthly", "temperatures"],
          bonus_temp: null,
          penalty_temp: null,
          tariff: {
            price_dkk_per_kwh: 0.54625,
            motivation_mode: null,
            motivation_bonus: false,
            disable_motivation: true,
          },
          annual: { "2026": 12000 },
          daily: { days: { "1": 40 }, month: "Dec 2026", gennemsnit: 40 },
          return_temp: { annual: { "2026": 45.0 }, monthly_2026: { Dec: 45.0 } },
          cost_estimate: { current_return_temp: 45.0 },
        },
      },
    },
    callWS: () => Promise.resolve({}),
  };
  const dfDisHtml = dfDis.shadowRoot.innerHTML;
  const dfDisBody = dfDisHtml.replace(/<style>[\s\S]*?<\/style>/g, "");
  assert.ok(dfDisBody.includes('class="pill pill-btn pill-muted" data-detail="heat"'), "DanskForbrugCard uses pill-muted when motivation disabled");
  assert.ok(!dfDisBody.includes('data-detail="heat"') || !/pill-(?:ok|bad)[^"]*data-detail="heat"/.test(dfDisBody), "DanskForbrugCard omits ok/bad coloring on heat pill when motivation disabled");
}

console.log("card_capabilities.test.js: OK");
