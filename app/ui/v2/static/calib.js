/* 한방 v2 카메라 보정 (설정 탭 카드 · 기록 표, 운영 · 설정 탭 경고 줄).
   - 검사 결과는 상태 소식(HB.calib)으로, 기록은 /api/calibration 으로 받는다.
   - 경고는 알림만 한다 (작업을 막지 않는다). 글자는 textContent 로만 넣는다.
   - 다시 맞추기는 손짓으로 누를 수 없다 (손 구역 판단이 쓰는 값을 바꾼다). */
(() => {
  "use strict";

  const SLOTS = ["top", "side"];
  const NAMES = { top: "정면 카메라", side: "측면 카메라" };
  const STATUS = {
    ok: ["맞음", "on"],
    warn: ["틀어짐", "off"],
    unknown: ["판단 못 함", "idle"],
    none: ["보정값 없음", "off"],
  };
  const RESULT = { ok: "맞음", warn: "틀어짐", unknown: "판단 못 함", none: "값 없음", saved: "저장함", refused: "저장 안 함" };

  const $ = (sel) => document.querySelector(sel);

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }

  const errText = (err) =>
    Object.entries(err || {})
      .map(([i, v]) => `${i}번 ${v}`)
      .join(" · ");

  const usedText = (r) => (r.source ? `${r.source} 값 · ${r.date || "날짜 없음"}` : "");

  /* ---------- 경고 줄 ---------- */
  function warnLines(calib) {
    const out = [];
    for (const slot of SLOTS) {
      const r = calib.cameras[slot] && calib.cameras[slot].result;
      if (!r) continue;
      if (r.status === "warn") {
        out.push(`⚠ ${NAMES[slot]} 보정이 틀어졌어요 (기준 ${calib.warn_mm}mm): ${errText(r.err_mm)} (mm). 설정 탭에서 다시 맞춰 주세요.`);
      } else if (r.status === "unknown") {
        out.push(`${NAMES[slot]} 보정 판단 못 함 — ${r.no_frame ? "화면이 안 와요" : "코너 마커가 2개 미만이에요"}.`);
      } else if (r.status === "none") {
        out.push(`${NAMES[slot]} 보정값이 없어요.`);
      }
      if (r.problem) out.push(`⚠ ${NAMES[slot]} 보정값을 작업대 보기에 못 써요: ${r.problem}`);
    }
    if (calib.error) out.push(`⚠ ${calib.error}`);
    return out;
  }

  let warnKey = null;

  function renderWarn(calib) {
    const lines = warnLines(calib);
    const key = lines.join("\n");
    if (key === warnKey) return;
    warnKey = key;
    for (const id of ["#calib-warn-main", "#calib-warn-settings"]) {
      const ul = $(id);
      ul.replaceChildren(...lines.map((t) => el("li", "", t)));
      ul.hidden = lines.length === 0;
    }
  }

  /* ---------- 카메라 카드 ---------- */
  const cards = {};

  function showResult(res) {
    const box = $("#calib-msg");
    box.textContent = res.msg || res.error || (res.ok ? "했어요." : "안 됐어요.");
    box.dataset.ok = res.ok ? "1" : "0";
    box.hidden = false;
  }

  async function send(slot, op, args) {
    const c = cards[slot];
    c.busy = true;
    render(HB.state);
    try {
      const res = await HB.send(op, args);
      showResult(res);
      // 위 · 측면이 바뀐 것 같다는 거절이면, 화면을 확인한 사람이 한 번 더 눌러 저장할 수 있다
      if (op === "calib_fit") c.force = Boolean(res.swap);
    } finally {
      c.busy = false;
      render(HB.state);
    }
  }

  function button(text, onClick) {
    const b = el("button", "btn", text);
    b.type = "button";
    b.addEventListener("click", onClick);
    return b;
  }

  function buildCard(slot) {
    const card = el("div", "card dev");
    const head = el("div", "dev-head");
    const state = el("span", "chip", "");
    head.append(el("strong", "dev-name", NAMES[slot]), state);
    const err = el("p", "dev-line");
    const used = el("p", "hint dev-detail");
    const row = el("div", "actions");
    const check = button("다시 검사", () => send(slot, "calib_check", { camera: slot }));
    const fit = button("다시 맞추기", () => send(slot, "calib_fit", { camera: slot, force: cards[slot].force }));
    fit.dataset.noHand = "";
    row.append(check, fit);
    card.append(head, err, used, row);
    cards[slot] = { card, state, err, used, check, fit, busy: false, force: false };
    return card;
  }

  function renderCard(slot, cam, working) {
    const c = cards[slot];
    const r = cam.result;
    const [text, st] = !cam.connected ? ["연결 안 됨", "idle"] : r ? STATUS[r.status] : ["확인 전", "idle"];
    c.state.textContent = text;
    c.state.dataset.state = st;
    c.err.textContent = r && errText(r.err_mm) ? `마커별 어긋남(mm): ${errText(r.err_mm)}` : "";
    const bits = [];
    if (r) {
      if (usedText(r)) bits.push(`기준: ${usedText(r)}`);
      if (r.missing && r.missing.length) bits.push(`안 보이는 마커: ${r.missing.join(", ")}번`);
      bits.push(`${r.time} 검사`);
    }
    c.used.textContent = bits.join(" · ");
    if (!cam.connected) c.force = false;
    c.fit.textContent = c.force ? "화면 확인함, 그래도 저장" : "다시 맞추기";
    const why = c.busy ? "하는 중이에요" : cam.connected ? "" : "카메라가 연결돼 있지 않아요";
    c.check.disabled = Boolean(why);
    c.check.title = why;
    const fitWhy = why || (working ? "작업 · 원격조작 중에는 바꿀 수 없어요" : "");
    c.fit.disabled = Boolean(fitWhy);
    c.fit.title = fitWhy;
  }

  /* ---------- 기록 표 ---------- */
  let loadedSeq = null;

  function rowEl(r) {
    const tr = el("tr");
    const moved = r.moved_mm ? r.moved_mm.join(" · ") : "";
    const cells = [
      r.time,
      NAMES[r.camera] || r.camera,
      r.kind === "recalibrate" ? "다시 맞추기" : "검사",
      `${RESULT[r.result] || r.result}${r.reason ? ` — ${r.reason}` : ""}`,
      errText(r.err_mm),
      usedText(r),
      moved,
    ];
    tr.append(...cells.map((t) => el("td", "", t || "")));
    return tr;
  }

  async function loadHistory(seq) {
    loadedSeq = seq;
    try {
      const res = await fetch("/api/calibration");
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || res.status);
      const rows = data.rows || [];
      if (rows.length) $("#calib-history").replaceChildren(...rows.map(rowEl));
      else {
        const td = el("td", "hint", "아직 기록이 없어요.");
        td.colSpan = 7;
        const tr = el("tr");
        tr.append(td);
        $("#calib-history").replaceChildren(tr);
      }
    } catch (e) {
      loadedSeq = null; // 다음 상태 때 다시 받는다
    }
  }

  /* ---------- 그리기 ---------- */
  function render(s) {
    const calib = HB.calib;
    if (!calib) return;
    renderWarn(calib);
    const d = (s && s.devices) || {};
    const working = Boolean(d.busy) || Object.values(d.teleop || {}).some((t) => t.on);
    for (const slot of SLOTS) renderCard(slot, calib.cameras[slot], working);
    if (HB.tab === "settings" && calib.seq !== loadedSeq) loadHistory(calib.seq);
  }

  document.addEventListener("DOMContentLoaded", () => {
    $("#calib-cards").replaceChildren(...SLOTS.map(buildCard));
    document.addEventListener("hb:tab", () => {
      loadedSeq = null;
      if (HB.state) render(HB.state);
    });
    HB.onState(render);
  });
})();
