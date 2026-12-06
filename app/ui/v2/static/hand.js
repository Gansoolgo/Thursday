/* 한방 v2 손짓 (작업 4.2, PRD F10).
   - 서버가 보낸 손 커서 위치(snapshot.gesture)에 동그란 커서를 띄우고, 집기를 시작하면 그 자리의 버튼을 누른다.
   - 눌러지는 것은 마우스로 누를 수 있는 것과 같다 (버튼 · 탭 · 링크). 로봇 계획을 시키는 길은 화면에 없다.
   - 단, 정지 풀기(#release-btn)와 글자 칸(#text-form, 보내기 = "응" 대답이 될 수 있음)은 손짓으로 누르지 않는다.
     [data-no-hand] 를 붙인 것도 같다. ■ 정지는 손짓으로도 눌린다.
   - 누를 대상은 집기를 시작한 순간의 자리(click_x · click_y)로 고른다 (그 뒤 손을 옮겨도 같은 자리).
   - 토크 끄기는 확인 창이 따로 뜨므로 집기를 한 번 더 해야 끈다. 집기 사이에 새로 뜬 창의 버튼은
     누르지 않는다 (창이 뜬 것을 본 뒤 다시 집어야 한다).
   - 커서 위치는 서버가 보내므로 화면이 새로 열려도 지난 집기를 다시 누르지 않는다 (click_seq).
   - 글자는 textContent 로만, 위치는 style.setProperty 로만 넣는다. */
(() => {
  "use strict";

  const CLICKABLE = 'button, [role="tab"], a[href], summary, input[type="checkbox"], select';
  const NO_HAND = "#release-btn, #text-form, [data-no-hand]"; // 사람이 손으로만 (손짓 대상 아님)
  const WINDOWS = '.modal, [role="dialog"], [role="alertdialog"]';
  let cursor = null;
  let hover = null;
  let lastSeq = null; // 마지막으로 본 click_seq (처음 본 값은 누르지 않는다)
  let seenWindows = new Set(); // 지난 상태 때 이미 떠 있던 창 (그 뒤 뜬 창은 이번 집기로 누르지 않는다)

  function ensureCursor() {
    if (cursor) return cursor;
    cursor = document.createElement("div");
    cursor.id = "hand-cursor";
    cursor.className = "hand-cursor";
    cursor.setAttribute("aria-hidden", "true");
    cursor.hidden = true;
    document.body.append(cursor);
    return cursor;
  }

  function usable(node) {
    if (!node || node.disabled || node.getAttribute("aria-disabled") === "true") return false;
    return node.offsetParent !== null || getComputedStyle(node).position === "fixed";
  }

  function pick(x, y) {
    const hit = document.elementFromPoint(x, y); // 커서는 pointer-events: none 이라 가려지지 않는다
    const node = hit && hit.closest(CLICKABLE);
    if (!usable(node) || node.closest(NO_HAND)) return null;
    return node;
  }

  function openWindows() {
    // 창은 position: fixed 라 offsetParent 로는 못 본다 — hidden 과 display 로 본다
    const shown = (w) => !w.hidden && getComputedStyle(w).display !== "none";
    return new Set(Array.from(document.querySelectorAll(WINDOWS)).filter(shown));
  }

  // 집기를 시작한 뒤 새로 뜬 창 안이면 누르지 않는다
  function freshWindow(node) {
    const w = node.closest(WINDOWS);
    return Boolean(w) && !seenWindows.has(w);
  }

  function setHover(node) {
    if (hover === node) return;
    if (hover) hover.classList.remove("hand-hover");
    hover = node;
    if (hover) hover.classList.add("hand-hover");
  }

  function onState(s) {
    const g = s.gesture;
    const c = ensureCursor();
    const windows = openWindows();
    if (!g || !g.present) {
      c.hidden = true;
      setHover(null);
      lastSeq = g ? g.click_seq : null;
      seenWindows = windows;
      return;
    }
    const x = g.x * window.innerWidth;
    const y = g.y * window.innerHeight;
    c.hidden = false;
    c.style.setProperty("--hx", `${x}px`);
    c.style.setProperty("--hy", `${y}px`);
    c.dataset.pinch = g.pinch ? "1" : "0";
    setHover(pick(x, y));
    if (lastSeq !== null && g.click_seq > lastSeq && Number.isFinite(g.click_x) && Number.isFinite(g.click_y)) {
      const target = pick(g.click_x * window.innerWidth, g.click_y * window.innerHeight);
      if (target && !freshWindow(target)) target.click();
    }
    lastSeq = g.click_seq;
    seenWindows = windows;
  }

  document.addEventListener("DOMContentLoaded", () => {
    ensureCursor();
    HB.onState(onState);
  });
})();
