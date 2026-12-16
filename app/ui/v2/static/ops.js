/* 한방 v2 운영 탭 (작업 2.6, PRD F3).
   - 맨 위: 지금 하는 일 · 6단계 진행선(듣기 → 계획 → 가드레일 → 확인 → 실행 → 결과). 상태에 따라 색이 바뀐다.
   - 위 카메라를 크게, 손목 2대 · 측면을 작게. 영상은 운영 탭이 보일 때만 받는다.
   - 접어 둔 것: 팔 1 · 2 카드(토크 버튼) · 원격조작 1 · 2 스위치 · 녹화 · 단계 목록 · 준비 상태 · 음성 · 손짓.
     접혀 있어도 제목 줄에 지금 상태를 보인다. 작업 중에는 팔로워 토크를 끌 수 없다.
   - 카드는 처음 한 번만 만들고 상태가 올 때마다 글자와 속성만 고친다. 글자는 textContent 로만 넣는다.
   - 로봇 계획을 승인하는 버튼은 없다. 로봇이 물으면 말로 대답한다. */
(() => {
  "use strict";

  const STAGES = ["듣기", "계획", "가드레일", "확인", "실행", "결과"];
  const STAGE_OF_KIND = { hear: "듣기", plan: "계획", gate: "가드레일", ask: "확인", act: "실행", say: "결과" };
  const FOLLOWERS = ["follower_a", "follower_b"];
  const PAIRS = [
    ["a", "원격조작 1", "leader_a", "follower_a"],
    ["b", "원격조작 2", "leader_b", "follower_b"],
  ];
  const BIG = "top";
  const SMALL = ["left", "right", "side"];
  const MAX_STEPS = 8;
  const SNAPSHOT_STEPS = 30; // 서버가 스냅숏에 싣는 진행 줄 수 (이만큼 차면 앞이 잘렸을 수 있다)
  const STAGE_NO = { hear: 0, plan: 1, gate: 2, ask: 3, act: 4, say: 5 }; // 진행 줄 종류 → 단계 번호
  const IDLE_FSM = new Set(["IDLE", "DONE", "ESTOP"]);
  const SIDE = "side"; // 작은 화면 중 손바닥 윤곽을 그리는 곳
  // "색 안내 보기" 를 누르면 펼쳐지는 줄
  const LEGEND = [
    "손 테두리 빨강 = 로봇 구역 안 (가까운 팔이 멈춰요) · 하늘색 = 사람 구역 · 건넴 띠",
    "손 안쪽 색: 파랑 = 왼손 손바닥 · 주황 = 오른손 손바닥 · 회색 = 손바닥 아님",
    "초록 = 손바닥 부분, + = 손바닥 중심",
    "초록 영역(팔 손바닥 놓는 곳) 안에 + 가 있으면 팔이 와요 (놓는 자리는 + 보다 약 7cm 로봇 쪽, 12/11 실측 보정)",
    "보라 점선 = 손 멈추는 띠",
    "흐린 점선 = 팔이 멈추지 않는 손 (손 감지가 못 봄)",
    "채운 칸 = 물건이 있음 · 굵은 하늘색 칸 = 목표 · 점선 칸 = 모름 또는 확실하지 않음",
  ];
  // 손 종류 색 (spikes/hand3/hand3_view.py 와 같은 색)
  const HAND_COLOR = { left_palm: "#1e78ff", right_palm: "#ff8c00", hand_other: "#969696" };
  const PALM_COLOR = "#3cc83c";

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
    const card = el("div", big ? "cam cam-big" : "cam");
    const head = el("div", "cam-tag"); // 이름 · 연결 상태는 영상 위에 겹친다
    const name = el("strong", "dev-name");
    const state = chip("", "idle");
    head.append(name, state);
    const box = el("div", "preview");
    const img = el("img");
    img.alt = "";
    img.hidden = true;
    const empty = el("span", "preview-empty", "연결 안 됨 · 설정 탭에서 모두 연결");
    box.append(img, empty);
    let canvas = null;
    if (big || slot === SIDE) {
      canvas = el("canvas", "overlay");
      canvas.setAttribute("aria-hidden", "true");
      box.append(canvas);
    }
    card.append(head, box);
    const v = { card, name, state, img, empty, box, canvas, live: false, want: false, err: false };
    cams[slot] = v;
    img.addEventListener("load", () => {
      v.err = false;
      syncPreview(slot);
    });
    img.addEventListener("error", () => {
      if (!v.live) return;
      // 영상 요청이 실패했다: 안내를 띄우고 잠시 뒤 다시 받는다 (연결 상태가 그대로여도)
      v.err = true;
      v.live = false;
      v.img.removeAttribute("src");
      v.img.hidden = true;
      syncPreview(slot);
      clearTimeout(v.retry);
      v.retry = setTimeout(() => {
        v.err = false; // 오류 표시를 풀어야 syncPreview 가 영상을 다시 요청한다
        syncPreview(slot);
      }, 2000);
    });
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
    if (show && !v.live && !v.err) {
      v.img.src = `/cam/${slot}.mjpg?t=${Date.now()}`;
      v.img.hidden = false;
      v.live = true;
    } else if (!show && v.live) {
      v.img.removeAttribute("src");
      v.img.hidden = true;
      v.live = false;
    }
    if (!show) v.err = false;
    v.empty.hidden = v.want && v.live && !v.err;
    if (!v.want) v.empty.textContent = "연결 안 됨 · 설정 탭에서 모두 연결";
    else if (v.err) v.empty.textContent = "영상을 받지 못했어요 — 다시 받는 중";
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

  /* 건넴 영역 켜고 끄기 (브라우저에 기억) */
  const HANDOVER_KEY = "hb.showHandover";
  function handoverShown() {
    try {
      return localStorage.getItem(HANDOVER_KEY) !== "0";
    } catch {
      return true;
    }
  }
  function setHandoverShown(on) {
    try {
      localStorage.setItem(HANDOVER_KEY, on ? "1" : "0");
    } catch {
      /* 저장 못 해도 이번 화면에는 적용 */
    }
  }

  function drawAllOverlays() {
    drawOverlay(BIG, HB.overlay);
    drawOverlay(SIDE, HB.overlaySide);
  }

  function drawOverlay(slot, shapes) {
    const v = cams[slot];
    const cv = v && v.canvas;
    if (!cv) return;
    const big = slot === BIG;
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
      ok: css("--ok", "#34d399"),
      think: css("--think", "#a78bfa"),
    };
    const showHandover = handoverShown();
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
    const label = (text, x, y, color) => {
      const w = ctx.measureText(text).width + 10;
      ctx.setLineDash([]);
      ctx.fillStyle = "rgba(5, 8, 12, 0.72)";
      ctx.fillRect(x, y - 10, w, 20);
      ctx.fillStyle = color;
      ctx.fillText(text, x + 5, y);
    };
    for (const s of shapes || []) {
      if (s.kind === "handover") {
        if (!showHandover) continue;
        const band = s.state === "band";
        ctx.setLineDash(band ? [6, 5] : []);
        ctx.lineWidth = band ? 1.5 : 2;
        ctx.strokeStyle = band ? C.think : C.ok;
        poly(s.points);
        if (!band) {
          ctx.globalAlpha = 0.14;
          ctx.fillStyle = C.ok;
          ctx.fill();
          ctx.globalAlpha = 1;
        }
        ctx.stroke();
        // 이름: 띠는 왼쪽 위, 팔 네모는 왼쪽 아래 (서로 겹치지 않게)
        const xs = s.points.map((p) => px(p)[0]);
        const ys = s.points.map((p) => px(p)[1]);
        const x0 = Math.min(...xs);
        label(s.label || "", x0 + 4, band ? Math.min(...ys) + 12 : Math.max(...ys) - 12, band ? C.think : C.ok);
      } else if (s.kind === "palm") {
        // 손바닥 부분 (초록) + 조각 놓을 점 (+)
        ctx.setLineDash([]);
        if (s.points) {
          poly(s.points);
          ctx.globalAlpha = 0.4;
          ctx.fillStyle = PALM_COLOR;
          ctx.fill();
          ctx.globalAlpha = 1;
          ctx.lineWidth = 1.5;
          ctx.strokeStyle = PALM_COLOR;
          ctx.stroke();
        }
        const [x, y] = px(s.center);
        const k = big ? 10 : 6;
        for (const [w, color] of [[5, "#ffffff"], [2, "#ef4444"]]) {
          ctx.lineWidth = w;
          ctx.strokeStyle = color;
          ctx.beginPath();
          ctx.moveTo(x - k, y);
          ctx.lineTo(x + k, y);
          ctx.moveTo(x, y - k);
          ctx.lineTo(x, y + k);
          ctx.stroke();
        }
      } else if (s.kind === "hand" && s.shape === "outline") {
        // 손 하나에 윤곽 하나: 안쪽 옅은 색 = 손 종류, 테두리 = 멈춤 여부 (측면은 손 종류 색)
        const kindColor = HAND_COLOR[s.hand] || C.muted;
        const edge =
          s.state === "stop" ? C.stop : s.state === "safe" ? C.accent : s.state === "none" ? kindColor : C.busy;
        poly(s.points);
        ctx.globalAlpha = 0.22;
        ctx.fillStyle = kindColor;
        ctx.fill();
        ctx.globalAlpha = 1;
        ctx.setLineDash(s.state === "unknown" ? [4, 4] : []);
        ctx.lineWidth = big ? 3 : 2;
        ctx.strokeStyle = edge;
        ctx.stroke();
        if (big && s.label) {
          // 이름표는 손 위에. 손이 화면 위에 걸려 자리가 없으면 손 아래에 (화면 밖으로 밀리지 않게)
          const xs = s.points.map((p) => px(p)[0]);
          const ys = s.points.map((p) => px(p)[1]);
          const top = Math.min(...ys) - 14;
          const y = top >= r.y + 10 ? top : Math.min(Math.max(...ys) + 14, r.y + r.h - 10);
          label(s.label, Math.max(Math.min(...xs), r.x), y, kindColor);
        }
      } else if (s.kind === "hand_extra") {
        // 손바닥 모델만 찾은 손 — 팔은 이 손으로 멈추지 않는다
        ctx.setLineDash([3, 5]);
        ctx.lineWidth = 1.5;
        ctx.strokeStyle = C.muted;
        poly(s.points);
        ctx.stroke();
      } else if (s.kind === "zone") {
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
        if (s.label) {
          const color = s.palm === "up" ? C.ok : s.palm === "down" ? C.stop : C.muted;
          label(s.label, x + s.radius * r.w + 4, y - s.radius * r.w, color);
        }
      } else if (s.kind === "cube") {
        // 소마 큐브 다음 조각 자리 (#235 PR-C). cube.js 가 없으면 그리지 않는다
        if (window.HBCube && window.HBCube.overlay) window.HBCube.overlay(ctx, s, px);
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
    STAGES.forEach((name) => {
      const li = el("li", "stage-step", name);
      li.dataset.state = "pending";
      stageItems.push(li);
    });
    bar.replaceChildren(...stageItems);
  }

  function renderStageBar(s) {
    const cur = s.stage === null || s.stage === undefined ? -1 : s.stage;
    const busy = !IDLE_FSM.has(s.fsm);
    // 실제로 거친 단계만 '끝남' 으로 칠한다 (아무것도 안 하고 ■ 를 눌러도 앞 단계가 끝난 것처럼 안 보이게).
    // 진행 줄이 한도(30줄)에 차서 오래된 줄이 잘렸으면 거친 것으로 본다.
    const rows = s.steps || [];
    const seen = new Set(rows.map((r) => STAGE_NO[r.k]).filter((n) => n !== undefined));
    const truncated = rows.length >= SNAPSHOT_STEPS;
    stageItems.forEach((li, i) => {
      let state = "pending";
      if (i < cur) state = truncated || seen.has(i) ? "done" : "pending";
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
    const key = `${(s.steps || []).length}:${last ? `${last.at}|${last.k}|${last.t}` : ""}`;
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

  /* ---------- 지금 하는 일 · 접은 줄의 지금 상태 ---------- */
  const NOW_LABEL = { idle: "대기 중", work: "지금 하는 중", ask: "로봇이 묻고 있어요", stop: "정지 중" };
  const LONG_TEXT = 60; // 이보다 긴 문장은 글씨를 줄인다 (카메라가 화면 밖으로 밀리지 않게)

  // 정지가 가장 먼저다: 정지 중에는 질문이 남아 있어도 빨강
  function nowState(s, ask) {
    if (s.estop) return "stop";
    if (ask) return "ask";
    // 작업이 도는 사이 로봇이 말하면 진행 상태가 "대기" 로 바뀌기도 한다: 팔이 움직이면 "하는 중" 이다
    return IDLE_FSM.has(s.fsm) && !HB.working(s) ? "idle" : "work";
  }

  function renderNow(s, ask) {
    const now = nowState(s, ask);
    // 쉬운 말은 doing.js 가 만든다. 기록 원문은 마우스를 올리거나 단계 목록에서 본다
    setText($("#doing"), HB.plainDoing(s));
    $("#doing").title = s.doing || "";
    $("#now-card").dataset.now = now;
    renderArmRows(s);
    const label = now === "idle" && s.fsm === "DONE" ? "끝났어요" : now === "work" && s.fsm === "HOLD" && !HB.moving(s) ? "보류했어요" : NOW_LABEL[now];
    setText($("#now-state"), label);
    for (const id of ["#doing", "#ops-ask-text"]) {
      const node = $(id);
      node.dataset.long = node.textContent.length > LONG_TEXT ? "1" : "0";
    }
  }

  // 팔마다 한 줄: 같은 내용이면 다시 그리지 않는다 (0.5초마다 상태가 온다)
  function renderArmRows(s) {
    const list = $("#arm-rows");
    const rows = HB.armRows ? HB.armRows(s) : [];
    const key = JSON.stringify(rows);
    if (list.dataset.key === key) return;
    list.dataset.key = key;
    list.hidden = rows.length === 0;
    list.replaceChildren(
      ...rows.map((r) => {
        const li = document.createElement("li");
        li.className = "arm-row";
        li.dataset.state = r.state;
        const name = document.createElement("span");
        name.className = "arm-row-name";
        name.textContent = r.name;
        const what = document.createElement("span");
        what.className = "arm-row-text";
        what.textContent = r.text;
        li.append(name, what);
        return li;
      }),
    );
  }

  // 보정 경고 줄은 calib.js 가 채운다. 여기서는 접은 한 줄(몇 건 · 첫 줄)만 만든다.
  function renderCalibFold() {
    const lines = Array.from($("#calib-warn-main").children, (li) => li.textContent);
    $("#calib-fold").hidden = lines.length === 0;
    setText($("#calib-fold-text"), lines.length ? `카메라 보정 경고 ${lines.length}건: ${lines[0]}` : "");
  }

  function foldNow(id, text, warn) {
    const node = $(id);
    setText(node, text);
    node.dataset.warn = warn ? "1" : "0";
  }

  function renderFolds(s) {
    const d = s.devices || {};
    const fol = FOLLOWERS.map((slot) => d.arms && d.arms[slot]).filter(Boolean);
    const ok = fol.filter((a) => a.ok).length;
    const off = fol.filter((a) => a.ok && a.torque_on === false).length;
    const stopped = fol.filter((a) => a.stopped).length;
    const tele = PAIRS.filter(([pair]) => d.teleop && d.teleop[pair] && d.teleop[pair].on).map(([, label]) => `${label} 켜짐`);
    const arms = [`팔 ${fol.length}개 중 ${ok}개 연결됨`];
    // 손 감지는 팔 하나만 세우기도 한다 (그때 전체 정지 표시는 없다)
    if (stopped) arms.push(`정지 중 ${stopped}개`);
    if (off) arms.push(`토크 꺼짐 ${off}개`);
    foldNow("#fold-arms", [...arms, ...tele].join(" · "), ok < fol.length || stopped > 0 || off > 0 || tele.length > 0);
    const r = s.record;
    let rec = !r ? "녹화 기능 없음" : r.recording ? `녹화 중 ${clock(r.elapsed_s || 0)}` : "녹화 안 함";
    if (r && r.error) rec += " · 오류"; // 녹화 중에도 오류가 있을 수 있다 (둘 다 보인다)
    foldNow("#fold-rec", rec, Boolean(r && (r.recording || r.error)));
    const n = (s.steps || []).length;
    foldNow("#fold-steps", n ? `최근 ${Math.min(n, MAX_STEPS)}줄` : "아직 없음", false);
    // 손 감지가 안 돌면 로봇 명령이 보류되므로 접혀 있어도 알린다
    const v = s.voice;
    const bad = Boolean(v && (v.mic || v.asr || (v.speaker && v.speaker.ok === false)));
    const voice = !v ? "음성 없음" : bad ? "음성 확인 필요" : "음성 켜짐";
    foldNow("#fold-voice", `${voice} · ${s.hand_fresh ? "손 감지 중" : "손 감지 안 됨"}`, bad || !s.hand_fresh);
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
    // 누르는 동안(마우스를 뗄 때까지) 다른 곳에서 상태가 뒤집히면 그 입력은 버린다:
    // 끄려고 누른 것이 켜기로 바뀌어 나가지 않게.
    let pressedOn = null;
    const toggle = button("켜기", (b) => {
      const was = pressedOn;
      pressedOn = null;
      if (was !== null && was !== toggle.dataset.on) return;
      act(b, "teleop", { pair, on: toggle.dataset.on !== "1" });
    });
    toggle.addEventListener("pointerdown", () => {
      pressedOn = toggle.dataset.on;
    });
    toggle.addEventListener("pointercancel", () => {
      pressedOn = null;
    });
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
    $("#cam-legend-list").replaceChildren(...LEGEND.map((t) => el("li", "", t)));
    buildStageBar();
    buildScene();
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

  /* ---------- 호출 장면 (작업 4.6, F11) ----------
     귀 상태(s.ear)를 네 장면(부름 → 듣는 중 → 생각 중 → 대답)과 대기로 보여 준다.
     여기서는 data-scene 과 글자, 막대 높이(--h), 원 모양(d)만 바꾼다. 읽기 전용.
     원은 상태 소식이 올 때마다 다시 그린다 (타이머 없음). 부름 · 듣는 중에는 마이크 소리만큼만 일렁이고,
     대답 · 생각 중에는 소리 크기를 알 수 없어 CSS 가 돌린다. */
  const SCENE_OF_EAR = {
    "대기": "대기",
    "부름 받음": "부름",
    "듣는 중": "듣는 중",
    "생각 중": "생각 중",
    "말하는 중": "대답",
  };
  const SCENE_TEXT = {
    "대기": "써스데이라고 불러 보세요",
    "부름": "네, 말씀하세요",
    "생각 중": "생각하는 중…",
  };
  const BAR_COUNT = 40;
  const bars = [];

  const ORB_POINTS = 10;
  // 바깥 원부터 가운데까지: 반지름, 가장 크게 일렁일 때의 비율
  const ORB_LAYERS = [[82, 0.14], [70, 0.11], [52, 0.15], [26, 0.18]];
  let orbPhase = 0;

  // 마이크 크기(0~1) → 일렁임 세기. 조용한 방(0.3 아래)은 0 이라 둥근 원 그대로다.
  const orbAmp = (x) => Math.min(1, Math.max(0, (x - 0.3) / 0.4));

  // 점 ORB_POINTS 개를 부드럽게 잇는 닫힌 곡선
  function blobPath(radius, wave, amp, phase, seed) {
    const pts = [];
    for (let i = 0; i < ORB_POINTS; i++) {
      const a = (i / ORB_POINTS) * 2 * Math.PI;
      const k = 0.6 * Math.sin(2 * a + phase + seed) + 0.4 * Math.sin(3 * a - 1.7 * phase + 2.3 * seed);
      const r = radius * (1 + wave * amp * k);
      pts.push([r * Math.cos(a), r * Math.sin(a)]);
    }
    const at = (i) => pts[(i + ORB_POINTS) % ORB_POINTS];
    const n = (x) => x.toFixed(1);
    let d = `M ${n(pts[0][0])} ${n(pts[0][1])}`;
    for (let i = 0; i < ORB_POINTS; i++) {
      const [p0, p1, p2, p3] = [at(i - 1), at(i), at(i + 1), at(i + 2)];
      d += ` C ${n(p1[0] + (p2[0] - p0[0]) / 6)} ${n(p1[1] + (p2[1] - p0[1]) / 6)}`;
      d += ` ${n(p2[0] - (p3[0] - p1[0]) / 6)} ${n(p2[1] - (p3[1] - p1[1]) / 6)} ${n(p2[0])} ${n(p2[1])}`;
    }
    return `${d} Z`;
  }

  function drawOrb(amp) {
    ORB_LAYERS.forEach(([radius, wave], i) => {
      $(`#orb-p${i}`).style.setProperty("d", `path("${blobPath(radius, wave, amp, orbPhase, i * 1.9)}")`);
    });
    $(".orb").style.setProperty("--orb-scale", (1 + 0.07 * amp).toFixed(3));
  }

  function buildScene() {
    for (let i = 0; i < BAR_COUNT; i++) bars.push(el("span", "scene-bar"));
    $("#scene-bars").replaceChildren(...bars);
    drawOrb(0);
  }

  // steps 에서 k 가 "plan" 인 가장 마지막 줄의 글자. 없으면 빈 글자 (지어내지 않는다).
  function planLine(s) {
    const steps = s.steps || [];
    for (let i = steps.length - 1; i >= 0; i--) {
      if (steps[i] && steps[i].k === "plan") return steps[i].t || "";
    }
    return "";
  }

  function renderScene(s) {
    const box = $("#call-scene");
    const tab = $("#tab-main");
    const v = s.voice;
    box.hidden = !v; // 음성 기능이 없으면 영역을 숨긴다
    if (!v) {
      delete tab.dataset.call;
      return;
    }
    const scene = Object.prototype.hasOwnProperty.call(SCENE_OF_EAR, s.ear) ? SCENE_OF_EAR[s.ear] : "대기";
    box.dataset.scene = scene;
    if (scene === "부름") tab.dataset.call = "1"; // 운영 탭 나머지를 살짝 어둡게 (CSS)
    else delete tab.dataset.call;
    const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
    let amp = 0;
    if (scene === "부름" || scene === "듣는 중") {
      const recent = (v.levels || []).slice(-3).filter((x) => typeof x === "number");
      amp = orbAmp(Math.max(0, ...recent));
      orbPhase += 0.9 * amp;
    } else if (scene === "대답") {
      amp = 0.65;
    }
    drawOrb(still ? 0 : amp);
    let text = SCENE_TEXT[scene] || "";
    let plan = "";
    if (scene === "듣는 중") {
      text = v.heard && v.heard.text ? v.heard.text : "";
      const lv = v.levels || [];
      bars.forEach((b, i) => {
        const x = typeof lv[i] === "number" && lv[i] > 0 ? Math.min(1, lv[i]) : 0;
        b.style.setProperty("--h", `${Math.round(x * 100)}%`);
      });
    } else if (scene === "대답") {
      const said = (s.said || []).slice(-1)[0];
      text = said ? said.text : "";
      plan = planLine(s);
    }
    // 같은 글자를 다시 쓰지 않는다 (aria-live 칸이 같은 안내를 되풀이해 읽지 않도록)
    setText($("#scene-name"), scene);
    setText($("#scene-text"), text);
    setText($("#scene-plan"), plan);
  }

  function setText(node, text) {
    if (node.textContent !== text) node.textContent = text;
  }

  /* 손짓 카드: 노트북 카메라 손짓이 켜져 있는지, 손이 보이는지, 안 되는 이유 */
  function renderGesture(s) {
    const g = s.gesture;
    const node = $("#gesture-line");
    if (!g) node.textContent = "이 서버에는 손짓 기능이 없어요";
    else if (g.reason) node.textContent = g.reason;
    else node.textContent = g.present ? (g.pinch ? "손짓: 집는 중" : "손짓: 손이 보여요") : "손짓: 손을 카메라에 보여 주세요";
  }

  function render(s) {
    if (!built) build();
    renderRecord(s);
    renderVoice(s);
    renderScene(s);
    const d = s.devices || {};
    const busy = Boolean(d.busy);
    for (const slot of [BIG, ...SMALL]) if (d.cams && d.cams[slot]) renderCam(slot, d.cams[slot]);
    drawAllOverlays();
    renderStageBar(s);
    renderSteps(s);
    for (const slot of FOLLOWERS) if (d.arms && d.arms[slot]) renderArm(slot, d.arms[slot], busy);
    for (const [pair] of PAIRS) if (d.teleop && d.teleop[pair]) renderTele(pair, d.teleop[pair], d.arms || {});
    // 로봇이 물으면 말로 대답하라고만 알린다 (화면에 승인 버튼은 없다).
    // 로봇 계획 · "조각 전달을 시작할까요?" (F3) 처럼 말로만 대답하는 질문
    const q = s.question;
    const ask = q && q.voice_only ? q : null;
    $("#ops-ask").hidden = !ask;
    if (ask) $("#ops-ask-text").textContent = ask.prompt;
    const said = (s.said || []).slice(-1)[0];
    $("#said").textContent = said ? `마지막으로 한 말: ${said.text}` : "";
    $("#said").title = said ? said.text : "";
    renderNow(s, ask);
    renderCalibFold();
    renderFolds(s);
    setChip($("#ear-chip"), `귀: ${s.ear || "대기"}`, s.ear && s.ear !== "대기" ? "busy" : "idle");
    renderGesture(s);
    const why = s.eyes && s.eyes.reason ? ` — ${s.eyes.reason}` : "";
    $("#hand-line").textContent = s.hand_fresh
      ? `손 ${s.hands || 0}개 감지 중`
      : `손 감지가 돌지 않아요 (로봇 명령은 보류돼요)${why}`;
  }

  // 알림 줄(정지 · 정지 실패 · Pico …)이 쓰는 높이를 --banners-h 로 알려 준다. 정지 중에 알림이 여러 줄
  // 겹쳐도 정면 카메라가 화면 안에 남게 하는 데 쓴다 (style.css .ops-grid). 알림 줄은 재기만 한다.
  function trackBanners() {
    const box = $(".banners");
    const root = document.documentElement;
    if (!box || !root || typeof ResizeObserver !== "function") return;
    new ResizeObserver(() => root.style.setProperty("--banners-h", `${box.offsetHeight}px`)).observe(box);
  }

  document.addEventListener("DOMContentLoaded", () => {
    build();
    trackBanners();
    const box = $("#show-handover");
    if (box) {
      box.checked = handoverShown();
      box.addEventListener("change", () => {
        setHandoverShown(box.checked);
        drawAllOverlays();
      });
    }
    document.addEventListener("hb:tab", () => {
      for (const slot of [BIG, ...SMALL]) syncPreview(slot);
      drawAllOverlays();
    });
    HB.onState((s) => render(s));
  });
})();
