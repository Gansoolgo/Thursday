/* 한방 v2 설정 탭 — 팔 대기 자세 카드 (config/hanbang_v2.yaml standby).
   - [대기 자세로]: 두뇌가 "옮길까요?" 를 묻기만 한다. 움직이는 것은 말 · 글자 칸의 "응" 뒤 (승인 버튼 없음).
   - [지금 자세 기록]: 지금 손끝을 설정 파일 모양으로 보여 준다. 파일은 사람이 고친다 (서버는 안 씀).
   - 글자는 모두 textContent 로 넣는다. settings.js 와 따로 둔다 (같은 파일을 여러 작업이 고치지 않게). */
(() => {
  "use strict";

  const ARMS = [
    ["follower_1", "follower_a", "팔 1"],
    ["follower_2", "follower_b", "팔 2"],
  ];
  const $ = (sel, root = document) => root.querySelector(sel);
  const cards = {};
  let built = false;

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }

  function button(text, onClick) {
    const b = el("button", "btn", text);
    b.type = "button";
    b.addEventListener("click", () => onClick(b));
    return b;
  }

  function setEnabled(btn, why) {
    btn.disabled = btn.dataset.busy === "1" || Boolean(why);
    btn.title = why || "";
  }

  async function act(btn, op, arm) {
    const box = $("#standby-msg");
    btn.dataset.busy = "1";
    btn.disabled = true;
    try {
      const res = await HB.send(op, { arm });
      box.textContent = res.msg || res.error || (res.ok ? "했어요." : "안 됐어요.");
      box.dataset.ok = res.ok ? "1" : "0";
      box.hidden = false;
    } finally {
      delete btn.dataset.busy;
      if (HB.state) render(HB.state);
    }
  }

  function build() {
    const root = $("#standby-cards");
    if (!root) return;
    root.replaceChildren(
      ...ARMS.map(([arm, , label]) => {
        const card = el("div", "card dev");
        const head = el("strong", "dev-name", `${label} 대기 자세`);
        const value = el("p", "dev-line");
        const go = button("대기 자세로", (b) => act(b, "standby_go", arm));
        const note = button("지금 자세 기록", (b) => act(b, "standby_note", arm));
        const row = el("div", "actions");
        row.append(go, note);
        card.append(head, value, row);
        cards[arm] = { value, go, note };
        return card;
      }),
    );
    built = true;
  }

  function render(s) {
    if (!built) build();
    if (!built) return;
    const d = s.devices || {};
    const busy = Boolean(d.busy);
    const values = s.standby || {};
    for (const [arm, slot] of ARMS) {
      const c = cards[arm];
      const v = values[arm];
      const ok = Boolean(d.arms && d.arms[slot] && d.arms[slot].ok);
      c.value.textContent = v
        ? `손끝 (${v.map((n) => Math.round(n)).join(", ")}) mm`
        : "비어 있음 — 기능 꺼짐 (config/hanbang_v2.yaml 의 standby)";
      setEnabled(
        c.go,
        !v ? "대기 자세가 설정에 없어요" : !ok ? "연결돼 있지 않아요" : busy ? "작업 중이에요" : s.estop ? "정지 상태예요" : "",
      );
      setEnabled(c.note, ok ? "" : "연결돼 있지 않아요");
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    build();
    HB.onState(render);
  });
})();
