/* 한방 v2 운영 탭 (작업 2.6, PRD F3).
   - 위 카메라를 크게, 손목 2대 · 측면을 작게. 영상은 운영 탭이 보일 때만 받는다.
   - 오른쪽: 지금 하는 일 · 6단계 진행 막대(듣기 → 계획 → 안전 → 확인 → 실행 → 결과) · 단계 목록.
   - 팔 1 · 2 카드(토크 버튼) · 원격조작 1 · 2 스위치. 작업 중에는 팔로워 토크를 끌 수 없다.
   - 카드는 처음 한 번만 만들고 상태가 올 때마다 글자와 속성만 고친다. 글자는 textContent 로만 넣는다.
   - 로봇 계획을 승인하는 버튼은 없다. 로봇이 물으면 말로 대답한다. */
(() => {
  "use strict";

  const STAGES = ["듣기", "계획", "안전", "확인", "실행", "결과"];
  const STAGE_OF_KIND = { hear: "듣기", plan: "계획", gate: "안전", ask: "확인", act: "실행", say: "결과" };
  const FOLLOWERS = ["follower_a", "follower_b"];
  const PAIRS = [
    ["a", "원격조작 1", "leader_a", "follower_a"],
    ["b", "원격조작 2", "leader_b", "follower_b"],
  ];
  const BIG = "top";
  const SMALL = ["left", "right", "side"];
  const MAX_STEPS = 8;
  const IDLE_FSM = new Set(["IDLE", "DONE", "ESTOP"]);

  const $ = (sel, root = document) => root.querySelector(sel);

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }

  function chip(text, state) {
    const c = el("span", "chip", text);
    c.dataset.state = state;
    return c;
  }

  function setChip(c, text, state) {
    c.textContent = text;
    c.dataset.state = state;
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

  async function act(btn, op, args) {
    btn.dataset.busy = "1";
    btn.disabled = true;
    const box = $("#ops-msg");
    try {
      const res = await HB.send(op, args);
      box.textContent = res.msg || res.error || (res.ok ? "했어요." : "안 됐어요.");
      box.dataset.ok = res.ok ? "1" : "0";
      box.hidden = false;
    } finally {
      delete btn.dataset.busy;
      if (HB.state) render(HB.state);
    }
  }

  /* ---------- 카메라 ---------- */
  const cams = {};

  function buildCam(slot, big) {
    const card = el("div", big ? "card cam cam-big" : "card cam");
    const head = el("div", "dev-head");
    const name = el("strong", "dev-name");
    const state = chip("", "idle");
    head.append(name, state);
    const box = el("div", big ? "preview preview-wide" : "preview");
    const img = el("img");
    img.alt = "";
    img.hidden = true;
    const empty = el("span", "preview-empty", "연결 안 됨 · 설정 탭에서 모두 연결");
    box.append(img, empty);
    card.append(head, box);
    cams[slot] = { card, name, state, img, empty, live: false, want: false };
    return card;
  }

  function renderCam(slot, c) {
    const v = cams[slot];
    v.name.textContent = c.name;
    setChip(v.state, c.ok ? "연결됨" : "연결 안 됨", c.ok ? "on" : "idle");
    v.want = c.ok;
    syncPreview(slot);
  }

  // 영상은 운영 탭이 보일 때만 받는다 (다른 탭에서는 카메라 영상을 계속 받지 않게).
  function syncPreview(slot) {
    const v = cams[slot];
    const show = v.want && HB.tab === "main";
    if (show && !v.live) {
      v.img.src = `/cam/${slot}.mjpg?t=${Date.now()}`;
      v.img.hidden = false;
      v.live = true;
    } else if (!show && v.live) {
      v.img.removeAttribute("src");
      v.img.hidden = true;
      v.live = false;
    }
    v.empty.hidden = v.want && v.live;
    if (!v.want) v.empty.textContent = "연결 안 됨 · 설정 탭에서 모두 연결";
    else if (!v.live) v.empty.textContent = "영상은 이 탭에서만 받아요";
  }

  /* ---------- 진행 막대 · 단계 목록 ---------- */
  const stageItems = [];

  function buildStageBar() {
    const bar = $("#stage-bar");
    STAGES.forEach((name, i) => {
      const li = el("li", "stage");
      li.append(el("span", "stage-no", String(i + 1)), el("span", "stage-name", name));
      li.dataset.state = "pending";
      stageItems.push(li);
    });
    bar.replaceChildren(...stageItems);
  }

  function renderStageBar(s) {
    const cur = s.stage === null || s.stage === undefined ? -1 : s.stage;
    const busy = !IDLE_FSM.has(s.fsm);
    stageItems.forEach((li, i) => {
      let state = "pending";
      if (i < cur) state = "done";
      else if (i === cur) state = s.estop ? "stop" : busy ? "current" : "done";
      li.dataset.state = state;
      if (state === "current") li.setAttribute("aria-current", "step");
      else li.removeAttribute("aria-current");
    });
    $("#stage-bar").setAttribute(
      "aria-label",
      cur < 0 ? "아직 시작 전" : `${STAGES[cur]} 단계${busy ? " 진행 중" : ""}`,
    );
  }

  let stepKey = "";

  function renderSteps(s) {
    const rows = (s.steps || []).slice(-MAX_STEPS).reverse(); // 새것이 위
    const last = rows[0];
    const key = `${(s.steps || []).length}:${last ? last.at : ""}`;
    if (key === stepKey) return; // 바뀐 게 없으면 다시 그리지 않는다
    stepKey = key;
    const ol = $("#step-list");
    if (rows.length === 0) {
      ol.replaceChildren(el("li", "hint", "아직 한 일이 없어요."));
      return;
    }
    ol.replaceChildren(
      ...rows.map((r) => {
        const li = el("li", "step");
        const text = el("span", "step-text", r.t);
        text.title = r.t; // 긴 글(계획 원문 등)은 두 줄로 줄이고 전체는 마우스를 올리면 본다
        li.append(el("span", "step-at", `${r.at}초`), chip(STAGE_OF_KIND[r.k] || "기타", "idle"), text);
        return li;
      }),
    );
  }

  /* ---------- 팔 · 원격조작 카드 ---------- */
  const arms = {};
  const teles = {};

  function buildArm(slot) {
    const card = el("div", "card dev");
    const head = el("div", "dev-head");
    const name = el("strong", "dev-name");
    const state = chip("", "idle");
    head.append(name, state);
    const detail = el("p", "hint dev-detail");
    const torque = el("p", "dev-line");
    const row = el("div", "actions");
    const on = button("토크 켜기", (b) => act(b, "torque", { slot, on: true }));
    const off = button("토크 끄기", (b) => act(b, "torque", { slot, on: false }));
    row.append(on, off);
    card.append(head, detail, torque, row);
    arms[slot] = { card, name, state, detail, torque, on, off };
    return card;
  }

  function renderArm(slot, a, busy) {
    const c = arms[slot];
    c.name.textContent = a.name;
    setChip(c.state, a.ok ? "연결됨" : "연결 안 됨", a.ok ? "on" : "idle");
    const bits = [];
    if (a.temp_max !== null && a.temp_max !== undefined) bits.push(`모터 ${Math.round(a.temp_max)}°C`);
    if (a.stopped) bits.push("정지 중");
    c.detail.textContent = a.error || bits.join(" · ");
    c.torque.textContent = !a.ok
      ? "토크: 연결 후에 보여요"
      : a.torque_on === true
        ? "토크: 켜짐"
        : a.torque_on === false
          ? "토크: 꺼짐"
          : "토크: 알 수 없음";
    setEnabled(c.on, a.ok ? "" : "연결돼 있지 않아요");
    setEnabled(c.off, !a.ok ? "연결돼 있지 않아요" : busy ? "작업 중에는 팔로워 토크를 끌 수 없어요" : "");
  }

  function buildTele([pair, label, lead, fol]) {
    const card = el("div", "card dev");
    const head = el("div", "dev-head");
    const state = chip("", "idle");
    head.append(el("strong", "dev-name", label), state);
    const pairText = el("p", "hint dev-detail");
    const why = el("p", "dev-line why");
    const row = el("div", "actions");
    const toggle = button("켜기", (b) => act(b, "teleop", { pair, on: toggle.dataset.on !== "1" }));
    toggle.setAttribute("role", "switch");
    row.append(toggle);
    card.append(head, pairText, why, row);
    teles[pair] = { card, state, pairText, why, toggle, lead, fol };
    return card;
  }

  function renderTele(pair, t, devArms) {
    const c = teles[pair];
    const nm = (slot) => (devArms[slot] ? devArms[slot].name : slot);
    c.pairText.textContent = `${nm(c.lead)} → ${nm(c.fol)}`;
    setChip(c.state, t.on ? "켜짐" : "꺼짐", t.on ? "busy" : "idle");
    c.why.textContent = t.on ? t.msg || "" : t.block || "";
    c.toggle.dataset.on = t.on ? "1" : "0";
    c.toggle.setAttribute("aria-checked", t.on ? "true" : "false");
    c.toggle.textContent = t.on ? "끄기" : "켜기";
    setEnabled(c.toggle, t.on ? "" : t.block || "");
  }

  /* ---------- 그리기 ---------- */
  let built = false;

  function build() {
    $("#cam-big").replaceChildren(buildCam(BIG, true));
    $("#cam-small").replaceChildren(...SMALL.map((s) => buildCam(s, false)));
    buildStageBar();
    $("#ops-arms").replaceChildren(
      ...FOLLOWERS.map(buildArm),
      ...PAIRS.map(buildTele),
    );
    built = true;
  }

  function render(s) {
    if (!built) build();
    const d = s.devices || {};
    const busy = Boolean(d.busy);
    for (const slot of [BIG, ...SMALL]) if (d.cams && d.cams[slot]) renderCam(slot, d.cams[slot]);
    renderStageBar(s);
    renderSteps(s);
    for (const slot of FOLLOWERS) if (d.arms && d.arms[slot]) renderArm(slot, d.arms[slot], busy);
    for (const [pair] of PAIRS) if (d.teleop && d.teleop[pair]) renderTele(pair, d.teleop[pair], d.arms || {});
    // 로봇이 물으면 말로 대답하라고만 알린다 (화면에 승인 버튼은 없다)
    const q = s.question;
    const ask = q && q.kind === "plan" ? q : null;
    $("#ops-ask").hidden = !ask;
    if (ask) $("#ops-ask-text").textContent = ask.prompt;
    const said = (s.said || []).slice(-1)[0];
    $("#said").textContent = said ? `마지막으로 한 말: ${said.text}` : "";
    setChip($("#ear-chip"), `귀: ${s.ear || "대기"}`, s.ear && s.ear !== "대기" ? "busy" : "idle");
    $("#hand-line").textContent = s.hand_fresh
      ? `손 ${s.hands || 0}개 감지 중`
      : "손 감지가 돌지 않아요 (로봇 명령은 보류돼요)";
  }

  document.addEventListener("DOMContentLoaded", () => {
    build();
    document.addEventListener("hb:tab", () => {
      for (const slot of [BIG, ...SMALL]) syncPreview(slot);
    });
    HB.onState((s) => render(s));
  });
})();
