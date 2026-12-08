/* 한방 v2 화면 JS 시험용 아주 작은 DOM 대역 (node 로 돈다, 브라우저 · 라이브러리 없음).
   - 선택자는 쉼표 목록과 tag · #id · .class · [attr] · [attr="v"] 묶음만 안다 (조합자 없음).
   - 문서에 없는 #id 를 찾으면 빈 요소를 만들어 준다 (그 화면 파일이 쓰는 칸을 다 만들 필요 없게).
   - elementFromPoint 는 rect 가 있는 요소 중 보이는 것, 나중에 붙은 것(위에 그려진 것)을 고른다.
   tests/test_ui_js_v2.py 가 부른다. */
"use strict";

const fs = require("fs");
const vm = require("vm");

function parseSimple(sel) {
  const out = { tag: null, id: null, classes: [], attrs: [] };
  const re = /([a-zA-Z][\w-]*)|#([\w-]+)|\.([\w-]+)|\[([\w-]+)(?:="([^"]*)")?\]/g;
  let m;
  let pos = 0;
  while ((m = re.exec(sel))) {
    if (m.index !== pos) throw new Error(`모르는 선택자: ${sel}`);
    pos = re.lastIndex;
    if (m[1]) out.tag = m[1].toLowerCase();
    else if (m[2]) out.id = m[2];
    else if (m[3]) out.classes.push(m[3]);
    else out.attrs.push([m[4], m[5]]);
  }
  if (pos !== sel.length) throw new Error(`모르는 선택자: ${sel}`);
  return out;
}

class ClassList {
  constructor(el) {
    this.el = el;
  }
  _get() {
    return (this.el.className || "").split(/\s+/).filter(Boolean);
  }
  add(c) {
    const l = this._get();
    if (!l.includes(c)) this.el.className = [...l, c].join(" ");
  }
  remove(c) {
    this.el.className = this._get().filter((x) => x !== c).join(" ");
  }
  contains(c) {
    return this._get().includes(c);
  }
}

class El {
  constructor(doc, tag) {
    this.ownerDocument = doc;
    this.tagName = tag.toUpperCase();
    this.attrs = {};
    this.children = [];
    this.parentNode = null;
    this.hidden = false;
    this.disabled = false;
    this.dataset = {};
    this.className = "";
    this.classList = new ClassList(this);
    this.textContent = "";
    this.listeners = {};
    this.clicks = 0;
    this.rect = null; // [x0, y0, x1, y1] 화면 픽셀
    const props = {};
    this.style = {
      setProperty: (k, v) => {
        props[k] = v;
      },
      getPropertyValue: (k) => props[k],
    };
  }
  get id() {
    return this.attrs.id || "";
  }
  set id(v) {
    this.attrs.id = v;
  }
  getAttribute(k) {
    if (k === "class") return this.className;
    return k in this.attrs ? this.attrs[k] : null;
  }
  setAttribute(k, v) {
    if (k === "class") this.className = String(v);
    else this.attrs[k] = String(v);
  }
  hasAttribute(k) {
    return this.getAttribute(k) !== null;
  }
  append(...kids) {
    for (const k of kids) {
      if (typeof k === "string") continue;
      k.parentNode = this;
      this.children.push(k);
    }
  }
  replaceChildren(...kids) {
    this.children = [];
    this.append(...kids);
  }
  addEventListener(type, fn) {
    (this.listeners[type] ||= []).push(fn);
  }
  dispatch(type, ev = {}) {
    for (const fn of this.listeners[type] || []) fn({ currentTarget: this, target: this, preventDefault() {}, ...ev });
  }
  click() {
    this.clicks += 1;
    this.dispatch("click");
  }
  focus() {}
  _matchesOne(s) {
    if (s.tag && this.tagName.toLowerCase() !== s.tag) return false;
    if (s.id && this.id !== s.id) return false;
    if (s.classes.some((c) => !this.classList.contains(c))) return false;
    for (const [k, v] of s.attrs) {
      if (k.startsWith("data-")) {
        const key = k.slice(5).replace(/-(\w)/g, (_, c) => c.toUpperCase());
        const dv = key in this.dataset ? this.dataset[key] : this.getAttribute(k);
        if (dv === null || dv === undefined) return false;
        if (v !== undefined && dv !== v) return false;
        continue;
      }
      const a = this.getAttribute(k);
      if (a === null) return false;
      if (v !== undefined && a !== v) return false;
    }
    return true;
  }
  matches(sel) {
    return sel.split(",").some((p) => this._matchesOne(parseSimple(p.trim())));
  }
  closest(sel) {
    for (let n = this; n && n instanceof El; n = n.parentNode) if (n.matches(sel)) return n;
    return null;
  }
  *walk() {
    for (const c of this.children) {
      yield c;
      yield* c.walk();
    }
  }
  querySelectorAll(sel) {
    return [...this.walk()].filter((e) => e.matches(sel));
  }
  querySelector(sel) {
    return this.querySelectorAll(sel)[0] || null;
  }
  get offsetParent() {
    for (let n = this; n && n instanceof El; n = n.parentNode) if (n.hidden) return null;
    return this.ownerDocument.body;
  }
}

