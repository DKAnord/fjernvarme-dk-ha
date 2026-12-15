// Node harness: outdoor temperature source line (no real HA / network).
"use strict";
const fs = require("fs");
const path = require("path");
const assert = require("assert");

class FakeShadow {
  constructor() { this.innerHTML = ""; this.els = {}; }
  getElementById(id) {
    if (!this.innerHTML.includes(`id="${id}"`)) return null;
    if (!this.els[id]) this.els[id] = { id, value: "", listeners: {}, addEventListener(ev, fn) { this.listeners[ev] = fn; }, setAttribute() {}, style: {}, classList: { add() {}, remove() {}, toggle() {} } };
    return this.els[id];
  }
  querySelector() { return null; }
  querySelectorAll() { return []; }
}
global.HTMLElement = class { attachShadow() { this.shadowRoot = new FakeShadow(); return this.shadowRoot; } };
const defined = {};
global.customElements = { get: (n) => defined[n], define: (n, c) => { defined[n] = c; } };
global.window = global;
global.document = { createElement: () => ({}) };
global.setInterval = () => 0;
global.clearInterval = () => {};
eval(fs.readFileSync(path.join(__dirname, "../../custom_components/kmd_easy_energy/frontend/kmd-easy-energy-card.js"), "utf8"));
const Card = defined["kmd-easy-energy-card"];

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

const render = (attrs, calls) => { const c = new Card(); c.setConfig({}); c.hass = mkHass(attrs, calls || []); return c; };
const ALL_KMD = ["billing", "cost", "daily", "forecast", "hourly", "mitid", "monthly", "reminder", "temperatures", "volume"];
const WX = { monthly_temp: { "2026-10": 9.1 }, daily_temp: { "2026-11-20": 4.2 } };
const note = (attrs) => {
  const html = render(Object.assign({ capabilities: ALL_KMD, backend: "kmd", weather: WX }, attrs)).shadowRoot.innerHTML;
  const m = /data-section="temp-source">([^<]*)</.exec(html);
  return m ? m[1] : null;
};

// 1) HA sensor only.
assert.strictEqual(
  note({ temp_source: "ha_sensor", outdoor_temp: { source: "ha_sensor", entity_id: "sensor.ude", sensor_name: "Udetermometer" } }),
  "🌡️ Udetemp: Udetermometer",
);
// Falls back to the entity id when the name is unknown; names are HTML-escaped.
assert.strictEqual(note({ temp_source: "ha_sensor", outdoor_temp: { entity_id: "sensor.ude" } }), "🌡️ Udetemp: sensor.ude");
assert.ok(note({ temp_source: "ha_sensor", outdoor_temp: { sensor_name: "<b>x</b>" } }).includes("&lt;b&gt;x&lt;/b&gt;"));

// 2) Open-Meteo at HA home / utility / custom location.
assert.strictEqual(note({ temp_source: "open_meteo_home", outdoor_temp: { configured_location: "home" } }), "🌡️ Udetemp: Open-Meteo (HA-hjemmelokation)");
assert.strictEqual(note({ temp_source: "open_meteo_utility" }), "🌡️ Udetemp: Open-Meteo (værkets placering)");
assert.strictEqual(note({ temp_source: "open_meteo_custom" }), "🌡️ Udetemp: Open-Meteo (egen placering)");

// 3) Mixed: sensor since a date, Open-Meteo before.
assert.strictEqual(
  note({ temp_source: "mixed", outdoor_temp: { sensor_name: "Udetermometer", sensor_since: "2026-03-05", open_meteo_location: "home" } }),
  "🌡️ Udetemp: Udetermometer fra 5. mar 2026; dage uden sensorstatistik: Open-Meteo (HA-hjemmelokation)",
);

// 4) Sensor configured but without long-term statistics; pending change.
assert.strictEqual(
  note({ temp_source: "open_meteo_home", outdoor_temp: { entity_id: "sensor.ude", sensor_name: "Ude", sensor_status: "no_statistics" } }),
  "🌡️ Udetemp: Open-Meteo (HA-hjemmelokation) · Ude har endnu ingen langtidsstatistik",
);
assert.ok(note({ temp_source: "open_meteo_home", outdoor_temp: { pending: true } }).endsWith("opdateres ved næste synkronisering"));

// 5) Capability-driven: hidden without temperature data, without a source, or
//    when the backend shows neither monthly nor daily sections.
assert.strictEqual(note({ temp_source: "open_meteo_home", weather: {} }), null);
assert.strictEqual(note({ temp_source: null }), null);
assert.strictEqual(note({ temp_source: "open_meteo_home", capabilities: ["hourly", "cost"] }), null);
// Unknown attributes (e.g. stray coordinates) are never rendered in the line.
const odd = note({ temp_source: "open_meteo_home", outdoor_temp: { configured_location: "home", latitude: 56.987654, longitude: 10.123456 } });
assert.ok(!odd.includes("56.98") && !odd.includes("10.12"), "no coordinates in the source line");

// 6) English card language.
const c = new Card(); c.setConfig({ language: "en" });
c.hass = mkHass({ capabilities: ALL_KMD, weather: WX, temp_source: "open_meteo_utility" }, []);
assert.ok(c.shadowRoot.innerHTML.includes("Outdoor temp: Open-Meteo (utility location)"));

// 7) Monthly chart: last year's temperature as a dashed line, only when there is data for it.
const curYr = new Date().getFullYear();
const prevYr = curYr - 1;
const monthlyPanel = (monthly_temp) => {
  const html = render({
    capabilities: ALL_KMD, backend: "kmd", weather: { monthly_temp },
    annual: { [prevYr]: 200, [curYr]: 300 }, monthly: { [prevYr]: { Jan: 90, Feb: 110 }, [curYr]: { Jan: 160, Feb: 140 } },
  }).shadowRoot.innerHTML;
  const i = html.indexOf('data-section="monthly"');
  assert.ok(i >= 0, "monthly panel is rendered");
  return html.slice(i, html.indexOf("</svg>", i));
};
const both = monthlyPanel({ [`${prevYr}-01`]: 2.4, [`${prevYr}-02`]: 1.7, [`${curYr}-01`]: -1.2, [`${curYr}-02`]: -0.7 });
assert.ok(both.includes('class="temp-prev"'), "dashed line for the previous year");
assert.ok(both.includes('class="dash-leg"'), "dashed legend swatch");
assert.ok(both.includes(`°C ${curYr}</span>`) && both.includes(`°C ${prevYr}</span>`), "legend names both years");
assert.ok(both.includes(`${curYr} -1,2°C`) && both.includes(`${prevYr} 2,4°C`), "tooltip shows both temperatures");
const onlyCur = monthlyPanel({ [`${curYr}-01`]: -1.2, [`${curYr}-02`]: -0.7 });
assert.ok(!onlyCur.includes('class="temp-prev"') && !onlyCur.includes(`°C ${prevYr}</span>`), "no previous-year line without data");

console.log("card_outdoor_temp.test.js: OK");
