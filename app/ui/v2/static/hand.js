/* 한방 v2 손짓 (작업 4.2, PRD F10).
   - 서버가 보낸 손 커서 위치(snapshot.gesture)에 동그란 커서를 띄우고, 집기를 시작하면 그 자리의 버튼을 누른다.
   - 눌러지는 것은 마우스로 누를 수 있는 것과 같다 (버튼 · 탭 · 링크). 로봇 계획을 시키는 길은 화면에 없다.
   - 토크 끄기는 확인 창이 따로 뜨므로 집기를 한 번 더 해야 끈다 (창의 버튼도 같은 방식으로 눌린다).
   - 커서 위치는 서버가 보내므로 화면이 새로 열려도 지난 집기를 다시 누르지 않는다 (click_seq).
   - 글자는 textContent 로만, 위치는 style.setProperty 로만 넣는다. */
(() => {
  "use strict";

  const CLICKABLE = 'button, [role="tab"], a[href], summary, input[type="checkbox"], select';
  let cursor = null;
  let hover = null;
  let lastSeq = null; // 마지막으로 본 click_seq (처음 본 값은 누르지 않는다)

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
    return usable(node) ? node : null;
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
    if (!g || !g.present) {
      c.hidden = true;
      setHover(null);
      lastSeq = g ? g.click_seq : null;
      return;
    }
    const x = g.x * window.innerWidth;
    const y = g.y * window.innerHeight;
    c.hidden = false;
    c.style.setProperty("--hx", `${x}px`);
    c.style.setProperty("--hy", `${y}px`);
    c.dataset.pinch = g.pinch ? "1" : "0";
    const target = pick(x, y);
    setHover(target);
    if (lastSeq !== null && g.click_seq > lastSeq && target) target.click();
    lastSeq = g.click_seq;
  }

  document.addEventListener("DOMContentLoaded", () => {
    ensureCursor();
    HB.onState(onState);
  });
})();
