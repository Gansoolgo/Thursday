/* 한방 v2 토크 끄기 확인 창 (작업 2.4, PRD F6).
   - 두뇌에 앱 질문(kind "app")이 있을 때만 뜬다. 로봇 계획 질문(kind "plan")은 여기서 대답하지 않는다.
   - 취소가 기본 선택이다 (창이 뜰 때 포커스). 남은 시간은 서버가 준 remaining_s 로 센다.
   - 10초 안에 답이 없으면 서버가 취소한다 (이 창은 보여 주기만 한다).
   - ■ 정지는 맨 위 줄에 그대로 있고 이 창 위에서도 눌린다. 글자는 textContent 로만 넣는다. */
(() => {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const TICK_MS = 100;

  const YES_GUARD_MS = 500; // 새 질문이 뜬 직후에는 '확인' 을 받지 않는다 (앞 질문을 향한 집기 · 클릭)

  let shown = null; // 지금 떠 있는 질문 번호
  let shownKey = null; // 질문 번호 + 글 (서버가 다시 켜져 번호가 겹쳐도 다른 질문으로 알아본다)
  let openedAt = 0; // 창이 뜬 시각 (performance.now())
  let answered = null; // 방금 답한 질문 키 (같은 질문으로 다시 뜨지 않게)
  let endAt = 0; // performance.now() 기준 마감
  let total = 10;
  let timer = null;

  function paint() {
    const left = Math.max(0, (endAt - performance.now()) / 1000);
    $("#confirm-bar").style.width = `${Math.min(100, (left / total) * 100)}%`;
    $("#confirm-left").textContent = `${Math.ceil(left)}초 안에 답이 없으면 취소돼요.`;
  }

  const keyOf = (q) => `${q.qid}|${q.prompt}`;

  // 뒤 화면은 창이 떠 있는 동안 키보드로도 못 가게 한다 (■ 정지가 든 맨 위 줄과 창은 그대로).
  // 알림 줄('정지 풀기' 가 든 곳)도 창 뒤에서는 키보드로 못 가게 한다. ■ 정지는 맨 위 줄에 그대로 있다.
  function lockBackground(on) {
    for (const node of document.querySelectorAll("main.stage, .banners")) {
      if (on) node.setAttribute("inert", "");
      else node.removeAttribute("inert");
    }
  }

  // 창은 맨 위 줄(■ 정지 · 좁은 창에서는 여러 줄) 바로 아래에서 시작한다 — 줄이 높아도 창을 덮지 않게.
  function placeBelowHeader() {
    const bar = document.querySelector(".topbar");
    const h = bar ? bar.offsetHeight : 0;
    $("#confirm-modal").style.setProperty("--topbar-h", `${h}px`);
  }

  function open(q) {
    shown = q.qid;
    shownKey = keyOf(q);
    openedAt = performance.now();
    lockBackground(true);
    placeBelowHeader();
    total = Math.max(q.remaining_s || 10, 1);
    endAt = performance.now() + (q.remaining_s ?? 10) * 1000;
    $("#confirm-text").textContent = q.prompt;
    $("#confirm-cancel").disabled = false;
    $("#confirm-yes").disabled = false;
    $("#confirm-modal").hidden = false;
    paint();
    clearInterval(timer);
    timer = setInterval(paint, TICK_MS);
    $("#confirm-cancel").focus(); // 실수로 엔터를 눌러도 취소가 눌리게
    window.addEventListener("resize", onResize);
  }

  function onResize() {
    if (shown !== null) placeBelowHeader();
  }

  function close() {
    window.removeEventListener("resize", onResize);
    shown = null;
    shownKey = null;
    lockBackground(false);
    clearInterval(timer);
    timer = null;
    $("#confirm-modal").hidden = true;
  }

  async function answer(op, doneText) {
    const qid = shown;
    const key = shownKey;
    if (qid === null) return;
    // 방금 뜬 질문에는 '확인' 을 받지 않는다 (같은 순간 앞 질문에 눌린 클릭이 새 질문을 승인하지 않게)
    if (op === "confirm_app" && performance.now() - openedAt < YES_GUARD_MS) return;
    $("#confirm-cancel").disabled = true;
    $("#confirm-yes").disabled = true;
    let res;
    try {
      res = await HB.send(op, { qid });
    } catch (e) {
      res = { ok: false, error: `전송하지 못했어요: ${e.message}` };
    }
    if (shownKey !== key) {
      // 답을 기다리는 사이 다른 질문이 떴다 — 그 창은 건드리지 않는다
      if (res.ok) HB.note(doneText);
      return;
    }
    if (res.ok) {
      answered = key;
      close();
      HB.note(doneText);
    } else {
      // 서버가 받지 않았다: 같은 질문이 남아 있으면 다시 누를 수 있게 한다 (없어졌으면 다음 상태가 닫는다)
      $("#confirm-cancel").disabled = false;
      $("#confirm-yes").disabled = false;
      HB.note(res.error || "처리하지 못했어요. 다시 눌러 주세요.");
    }
  }

  function onState(s) {
    const q = s.question;
    const app = q && q.kind === "app" ? q : null;
    if (!app) {
      if (shown !== null) close();
      answered = null;
      return;
    }
    if (keyOf(app) === answered) return;
    if (shownKey !== keyOf(app)) open(app);
    else if (app.remaining_s !== null && app.remaining_s !== undefined) {
      endAt = performance.now() + app.remaining_s * 1000; // 서버 시계가 기준
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    $("#confirm-yes").addEventListener("click", () => answer("confirm_app", "확인했어요."));
    $("#confirm-cancel").addEventListener("click", () => answer("cancel_question", "취소했어요."));
    HB.onState(onState);
  });
})();
