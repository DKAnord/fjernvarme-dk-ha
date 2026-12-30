// Shared Node.js DOM & VM test harness for kmd-easy-energy-card.js (no eval).
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const ROOT = path.resolve(__dirname, "../..");
const CARD_PATH = path.join(ROOT, "custom_components/kmd_easy_energy/frontend/kmd-easy-energy-card.js");
const MANIFEST_PATH = path.join(ROOT, "custom_components/kmd_easy_energy/manifest.json");
const MANIFEST_VERSION = String(JSON.parse(fs.readFileSync(MANIFEST_PATH, "utf8")).version);

function unescapeAttr(s) {
  return String(s || "")
    .replace(/&amp;/g, "&")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">");
}

function parseDataNodes(html, attrName, datasetKey, allowDupes = false) {
  const nodes = [];
  const seen = new Set();
  const re = new RegExp(`${attrName}="([^"]+)"`, "g");
  let m;
  while ((m = re.exec(html)) !== null) {
    const val = unescapeAttr(m[1]);
    if (!allowDupes && seen.has(val)) continue;
    seen.add(val);
    nodes.push({
      dataset: { [datasetKey]: val },
      listeners: {},
      addEventListener(ev, fn) { this.listeners[ev] = fn; },
      click() { if (typeof this.listeners.click === "function") this.listeners.click({ target: this }); },
      setAttribute() {},
      style: {},
      classList: { add() {}, remove() {}, toggle() {} },
    });
  }
  return nodes;
}

class FakeElement {
  constructor(id = "") {
    this.id = id;
    this._html = "";
    this.innerHTMLSetCount = 0;
    this.value = "";
    this.checked = false;
    this.src = "";
    this.textContent = "";
    this.children = [];
    this.appendCount = 0;
    this.listeners = {};
    this.attrs = {};
    this.dataset = {};
    this.style = {};
    this._classes = new Set();
    this.classList = {
      add: (c) => this._classes.add(c),
      remove: (c) => this._classes.delete(c),
      toggle: (c, f) => {
        if (f === undefined) {
          if (this._classes.has(c)) this._classes.delete(c);
          else this._classes.add(c);
        } else if (f) this._classes.add(c);
        else this._classes.delete(c);
      },
      contains: (c) => this._classes.has(c),
    };
    this._els = {};
    this._detailNodes = [];
    this._closeNodes = [];
    this._hrefNodes = [];
    this._navNodes = [];
    this._moreNodes = [];
    this._moreInfoNodes = [];
    this._tipNodes = [];
  }

  get innerHTML() {
    return this._html;
  }

  set innerHTML(val) {
    this._html = String(val || "");
    this.innerHTMLSetCount += 1;
    this._els = {};
    this.children = [];
    this._detailNodes = parseDataNodes(this._html, "data-detail", "detail");
    this._hrefNodes = parseDataNodes(this._html, "data-href", "href");
    this._navNodes = parseDataNodes(this._html, "data-nav", "nav");
    this._moreNodes = parseDataNodes(this._html, "data-more", "more", true);
    this._moreInfoNodes = parseDataNodes(this._html, "data-more-info", "moreInfo", true);
    this._tipNodes = parseDataNodes(this._html, "data-tip", "tip", true);
    this._closeNodes = [];
    const closeRe = /<button[^>]*data-modal-close="1"[^>]*>/g;
    let m;
    while ((m = closeRe.exec(this._html)) !== null) {
      const idMatch = m[0].match(/id="([^"]+)"/);
      if (idMatch) {
        this._closeNodes.push(this.getElementById(idMatch[1]));
      } else {
        this._closeNodes.push(new FakeElement(""));
      }
    }
  }

  getElementById(id) {
    if (!this._html.includes(`id="${id}"`)) return null;
    if (!this._els[id]) {
      const el = new FakeElement(id);
      const srcMatch = this._html.match(new RegExp(`id="${id}"[^>]*src="([^"]*)"`));
      if (srcMatch) el.src = unescapeAttr(srcMatch[1]);
      this._els[id] = el;
    }
    return this._els[id];
  }

  querySelector(sel) {
    if (typeof sel === "string" && sel.startsWith("#")) {
      return this.getElementById(sel.slice(1));
    }
    const navMatch = typeof sel === "string" && sel.match(/^\[data-nav="([^"]+)"\]$/);
    if (navMatch) {
      return this._navNodes.find((n) => n.dataset.nav === navMatch[1]) || null;
    }
    return null;
  }

  querySelectorAll(sel) {
    if (sel === "[data-detail]") return this._detailNodes;
    if (sel === "[data-modal-close]") return this._closeNodes;
    if (sel === "[data-href]") return this._hrefNodes;
    if (sel === "[data-nav]") return this._navNodes;
    if (sel === "[data-more]") return this._moreNodes;
    if (sel === "[data-more-info]") return this._moreInfoNodes;
    if (sel === "[data-tip]") return this._tipNodes;
    return [];
  }

  appendChild(ch) {
    this.children.push(ch);
    this.appendCount += 1;
    return ch;
  }

  addEventListener(ev, fn) {
    this.listeners[ev] = fn;
  }

  click() {
    if (typeof this.listeners.click === "function") this.listeners.click({ target: this });
  }

  setAttribute(k, v) {
    this.attrs[k] = String(v);
  }

  getAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
  }
}

