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

  function showStopResult(res) {
    if (!res || res.ok === false) {
      note((res && res.error) || "정지 명령을 보내지 못했어요. 멀티탭을 꺼 주세요.", 8000);
      return;
    }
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
  async function release() {
    const res = await HB.send("release");
    if (!res.ok) note(res.msg || res.error || "정지를 풀지 못했어요", 6000);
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
    // 정지 명령이 실패한 팔 (멀티탭 경고)
    const failed = Object.keys(s.stop_failed || {});
    $("#banner-stopfail").hidden = failed.length === 0;
    $("#stopfail-list").textContent = failed.length ? `(${failed.join(", ")})` : "";
    // 지금 하는 일 · 진행 상태
    const [label, st] = s.estop ? ["정지", "stop"] : FSM_LABEL[s.fsm] || [s.fsm, "idle"];
    setChip($("#fsm-chip"), label, st);
    $("#doing").textContent = s.doing || "아직 아무것도 안 했어요.";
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
  document.addEventListener("DOMContentLoaded", () => {
    wireTabs();
    $("#stop-btn").addEventListener("click", () => HB.stop());
    $("#release-btn").addEventListener("click", release);
    // Esc 키도 ■ 정지다 (손이 마우스에서 멀 때)
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !e.repeat) HB.stop();
    });
    renderLink();
    connect();
  });
})();
