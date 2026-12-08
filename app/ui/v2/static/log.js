/* 한방 v2 기록 · 그래프 탭 (작업 2.8, PRD F5).
   - 기록: 기본은 "중요한 것만"(완료 · 보류 · 정지 · 거절 한 줄씩). 전체 로그는 버튼으로 따로 연다.
   - 그래프 1: 사건마다 단계별 걸린 시간 (음성 인식 · 계획 · 안전 검사 · 움직임) 쌓은 막대.
   - 그래프 2: 팔마다 가장 뜨거운 모터 온도의 시간 변화.
   - 실제로 잰 값만 그린다. 값이 없으면 빈칸이고, 선은 못 읽은 곳에서 끊는다. 값을 채우거나 이어 주지 않는다.
   - 자료는 /api/log 에서 받는다. 기록 · 그래프 탭이 보일 때만 2초마다 다시 받는다.
   - 글자는 textContent 로만 넣는다. 그림은 canvas 에만 그린다. */
(() => {
  "use strict";

  const POLL_MS = 2000;
  const MAX_BARS = 12;
  const STAGE_DEFS = [
    ["asr", "음성 인식", "--accent"],
    ["plan", "계획", "--think"],
    ["gate", "안전 검사", "--ok"],
    ["motion", "움직임", "--busy"],
  ];
  const ARM_NAMES = {
    follower_a: "팔로워 1",
    leader_a: "리더 1",
    follower_b: "팔로워 2",
    leader_b: "리더 2",
  };
  const ARM_COLORS = ["--accent", "--think", "--ok", "--busy"];
  const KIND_BY_STEP = {
    hear: "듣기",
    plan: "계획",
    gate: "안전",
    ask: "확인",
    act: "실행",
    say: "결과",
    see: "봄",
  };

  const $ = (sel, root = document) => root.querySelector(sel);

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }

  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const isNum = (v) => typeof v === "number" && Number.isFinite(v);

  let data = null;
  let files = null; // 녹화 · 사진 목록
  let filesKey = "";
  let filesErr = null; // 목록을 못 받은 이유 (받으면 null)
  const FETCH_TIMEOUT_MS = 8000;
  let showAll = false;
  let timer = null;
  let loading = false;
  let failed = null;

  function say(text) {
    const box = $("#log-msg");
    if (!box) return;
    box.hidden = !text;
    box.textContent = text || "";
    box.dataset.ok = "0";
  }

  /* ---------- 자료 받기 ---------- */
  async function load() {
    if (loading) return;
    loading = true;
    // 응답이 끝나지 않아도 8초 뒤 끊고 다음 주기에 다시 받는다 (본문을 읽는 동안도 포함)
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), FETCH_TIMEOUT_MS);
    try {
      const res = await fetch("/api/log", { cache: "no-store", signal: ctl.signal });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      data = await res.json();
      failed = null;
    } catch (e) {
      const why = e.name === "AbortError" ? "응답이 없어요" : e.message;
      failed = `기록을 받지 못했어요: ${why}. 다시 받는 중이에요.`;
    } finally {
      clearTimeout(timer);
      loading = false;
    }
    render();
  }

  async function loadFiles() {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), FETCH_TIMEOUT_MS);
    try {
      const res = await fetch("/api/recordings", { cache: "no-store", signal: ctl.signal });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      files = await res.json();
      filesErr = null;
    } catch (e) {
      // 마지막으로 받은 목록은 그대로 두고 '못 받았다' 를 알린다 (빈 목록처럼 보이지 않게)
      filesErr = e.name === "AbortError" ? "응답이 없어요" : e.message;
    } finally {
      clearTimeout(timer);
    }
    renderFiles();
  }

  function link(text, href) {
    const a = el("a", "btn", text);
    a.setAttribute("href", href);
    a.setAttribute("download", "");
    return a;
  }

  function renderFiles() {
    if (!files && !filesErr) return;
    const key = JSON.stringify([files, filesErr]);
    if (key === filesKey) return; // 바뀐 게 없으면 다시 그리지 않는다 (누르는 중인 링크가 바뀌지 않게)
    filesKey = key;
    const recs = $("#dl-recordings");
    // 다시 그리는 동안 키보드 포커스가 있던 링크는 같은 주소의 새 링크로 되돌려 준다
    const focusHref = document.activeElement?.closest?.("#dl-recordings, #dl-photos")
      ? document.activeElement.getAttribute("href")
      : null;
    recs.replaceChildren();
    if (filesErr) {
      recs.append(
        el(
          "li",
          "hint",
          files
            ? `목록을 새로 받지 못했어요 (${filesErr}) — 아래는 마지막으로 받은 목록이에요.`
            : `녹화·사진 목록을 받지 못했어요 (${filesErr}). 다시 받는 중이에요.`,
        ),
      );
    }
    if (!files) {
      $("#dl-photos").replaceChildren();
      return;
    }
    for (const r of files.recordings) {
      const li = el("li", "dl-item");
      const frames = Object.entries(r.frames || {})
        .map(([cam, n]) => `${cam} ${n}장`)
        .join(" · ");
      const where = r.recording ? "녹화 중" : `${r.seconds ?? "?"}초 · ${frames}`;
      li.append(el("span", "dl-name", `녹화 ${r.name} — ${where}`));
      if (!r.recording && r.complete === false) {
        // 녹화기가 깨졌다고 적은 녹화: 정상 녹화처럼 보이지 않게 이유를 붙인다 (원본은 원인 확인용으로 남김)
        li.classList.add("dl-broken");
        li.append(el("span", "dl-warn", ` ⚠ 깨진 녹화: ${r.broken || "이유 모름"}`));
      }
      if (!r.recording) {
        const base = `/api/recordings/${encodeURIComponent(r.name)}`;
        li.append(link("원본 zip", `${base}/original.zip`));
        if ((r.frames || {}).top) li.append(link("그림 넣은 영상", `${base}/overlay.mp4`));
        else li.append(el("span", "hint", "그림 넣은 영상은 정면 카메라 영상이 있어야 만들 수 있어요"));
      }
      recs.append(li);
    }
    const photos = $("#dl-photos");
    photos.replaceChildren();
    for (const p of files.photos) {
      const li = el("li", "dl-item");
      li.append(el("span", "dl-name", `사진 ${p.name}`));
      const base = `/api/photos/${encodeURIComponent(p.name)}`;
      li.append(link("원본", `${base}/original.png`));
      li.append(link("인식 결과 JSON", `${base}/original.json`));
      li.append(link("그림 넣은 사진", `${base}/overlay.png`));
      photos.append(li);
    }
    if (focusHref) {
      const again = [...document.querySelectorAll("#dl-recordings a, #dl-photos a")].find(
        (a) => a.getAttribute("href") === focusHref,
      );
      if (again) again.focus();
    }
  }

  function visible() {
    return window.HB && (HB.tab === "log" || HB.tab === "graph");
  }

  function sync() {
    if (visible()) {
      if (timer === null) {
        load();
        timer = setInterval(load, POLL_MS);
      }
    } else if (timer !== null) {
      clearInterval(timer);
      timer = null;
    }
  }

  /* ---------- 기록 ---------- */
  function fmtMs(ms) {
    if (!isNum(ms)) return "";
    return ms >= 1000 ? `${(ms / 1000).toFixed(1)}초` : `${Math.round(ms)}ms`;
  }

  function renderImportant(events) {
    const ol = $("#log-important");
    ol.replaceChildren();
    const rows = events.filter((e) => e.important).slice().reverse(); // 새 것이 위
    for (const e of rows) {
      const li = el("li", "log-item");
      li.append(el("span", "log-time", e.t));
      const kind = el("span", "log-kind", e.kind || e.res);
      kind.dataset.kind = e.kind || "";
      li.append(kind);
      li.append(el("span", "log-label", e.label));
      li.append(el("span", "log-total", isNum(e.total) ? `걸린 시간 ${fmtMs(e.total)}` : "걸린 시간 모름"));
      ol.append(li);
    }
  }

  function renderFull(steps) {
    const ol = $("#log-full");
    ol.replaceChildren();
    for (const s of steps.slice().reverse()) {
      const li = el("li", "log-item");
      li.append(el("span", "log-time", `+${s.at}s`));
      li.append(el("span", "log-kind", KIND_BY_STEP[s.k] || s.k));
      li.append(el("span", "log-label", `${s.f} · ${s.t}`));
      if (isNum(s.ms)) li.append(el("span", "log-total", fmtMs(s.ms)));
      ol.append(li);
    }
  }

  /* ---------- 그래프 공통 ---------- */
  function prepare(canvas) {
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth || 720;
    const h = Math.round((w * 260) / 720);
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    ctx.font = "12px system-ui, sans-serif";
    return { ctx, w, h };
  }

  function emptyNote(canvas, text) {
    const { ctx, w, h } = prepare(canvas);
    ctx.fillStyle = css("--muted");
    ctx.textAlign = "center";
    ctx.fillText(text, w / 2, h / 2);
  }

  function niceMax(v) {
    if (v <= 0) return 1;
    const p = 10 ** Math.floor(Math.log10(v));
    for (const m of [1, 2, 2.5, 5, 10]) if (m * p >= v) return m * p;
    return 10 * p;
  }

  function legend(ul, items) {
    ul.replaceChildren();
    for (const [name, color] of items) {
      const li = el("li", "", name);
      li.style.setProperty("--sw", css(color));
      ul.append(li);
    }
  }

  /* ---------- 그래프 1: 단계별 걸린 시간 ---------- */
  function renderStages(rows) {
    const canvas = $("#graph-stages");
    const text = $("#graph-stages-text");
    legend($("#graph-stages-legend"), STAGE_DEFS.map(([, name, color]) => [name, color]));
    text.replaceChildren();
    const recent = rows.slice(-MAX_BARS);
    const totals = recent.map((r) => STAGE_DEFS.reduce((a, [k]) => a + (isNum(r[k]) ? r[k] : 0), 0));
    if (recent.length === 0 || Math.max(...totals) <= 0) {
      emptyNote(canvas, "아직 잰 값이 없어요");
      return;
    }
    const { ctx, w, h } = prepare(canvas);
    const padL = 48;
    const padR = 10;
    const padT = 10;
    const padB = 26;
    const top = niceMax(Math.max(...totals));
    const y = (v) => padT + (h - padT - padB) * (1 - v / top);
    ctx.strokeStyle = css("--line");
    ctx.fillStyle = css("--muted");
    ctx.textAlign = "right";
    for (let i = 0; i <= 4; i += 1) {
      const v = (top * i) / 4;
      ctx.beginPath();
      ctx.moveTo(padL, y(v));
      ctx.lineTo(w - padR, y(v));
      ctx.stroke();
      ctx.fillText(fmtMs(v) || "0", padL - 6, y(v) + 4);
    }
    const slot = (w - padL - padR) / MAX_BARS;
    const bar = Math.min(40, slot * 0.7);
    recent.forEach((r, i) => {
      const x = padL + slot * i + (slot - bar) / 2;
      let acc = 0;
      for (const [k, , color] of STAGE_DEFS) {
        if (!isNum(r[k]) || r[k] <= 0) continue; // 재지 않은 단계는 그리지 않는다
        ctx.fillStyle = css(color);
        ctx.fillRect(x, y(acc + r[k]), bar, y(acc) - y(acc + r[k]));
        acc += r[k];
      }
      ctx.fillStyle = css("--muted");
      ctx.textAlign = "center";
      ctx.fillText(String(rows.length - recent.length + i + 1), x + bar / 2, h - 8);
    });
    // 같은 값을 글자로도 — 그림을 못 보는 사람 · 정확한 값을 보고 싶을 때
    recent.forEach((r, i) => {
      const parts = STAGE_DEFS.map(([k, name]) => `${name} ${isNum(r[k]) ? fmtMs(r[k]) : "재지 않음"}`);
      text.append(el("li", "", `${rows.length - recent.length + i + 1}. ${r.label} — ${parts.join(" · ")}`));
    });
  }

  /* ---------- 그래프 2: 모터 온도 ---------- */
  function renderTemps(temps) {
    const canvas = $("#graph-temps");
    const text = $("#graph-temps-text");
    text.replaceChildren();
    const slots = Object.keys(temps).filter((s) => temps[s].some((p) => isNum(p.max)));
    legend(
      $("#graph-temps-legend"),
      slots.map((s, i) => [ARM_NAMES[s] || s, ARM_COLORS[i % ARM_COLORS.length]]),
    );
    if (slots.length === 0) {
      emptyNote(canvas, "아직 잰 온도가 없어요");
      return;
    }
    const { ctx, w, h } = prepare(canvas);
    const padL = 44;
    const padR = 10;
    const padT = 10;
    const padB = 26;
    const span = Math.max(60, ...slots.map((s) => Math.max(...temps[s].map((p) => p.ago_s))));
    const vals = slots.flatMap((s) => temps[s].filter((p) => isNum(p.max)).map((p) => p.max));
    const lo = Math.floor(Math.min(...vals, 40) / 10) * 10;
    const hi = Math.max(lo + 10, Math.ceil(Math.max(...vals) / 10) * 10);
    const x = (ago) => padL + (w - padL - padR) * (1 - ago / span);
    const y = (v) => padT + (h - padT - padB) * (1 - (v - lo) / (hi - lo));
    ctx.strokeStyle = css("--line");
    ctx.fillStyle = css("--muted");
    ctx.textAlign = "right";
    for (let v = lo; v <= hi; v += 10) {
      ctx.beginPath();
      ctx.moveTo(padL, y(v));
      ctx.lineTo(w - padR, y(v));
      ctx.stroke();
      ctx.fillText(`${v}°`, padL - 6, y(v) + 4);
    }
    ctx.textAlign = "left";
    ctx.fillText(span >= 120 ? `${Math.round(span / 60)}분 전` : `${Math.round(span)}초 전`, padL, h - 8);
    ctx.textAlign = "right";
    ctx.fillText("지금", w - padR, h - 8);
    slots.forEach((s, i) => {
      ctx.strokeStyle = css(ARM_COLORS[i % ARM_COLORS.length]);
      ctx.fillStyle = ctx.strokeStyle;
      ctx.lineWidth = 2;
      ctx.beginPath();
      let pen = false;
      for (const p of temps[s]) {
        if (!isNum(p.max)) {
          pen = false; // 못 읽은 곳은 선을 끊는다
          continue;
        }
        if (pen) ctx.lineTo(x(p.ago_s), y(p.max));
        else ctx.moveTo(x(p.ago_s), y(p.max));
        pen = true;
      }
      ctx.stroke();
      ctx.lineWidth = 1;
      for (const p of temps[s]) {
        if (isNum(p.max)) ctx.fillRect(x(p.ago_s) - 1.5, y(p.max) - 1.5, 3, 3);
      }
      const byNew = [...temps[s]].sort((p, q) => p.ago_s - q.ago_s); // 가장 최근이 앞
      const newest = byNew[0];
      const last = byNew.find((p) => isNum(p.max));
      const name = ARM_NAMES[s] || s;
      if (newest === last) {
        text.append(el("li", "", `${name}: 지금 가장 뜨거운 모터 ${last.max}도 (점 ${temps[s].length}개)`));
      } else {
        // 가장 최근 표본을 못 읽었다 — 예전 값을 '지금' 으로 보여 주지 않는다
        const ago = Math.round(last.ago_s);
        text.append(el("li", "", `${name}: 지금은 못 읽어요 (마지막 측정 ${last.max}도, ${ago}초 전)`));
      }
    });
  }

  /* ---------- 그리기 ---------- */
  function render() {
    if (!visible()) return;
    say(failed);
    if (!data) return;
    if (HB.tab === "log") {
      renderImportant(data.events);
      loadFiles();
      if (showAll) renderFull(data.steps);
      if (data.write_error) say(`기록 파일에 쓰지 못했어요: ${data.write_error}. 화면에는 그대로 보여요.`);
    } else {
      renderStages(data.stage_times);
      renderTemps(data.temps);
    }
  }

  function init() {
    const btn = $("#log-show-all");
    btn.addEventListener("click", () => {
      showAll = !showAll;
      btn.setAttribute("aria-pressed", showAll ? "true" : "false");
      btn.textContent = showAll ? "전체 로그 닫기" : "전체 로그 열기";
      $("#log-full-card").hidden = !showAll;
      render();
    });
    document.addEventListener("hb:tab", () => {
      sync();
      render();
    });
    window.addEventListener("resize", render);
    sync();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
