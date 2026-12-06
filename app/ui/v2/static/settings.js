/* 한방 v2 설정 탭 (작업 2.3, PRD F4 · F7).
   - 카드는 처음 한 번만 만들고, 상태가 올 때마다 글자와 속성만 고친다 (초당 10번 다시 그리지 않는다).
   - 글자는 모두 textContent 로 넣는다 (장치 이름 · 오류 문장이 HTML 로 읽히지 않게).
   - 로봇 계획을 승인하는 버튼은 없다. 글자 칸의 "응" 은 들은 말과 같은 길(source="text")로 간다. */
(() => {
  "use strict";

  const ARMS = ["follower_a", "leader_a", "follower_b", "leader_b"];
  const PAIRS = [
    ["a", "원격조작 1", "leader_a", "follower_a"],
    ["b", "원격조작 2", "leader_b", "follower_b"],
  ];
  const CAMS = ["left", "right", "side", "top", "gesture"];
  const MODELS = [
    ["asr", "음성 인식"],
    ["llm", "계획"],
    ["hand", "손 인식"],
    ["soma_seg", "조각 분할"],
  ];
  const ROUTE_TEXT = {
    stop: "정지로 처리했어요.",
    answer: "대답으로 받았어요.",
    app: "앱 조작으로 처리했어요.",
    robot: "계획을 만드는 중이에요. 운영 탭에서 보세요.",
    ignored: "받지 않았어요. (질문이 나오기 전에 한 대답이거나 빈 글자예요)",
  };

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

  /* ---------- 조작 보내기 (누르는 동안 그 버튼만 잠근다) ---------- */
  const resultBox = () => $("#settings-msg");

  function showResult(box, res) {
    const text = res.msg || res.error || (res.ok ? "했어요." : "안 됐어요.");
    box.textContent = text;
    box.dataset.ok = res.ok ? "1" : "0";
    box.hidden = false;
  }

  async function act(btn, op, args, box = resultBox()) {
    btn.dataset.busy = "1";
    btn.disabled = true;
    try {
      showResult(box, await HB.send(op, args));
    } finally {
      delete btn.dataset.busy;
      if (HB.state) render(HB.state, HB.server); // 규칙대로 다시 잠그거나 연다
    }
  }

  function button(text, cls, onClick) {
    const b = el("button", `btn ${cls}`.trim(), text);
    b.type = "button";
    b.addEventListener("click", () => onClick(b));
    return b;
  }

  // 누르는 중이 아닐 때만 규칙(why)에 따라 잠근다. why 가 있으면 이유를 툴팁으로.
  function setEnabled(btn, why) {
    btn.disabled = btn.dataset.busy === "1" || Boolean(why);
    btn.title = why || "";
  }

  /* ---------- 팔 카드 ---------- */
  const armCards = {};

  function buildArm(slot) {
    const card = el("div", "card dev");
    const head = el("div", "dev-head");
    const name = el("strong", "dev-name");
    const role = chip("", "idle");
    head.append(name, role);
    const status = chip("", "idle");
    const detail = el("p", "hint dev-detail");
    const torque = el("p", "dev-line");
    const row = el("div", "actions");
    const sw = button("연결", "", (b) => {
      const on = sw.dataset.on === "1";
      act(b, on ? "disconnect_arm" : "connect_arm", { slot });
    });
    sw.setAttribute("role", "switch");
    const tOn = button("토크 켜기", "", (b) => act(b, "torque", { slot, on: true }));
    const tOff = button("토크 끄기", "", (b) => act(b, "torque", { slot, on: false }));
    row.append(sw, tOn, tOff);
    card.append(head, status, detail, torque, row);
    armCards[slot] = { card, name, role, status, detail, torque, sw, tOn, tOff };
    return card;
  }

  function renderArm(slot, a, busy) {
    const c = armCards[slot];
    c.name.textContent = a.name;
    const isFollower = a.role === "follower";
    setChip(c.role, isFollower ? "팔로워" : "리더", "idle");
    const failed = !a.ok && a.status && a.status !== "연결 안 됨";
    setChip(c.status, a.ok ? "연결됨" : failed ? "연결 실패" : "연결 안 됨", a.ok ? "on" : failed ? "off" : "idle");
    const bits = [];
    if (a.port) bits.push(a.port);
    if (a.temp_max !== null && a.temp_max !== undefined) bits.push(`모터 ${Math.round(a.temp_max)}°C`);
    if (a.stopped) bits.push("정지 중");
    c.detail.textContent = a.error ? `${a.error}` : bits.join(" · ");
    c.torque.textContent =
      !a.ok ? "토크: 연결 후에 보여요" : a.torque_on === true ? "토크: 켜짐" : a.torque_on === false ? "토크: 꺼짐" : "토크: 알 수 없음";
    c.sw.dataset.on = a.ok ? "1" : "0";
    c.sw.setAttribute("aria-checked", a.ok ? "true" : "false");
    c.sw.textContent = a.ok ? "연결 끊기" : "연결";
    setEnabled(c.sw, busy ? "작업 중에는 바꿀 수 없어요" : "");
    setEnabled(c.tOn, a.ok ? "" : "연결돼 있지 않아요");
    setEnabled(c.tOff, !a.ok ? "연결돼 있지 않아요" : isFollower && busy ? "작업 중에는 팔로워 토크를 끌 수 없어요" : "");
  }

  /* ---------- 원격조작 카드 ---------- */
  const teleCards = {};

  function buildTele([pair, label, lead, fol]) {
    const card = el("div", "card dev");
    const head = el("div", "dev-head");
    head.append(el("strong", "dev-name", label), chip("", "idle"));
    const pairText = el("p", "hint dev-detail");
    const why = el("p", "dev-line why");
    const row = el("div", "actions");
    const toggle = button("켜기", "", (b) => {
      const on = toggle.dataset.on !== "1";
      act(b, "teleop", { pair, on });
    });
    toggle.setAttribute("role", "switch");
    row.append(toggle);
    card.append(head, pairText, why, row);
    teleCards[pair] = { card, chip: head.lastChild, pairText, why, toggle, lead, fol };
    return card;
  }

  function renderTele(pair, t, arms) {
    const c = teleCards[pair];
    const nm = (slot) => (arms[slot] ? arms[slot].name : slot);
    c.pairText.textContent = `${nm(c.lead)} → ${nm(c.fol)}`;
    setChip(c.chip, t.on ? "켜짐" : "꺼짐", t.on ? "busy" : "idle");
    // 켤 수 없으면 이유를 글자로 (PRD F7). 켜져 있으면 일꾼 상태 문장.
    c.why.textContent = t.on ? t.msg || "" : t.block || "";
    c.toggle.dataset.on = t.on ? "1" : "0";
    c.toggle.setAttribute("aria-checked", t.on ? "true" : "false");
    c.toggle.textContent = t.on ? "끄기" : "켜기";
    setEnabled(c.toggle, t.on ? "" : t.block || "");
  }

  /* ---------- 카메라 미리보기 ---------- */
  const camCards = {};

  function buildCam(slot) {
    const card = el("div", "card dev cam");
    const head = el("div", "dev-head");
    head.append(el("strong", "dev-name"), chip("", "idle"));
    const box = el("div", "preview");
    const img = el("img");
    img.alt = "";
    img.hidden = true;
    const empty = el("span", "preview-empty", "연결 안 됨");
    box.append(img, empty);
    const detail = el("p", "hint dev-detail");
    card.append(head, box, detail);
    camCards[slot] = { card, name: head.firstChild, chip: head.lastChild, img, empty, detail, live: false };
    return card;
  }

  function renderCam(slot, c) {
    const v = camCards[slot];
    v.name.textContent = c.name;
    const failed = !c.ok && c.status && c.status !== "연결 안 됨";
    setChip(v.chip, c.ok ? "연결됨" : failed ? "연결 실패" : "연결 안 됨", c.ok ? "on" : failed ? "off" : "idle");
    v.detail.textContent = c.error || (c.source && c.source !== "none" ? c.source : "");
    v.want = c.ok;
    syncPreview(slot);
  }

  // 미리보기 영상은 설정 탭이 보일 때만 받는다 (다른 탭에서는 카메라 영상을 계속 받지 않게).
  function syncPreview(slot) {
    const v = camCards[slot];
    const show = Boolean(v.want) && HB.tab === "settings";
    if (show && !v.live) {
      v.img.src = `/cam/${slot}.mjpg?t=${Date.now()}`;
      v.img.hidden = false;
      v.empty.hidden = true;
      v.live = true;
    } else if (!show && v.live) {
      v.img.removeAttribute("src");
      v.img.hidden = true;
      v.live = false;
    }
    v.empty.hidden = Boolean(v.want) && v.live;
    if (!v.want) v.empty.textContent = "연결 안 됨";
    else if (!v.live) v.empty.textContent = "미리보기는 이 탭에서만 받아요";
  }

  /* ---------- 연결 결과 줄 · 모델 · Pico ---------- */
  function renderRows(rows) {
    const ul = $("#conn-rows");
    if (!rows || rows.length === 0) {
      ul.replaceChildren(el("li", "hint", "아직 연결을 시도하지 않았어요. 위의 모두 연결을 눌러 보세요."));
      return;
    }
    ul.replaceChildren(
      ...rows.map((r) => {
        const li = el("li", "row");
        const tag = r.ok ? chip("연결됨", "on") : r.skip ? chip("건너뜀", "idle") : chip("실패", "off");
        li.append(tag, el("strong", "row-name", r.name || r.slot), el("span", "row-msg", r.msg || ""));
        return li;
      }),
    );
  }

  function renderModels(models) {
    const ul = $("#model-list");
    ul.replaceChildren(
      ...MODELS.map(([key, label]) => {
        const m = (models && models[key]) || null;
        const li = el("li", "row");
        const tag = !m ? chip("확인 중", "idle") : m.ready ? chip("준비됨", "on") : chip("없음", "off");
        li.append(tag, el("strong", "row-name", label));
        if (m && m.error) li.append(el("span", "row-msg", m.error));
        return li;
      }),
    );
  }

  function renderPico(p) {
    const box = $("#pico-card");
    if (!p) {
      box.replaceChildren(chip("확인 안 함", "idle"));
      return;
    }
    const stop = p.state === "STOP";
    const tag = stop ? chip("정지 중", "stop") : p.connected ? chip("연결됨", "on") : chip("끊김", "off");
    const lines = [];
    if (p.port) lines.push(p.port);
    if (stop && p.reasons && p.reasons.length) lines.push(`이유: ${p.reasons.join(", ")}`);
    if (p.error) lines.push(p.error);
    box.replaceChildren(tag, ...lines.map((t) => el("p", "hint dev-detail", t)));
  }

  /* ---------- 기다리는 질문 (토크 끄기 확인) ---------- */
  function renderQuestion(q) {
    const box = $("#pending-q");
    // 로봇 계획 질문은 말로만 대답한다 — 여기서는 앱 조작 질문만 보인다.
    const app = q && q.kind === "app";
    box.hidden = !app;
    if (app) {
      $("#pending-q-text").textContent = q.prompt;
      box.dataset.qid = String(q.qid);
    }
  }

  /* ---------- 그리기 ---------- */
  let built = false;

  function build() {
    $("#arm-cards").replaceChildren(...ARMS.map(buildArm));
    $("#teleop-cards").replaceChildren(...PAIRS.map(buildTele));
    $("#cam-cards").replaceChildren(...CAMS.map(buildCam));
    built = true;
  }

  function render(s, server) {
    if (!built) build();
    const d = s.devices || {};
    const busy = Boolean(d.busy);
    for (const slot of ARMS) if (d.arms && d.arms[slot]) renderArm(slot, d.arms[slot], busy);
    for (const [pair] of PAIRS) if (d.teleop && d.teleop[pair]) renderTele(pair, d.teleop[pair], d.arms || {});
    for (const slot of CAMS) if (d.cams && d.cams[slot]) renderCam(slot, d.cams[slot]);
    renderRows(s.rows);
    renderModels(server && server.models);
    renderPico(server && server.pico);
    renderQuestion(s.question);
    // 모두 연결 · 모두 끊기는 작업 중에는 서버가 거절한다 — 이유를 미리 보여 준다
    setEnabled($("#connect-all"), busy ? "작업 중에는 바꿀 수 없어요" : "");
    setEnabled($("#disconnect-all"), busy ? "작업 중에는 바꿀 수 없어요" : "");
  }

  /* ---------- 시작 ---------- */
  document.addEventListener("DOMContentLoaded", () => {
    build();
    $("#connect-all").addEventListener("click", (e) => act(e.currentTarget, "connect_all", {}));
    $("#disconnect-all").addEventListener("click", (e) => act(e.currentTarget, "disconnect_all", {}));
    $("#pending-q-cancel").addEventListener("click", (e) => {
      const qid = Number($("#pending-q").dataset.qid);
      act(e.currentTarget, "cancel_question", { qid });
    });

    $("#text-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const input = $("#text-input");
      const text = input.value.trim();
      if (!text) return;
      const btn = e.currentTarget.querySelector("button");
      btn.disabled = true;
      // 지금 떠 있는 질문 번호를 같이 보낸다 — 질문이 나오기 전에 한 대답은 두뇌가 받지 않는다.
      const q = HB.state && HB.state.question;
      const res = await HB.send("say", { text, seen_q: q ? q.qid : null });
      const box = $("#text-result");
      box.textContent = res.ok ? ROUTE_TEXT[res.route] || "보냈어요." : res.error || "보내지 못했어요.";
      box.dataset.ok = res.ok ? "1" : "0";
      box.hidden = false;
      if (res.ok) input.value = "";
      btn.disabled = false;
      input.focus();
    });

    document.addEventListener("hb:tab", () => {
      for (const slot of CAMS) syncPreview(slot);
    });
    HB.onState(render);
  });
})();
