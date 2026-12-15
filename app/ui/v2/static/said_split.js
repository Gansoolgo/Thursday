/* 한방 v2 로봇이 한 말을 팔마다 나누기 (12/14 실물 시험 요청: 두 팔이 같이 움직이면 한 줄에 섞여 헷갈림).
   - 두뇌는 말에 팔 표시를 따로 주지 않는다. 그래서 화면에서 글자와 조립 상태로 고른다.
     1) 말에 "팔 1" · "팔 2" 가 하나만 있으면 그 팔. 둘 다 있으면 공통.
     2) "띠 왼쪽" · "전달 칸 1" → 팔 1, "띠 오른쪽" · "전달 칸 2" → 팔 2.
     3) "T 조각" 처럼 조각 이름만 있으면 조립 상태(쥔 조각 · 하는 일)에서 그 조각의 팔, 없으면 그 조각을
        마지막으로 다룬 팔 (앞의 말에서 배운 것).
     4) 그래도 모르면 공통.
   - 화면 표시만 한다. 판단 · 동작에는 쓰지 않는다. 글자는 textContent 로만 넣는다. */
(() => {
  "use strict";

  const ARMS = ["follower_1", "follower_2"];
  const learned = {}; // 조각 글자(대문자) → 마지막으로 다룬 팔

  function pieceOf(text) {
    const m = /([VLTZABP]) 조각/.exec(text || "");
    return m ? m[1] : null;
  }

  // 조립 상태(holding · jobs)에서 조각 글자 → 팔
  function asmArms(asm) {
    const out = {};
    const put = (arm, id) => {
      const m = /soma_([a-z])/.exec(String(id || ""));
      if (m && ARMS.includes(arm)) out[m[1].toUpperCase()] = arm;
    };
    for (const [arm, id] of Object.entries((asm && asm.holding) || {})) put(arm, id);
    for (const [arm, job] of Object.entries((asm && asm.jobs) || {})) put(arm, String(job).split(":")[1]);
    return out;
  }

  // 말 하나 → "follower_1" · "follower_2" · null(공통)
  function armOf(text, asm) {
    const t = String(text || "");
    const one = /팔 ?1(?!\d)/.test(t);
    const two = /팔 ?2(?!\d)/.test(t);
    let arm = null;
    if (one !== two) arm = one ? "follower_1" : "follower_2";
    else if (!one) {
      const left = /띠 왼쪽|전달 칸 ?1(?!\d)|H1\b/.test(t);
      const right = /띠 오른쪽|전달 칸 ?2(?!\d)|H2\b/.test(t);
      if (left !== right) arm = left ? "follower_1" : "follower_2";
    }
    const piece = pieceOf(t);
    if (!arm && !(one && two) && piece) arm = asmArms(asm)[piece] || learned[piece] || null;
    if (arm && piece && !(one && two)) learned[piece] = arm;
    return arm;
  }

  // said 목록(오래된 것 → 새 것) → {follower_1, follower_2, common}: 각자 가장 새 말
  function split(said, asm) {
    const out = { follower_1: null, follower_2: null, common: null };
    for (const row of said || []) {
      const text = row && typeof row.text === "string" ? row.text : "";
      if (!text) continue;
      out[armOf(text, asm) || "common"] = row;
    }
    return out;
  }

  // node 칸에 "팔 1 │ …" · "팔 2 │ …" · "공통 │ …" 줄을 그린다. 같은 글이면 다시 쓰지 않는다
  function render(node, said, asm, prefix) {
    if (!node) return;
    const parts = split(said, asm);
    const lines = [
      ["팔 1", parts.follower_1],
      ["팔 2", parts.follower_2],
      ["공통", parts.common],
    ].filter(([, row]) => row);
    const key = lines.map(([n, r]) => `${n}|${r.t}|${r.text}`).join("\n");
    if (node.dataset.saidKey === key) return;
    node.dataset.saidKey = key;
    node.replaceChildren(
      ...lines.map(([name, row]) => {
        const p = document.createElement("p");
        p.className = "said-line";
        const tag = document.createElement("span");
        tag.className = "said-arm";
        tag.textContent = `${prefix || ""}${name}`;
        const body = document.createElement("span");
        body.className = "said-text";
        body.textContent = row.text;
        p.title = row.text;
        p.append(tag, body);
        return p;
      }),
    );
  }

  const api = { armOf, split, render, _learned: learned };
  if (typeof window !== "undefined") window.HBSaid = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})();