function makeDom({ width = 1000, height = 800 } = {}) {
  const listeners = {};
  const doc = {
    listeners,
    addEventListener(type, fn) {
      (listeners[type] ||= []).push(fn);
    },
    dispatchEvent(ev) {
      for (const fn of listeners[ev.type] || []) fn(ev);
    },
    createElement(tag) {
      return new El(doc, tag);
    },
    querySelectorAll(sel) {
      return [...doc.body.walk()].filter((e) => e.matches(sel));
    },
    querySelector(sel) {
      const hit = doc.querySelectorAll(sel)[0];
      if (hit) return hit;
      const m = /^#([\w-]+)$/.exec(sel);
      if (!m) return null;
      const e = new El(doc, "div"); // 없는 칸은 만들어 준다 (숨긴 채로)
      e.id = m[1];
      e.hidden = true;
      doc.body.append(e);
      return e;
    },
    getElementById(id) {
      return doc.querySelector(`#${id}`);
    },
    elementFromPoint(x, y) {
      const all = [...doc.body.walk()].filter(
        (e) => e.rect && e.offsetParent !== null && x >= e.rect[0] && x < e.rect[2] && y >= e.rect[1] && y < e.rect[3],
      );
      return all.length ? all[all.length - 1] : null;
    },
  };
  doc.body = new El(doc, "body");
  const win = {
    innerWidth: width,
    innerHeight: height,
    getComputedStyle: () => ({ position: "static" }),
  };
  return { doc, win };
}

function el(doc, tag, attrs = {}, parent = null) {
  const e = doc.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "rect") e.rect = v;
    else if (k === "hidden") e.hidden = v;
    else if (k === "class") e.className = v;
    else e.setAttribute(k, v);
  }
  (parent || doc.body).append(e);
  return e;
}

/* 화면 파일 하나를 돌린다. extra 는 전역에 더할 것 (HB · fetch · WebSocket …). */
function load(file, { doc, win }, extra = {}) {
  const ctx = {
    document: doc,
    window: win,
    console,
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    Promise,
    performance: { now: () => Date.now() },
    getComputedStyle: win.getComputedStyle,
    CustomEvent: class {
      constructor(type, init = {}) {
        this.type = type;
        this.detail = init.detail;
      }
    },
    ...extra,
  };
  ctx.window = Object.assign(win, extra);
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync(file, "utf8"), ctx, { filename: file });
  for (const fn of doc.listeners.DOMContentLoaded || []) fn({ type: "DOMContentLoaded" });
  return ctx;
}

/* 소스에서 이름 붙은 함수 하나만 꺼낸다 (중괄호 짝 맞추기). */
function extractFunction(file, name) {
  const src = fs.readFileSync(file, "utf8");
  const start = src.indexOf(`function ${name}(`);
  if (start < 0) throw new Error(`${name} 이 없음`);
  let depth = 0;
  for (let i = src.indexOf("{", start); i < src.length; i++) {
    if (src[i] === "{") depth++;
    else if (src[i] === "}" && --depth === 0) return src.slice(start, i + 1);
  }
  throw new Error(`${name} 끝을 못 찾음`);
}

module.exports = { makeDom, el, load, extractFunction, El };
