/* 한방 v2 화면 틀 (작업 2.2).
   - WebSocket(/ws)으로 두뇌 상태를 받고 조작을 보낸다. 0.5초마다 살아 있다는 신호(beat)를 보낸다.
   - ■ 정지는 WebSocket 이 열려 있으면 그것으로, 안 열려 있거나 1초 안에 답이 없으면 HTTP(/api/stop)로도 보낸다.
   - 로봇 계획을 승인하는 버튼은 만들지 않는다. "응" 은 말(또는 설정 탭 글자 칸)로만 받는다.
   - 다음 작업(2.3 설정 · 2.6 운영 · 2.8 기록)은 HB.onState 로 상태를 받아 자기 탭을 그리고,
     HB.send 로 조작을 보낸다. */
(() => {
  "use strict";

  const BEAT_MS = 500;
  const ACK_TIMEOUT_MS = 1000;
  const RETRY_MS = [500, 1000, 2000];
  const TABS = ["main", "log", "graph", "settings"];

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const HB = {
    state: null, // 마지막으로 받은 두뇌 스냅숏
    server: null, // 서버가 붙여 준 정보 (연결 수 · 시계 오류)
    connected: false,
    _subs: [],
    _pending: new Map(), // id → {resolve, timer}
    _seq: 0,
    _ws: null,
    _tryCount: 0,
    _tabSeq: null,
  };
  window.HB = HB;

  /* ---------- 상태 구독 ---------- */
  HB.onState = (fn) => {
    HB._subs.push(fn);
    if (HB.state) fn(HB.state, HB.server);
  };

  function emit() {
    for (const fn of HB._subs) {
      try {
        fn(HB.state, HB.server);
      } catch (e) {
        console.error("상태 그리기 오류", e);
      }
    }
  }

  /* ---------- 조작 보내기 ---------- */
  // 조작을 보내고 서버의 답(ack)을 기다린다. 연결이 안 열려 있으면 바로 {ok:false} 로 끝난다.
  HB.send = (op, args = {}) =>
    new Promise((resolve) => {
      const ws = HB._ws;
      if (!ws || ws.readyState !== WebSocket.OPEN) {
        resolve({ ok: false, error: "서버와 연결되어 있지 않아요" });
        return;
      }
      const id = `c${++HB._seq}`;
      const timer = setTimeout(() => {
        HB._pending.delete(id);
        resolve({ ok: false, error: "서버가 답하지 않아요", timeout: true });
      }, ACK_TIMEOUT_MS * 8);
      HB._pending.set(id, { resolve, timer });
      ws.send(JSON.stringify({ op, args, id }));
    });

  function onAck(msg) {
    const p = HB._pending.get(msg.id);
    if (!p) return;
    HB._pending.delete(msg.id);
    clearTimeout(p.timer);
    p.resolve(msg);
  }

  /* ---------- ■ 정지 ---------- */
  async function httpStop() {
    // 같은 화면에서 보낸 POST 라 브라우저가 Origin 을 붙여 준다.
    const r = await fetch("/api/stop", { method: "POST" });
    return r.json();
  }

  HB.stop = async () => {
    stopCount += 1;
    flashStop();
    const ws = HB._ws;
    let res = null;
    if (ws && ws.readyState === WebSocket.OPEN) {
      // 1초 안에 답이 없으면 HTTP 로도 보낸다 (정지는 두 번 가도 해롭지 않다).
      const id = `c${++HB._seq}`;
      const viaWs = new Promise((resolve) => {
        const timer = setTimeout(() => {
          HB._pending.delete(id);
          resolve(null);
        }, ACK_TIMEOUT_MS);
        HB._pending.set(id, { resolve, timer });
      });
      ws.send(JSON.stringify({ op: "stop", args: {}, id }));
      res = await viaWs;
    }
    if (!res || !res.ok) {
      try {
        res = await httpStop();
      } catch (e) {
        res = { ok: false, error: "정지 명령을 보내지 못했어요. 멀티탭을 꺼 주세요." };
      }
    }
    showStopResult(res);
    return res;
  };

  // 정지 명령이 서버에 가지 못했을 때 이미 정지 중이었는가 (그러면 '정지 중' 상태만으로는 이 줄을 지우지 않는다)
  let failedWhileEstop = false;
  let stopCount = 0; // 이 화면이 ■ 정지를 보낸 횟수 (정지 풀기 누르는 사이 새 정지가 있었는지 보려고)

  function showStopResult(res) {
    const sendFail = $("#banner-stopsend");
    if (!res || res.ok === false) {
      // 정지 명령 자체가 안 갔다: 사라지지 않는 빨간 줄. 서버가 정지를 받았다고 확인되면 사라진다 (render).
      $("#stopsend-why").textContent = res && res.error ? `(${res.error})` : "";
      failedWhileEstop = Boolean(HB.state && HB.state.estop);
      sendFail.hidden = false;
      return;
    }
    sendFail.hidden = true;
    // 정지 명령이 실패한 팔은 다음 상태를 기다리지 않고 바로 알린다 — WebSocket 이 끊겨
    // HTTP 로 보낸 경우 다음 상태가 안 올 수 있다. 연결이 돌아오면 상태(stop_failed)가 이어서 그린다.
    const f = res.failed || {};
    const names = (Array.isArray(f) ? f : Object.keys(f)).slice().sort();
    if (names.length) {
      $("#banner-stopfail").hidden = false;
      $("#stopfail-list").textContent = `(${names.join(", ")})`;
      note(`${names.join(", ")} 정지 명령이 실패했어요. 멀티탭 스위치를 꺼 주세요`, 15000);
    }
  }

  function flashStop() {
    const b = $("#stop-btn");
    b.disabled = false;
    b.dataset.sent = "1";
    setTimeout(() => delete b.dataset.sent, 400);
  }

  /* ---------- 정지 풀기 (사람이 화면에서만) ---------- */
  // seq: 풀기를 누르기 시작할 때 서버가 알려 준 정지 번호. 그 사이 다른 창 · 음성으로 새 정지가
  // 걸렸으면 서버가 이 풀기를 거절한다 (옛 입력이 새 정지를 풀지 못하게). Pico 정지는 이 번호에 안 잡힌다.
  // 번호를 못 받았으면 번호 없이 보내고, 서버가 거절하며 새로고침하라고 알린다.
  const stopSeqNow = () => (HB.server && Number.isInteger(HB.server.stop_seq) ? HB.server.stop_seq : null);

  // 사람이 풀어야 하는 팔들 — 누르는 사이 다른 팔이 새로 섰으면 그 팔까지 풀지 않는다
  const holdsNow = () => Object.keys((HB.state && HB.state.arm_holds) || {}).sort().join();

  async function release(seq = null, holds = "") {
    const seen = holds ? holds.split(",") : [];
    const res = await HB.send("release", seq === null ? {} : { stop_seq: seq, holds: seen });
    if (!res.ok) note(res.msg || res.error || "정지를 풀지 못했어요", 6000);
  }

  // 풀기는 1초 누르고 있어야 한다 (마우스 · 터치 · 키보드 Space/Enter). 중간에 떼거나 손가락이 버튼 밖으로
  // 나가면 취소. 누르는 사이 이 화면에서 ■ 정지(Esc 포함)가 다시 눌렸으면 풀지 않는다.
  // 보조기기가 누르기 없이 보내는 클릭(detail 0)은 5초 안에 두 번 와야 푼다 (한 번 톡으로는 풀리지 않게).
  // 마우스 · 터치 클릭(detail 1 이상)은 위 누르기에서 이미 처리했으니 무시한다.
  const HOLD_MS = 1000;
  const AT_CONFIRM_MS = 5000;

  function wireRelease() {
    const btn = $("#release-btn");
    let timer = null;
    let seenStops = 0; // 누르기를 시작할 때 이 화면이 보낸 정지 횟수
    let seenSeq = null; // 누르기를 시작할 때 서버가 알려 준 정지 번호
    let atFirst = 0; // 입력 없는 클릭의 첫 시각
    let atSeenStops = 0;
    let atSeq = null;
    let seenHolds = ""; // 누르기를 시작할 때 사람이 풀어야 하던 팔들
    let atHolds = "";
    const canRelease = (seen, holds) => {
      if ($("#banner-estop").hidden) return false; // 그사이 정지가 이미 풀렸다
      if (seen !== stopCount || holds !== holdsNow()) {
        note("누르는 사이 정지가 다시 눌렸어요. 풀리지 않았어요. 주변을 확인하고 다시 누르세요.", 6000);
        return false;
      }
      return true;
    };
    const start = () => {
      if (timer !== null) return;
      seenStops = stopCount;
      seenSeq = stopSeqNow();
      seenHolds = holdsNow();
      btn.dataset.holding = "1";
      timer = setTimeout(() => {
        timer = null;
        delete btn.dataset.holding;
        if (canRelease(seenStops, seenHolds)) release(seenSeq, seenHolds);
      }, HOLD_MS);
    };
    const cancel = () => {
      if (timer === null) return;
      clearTimeout(timer);
      timer = null;
      delete btn.dataset.holding;
      note("정지 풀기는 1초 동안 누르고 있어야 해요. 풀리지 않았어요.", 3000);
    };
    btn.addEventListener("pointerdown", (e) => {
      if (e.button === undefined || e.button === 0) start();
    });
    // 터치는 손가락이 버튼 밖으로 나가도 pointerleave 가 안 온다 (암묵적 포인터 고정) — 좌표로 본다
    btn.addEventListener("pointermove", (e) => {
      if (timer === null || typeof btn.getBoundingClientRect !== "function") return;
      const r = btn.getBoundingClientRect();
      if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) cancel();
    });
    for (const t of ["pointerup", "pointerleave", "pointercancel", "blur"]) btn.addEventListener(t, cancel);
    btn.addEventListener("contextmenu", (e) => e.preventDefault()); // 길게 누르면 뜨는 메뉴가 누르기를 끊지 않게
    btn.addEventListener("keydown", (e) => {
      if (e.key !== " " && e.key !== "Enter") return;
      e.preventDefault();
      if (!e.repeat) start();
    });
    btn.addEventListener("keyup", (e) => {
      if (e.key !== " " && e.key !== "Enter") return;
      e.preventDefault();
      cancel();
    });
    btn.addEventListener("click", (e) => {
      if (e.detail > 0) return; // 마우스 · 터치 클릭: 누르기에서 처리했다 (톡 누른 것으로 풀리지 않는다)
      const now = performance.now();
      if (atFirst && now - atFirst <= AT_CONFIRM_MS) {
        const seen = atSeenStops;
        atFirst = 0;
        if (canRelease(seen, atHolds)) release(atSeq, atHolds);
      } else {
        atFirst = now;
        atSeenStops = stopCount;
        atSeq = stopSeqNow();
        atHolds = holdsNow();
        note("정지를 풀려면 5초 안에 한 번 더 누르세요.", AT_CONFIRM_MS);
      }
    });
  }

  /* ---------- 알림 ---------- */
  let noteTimer = null;
  function note(text, ms = 5000) {
    const el = $("#banner-note");
    el.textContent = text;
    el.hidden = false;
    clearTimeout(noteTimer);
    noteTimer = setTimeout(() => {
      el.hidden = true;
    }, ms);
  }
  HB.note = note;

  /* ---------- 탭 ---------- */
  HB.selectTab = (name, { focus = false, remember = true } = {}) => {
    if (!TABS.includes(name)) return;
    for (const btn of $$(".tab")) {
      const on = btn.dataset.tab === name;
      btn.setAttribute("aria-selected", on ? "true" : "false");
      btn.tabIndex = on ? 0 : -1;
      if (on && focus) btn.focus();
    }
    for (const panel of $$(".panel")) {
      panel.hidden = panel.id !== `tab-${name}`;
    }
    if (remember && location.hash !== `#${name}`) history.replaceState(null, "", `#${name}`);
    HB.tab = name;
    document.dispatchEvent(new CustomEvent("hb:tab", { detail: name }));
  };

  function wireTabs() {
    const btns = $$(".tab");
    for (const btn of btns) {
      btn.addEventListener("click", () => HB.selectTab(btn.dataset.tab));
      btn.addEventListener("keydown", (e) => {
        const i = btns.indexOf(btn);
        let next = null;
        if (e.key === "ArrowRight") next = btns[(i + 1) % btns.length];
        if (e.key === "ArrowLeft") next = btns[(i - 1 + btns.length) % btns.length];
        if (next) {
          e.preventDefault();
          HB.selectTab(next.dataset.tab, { focus: true });
        }
      });
    }
    const first = location.hash.slice(1);
    HB.selectTab(TABS.includes(first) ? first : "main", { remember: false });
  }

  /* ---------- 상태 그리기 (틀에 있는 것만) ---------- */
  // Pico 비상 정지 상태별 화면 문구 (app/core/pico_voice.py 의 음성 안내와 같은 뜻)
const PICO_STOP_TEXT = {
  pressed: "비상정지 버튼이 눌렸어요. 주변을 확인하고 빨간 버튼을 돌려 주세요.",
  waiting_restart: "빨간 버튼이 풀렸어요. 작업대를 정리하고 손을 뺀 뒤 초록 버튼을 눌러 주세요. 앱이 다시 켜져요.",
};
const FSM_LABEL = {
    IDLE: ["대기", "idle"],
    OBSERVE: ["듣는 중", "busy"],
    PLAN: ["계획 중", "busy"],
    VALIDATE: ["가드레일 검사", "busy"],
    ASK: ["대답 기다림", "busy"],
    EXECUTE: ["실행 중", "busy"],
    HOLD: ["보류", "busy"],
    DONE: ["끝남", "on"],
    ESTOP: ["정지", "stop"],
  };

  function setChip(el, text, state) {
    el.textContent = text;
    el.dataset.state = state;
  }

  function renderLink() {
    const chip = $("#link-chip");
    if (HB.connected) setChip(chip, "서버 연결됨", "on");
    else setChip(chip, HB._tryCount === 0 ? "서버 연결 중" : "서버 끊김", HB._tryCount === 0 ? "connecting" : "off");
    $("#banner-link").hidden = HB.connected || HB._tryCount === 0;
  }

  function render(s, server) {
    // 정지 중이면 안내 줄과 정지 풀기 버튼
    // 팔 하나만 세웠어도 사람이 풀어야 하면 (모터 부하 · 온도) 같은 버튼을 보여 준다
    $("#banner-estop").hidden = !s.estop && !Object.keys(s.arm_holds || {}).length;
    // '보내지 못했어요' 줄은 서버가 새 정지를 받았을 때(정지 아니던 것이 정지로) 또는 정지가 풀렸을 때만 지운다.
    // 이미 정지 중일 때 다시 보낸 것이 실패한 경우에는, 같은 정지 상태만으로 이 줄을 지우지 않는다.
    const sendFailBox = $("#banner-stopsend");
    if (!sendFailBox.hidden && s.estop !== failedWhileEstop) sendFailBox.hidden = true;
    // ■ 정지 버튼은 정지 중에도 같은 자리에서 '정지됨' 으로 바뀐다
    const stopBtn = $("#stop-btn");
    if (s.estop) stopBtn.dataset.estop = "1";
    else delete stopBtn.dataset.estop;
    const stopText = s.estop ? "■ 정지됨" : "■ 정지";
    const stopLabel = $("#stop-label");
    if (stopLabel.textContent !== stopText) stopLabel.textContent = stopText;
    // 종료: 정지 중에는 못 누른다 (먼저 정지를 풀어야 한다). 진행 중이면 글자가 바뀐다
    const finishBtn = $("#finish-btn");
    const finishText = s.finishing ? "종료하는 중" : "종료";
    finishBtn.disabled = Boolean(s.estop || s.finishing);
    if (finishBtn.textContent !== finishText) finishBtn.textContent = finishText;
    // 정지 걸림(소프트웨어 상태)만 말한다. 팔이 실제로 다 섰는지는 알 수 없다 (stop_failed 가 있을 수 있다).
    const stopFailedArms = Object.keys(s.stop_failed || {});
    stopBtn.setAttribute(
      "aria-label",
      s.estop
        ? `정지가 걸려 있어요.${stopFailedArms.length ? " 일부 팔은 정지 명령이 실패했어요." : ""} 다시 누르면 정지를 한 번 더 보내요. 단축키 Esc`
        : "정지: 모든 팔을 바로 세웁니다. 단축키 Esc",
    );
    // 하드웨어 비상 정지 장치(Pico)가 설정돼 있는데 끊겼으면 맨 위 줄에서도 알린다 (설정 탭까지 안 가도 보이게)
    const pico = server && server.pico;
    const picoCut = Boolean(pico) && pico.connected === false;
    $("#pico-chip").hidden = !picoCut;
    $("#banner-pico").hidden = !picoCut;
    // Pico 비상 정지 3가지 상태 (12/14 휘성 님과 맞춘 흐름) — 음성 안내와 같은 말
    const picoStop = PICO_STOP_TEXT[pico && pico.phase] || "";
    $("#banner-pico-stop").hidden = !picoStop;
    $("#banner-pico-stop").textContent = picoStop;
    // 정지 명령이 실패한 팔 (멀티탭 경고)
    const failed = Object.keys(s.stop_failed || {});
    $("#banner-stopfail").hidden = failed.length === 0;
    $("#stopfail-list").textContent = failed.length ? `(${failed.join(", ")})` : "";
    // 진행 상태 (지금 하는 일 문장은 ops.js 가 채운다)
    const [label, st] = s.estop ? ["정지", "stop"] : FSM_LABEL[s.fsm] || [s.fsm, "idle"];
    setChip($("#fsm-chip"), label, st);
    // 준비 상태 (R1): 준비됨 · 보는 중 · 준비 안 됨과 빠진 것 하나하나. 점검이 없으면 예전 목록
    const ready = s.ready;
    const READY_CHIP = { ready: ["준비됨", "on"], waiting: ["보는 중", "connecting"], missing: ["준비 안 됨", "off"] };
    const [rLabel, rState] = ready ? READY_CHIP[ready.state] || [ready.state, "idle"] : ["확인 중", "idle"];
    setChip($("#ready-chip"), rLabel, rState);
    const lines = ready ? ready.lines || [] : s.missing || [];
    const list = $("#missing");
    list.replaceChildren(...lines.map((t) => Object.assign(document.createElement("li"), { textContent: t })));
    // 두뇌 시계가 멈췄으면 알린다 (손 감지 멈춤 정지 · 확인 시간이 멈춘다)
    if (server && server.tick_error) note(`두뇌 시계 오류: ${server.tick_error}`, 3000);
    // 말로 "설정 보여 줘" 하면 두뇌가 탭 번호(seq)를 올린다 — 올랐을 때만 따라 옮겨 간다
    const t = s.tab || {};
    if (HB._tabSeq === null) HB._tabSeq = t.seq || 0;
    else if (t.seq !== HB._tabSeq) {
      HB._tabSeq = t.seq;
      HB.selectTab(t.name);
    }
  }

  /* ---------- 연결 ---------- */
  let beatTimer = null;

  function connect() {
    const url = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`;
    const ws = new WebSocket(url);
    HB._ws = ws;
    ws.onopen = () => {
      HB.connected = true;
      HB._tryCount = 0;
      renderLink();
      clearInterval(beatTimer);
      beatTimer = setInterval(() => {
        if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ op: "beat", args: {}, id: "beat" }));
      }, BEAT_MS);
    };
    ws.onmessage = (ev) => {
      let msg;
      try {
        msg = JSON.parse(ev.data);
      } catch (e) {
        return;
      }
      if (msg.type === "state") {
        HB.state = msg.snapshot;
        HB.server = msg.server;
        HB.calib = msg.calib || null; // 카메라 보정 검사 결과
        HB.overlay = msg.overlay || []; // 위 카메라에 겹쳐 그릴 도형 (작업 2.7)
        HB.overlaySide = msg.overlay_side || []; // 측면 카메라 손바닥 윤곽 (화면용, #38)
        render(HB.state, HB.server);
        emit();
      } else if (msg.type === "ack") {
        if (msg.id !== "beat") onAck(msg);
      }
    };
    ws.onclose = () => {
      clearInterval(beatTimer);
      HB.connected = false;
      for (const [id, p] of HB._pending) {
        clearTimeout(p.timer);
        p.resolve({ ok: false, error: "서버와 연결이 끊겼어요" });
        HB._pending.delete(id);
      }
      const wait = RETRY_MS[Math.min(HB._tryCount, RETRY_MS.length - 1)];
      HB._tryCount += 1;
      renderLink();
      setTimeout(connect, wait);
    };
    ws.onerror = () => ws.close();
  }

  /* ---------- 시작 ---------- */
  // 맨 위 줄 높이를 --topbar-h 로 알려 준다 (알림 줄이 그 바로 아래에 붙게). 줄이 바뀌면 다시 잰다.
  function trackTopbar() {
    const bar = $(".topbar");
    const root = document.documentElement;
    if (!bar || !root) return;
    const set = () => root.style.setProperty("--topbar-h", `${bar.offsetHeight}px`);
    set();
    if (typeof ResizeObserver === "function") new ResizeObserver(set).observe(bar);
  }

  document.addEventListener("DOMContentLoaded", () => {
    wireTabs();
    trackTopbar();
    $("#stop-btn").addEventListener("click", () => HB.stop());
    $("#finish-btn").addEventListener("click", async () => {
      const btn = $("#finish-btn");
      btn.disabled = true; // 두 번 누르지 않게 — 다음 상태 소식이 다시 정한다
      const res = await HB.send("finish");
      if (!res.ok) btn.disabled = false;
    });
    $("#stopsend-retry").addEventListener("click", () => HB.stop());
    wireRelease();
    // Esc 키도 ■ 정지다 (손이 마우스에서 멀 때).
    // 한글 입력 조합 중의 Esc(조합 취소)는 정지로 보내지 않는다. 글자 칸 안의 Esc 는 그대로 정지다
    // (글자를 보낸 뒤 포커스가 칸에 남아 있는 일이 흔해서, 칸 안에서 막으면 Esc 가 안 먹는 때가 생긴다).
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !e.repeat && !e.isComposing && e.keyCode !== 229) HB.stop();
    });
    renderLink();
    connect();
  });
})();