class FakeShadow extends FakeElement {
  constructor() {
    super("__shadow__");
    this._containers = ["dfMain", "dfModalRoot"];
  }

  get innerHTML() {
    let out = this._html;
    for (const cid of this._containers) {
      if (this._els[cid] && this._els[cid]._html) {
        out = out.replace(`<div id="${cid}"></div>`, `<div id="${cid}">${this._els[cid]._html}</div>`);
      }
    }
    return out;
  }

  set innerHTML(val) {
    super.innerHTML = val;
  }

  getElementById(id) {
    const direct = super.getElementById(id);
    if (direct) return direct;
    for (const cid of this._containers) {
      const box = this._els[cid];
      if (box) {
        const nested = box.getElementById(id);
        if (nested) return nested;
      }
    }
    return null;
  }

  querySelectorAll(sel) {
    const out = [...super.querySelectorAll(sel)];
    for (const cid of this._containers) {
      const box = this._els[cid];
      if (box) out.push(...box.querySelectorAll(sel));
    }
    return out;
  }
}

function loadCardEnv(opts = {}) {
  const defined = {};
  const intervals = [];
  const timeouts = [];
  const realSetTimeout = global.setTimeout;
  const realClearTimeout = global.clearTimeout;
  const realSetInterval = global.setInterval;
  const realClearInterval = global.clearInterval;

  global.HTMLElement = class {
    constructor() {
      this._attrs = {};
      this._events = [];
    }
    attachShadow() {
      this.shadowRoot = new FakeShadow();
      return this.shadowRoot;
    }
    setAttribute(k, v) {
      this._attrs[k] = String(v);
    }
    getAttribute(k) {
      return Object.prototype.hasOwnProperty.call(this._attrs, k) ? this._attrs[k] : null;
    }
    hasAttribute(k) {
      return Object.prototype.hasOwnProperty.call(this._attrs, k);
    }
    removeAttribute(k) {
      delete this._attrs[k];
    }
    toggleAttribute(k, force) {
      const on = force === undefined ? !this.hasAttribute(k) : Boolean(force);
      if (on) this._attrs[k] = "";
      else delete this._attrs[k];
      return on;
    }
    dispatchEvent(ev) {
      this._events.push(ev);
      return true;
    }
  };

  global.CustomEvent = class {
    constructor(type, init) {
      this.type = type;
      Object.assign(this, init || {});
    }
  };

  global.customElements = {
    get: (n) => defined[n],
    define: (n, c) => { defined[n] = c; },
  };
  global.window = global;
  global.window.customCards = [];
  global.document = {
    createElement: (tag) => {
      const Ctor = defined[tag];
      return Ctor ? new Ctor() : new global.HTMLElement();
    },
  };

  if (opts.fakeIntervals !== false) {
    global.setInterval = (fn, ms) => {
      const t = { fn, ms };
      intervals.push(t);
      return t;
    };
    global.clearInterval = (t) => {
      const idx = intervals.indexOf(t);
      if (idx >= 0) intervals.splice(idx, 1);
    };
  }

  if (opts.fakeTimeouts === true) {
    global.setTimeout = (fn, ms) => {
      const t = { fn, ms };
      timeouts.push(t);
      return t;
    };
    global.clearTimeout = (t) => {
      const idx = timeouts.indexOf(t);
      if (idx >= 0) timeouts.splice(idx, 1);
    };
  }

  const src = fs.readFileSync(CARD_PATH, "utf8");
  vm.runInThisContext(src, { filename: CARD_PATH });

  return {
    defined,
    Card: defined["kmd-easy-energy-card"],
    CardEditor: defined["kmd-easy-energy-card-editor"],
    ForbrugCard: defined["dansk-forbrug-card"],
    ForbrugEditor: defined["dansk-forbrug-card-editor"],
    intervals,
    timeouts,
    manifestVersion: MANIFEST_VERSION,
    restoreTimers() {
      global.setTimeout = realSetTimeout;
      global.clearTimeout = realClearTimeout;
      global.setInterval = realSetInterval;
      global.clearInterval = realClearInterval;
    },
  };
}

module.exports = {
  ROOT,
  CARD_PATH,
  MANIFEST_PATH,
  MANIFEST_VERSION,
  FakeElement,
  FakeShadow,
  loadCardEnv,
};
