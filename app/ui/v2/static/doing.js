/* 한방 v2 "지금 하는 일" 큰 글씨: 두뇌 상태 → 쉬운 말 한 문장.
   - 진행 줄(steps)은 기록용이라 "결과: FAILED", 계획 JSON 같은 글이 섞인다. 원문은 단계 목록에 그대로 있고
     큰 글씨에만 쉬운 말을 쓴다.
   - 화면이 받은 상태에서 확실히 알 수 있는 것만 말한다. 어느 조각인지 모르면 조각 이름을 빼고 말한다.
   - 정지가 가장 먼저다. 팔이 실제로 섰는지는 화면이 모르므로 "정지를 걸었어요" 까지만 말한다. */
(() => {
  "use strict";

  const FAILED_STOP = "정지 명령이 실패한 팔이 있어요. 멀티탭을 꺼 주세요.";
  const CHECK_ARMS = "팔 주변을 확인한 뒤 풀어 주세요.";

  const text = (row) => (row && typeof row.t === "string" ? row.t : "");
  const armName = (id) => (/^follower_\d+$/.test(id) ? `팔 ${id.split("_")[1]}` : "팔");

  // soma_t_0 · soma_t → "T 조각". 모르는 이름이면 빈 글자
  function pieceName(id) {
    const m = /^soma_([a-z])(?:_\d+)?$/.exec(id || "");
    if (m) return `${m[1].toUpperCase()} 조각`;
    return /^handkerchief(?:_\d+)?$/.test(id || "") ? "손수건" : "";
  }

  function slotName(id) {
    const m = /^([SH])(\d+)$/.exec(id || "");
    if (!m) return "";
    return m[1] === "S" ? `수납 ${m[2]}번 칸` : "전달 칸";
  }

  // 동작 하나를 [하는 중, 했음, 못 했음] 문장으로. 모르는 동작이면 null
  function stepWords(skill, args) {
    const what = pieceName(args.object_id) || "물건";
    const to = slotName(args.slot_id) ? `${slotName(args.slot_id)}으로 ` : "";
    if (skill === "hand_over") return [`${what}을 건네고 있어요.`, `${what}을 건넸어요.`, `${what}을 건네지 못했어요.`];
    if (skill === "pick_place") return [`${what}을 ${to}옮기고 있어요.`, `${what}을 ${to}옮겼어요.`, `${what}을 옮기지 못했어요.`];
    if (skill === "fold") return ["팔을 접고 있어요.", "팔을 접었어요.", "팔을 접지 못했어요."];
    if (skill === "standby") return ["팔을 준비 자세로 옮기고 있어요.", "팔을 준비 자세로 옮겼어요.", "팔을 준비 자세로 옮기지 못했어요."];
    return null;
  }

  function parse(json) {
    try {
      const v = JSON.parse(json);
      return v && typeof v === "object" ? v : null;
    } catch {
      return null;
    }
  }

  const lastIndex = (rows, fit, from = rows.length - 1) => {
    for (let i = from; i >= 0; i--) if (fit(text(rows[i]), rows[i])) return i;
    return -1;
  };

  // 도는 작업의 계획: 마지막 "실행 시작" 줄 바로 앞의 계획. 시작한 뒤에 나온 계획(작업이 도는 중에 또 시킨 말),
  // 들은 말이 다른 계획, 안전 검사에서 거절된 계획은 지금 일이 아니므로 쓰지 않는다 (모르면 빈 목록)
  function planOf(rows, said) {
    const start = lastIndex(rows, (t) => t.startsWith("실행 시작"));
    const heard = lastIndex(rows, (t) => t === `들음: "${said}"`, start);
    const at = lastIndex(rows, (t) => t.startsWith("계획: {"), start);
    if (heard < 0 || at < heard || rows.slice(at, start).some((r) => r.k === "gate" && r.bad)) return [];
    const plan = at >= 0 ? parse(text(rows[at]).slice("계획: ".length)) : null;
    return plan && Array.isArray(plan.steps) ? plan.steps : [];
  }

  function jobText(rows, label) {
    const said = String(label || "").replace(/^v2: /, "");
    if (said === "맡긴 정리") {
      const m = /^맡긴 정리: (\S+) → (\S+)/.exec(text(rows[lastIndex(rows, (t) => /^맡긴 정리: \S+ → /.test(t))]));
      return m ? stepWords("pick_place", { object_id: m[1], slot_id: m[2] })[0] : "맡긴 정리를 하고 있어요.";
    }
    if (/ \(정리 제안\)$/.test(said)) return "조각을 정리하고 있어요.";
    if (/^팔 .*접힌 자세로$/.test(said)) return stepWords("fold", {})[0];
    if (/^팔 .*준비 자세로$/.test(said)) return stepWords("standby", {})[0];
    const steps = planOf(rows, said);
    // 여러 단계면 그중 어느 단계를 하는 중인지 화면은 모른다
    if (steps.length > 1) return `시키신 일 ${steps.length}가지를 차례로 하고 있어요.`;
    const s = steps[0];
    const words = s && stepWords(s.skill, { ...s, ...(s.args || {}) });
    return words ? words[0] : said ? `시키신 일을 하고 있어요: ${said}` : "시키신 일을 하고 있어요.";
  }

  const ASSEMBLY = {
    pick: (p) => `${p}을 집고 있어요`,
    give: (p) => `${p}을 손 위에 놓고 있어요`,
    drop: (p) => `${p}을 전달 칸에 놓고 있어요`,
    back: () => "기다리는 자리로 돌아가고 있어요",
    putback: (p) => `${p}을 제자리에 되돌려 놓고 있어요`,
  };

  // 조립은 두 팔이 따로 움직인다: {팔 id: "pick:soma_t"}. 손 때문에 세운 팔의 일은 뺀다
  const movingJobs = (s) =>
    Object.entries((s.assembly && s.assembly.jobs) || {}).filter(([arm]) => !(s.arm_stops && arm in s.arm_stops));

  function assemblyText(s) {
    const a = s.assembly;
    const doing = movingJobs(s).map(([arm, job]) => {
      const [kind, piece] = String(job).split(":");
      const words = ASSEMBLY[kind];
      return `${armName(arm)}${/[2459]$/.test(arm) ? "가" : "이"} ${words ? words(pieceName(piece) || "조각") : "움직이고 있어요"}`;
    });
    if (doing.length) return `${doing.join(". ")}.`;
    const held = Object.values(a.holding || {}).map(pieceName).filter(Boolean);
    return held.length ? `${held.join(", ")}을 들고 기다리고 있어요.` : "조립을 돕고 있어요.";
  }

  function stopText(s, rows) {
    if (Object.keys(s.stop_failed || {}).length) return FAILED_STOP;
    const row = rows[rows.length - 1];
    const last = text(row);
    // 풀기에 성공한 줄(IDLE)이 마지막이면 그 뒤 새 정지가 걸렸고 기록만 아직 안 온 것이다
    if (last.startsWith("정지 풀기: ") && row.f !== "IDLE") return `아직 정지를 풀지 못했어요. ${last.slice("정지 풀기: ".length)}`;
    // 지금 걸린 정지의 까닭만 본다: 마지막으로 정지를 푼 줄보다 앞은 지난 정지다. 까닭을 모르면 말하지 않는다
    const freed = lastIndex(rows, (t, r) => t.startsWith("정지 풀기: ") && r.f === "IDLE");
    const now = rows.slice(freed + 1);
    const why = text(now[lastIndex(now, (t) => /^■ 정지|^화면 연결이 끊겨|^손 감지가 멈춰|^봄: 작업 구역에 사람 손/.test(t))]);
    const cause = why.startsWith("화면 연결이 끊겨") ? "화면 연결이 끊겨서 "
      : why.startsWith("손 감지가 멈춰") ? "손 감지가 멈춰서 "
      : why.startsWith("봄: ") ? "손이 보여서 " : "";
    return `${cause}정지를 걸었어요. ${CHECK_ARMS}`;
  }

  // 끝난 일: "결과:" 줄 바로 앞의 "실행: 동작({...}) → 상태" 줄들을 읽는다
  function resultText(rows, ok) {
    const end = lastIndex(rows, (t) => t.startsWith("결과: "));
    const done = [];
    const start = lastIndex(rows, (t) => t.startsWith("실행 시작"), end);
    // 사이에 "봄:" 같은 다른 줄이 낄 수 있어 시작 줄까지 다 본다. 시작 줄이 잘렸으면 몇 가지였는지 모른다
    for (let i = end - 1; start >= 0 && i > start; i--) {
      const m = /^실행: (\w+)\((\{.*?\})\) → (.*)$/.exec(text(rows[i]));
      if (m) done.unshift({ skill: m[1], args: parse(m[2]) || {}, res: m[3] });
    }
    if (ok) {
      const words = done.length === 1 && stepWords(done[0].skill, done[0].args);
      return words ? words[1] : "다 했어요.";
    }
    const bad = done.find((d) => d.res !== "SUCCESS");
    if (bad && bad.res.startsWith("Skill 구현 전")) return "아직 할 줄 모르는 일이에요.";
    if (text(rows[end]) === "결과: ESTOP") return "하던 일을 멈췄어요.";
    const words = bad && stepWords(bad.skill, bad.args);
    return words ? words[2] : "하려던 일을 하지 못했어요.";
  }

  function holdText(rows) {
    const last = text(rows[rows.length - 1]);
    if (last.startsWith("결과: ")) return resultText(rows, false);
    if (last.startsWith('로봇 말: "지금은 움직이지')) return "지금은 움직이지 않을게요.";
    return "하려던 일을 하지 못했어요.";
  }

  // 놀고 있을 때: 귀 → 방금 있었던 일 → 준비 상태 순서
  function idleText(s, rows) {
    if (s.ear === "부름 받음" || s.ear === "듣는 중") return "듣고 있어요. 말씀하세요.";
    if (s.ear === "생각 중") return "무슨 말인지 생각하고 있어요.";
    if (teleopOn(s)) return "원격조작이 켜져 있어요.";
    const last = text(rows[rows.length - 1]);
    if (last.startsWith("정지 풀기: ")) return "정지를 풀었어요. 시키실 일을 기다리고 있어요.";
    const heard = lastIndex(rows, (t) => t.startsWith("들음: "));
    const refused = lastIndex(rows, (_, r) => r.k === "gate" && r.bad);
    if (refused >= 0 && refused > heard && rows[rows.length - 1].k === "say") return "그 일은 지금 할 수 없어요.";
    if (s.ready && s.ready.state === "missing") return "준비가 덜 됐어요. 아래 준비 상태를 확인해 주세요.";
    if (s.ready && s.ready.state === "waiting") return "준비하고 있어요.";
    return "시키실 일을 기다리고 있어요.";
  }

  // 팔이 작업 때문에 움직이는 중인가 (작업 하나 또는 조립 중 팔별 작업)
  const working = (s) => Boolean(s.job || movingJobs(s).length);
  const teleopOn = (s) => Object.values((s.devices && s.devices.teleop) || {}).some((t) => t && t.on);
  // 팔 하나를 세운 뒤에도 움직일 수 있는 팔이 남았나 (작업 · 조립 · 다른 짝의 원격조작)
  const moving = (s) => working(s) || (Object.keys(s.arm_stops || {}).length > 0 && teleopOn(s));

  // 팔 하나만 세웠으면 다른 팔은 계속 움직일 수 있다: 세운 팔과 움직이는 팔을 같이 말한다
  function armStopText(s, stopped) {
    const last = stopped[stopped.length - 1];
    const said = `${stopped.map(armName).join(", ")}${/[2459]$/.test(last) ? "를" : "을"} 잠깐 멈췄어요.`;
    if (movingJobs(s).length) return `${said} ${assemblyText(s)}`;
    if (teleopOn(s)) return `${said} 다른 팔은 원격조작이 켜져 있어요.`;
    return s.job && stopped.length < 2 ? `${said} 다른 팔은 움직이고 있을 수 있어요.` : said;
  }

  // 물음 없이 다시 말해 달라고만 한 때("어느 칸에 놓을까요? 다시 말해 주세요."): 그 부탁을 그대로 보인다
  function askText(rows) {
    const m = /^로봇: "([\s\S]*)"$/.exec(text(rows[lastIndex(rows, (_, r) => r.k === "ask")]));
    return m ? m[1] : "대답을 기다리고 있어요.";
  }

  function plainDoing(s) {
    const rows = s.steps || [];
    const last = text(rows[rows.length - 1]);
    if (s.estop) return stopText(s, rows);
    const stopped = Object.keys(s.arm_stops || {});
    if (stopped.length) return armStopText(s, stopped);
    // 물음 카드(노랑)로 안 뜨는 질문(조립 중 · 앱 조작)도 여기서 읽을 수 있게, 작업보다 먼저 둔다
    if (s.question) return s.question.prompt || "대답을 기다리고 있어요.";
    // 일하는 중에 받은 새 말을 다시 말해 달라고 한 때. 이미 거둔 질문("…?")은 다시 띄우지 않는다
    if (s.fsm === "ASK" && /주세요[.!]$/.test(askText(rows))) return askText(rows);
    if (s.job) return jobText(rows, s.job.label);
    if (working(s)) return assemblyText(s);
    if (s.thinking) return "무엇을 할지 생각하고 있어요.";
    if (last.startsWith("기다림: 팔 접는 중")) return "팔을 접고 있어요. 다 접으면 시작할게요.";
    if (last.startsWith("기다림: ")) return "작업대를 보고 있어요. 보이면 시작할게요.";
    if (s.assembly && s.assembly.active) return assemblyText(s);
    switch (s.fsm) {
      case "IDLE": return idleText(s, rows);
      case "OBSERVE": return last.startsWith("대답: ") ? "물어보신 것에 대답했어요." : last.startsWith("봄: ") ? "작업대를 지켜보고 있어요." : "말씀을 들었어요.";
      case "PLAN": return "무엇을 할지 정하고 있어요.";
      case "VALIDATE": return "해도 안전한지 확인하고 있어요.";
      case "ASK": return askText(rows);
      case "EXECUTE": return "시키신 일을 하고 있어요.";
      case "HOLD": return holdText(rows);
      case "DONE": return last.startsWith("결과: ") ? resultText(rows, true) : last.startsWith("맡긴 정리") ? "맡긴 정리가 끝났어요." : "다 했어요.";
      default: return s.doing || "시키실 일을 기다리고 있어요.";
    }
  }

  // 팔마다 한 줄 (12/16 사용자: 조립 중 팔 1 · 팔 2 가 따로 무엇을 하는지 실시간으로).
  // 조립 중이거나 조립이 쥔 · 움직이는 팔이 있을 때만 줄을 낸다. 없으면 빈 목록
  const ARMS = ["follower_1", "follower_2"];
  function armRows(s) {
    const a = s.assembly || {};
    const jobs = a.jobs || {};
    const holding = a.holding || {};
    if (!a.active && !Object.keys(jobs).length && !Object.keys(holding).length) return [];
    const stops = s.arm_stops || {};
    const holds = s.arm_holds || {};
    const astray = new Set(a.astray || []);
    const arms = [...new Set([...ARMS, ...Object.keys(jobs), ...Object.keys(holding)])].sort();
    return arms.map((arm) => {
      const row = (state, words) => ({ arm, name: armName(arm), state, text: words });
      if (s.estop) return row("stop", "정지");
      if (arm in holds) return row("stop", "멈춤 — 확인한 뒤 화면에서 풀어 주세요");
      if (arm in stops) return row("stop", "잠깐 멈춤 — 곧 저절로 풀려요");
      const job = jobs[arm];
      if (job) {
        const [kind, piece] = String(job).split(":");
        const words = ASSEMBLY[kind];
        return row("work", words ? words(pieceName(piece) || "조각") : "움직이고 있어요");
      }
      if (holding[arm]) return row("hold", `${pieceName(holding[arm]) || "조각"}을 들고 기다려요`);
      if (astray.has(arm)) return row("hold", "기다리는 자리로 돌아갈 차례예요");
      return row("idle", "쉬는 중");
    });
  }

  HB.plainDoing = plainDoing;
  HB.armRows = armRows;
  HB.working = working;
  HB.moving = moving;
})();
