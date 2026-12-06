// confirm.js 를 가짜 화면(DOM)에 올려 시나리오를 돌리고 결과를 JSON 으로 낸다 (tests/test_b3_review_v2.py 가 부른다).
import fs from "node:fs";
import vm from "node:vm";

const src = fs.readFileSync(process.argv[2], "utf-8");

function makeEnv() {
  let now = 1000;
  const els = {};
  const mk = () => ({
    style: { vars: {}, setProperty(k, v) { this.vars[k] = v; } }, textContent: "", disabled: false, hidden: true, handlers: {},
    addEventListener(t, f) { this.handlers[t] = f; },
    focus() {}, setAttribute(k, v) { this[k] = v; }, removeAttribute(k) { delete this[k]; },
  });
  const el = (sel) => (els[sel] ||= mk());
  const main = mk();
  const banners = mk();
  const topbar = mk();
  topbar.offsetHeight = 150; // 좁은 창에서 쌓인 맨 위 줄 높이
  const notes = [];
  const sends = [];
  let onState = null;
  let reply = async () => ({ ok: true });
  const ctx = {
    document: {
      querySelector: (sel) => (sel === ".topbar" ? topbar : el(sel)),
      querySelectorAll: (sel) => [
        ...(sel.includes("main.stage") ? [main] : []),
        ...(sel.includes(".banners") ? [banners] : []),
      ],
      addEventListener: (t, f) => f(),
    },
    window: { addEventListener() {}, removeEventListener() {} },
    performance: { now: () => now },
    setInterval: () => 1, clearInterval: () => {},
    HB: {
      onState: (f) => { onState = f; },
      send: (op, args) => { sends.push([op, args.qid]); return reply(op, args); },
      note: (m) => notes.push(m),
    },
    console,
  };
  vm.createContext(ctx);
  vm.runInContext(src, ctx);
  return {
    els, main, banners, notes, sends, el,
    state: (q) => onState({ question: q }),
    advance: (ms) => { now += ms; },
    setReply: (f) => { reply = f; },
  };
}
const Q = (qid, prompt = "팔 1 토크를 끌까요?") => ({ kind: "app", qid, prompt, remaining_s: 10 });
const tick = () => new Promise((r) => setTimeout(r, 0));
const out = {};

{ // 새 질문이 뜬 직후의 '확인' 은 받지 않는다 (R6-F1)
  const e = makeEnv();
  e.state(Q(1)); e.advance(2000);
  e.state(Q(2, "팔 2 토크를 끌까요?"));
  await e.el("#confirm-yes").handlers.click(); await tick();
  out.guard_sends_during_guard = e.sends.length;
  e.advance(600);
  await e.el("#confirm-yes").handlers.click(); await tick();
  out.guard_sends_after = e.sends.map((s) => s.join(":"));
}
{ // 번호가 같아도 글이 다르면 다른 질문 (서버 재시작 · 팔 바뀜) (R6-F2)
  const e = makeEnv();
  e.state(Q(1, "팔 1 토크를 끌까요?"));
  e.state(Q(1, "팔 2 토크를 끌까요?"));
  out.reopened_text = e.el("#confirm-text").textContent;
}
{ // 앞 질문의 답이 늦게 와도 새 질문 창을 닫지 않는다 (R6-F6)
  const e = makeEnv();
  let release;
  e.setReply(() => new Promise((r) => { release = r; }));
  e.state(Q(1)); e.advance(600);
  const p = e.el("#confirm-cancel").handlers.click();
  e.state(Q(2, "팔 2 토크를 끌까요?"));
  release({ ok: true }); await p; await tick();
  out.late_ack_modal_hidden = e.el("#confirm-modal").hidden;
  out.late_ack_text = e.el("#confirm-text").textContent;
}
{ // 보내기가 실패하면 창이 남고 다시 누를 수 있다 (R6-F7)
  const e = makeEnv();
  e.setReply(async () => ({ ok: false, error: "서버와 연결되어 있지 않아요" }));
  e.state(Q(1)); e.advance(600);
  await e.el("#confirm-cancel").handlers.click(); await tick();
  out.fail_modal_hidden = e.el("#confirm-modal").hidden;
  out.fail_cancel_disabled = e.el("#confirm-cancel").disabled;
  e.state(Q(1)); // 같은 질문이 계속 오면 창은 그대로
  out.fail_still_open = e.el("#confirm-modal").hidden === false;
}
{ // 창이 떠 있는 동안 뒤 화면은 inert (R6-F8)
  const e = makeEnv();
  e.state(Q(1));
  out.inert_when_open = "inert" in e.main;
  e.state(null);
  out.inert_when_closed = "inert" in e.main;
}
{ // 정지 풀기가 든 알림 줄도 창 뒤에서는 키보드로 못 간다 (R6-F8)
  const e = makeEnv();
  e.state(Q(1));
  out.banners_inert_when_open = "inert" in e.banners;
  e.state(null);
  out.banners_inert_when_closed = "inert" in e.banners;
}
{ // 창은 맨 위 줄 높이만큼 아래에서 시작한다 (R6-F9)
  const e = makeEnv();
  e.state(Q(1));
  out.modal_topbar_h = e.el("#confirm-modal").style.vars["--topbar-h"] ?? null;
}
console.log(JSON.stringify(out));
