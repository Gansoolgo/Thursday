/* 한방 v2 토크 끄기 확인 창 (작업 2.4, PRD F6).
   - 두뇌에 앱 질문(kind "app")이 있을 때만 뜬다. 로봇 계획 질문(kind "plan")은 여기서 대답하지 않는다.
   - 취소가 기본 선택이다 (창이 뜰 때 포커스). 남은 시간은 서버가 준 remaining_s 로 센다.
   - 10초 안에 답이 없으면 서버가 취소한다 (이 창은 보여 주기만 한다).
   - ■ 정지는 맨 위 줄에 그대로 있고 이 창 위에서도 눌린다. 글자는 textContent 로만 넣는다. */
(() => {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const TICK_MS = 100;

  let shown = null; // 지금 떠 있는 질문 번호
  let answered = null; // 방금 답한 질문 번호 (같은 질문으로 다시 뜨지 않게)
  let endAt = 0; // performance.now() 기준 마감
  let total = 10;
  let timer = null;

  function paint() {
    const left = Math.max(0, (endAt - performance.now()) / 1000);
    $("#confirm-bar").style.width = `${Math.min(100, (left / total) * 100)}%`;
    $("#confirm-left").textContent = `${Math.ceil(left)}초 안에 답이 없으면 취소돼요.`;
  }

  function open(q) {
    shown = q.qid;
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
  }

  function close() {
    shown = null;
    clearInterval(timer);
    timer = null;
    $("#confirm-modal").hidden = true;
  }

  async function answer(op, doneText) {
    const qid = shown;
    if (qid === null) return;
    answered = qid;
    $("#confirm-cancel").disabled = true;
    $("#confirm-yes").disabled = true;
    const res = await HB.send(op, { qid });
    close();
    if (res.ok) HB.note(doneText);
    else HB.note(res.error || "이미 시간이 지났거나 질문이 바뀌어서 처리하지 못했어요.");
  }

  function onState(s) {
    const q = s.question;
    const app = q && q.kind === "app" ? q : null;
    if (!app) {
      if (shown !== null) close();
      answered = null;
      return;
    }
    if (app.qid === answered) return;
    if (shown !== app.qid) open(app);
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
