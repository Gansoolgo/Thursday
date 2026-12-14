// ops.js 를 가짜 화면에 올려 영상 재시도를 시험한다 (tests/test_b3_review_v2.py 가 부른다).
import fs from "node:fs";
import vm from "node:vm";

const src = fs.readFileSync(process.argv[2], "utf-8");
const doing = fs.readFileSync(process.argv[2].replace(/ops\.js$/, "doing.js"), "utf-8"); // ops.js 가 쓰는 쉬운 말
const els = {};
const created = [];
const mk = (tag = "div") => ({
  tag, style: { setProperty() {} }, dataset: {}, children: [], hidden: false, textContent: "", className: "",
  handlers: {},
  append(...a) { this.children.push(...a); }, replaceChildren(...a) { this.children = a; },
  addEventListener(t, f) { this.handlers[t] = f; },
  setAttribute(k, v) { this[k] = v; }, removeAttribute(k) { delete this[k]; },
  getContext() { return new Proxy({}, { get: () => () => {}, set: () => true }); },
  classList: { add() {}, remove() {} }, closest() { return null; },
  getBoundingClientRect() { return { width: 100, height: 100 }; },
});
const timers = [];
const ctx = {
  document: {
    querySelector: (s) => (els[s] ??= mk()),
    querySelectorAll: () => [],
    createElement: (tag) => { const e = mk(tag); created.push(e); return e; },
    addEventListener: (t, f) => f(),
    activeElement: null,
  },
  HB: { tab: "main", onState: (f) => { ctx.fire = f; }, send: async () => ({ ok: true }), note() {} },
  console, Date, Math, JSON, Set, Map, Object, Array, Number, String, Promise,
  setTimeout: (f, ms) => { timers.push(f); return timers.length; }, clearTimeout() {},
  setInterval: () => 1, clearInterval() {}, requestAnimationFrame() {},
  performance: { now: () => 0 }, getComputedStyle: () => ({ getPropertyValue: () => "" }),
};
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(doing, ctx);
vm.runInContext(src, ctx);

const state = { fsm: "IDLE", stage: null, estop: false, steps: [], devices: { cams: { top: { name: "위", ok: true } }, arms: {}, teleop: {} }, question: null };
ctx.fire(state);
const img = created.find((e) => e.tag === "img");
const out = { first_src: Boolean(img.src) };
img.handlers.error(); // 영상 요청이 실패했다
out.src_after_error = Boolean(img.src);
while (timers.length) timers.shift()(); // 재시도 타이머
out.src_after_retry = Boolean(img.src);
console.log(JSON.stringify(out));
