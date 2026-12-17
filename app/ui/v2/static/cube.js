/* 한방 v2 운영 탭 — 「소마 큐브」 카드 (#235 PR-B).
   상태 소식 snapshot.cube (app/ui/v2/cube.py) 를 받아 보인다:
     상태 · 놓은 순서 · 남은 해답 수 · 다음 조각 후보 · 물을 것 · 최근 판단 · 3D 큐브 그림.
   - 그림은 canvas 2D. 놓인 조각은 불투명 (뒤 칸부터 앞 칸 순서로 칠해 앞 칸이 덮는다).
     다음 조각 자리는 놓인 조각과 다르게: 어두운 조각 색으로 꽉 채우고 조각 색 점선 테두리
     (12/17: 예전에는 비치게 칠해 뒤 조각 색이 섞여 모양을 잘못 읽었다 — 세운 T 가 B 처럼 보임).
   - 옆 「다음 조각」 칸: 다음 조각만 같은 방향 · 바닥 3×3 격자 위에 진하게 그리고 이름 · 색을 글로 (12/17).
   - 조각 색 = 실물 색 (config/worlds/soma.yaml): V 빨강 · L 주황 · T 노랑 · Z 파랑 · A 초록 · B 갈색 · P 보라
   - 글자는 모두 textContent 로만 넣는다. 대답 버튼은 없다 (말 · 글자 칸으로 대답, 3단계에서). */
