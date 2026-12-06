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
  const LEGEND =
    "빨간 원 = 작업 구역 안의 손(팔이 멈춰요) · 하늘색 원 = 구역 밖 손 · 채운 칸 = 물건이 있음 · " +
    "굵은 하늘색 칸 = 목표 · 점선 칸 = 모름 또는 확실하지 않음";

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
    let canvas = null;
    if (big) {
      canvas = el("canvas", "overlay");
      canvas.setAttribute("aria-hidden", "true");
      box.append(canvas);
    }
    card.append(head, box);
    if (big) card.append(el("p", "hint", LEGEND));
    cams[slot] = { card, name, state, img, empty, box, canvas, live: false, want: false };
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


  /* ---------- 겹쳐 그리기 (작업 2.7): 서버가 준 도형을 위 카메라 영상 위에 그린다 ---------- */
  function css(name, fallback) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
  }

  // 영상이 칸 안에 contain 으로 들어간 실제 자리 (도형은 영상 기준 0~1 비율)
  function imageRect(v) {
    const W = v.box.clientWidth;
    const H = v.box.clientHeight;
    const nw = v.img.naturalWidth || W;
    const nh = v.img.naturalHeight || H;
    const k = Math.min(W / nw, H / nh);
    return { x: (W - nw * k) / 2, y: (H - nh * k) / 2, w: nw * k, h: nh * k };
  }

  function drawOverlay(shapes) {
    const v = cams[BIG];
    const cv = v.canvas;
    if (!cv) return;
    const dpr = window.devicePixelRatio || 1;
    const W = v.box.clientWidth;
    const H = v.box.clientHeight;
    if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) {
      cv.width = Math.round(W * dpr);
      cv.height = Math.round(H * dpr);
    }
    const ctx = cv.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    if (!v.live) return; // 영상이 없으면 그림도 없다
    const r = imageRect(v);
    const C = {
      accent: css("--accent", "#38bdf8"),
      busy: css("--busy", "#fb923c"),
      stop: css("--stop", "#ef4444"),
      muted: css("--muted", "#94a3b8"),
    };
    const px = (p) => [r.x + p[0] * r.w, r.y + p[1] * r.h];
    const poly = (points) => {
      ctx.beginPath();
      points.forEach((p, i) => {
        const [x, y] = px(p);
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.closePath();
    };
    ctx.font = "13px system-ui, sans-serif";
    ctx.textBaseline = "middle";
    for (const s of shapes || []) {
      if (s.kind === "zone") {
        ctx.setLineDash([8, 6]);
        ctx.strokeStyle = C.accent;
        ctx.lineWidth = 2;
        poly(s.points);
        ctx.stroke();
      } else if (s.kind === "slot") {
        const st = s.state;
        ctx.setLineDash(st === "unknown" || st === "unsure" ? [4, 4] : []);
        ctx.lineWidth = st === "target" ? 3 : 1.5;
        ctx.strokeStyle = st === "target" ? C.accent : st === "unsure" ? C.busy : C.muted;
        poly(s.points);
        if (st === "full" || st === "target") {
          ctx.globalAlpha = 0.35;
          ctx.fillStyle = st === "target" ? C.accent : C.busy;
          ctx.fill();
          ctx.globalAlpha = 1;
        }
        ctx.stroke();
        const [lx, ly] = px(s.points[0]);
        ctx.fillStyle = "#e6edf5";
        ctx.fillText(s.label || s.id, lx + 3, ly + 9);
      } else if (s.kind === "hand") {
        const [x, y] = px(s.center);
        ctx.setLineDash(s.state === "unknown" ? [4, 4] : []);
        ctx.lineWidth = 4;
        ctx.strokeStyle = s.state === "stop" ? C.stop : s.state === "safe" ? C.accent : C.busy;
        ctx.beginPath();
        ctx.arc(x, y, s.radius * r.w, 0, Math.PI * 2);
        if (s.state === "stop") {
          ctx.globalAlpha = 0.25;
          ctx.fillStyle = C.stop;
          ctx.fill();
          ctx.globalAlpha = 1;
        }
        ctx.stroke();
      } else if (s.kind === "note") {
        const [x, y] = px(s.pos);
        const w = ctx.measureText(s.text).width + 12;
        ctx.setLineDash([]);
        ctx.fillStyle = "rgba(5, 8, 12, 0.78)";
        ctx.fillRect(x, y - 11, w, 22);
        ctx.fillStyle = s.state === "warn" ? C.busy : "#e6edf5";
        ctx.fillText(s.text, x + 6, y);
      }
    }
    ctx.setLineDash([]);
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
    $("#rec-toggle").addEventListener("click", (e) => act(e.currentTarget, e.currentTarget.dataset.op));
    $("#photo-btn").addEventListener("click", (e) => act(e.currentTarget, "photo"));
  }

  const END_REASON = {
    stopped: "사람이 끝냈어요",
    max_length: "최대 길이에 닿아 저절로 끝났어요",
    disk_low: "남은 디스크가 모자라 끝냈어요",
    write_error: "파일을 쓰지 못해 끝났어요",
    no_camera: "녹화할 카메라가 모두 끊겨 끝났어요",
  };

  function clock(sec) {
    const m = Math.floor(sec / 60);
    return `${m}:${String(Math.floor(sec % 60)).padStart(2, "0")}`;
  }

  /* 녹화 · 사진: 어느 탭에서든 맨 위 줄의 "녹화 중" 표시가 보인다 */
  function renderRecord(s) {
    const r = s.record;
    const chip = $("#rec-chip");
    const on = Boolean(r && r.recording);
    chip.hidden = !on;
    if (on) chip.textContent = `● 녹화 중 ${clock(r.elapsed_s || 0)}`;
    const toggle = $("#rec-toggle");
    const photo = $("#photo-btn");
    toggle.textContent = on ? "녹화 끝" : "녹화 시작";
    const none = r === null || r === undefined;
    toggle.dataset.op = on ? "record_stop" : "record_start";
    toggle.disabled = toggle.dataset.busy === "1" || none;
    photo.disabled = photo.dataset.busy === "1" || none;
    const info = $("#rec-info");
    if (none) {
      info.textContent = "이 서버에는 녹화 기능이 없어요";
    } else if (on) {
      const n = Object.entries(r.frames || {})
        .map(([cam, c]) => `${cam} ${c}장`)
        .join(" · ");
      info.textContent = `녹화 중 · ${clock(r.elapsed_s || 0)} / 최대 ${clock(r.max_s || 0)} · ${n}`;
    } else if (r.last) {
      const l = r.last;
      info.textContent =
        `마지막 녹화: ${l.seconds ?? "?"}초 · ${l.lines ?? 0}장 · ${END_REASON[l.reason] || l.reason}`;
    } else {
      info.textContent = "아직 녹화하지 않았어요";
    }
    if (r && r.error) info.textContent += ` (오류: ${r.error})`;
  }

  /* 음성 카드: 마이크 소리 크기(막대), 알아들은 말, 로봇이 한 말, 안 되는 이유 */
  function renderVoice(s) {
    const v = s.voice;
    const cv = $("#wave");
    const heard = $("#voice-heard");
    const note = $("#voice-note");
    const said = (s.said || []).slice(-1)[0];
    $("#voice-said").textContent = said ? `로봇: ${said.text}` : "";
    if (!v) {
      heard.textContent = "";
      note.textContent = "이 서버에는 음성 기능이 없어요";
      return;
    }
    if (v.heard) {
      heard.textContent = `들은 말: ${v.heard.text}${v.heard.accepted ? "" : " (부르지 않아서 무시했어요)"}`;
      heard.dataset.ok = v.heard.accepted ? "yes" : "no";
    } else {
      heard.textContent = "";
    }
    const why = [];
    if (v.mic) why.push(v.mic);
    if (v.asr) why.push(v.asr);
    if (v.speaker && v.speaker.ok === false) why.push(`소리가 안 나요: ${v.speaker.error}`);
    note.textContent = why.join(" · ");
    const dpr = window.devicePixelRatio || 1;
    const W = cv.clientWidth;
    const H = cv.clientHeight;
    if (!W || !H) return;
    if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) {
      cv.width = Math.round(W * dpr);
      cv.height = Math.round(H * dpr);
    }
    const ctx = cv.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const lv = v.levels || [];
    const step = W / Math.max(lv.length, 1);
    ctx.fillStyle = css("--accent", "#38bdf8");
    lv.forEach((x, i) => {
      const h = Math.max(2, Math.min(1, x) * (H - 4));
      ctx.fillRect(i * step + 1, (H - h) / 2, Math.max(1, step - 2), h);
    });
  }

  function render(s) {
    if (!built) build();
    renderRecord(s);
    renderVoice(s);
    const d = s.devices || {};
    const busy = Boolean(d.busy);
    for (const slot of [BIG, ...SMALL]) if (d.cams && d.cams[slot]) renderCam(slot, d.cams[slot]);
    drawOverlay(HB.overlay);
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
      drawOverlay(HB.overlay);
    });
    HB.onState((s) => render(s));
  });
})();