(() => {
  "use strict";

  const PIECE_COLOR = {
    V: "#e5484d",
    L: "#f76b15",
    T: "#f5d90a",
    Z: "#3e63dd",
    A: "#30a46c",
    B: "#8d5a3b",
    P: "#8e4ec6",
  };
  const OTHER = "#94a3b8";
  const EDGE = "#0b0f14";
  const COLOR_NAME = { V: "빨강", L: "주황", T: "노랑", Z: "파랑", A: "초록", B: "갈색", P: "보라" };
  const NEXT_DARK = 0.65; // 다음 조각 자리 채움: 조각 색을 어둡게 (0 = 조각 색 그대로, 1 = 배경색)
  const GRID = "#263142";
  const STATUS = {
    hand: "손이 빠지길 기다리는 중",
    reading: "읽는 중",
    done: "다 맞췄어요!",
    dead_end: "해답 없음 · 마지막 조각 확인",
  };
  const $ = (id) => document.getElementById(id);

  /* ---------- 색 ---------- */
  function hex(rgb) {
    return "#" + rgb.map((v) => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, "0")).join("");
  }
  function rgb(h) {
    return [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
  }
  function mix(h, to, t) {
    const a = rgb(h);
    const b = rgb(to);
    return hex(a.map((v, i) => v + (b[i] - v) * t));
  }
  function color(letter) {
    return PIECE_COLOR[String(letter || "").toUpperCase()] || OTHER;
  }
  function letterOf(piece) {
    return String(piece).replace(/^soma_/, "").toUpperCase();
  }

  /* ---------- 3D 면 (뒤 → 앞) ----------
     칸 (x, y, z): x 는 왼쪽 아래, y 는 오른쪽 아래, z 는 위. x + y 가 클수록 보는 사람 쪽.
     작업대 좌표는 오른손 좌표계라 (+x, +y, +z) 쪽 위에서 보면 x 가 왼쪽 아래로 보인다
     (12/17: 예전에는 x 를 오른쪽 아래로 그려 거울상이었다 — 사람이 그림대로 놓으면 좌우가 뒤바뀜).
     보이는 면은 윗면(top) · +x 면(왼쪽, "left") · +y 면(오른쪽, "right"). */
  function faces(pieces, next) {
    const cubes = [];
    for (const [p, cells] of Object.entries(pieces || {})) {
      for (const c of cells) cubes.push({ piece: letterOf(p), cell: c.map(Number), next: false });
    }
    if (next && next.cells) {
      for (const c of next.cells) cubes.push({ piece: letterOf(next.piece), cell: c.map(Number), next: true });
    }
    // 판독 좌표는 카메라용으로 유지하고 그림의 복사본만 같은 거리만큼 옮긴다.
    for (const axis of [0, 1]) {
      const values = cubes.map((q) => q.cell[axis]);
      const shift = Math.max(0, -Math.min(...values)) - Math.max(0, Math.max(...values) - 2);
      for (const q of cubes) q.cell[axis] += shift;
    }
    cubes.sort((a, b) => a.cell[0] + a.cell[1] - (b.cell[0] + b.cell[1]) || a.cell[2] - b.cell[2]);
    const out = [];
    for (const q of cubes) {
      const base = color(q.piece);
      const [x, y, z] = q.cell;
      const f = (face, pts, c) =>
        out.push({ piece: q.piece, cell: q.cell, face, next: q.next, color: c, edge: q.next ? base : EDGE, pts });
      f("right", [[x, y + 1, z], [x + 1, y + 1, z], [x + 1, y + 1, z + 1], [x, y + 1, z + 1]], mix(base, "#000000", 0.25));
      f("left", [[x + 1, y, z], [x + 1, y + 1, z], [x + 1, y + 1, z + 1], [x + 1, y, z + 1]], mix(base, "#000000", 0.4));
      f("top", [[x, y, z + 1], [x + 1, y, z + 1], [x + 1, y + 1, z + 1], [x, y + 1, z + 1]], base);
    }
    return out;
  }

  /* ---------- 그리기 ---------- */
  function prepare(canvas) {
    if (!canvas || !canvas.getContext) return null;
    const ctx = canvas.getContext("2d");
    if (!ctx) return null;
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth || 300;
    const h = canvas.clientHeight || 220;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    return { ctx, w, h };
  }

  function draw(canvas, list, grid) {
    const got = prepare(canvas);
    if (!got || !list) return;
    const { ctx, w, h } = got;
    const u = Math.min(w / 5.6, h / 6.4);
    const a = u * 0.866;
    const b = u * 0.5;
    const ox = w / 2;
    const oy = (h - 6 * b - 3 * u) / 2 + 3 * u;
    const at = ([x, y, z]) => [ox + (y - x) * a, oy + (x + y) * b - z * u];
    // 바닥 3×3 테두리 (빈 큐브에서도 자리가 보이게). grid 면 안쪽 칸 선도 (다음 조각 칸)
    ctx.strokeStyle = GRID;
    ctx.lineWidth = 1;
    ctx.beginPath();
    [[0, 0, 0], [3, 0, 0], [3, 3, 0], [0, 3, 0]].forEach((p, i) => {
      const [sx, sy] = at(p);
      if (i) ctx.lineTo(sx, sy);
      else ctx.moveTo(sx, sy);
    });
    ctx.closePath();
    if (grid) {
      for (const i of [1, 2]) {
        for (const [p, q] of [[[i, 0, 0], [i, 3, 0]], [[0, i, 0], [3, i, 0]]]) {
          ctx.moveTo(...at(p));
          ctx.lineTo(...at(q));
        }
      }
    }
    ctx.stroke();
    ctx.strokeStyle = EDGE;
    for (const f of list) {
      ctx.beginPath();
      f.pts.forEach((p, i) => {
        const [sx, sy] = at(p);
        if (i) ctx.lineTo(sx, sy);
        else ctx.moveTo(sx, sy);
      });
      ctx.closePath();
      if (f.next) {
        // 다음 조각 자리: 어두운 조각 색으로 꽉 채워 뒤 조각이 비치지 않게 + 조각 색 점선 테두리
        ctx.fillStyle = mix(f.color, EDGE, NEXT_DARK);
        ctx.fill();
        ctx.setLineDash([6, 4]);
        ctx.lineWidth = 2.5;
        ctx.strokeStyle = mix(f.edge, "#ffffff", 0.2); // 어두운 조각(B · P)도 점선이 보이게
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.lineWidth = 1;
        ctx.strokeStyle = EDGE;
      } else {
        ctx.fillStyle = f.color;
        ctx.fill();
        ctx.stroke();
      }
    }
  }

  /* 옆 「다음 조각」 칸: 다음 조각만 큰 그림과 같은 방향 · 같은 칸에 진하게 + 이름 · 색 */
  function drawPiece(m) {
    const box = $("cube-piece");
    if (!box) return;
    box.hidden = !m;
    if (!m) return;
    const letter = letterOf(m.piece);
    const c = color(letter);
    box.style.borderColor = c;
    const name = $("cube-piece-name");
    if (name) {
      name.textContent = `${letter} (${COLOR_NAME[letter] || "?"})`;
      name.style.color = c;
    }
    draw($("cube-piece-view"), faces({ [letter]: m.cells || [] }, null), true);
  }

  /* ---------- 글 ---------- */
  function setList(el, items) {
    if (!el) return;
    el.replaceChildren(
      ...items.map((t) => {
        const li = document.createElement("li");
        li.textContent = t;
        return li;
      }),
    );
  }
  function setText(id, text) {
    const el = $(id);
    if (el) el.textContent = text;
  }
  function setHidden(id, hide) {
    const el = $(id);
    if (el) el.hidden = hide;
  }

  function clear(status, reason) {
    setText("cube-status", status);
    setText("cube-order", "");
    setText("cube-ways", "");
    setHidden("cube-picks", true);
    setList($("cube-next"), []);
    setList($("cube-log"), []);
    setHidden("cube-ask", true);
    setText("cube-reason", reason || "");
    setHidden("cube-reason", !reason);
    prepare($("cube-view"));
    drawPiece(null);
  }

  function render(c) {
    if (!c) return clear("판독기 미연결", "");
    if (!c.on) return clear("판독 꺼짐", c.reason || "");
    const r = c.report;
    if (!r) return clear("대기 중", c.reason || "");

    const demo = c.reason?.startsWith("가짜 장비:");
    setText("cube-status", (demo ? "모의 · " : "") + (STATUS[r.status] || r.status));
    // 놓은 순서: 조립 중이면 팔이 가져다준 순서 (빈 판이면 처음부터), 아니면 판독 순서
    const order = Array.isArray(c.given) ? c.given : r.order;
    setText("cube-order", order.length ? `놓은 순서: ${order.join(" → ")}` : "놓은 조각 없음");
    // fixed (판독기 주도 조립): 해답 수 · 색칠 조각도 계획대로 — 판독 오류로 흔들리지 않게 (12/17)
    setText("cube-ways", `남은 해답 ${c.fixed ? c.ways : r.ways_left}가지`);
    const uncertain = c.uncertain || r.status === "hand" || r.ambiguous?.length || c.age_s > 5;
    const target = c.target && letterOf(c.target);
    // fixed: 판독기 주도 조립 — 계획의 점선은 손 · 애매함과 상관없이 그대로 그린다
    const next = c.fixed ? (c.next || []) : uncertain || r.status !== "reading" ? [] :
      (c.next || []).filter(m => !target || m.piece === target);
    setText("cube-picks-title", target ? "전달 조각 위치" : "배치 후보");
    setHidden("cube-picks", !next.length);
    setList($("cube-next"), next.map((m) => `${m.piece} · ${m.ways}가지`));
    setList($("cube-log"), c.log || []);

    const asks = r.ambiguous || [];
    setHidden("cube-ask", !asks.length);
    setText("cube-ask-text", asks.length ? asks[asks.length - 1].say : "");

    let reason = demo ? "" : c.reason || "";
    if (c.age_s != null && c.age_s > 5) reason = `${reason}${reason ? " · " : ""}마지막으로 읽은 지 ${Math.round(c.age_s)}초`;
    if (!reason && !asks.length && r.status === "reading" && !c.fixed) {
      if (uncertain) reason = "판독 확인 중";
      else if (target && !next.length) reason = target + " 배치 위치 미확인";
    }
    setText("cube-reason", reason);
    setHidden("cube-reason", !reason);

    draw($("cube-view"), faces(c.fixed ? c.placed : r.pieces, next[0] || null));
    drawPiece(next[0] || null);
  }

  /* ---------- 위 카메라 화면 겹침 (#235 PR-C) ----------
     ops.js 의 drawOverlay 가 kind "cube" 도형마다 부른다. px: 0~1 비율 → 화면 픽셀.
     다음 조각 자리 칸의 윗면: 조각 색 테두리 + 옅은 조각 색 채움 (불투명), 이름은 한 칸에만. */
  function overlay(ctx, s, px) {
    if (!ctx || !s || !s.points || !s.points.length) return;
    const c = color(s.piece);
    ctx.setLineDash([]);
    ctx.beginPath();
    s.points.forEach((p, i) => {
      const [x, y] = px(p);
      if (i) ctx.lineTo(x, y);
      else ctx.moveTo(x, y);
    });
    ctx.closePath();
    ctx.fillStyle = mix(c, "#ffffff", 0.6);
    ctx.fill();
    ctx.lineWidth = 3;
    ctx.strokeStyle = c;
    ctx.stroke();
    if (s.label) {
      const pts = s.points.map(px);
      const cx = pts.reduce((a, p) => a + p[0], 0) / pts.length;
      const cy = pts.reduce((a, p) => a + p[1], 0) / pts.length;
      ctx.fillStyle = EDGE;
      ctx.textAlign = "center";
      ctx.fillText(String(s.label), cx, cy);
      ctx.textAlign = "start";
    }
  }

  window.HBCube = { render, faces, color, overlay };
  if (window.HB) window.HB.onState((s) => render(s && s.cube));
})();
