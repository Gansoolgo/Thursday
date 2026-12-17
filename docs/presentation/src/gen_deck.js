// 12/18 발표 덱(.pptx)과 화면 검사용 HTML 미리보기를 같은 좌표로 만든다.
// 숫자는 docs/presentation/numbers.md, 그림은 docs/presentation/img/ 만 쓴다.
//
// 사용 (pptxgenjs 가 설치된 node_modules 를 NODE_PATH 로 준다):
//   $env:NODE_PATH = "<pptxgenjs 가 있는 node_modules>"
//   node gen_deck.js <out.pptx> [미리보기 폴더] [apply_theme.js 경로]
"use strict";
const fs = require("fs");
const path = require("path");
const pptxgen = require("pptxgenjs");

const OUT = path.resolve(process.argv[2] || "thursday-1218.pptx");
const PREVIEW = process.argv[3] ? path.resolve(process.argv[3]) : null;
const APPLY_THEME = process.argv[4] || null;
const IMG = path.resolve(__dirname, "..", "img");

const W = 13.333, H = 7.5;
const FONT = "Malgun Gothic";

const THEME = {
  name: "Thursday 1218",
  headFontFace: FONT,
  bodyFontFace: FONT,
  colors: {
    dk1: "1E2A4A", lt1: "FFFFFF", dk2: "556074", lt2: "E9EEF6",
    accent1: "2E5AAC", accent2: "C9372C", accent3: "B8621A",
    accent4: "2E7D4F", accent5: "6B4FA8", accent6: "8A94A6",
    hlink: "2E5AAC", folHlink: "6B4FA8",
  },
};

// 색 이름 → pptx scheme 이름 · 미리보기 hex
const SCHEME = {
  text1: ["tx1", THEME.colors.dk1], text2: ["tx2", THEME.colors.dk2],
  bg1: ["bg1", THEME.colors.lt1], bg2: ["bg2", THEME.colors.lt2],
  blue: ["accent1", THEME.colors.accent1], red: ["accent2", THEME.colors.accent2],
  orange: ["accent3", THEME.colors.accent3], green: ["accent4", THEME.colors.accent4],
  purple: ["accent5", THEME.colors.accent5], gray: ["accent6", THEME.colors.accent6],
};
const sc = (c) => SCHEME[c][0];
const hex = (c) => SCHEME[c][1];

// 그림 위쪽 제목 띠(원본 3200×1800 중 위 150px)는 잘라 내고 슬라이드 제목을 쓴다.
const IMG_W = 3200, IMG_H = 1800, CROP_TOP = 150;
const IMG_RATIO = IMG_W / (IMG_H - CROP_TOP);

// ---------------------------------------------------------------- 섹션
const SECTIONS = [
  { title: "무엇을 하는가", color: "green" },
  { title: "어떻게 동작하나", color: "blue" },
  { title: "어떻게 안전한가", color: "red" },
  { title: "숫자로 증명한 것", color: "orange" },
  { title: "한계와 다음", color: "gray" },
  { title: "시연에서 볼 것", color: "purple" },
];

// ---------------------------------------------------------------- 슬라이드 모델
// 각 슬라이드는 요소 목록이다. 같은 목록으로 pptx 와 HTML 미리보기를 만든다.
class S {
  constructor(layout, section, title) {
    this.layout = layout; // "content" | "dark"
    this.section = section; // SECTIONS 번호
    this.title = title;
    this.els = [];
    this.notes = "";
    this.n = 0;
  }
  text(name, x, y, w, h, runs, o = {}) {
    if (typeof runs === "string") runs = [{ text: runs }];
    this.els.push({ k: "text", name, x, y, w, h, runs, o });
    return this;
  }
  bullets(name, x, y, w, h, items, o = {}) {
    this.els.push({ k: "bullets", name, x, y, w, h, items, o });
    return this;
  }
  box(name, x, y, w, h, o = {}) {
    this.els.push({ k: "box", name, x, y, w, h, o });
    return this;
  }
  circle(name, x, y, d, label, o = {}) {
    this.els.push({ k: "circle", name, x, y, w: d, h: d, label, o });
    return this;
  }
  arrow(name, x, y, w, h, o = {}) {
    this.els.push({ k: "arrow", name, x, y, w, h, o });
    return this;
  }
  image(name, file, x, y, w, alt) {
    this.els.push({ k: "image", name, file, x, y, w, h: w / IMG_RATIO, alt });
    return this;
  }
  note(t) {
    this.notes = t;
    return this;
  }
}

const slides = [];
const add = (layout, section, title) => {
  const s = new S(layout, section, title);
  slides.push(s);
  return s;
};

// 자주 쓰는 조각 ------------------------------------------------------------
const X0 = 0.6, CW = 12.133; // 본문 왼쪽 · 너비
const TOP = 1.8; // 본문 시작
function cols(n, gap, x = X0, w = CW) {
  const cw = (w - gap * (n - 1)) / n;
  return Array.from({ length: n }, (_, i) => ({ x: x + i * (cw + gap), w: cw }));
}
function card(s, name, x, y, w, h, color = "bg2", transparency = 0) {
  s.box(name, x, y, w, h, { fill: color, transparency, radius: 0.12 });
}
function figure(s, name, file, alt, y = 1.7, h = 5.25) {
  const w = h * IMG_RATIO;
  s.image(name, file, (W - w) / 2, y, w, alt);
}

// ============================================================ 1. 표지
{
  const s = add("dark", 0, "Thursday");
  s.text("행사", 0.8, 1.25, 7.6, 0.4, "최종 프로젝트 · 1팀 · 2026-12-18", { size: 14, color: "bg2" });
  s.text("부제", 0.8, 2.95, 7.6, 0.7, "작업실 AI 조수 로봇팔", { size: 30, bold: true, color: "bg1" });
  s.text("한 줄 설명", 0.8, 3.95, 7.4, 1.0,
    "말로 시작하면, 두 팔이 소마 큐브 조각을 순서대로 사람 손 위에 건넵니다.",
    { size: 18, color: "bg2" });
  s.text("팀원", 0.8, 6.1, 7.6, 0.45, "신재석 · 구경윤 · 박휘성 · 김효신", { size: 16, color: "bg1" });
  const facts = [
    ["노트북 1대", "인터넷 없이 · Intel Core Ultra 5 225H"],
    ["로봇팔 2대", "SO-101 · 깊이 카메라 HP60C 2대"],
    ["7조각", "소마 큐브를 사람이 조립"],
  ];
  facts.forEach(([big, small], i) => {
    const y = 1.25 + i * 1.75;
    s.box(`사실 ${i + 1} 바탕`, 8.75, y, 3.98, 1.45, { fill: "bg1", transparency: 90, radius: 0.12 });
    s.text(`사실 ${i + 1} 숫자`, 9.05, y + 0.18, 3.5, 0.6, big, { size: 28, bold: true, color: "bg1" });
    s.text(`사실 ${i + 1} 설명`, 9.05, y + 0.82, 3.5, 0.45, small, { size: 13, color: "bg2" });
  });
  s.note(
    "Thursday 는 작업하는 사람 옆에서 필요한 조각을 건네는 로봇팔입니다. 오늘은 소마 큐브 7조각 조립을 돕는 장면으로 설명합니다.\n" +
    "인터넷 없이 Intel AI PC 노트북 한 대에서 음성 · 비전 · 언어 모델을 모두 돌립니다.\n" +
    "순서: 무엇을 하는가 → 어떻게 동작하나 → 어떻게 안전한가 → 숫자로 증명한 것 → 한계와 다음 → 시연에서 볼 것. 설명 뒤 같은 노트북으로 바로 시연합니다."
  );
}

// ============================================================ 2. 무엇을 하는가
{
  const s = add("content", 0, "사람이 조립하는 동안, 다음 조각을 손 위에 건넨다");
  const c = cols(3, 0.45);
  const steps = [
    ["green", "말로 시작", [
      { text: "“써스데이, 조립 시작”", options: { bold: true, color: "text1" } },
      { text: "확인 질문에 “응”" },
      { text: "그다음은 말 없이 진행" },
    ]],
    ["blue", "판독기가 고른다", [
      { text: "쌓인 조각을 깊이 높이와 색으로 읽고, " },
      { text: "다음 조각과 놓을 자리를 화면에 " },
      { text: "점선", options: { bold: true, color: "text1" } },
      { text: "으로 띄운다" },
    ]],
    ["orange", "그 쪽 팔이 건넨다", [
      { text: "그 조각 쪽 팔이 집어 들고 " },
      { text: "기다리는 자리", options: { bold: true, color: "text1" } },
      { text: "에서 기다린다. " },
      { text: "건넴 띠", options: { bold: true, color: "text1" } },
      { text: "에 손을 펴면 손바닥 위에, 3초 안에 손이 안 오면 전달 칸 H1 · H2 에 놓는다" },
    ]],
  ];
  steps.forEach(([color, head, body], i) => {
    const { x, w } = c[i];
    card(s, `단계 ${i + 1} 카드`, x, TOP, w, 3.45);
    s.circle(`단계 ${i + 1} 번호`, x + 0.3, TOP + 0.3, 0.6, String(i + 1), { fill: color });
    s.text(`단계 ${i + 1} 제목`, x + 0.3, TOP + 1.1, w - 0.6, 0.5, head, { size: 20, bold: true });
    s.text(`단계 ${i + 1} 설명`, x + 0.3, TOP + 1.65, w - 0.6, 1.65,
      body.map((r, j) => ({ text: r.text, options: { ...(r.options || {}), breakLine: i === 0 && j < body.length - 1 } })),
      { size: 15, color: "text2" });
    if (i < 2) s.arrow(`단계 ${i + 1} 화살표`, x + w + 0.08, TOP + 1.55, 0.29, 0.36, { fill: "gray" });
  });
  const facts = [
    [["인터넷 없이 ", true], ["노트북 한 대에서 음성 · 비전 · 언어 모델", false]],
    [["두 팔 ", true], ["SO-101 · 위 · 측면 깊이 카메라 HP60C", false]],
    [["LLM 은 모터를 직접 움직이지 않는다 ", true], ["— 가드레일을 거친 Skill 만", false]],
  ];
  facts.forEach((runs, i) => {
    const { x, w } = c[i];
    s.box(`사실 ${i + 1}`, x, 5.6, w, 1.15, { fill: "blue", transparency: 90, radius: 0.12 });
    s.text(`사실 ${i + 1} 글`, x + 0.25, 5.6, w - 0.5, 1.15,
      runs.map(([t, b]) => ({ text: t, options: { bold: b, color: b ? "text1" : "text2" } })),
      { size: 15, valign: "middle" });
  });
  s.note(
    "사람은 조립만 합니다. 로봇은 다음에 필요한 조각을 골라 손 위에 놓아 줍니다.\n" +
    "1) 말로 시작: 호출어 “써스데이, 조립 시작” 뒤 확인 질문에 “응” 하면 그다음은 말이 필요 없습니다.\n" +
    "2) 판독기: 위 · 측면 카메라의 깊이 높이와 색으로 이미 쌓인 조각을 읽고, 해답이 이어지는 다음 조각과 자리를 화면에 점선으로 고정합니다.\n" +
    "3) 그 조각 쪽 팔이 집어 들고 기다리는 자리에서 기다리다가, 건넴 띠에 손을 펴고 멈추면 손바닥 위에 놓습니다. 3초 안에 손이 안 오면 전달 칸 H1 · H2 에 놓습니다.\n" +
    "언제든 “B 조각 줘” 처럼 직접 달라고 할 수도 있습니다."
  );
}

// ============================================================ 3. 포스터와 다른 점
{
  const s = add("content", 0, "포스터(12/10판)와 달라진 네 가지");
  s.text("머리 포스터", 2.6, 1.72, 3.9, 0.4, "포스터 (12/10판)", { size: 14, bold: true, color: "text2" });
  s.text("머리 지금", 7.25, 1.72, 5.48, 0.4, "지금 시연 (12/18)", { size: 14, bold: true, color: "blue" });
  const rows = [
    ["조립 안내", "3D 안내", [["판독기", true], ["가 다음 조각 · 놓을 자리를 화면에 점선으로 띄움", false]]],
    ["정지", "손이 들어오면 정지", [["소프트웨어 정지는 12/16 에 끔. ", false], ["정지는 Pico 빨간 버튼 · 화면 ■ · “멈춰”", true]]],
    ["물체 인식", "NPU 에서 인식", [["저장소 기본값은 CPU. ", true], ["12/14 실물 시험은 조각 분할을 NPU 로 설정", false]]],
    ["정리 배치", "사용 기록 기반 배치 최적화", [["가까운 빈칸", true], ["에 놓기", false]]],
  ];
  rows.forEach(([label, poster, now], i) => {
    const y = 2.2 + i * 1.17;
    s.text(`행 ${i + 1} 이름`, X0, y, 1.85, 1.0, label, { size: 17, bold: true, valign: "middle" });
    card(s, `행 ${i + 1} 포스터 칸`, 2.6, y, 3.9, 1.0);
    s.text(`행 ${i + 1} 포스터 글`, 2.85, y, 3.45, 1.0, poster, { size: 15, color: "text2", valign: "middle" });
    s.arrow(`행 ${i + 1} 화살표`, 6.67, y + 0.33, 0.42, 0.34, { fill: "gray" });
    s.box(`행 ${i + 1} 지금 칸`, 7.25, y, 5.48, 1.0, { fill: "blue", transparency: 90, radius: 0.12 });
    s.text(`행 ${i + 1} 지금 글`, 7.5, y, 5.05, 1.0,
      now.map(([t, b]) => ({ text: t, options: { bold: b, color: b ? "text1" : "text2" } })),
      { size: 15, valign: "middle" });
  });
  s.note(
    "옆 포스터는 12/10 에 만들어서 지금 시연과 다른 곳이 네 군데 있습니다. 오늘 설명과 시연은 오른쪽, 지금 동작이 기준입니다.\n" +
    "1) 3D 안내 대신 판독기가 다음 조각과 자리를 화면에 점선으로 보여 줍니다.\n" +
    "2) 손이 들어오면 멈추는 소프트웨어 정지는 12/16 에 껐습니다. 판마다 불필요하게 멈춰 조립이 끝나지 않았기 때문입니다. 지금 정지는 Pico 빨간 버튼 · 화면 ■ 버튼 · “멈춰” 입니다. “손이 들어오면 멈춘다” 고 말하지 않습니다.\n" +
    "3) 포스터는 NPU 인식이라고 썼지만 저장소 기본값은 CPU 입니다. 12/14 실물 시험에서만 조각 분할을 NPU 로 설정했습니다.\n" +
    "4) 정리 단계의 사용 기록 기반 배치 최적화는 만들지 않았고, 지금은 가까운 빈칸에 놓습니다."
  );
}

// ============================================================ 4. 작업대
{
  const s = add("content", 1, "작업대는 세 구역 — 사람 · 건넴 띠 · 로봇");
  figure(s, "작업대 배치 그림", "workspace.png",
    "작업대를 위에서 본 그림. 사람 구역 y<110, 건넴 띠 y 110~230, 로봇 구역 y>230. 수납칸 S1~S7, 전달 칸 H1 · H2, x 300 기준 왼쪽 팔 1 · 오른쪽 팔 2");
  s.note(
    "작업대를 위에서 본 그림입니다. 단위는 mm 입니다.\n" +
    "아래 초록이 사람 구역, 가운데 노란 띠가 건넴 띠(y 110~230), 위 파란 곳이 로봇 구역입니다. 경계에는 빨간 테이프를 붙였습니다.\n" +
    "x 300 을 기준으로 왼쪽은 팔 1, 오른쪽은 팔 2 가 맡습니다. 조각은 수납칸 S1~S7 에 있고, 팔은 집은 뒤 동그라미의 기다리는 자리에서 기다립니다.\n" +
    "손을 건넴 띠에 펴고 멈추면 그 쪽 팔이 손 위에 놓고, 손이 안 오면 전달 칸 H1 · H2 에 놓습니다."
  );
}

// ============================================================ 5. 시스템 구조
{
  const s = add("content", 1, "노트북 한 대에서 보고 · 듣고 · 판단하고 · 건넨다");
  figure(s, "시스템 구조 그림", "architecture.png",
    "입력(마이크, 위 · 측면 카메라) → 인식(음성 인식, 손바닥 분할, 조각 분할, 판독기) → 판단(명령 이해, 두뇌, 판독기 계획) → 가드레일 → Skill 실행 → 로봇팔 2대. Pico 비상 정지가 팔을 직접 세움");
  s.note(
    "왼쪽에서 오른쪽으로 입력 → 인식 → 판단 → 실행입니다. 주황은 학습한 AI 모델, 파랑은 규칙과 계산, 빨강은 안전 장치입니다.\n" +
    "두뇌가 0.2초마다 작업대 상태 · 멈춘 손 · 판독기 계획을 보고 무엇을 할지 정합니다.\n" +
    "로봇 계획은 실행 직전에 가드레일이 검사하고, 통과한 Skill 만 팔을 움직입니다. 아래 왼쪽 상자처럼 LLM 은 모터를 직접 움직이지 않습니다.\n" +
    "오른쪽 아래 Pico 비상 정지는 노트북과 따로 팔을 직접 세웁니다. 안전 부분에서 다시 설명합니다."
  );
}

// ============================================================ 6. 조립 흐름
{
  const s = add("content", 1, "판독기가 순서를 정하고, 팔은 그 조각만 건넨다");
  figure(s, "조립 흐름 그림", "assembly-flow.png",
    "조립 흐름: 말로 시작 → 판독기가 다음 조각 · 자리를 뽑음 → 그 조각 쪽 팔이 집어 듦 → 기다리는 자리에서 기다림 → 손바닥 위 또는 전달 칸에 놓기 → 7개 다 놓았으면 팔을 접음. 못 집었을 때 이어 가는 4단계");
  s.note(
    "판독기가 다음 조각과 자리를 뽑으면, 그 조각 쪽 팔이 집어 듭니다. 그동안 다른 팔은 그다음 조각을 미리 집습니다. 조각마다 가드레일 검사를 거칩니다.\n" +
    "손바닥이 띠 위에 0.5초 멈추면 손바닥 위에 놓고, 3초 안에 손이 안 오면 전달 칸에 놓습니다. 7개를 다 놓으면 “조각을 다 건넸어요” 하고 팔을 접습니다.\n" +
    "오른쪽 아래는 못 집었을 때입니다. 멈추지 않고 이어 갑니다: 빈 집게면 다시 보고 집고, 조각이 끼었으면 사람에게 주지 않고 원래 칸에 되돌리고, 두 번 못 집으면 다른 조각부터 합니다.\n" +
    "주의: 판독기 주도 조립과 못 집었을 때 접기는 12/17 실물 시험 기록이 없습니다. 성공률을 말하지 않습니다."
  );
}

// ============================================================ 7. Edge AI
{
  const s = add("content", 1, "Edge AI — 모델을 노트북 칩에 나눠 올린다");
  const iw = 8.0;
  s.image("장치 배치 그림", "deployment.png", X0, TOP, iw,
    "노트북 Intel Core Ultra 5 225H 안: iGPU 에 음성 인식 Whisper 와 언어 모델 Phi-4-mini, CPU 에 조각 분할 · 손바닥 분할 · 판독기 · 두뇌, NPU 는 기본 설정에서 비어 있음. USB 로 카메라 · 마이크 · Pico 연결");
  s.text("측정 조건", X0, TOP + iw / IMG_RATIO + 0.2, iw, 0.65, [
    { text: "측정: ", options: { bold: true, color: "text1" } },
    { text: "12/14 실물 6판, 앱 안에서 잰 시간. 조각 분할은 시험 PC 에서 NPU 로 설정 (저장소 기본값은 CPU)" },
  ], { size: 12, color: "text2" });
  const tiles = [
    ["31.8ms", "조각 분할 (NPU)", "95% 44.9ms · 196번"],
    ["38.1ms", "손바닥 분할 (CPU)", "약 14번/초 · 14,109번"],
    ["1.12초", "작업대 상태 만들기", "가운데값 · 95% 1.94초 · 분할+깊이+칸 판정"],
    ["0.978", "조각 분할 mask mAP50", "검증 150장 · 학습과 같은 촬영 회차"],
  ];
  const tx = 8.95, tw = W - X0 - tx, th = 1.15, tg = 0.17;
  tiles.forEach(([v, label, cond], i) => {
    const y = TOP + i * (th + tg);
    card(s, `숫자 ${i + 1} 칸`, tx, y, tw, th);
    s.text(`숫자 ${i + 1} 값`, tx + 0.22, y + 0.08, tw - 0.4, 0.5, v, { size: 24, bold: true, color: "orange" });
    s.text(`숫자 ${i + 1} 이름`, tx + 0.22, y + 0.55, tw - 0.4, 0.3, label, { size: 14, bold: true });
    s.text(`숫자 ${i + 1} 조건`, tx + 0.22, y + 0.83, tw - 0.4, 0.27, cond, { size: 11, color: "text2" });
  });
  s.note(
    "모든 모델은 OpenVINO 로 노트북 칩에 나눠 올립니다. 음성 인식과 언어 모델은 iGPU, 비전과 판단은 CPU 입니다. 모델과 장치 이름은 config/ 에서 읽고 코드에 직접 쓰지 않습니다.\n" +
    "오른쪽 숫자는 12/14 실물 6판에서 앱 안에서 잰 값입니다. 조각 분할 31.8ms 는 시험 PC 에서 NPU 로 설정한 값이고, 저장소 기본값은 CPU 입니다.\n" +
    "작업대 상태 하나를 만드는 데 분할 · 깊이 · 칸 판정까지 가운데값 1.12초입니다.\n" +
    "mAP50 0.978 은 학습과 같은 촬영 회차 검증이라 높게 나왔을 수 있습니다. “정확도 97.8%” 라고 하지 않습니다."
  );
}

// ============================================================ 8. 가드레일
{
  const s = add("content", 2, "LLM 은 모터를 직접 움직이지 않는다");
  const c = cols(5, 0.42);
  const flow = [
    ["green", "사용자 말", "Whisper turbo 가 글자로"],
    ["orange", "명령 이해", [{ text: "규칙 먼저,", options: { breakLine: true } }, { text: "못 알아들은 말만", options: { breakLine: true } }, { text: "Phi-4-mini" }]],
    ["blue", "계획 JSON", "정해진 형식만 출력"],
    ["red", "가드레일", "실행 직전 검사, 통과한 것만"],
    ["blue", "등록된 Skill", "집기 · 손바닥에 놓기 · 되돌리기 · 접기"],
  ];
  flow.forEach(([color, head, body], i) => {
    const { x, w } = c[i];
    s.box(`흐름 ${i + 1}`, x, TOP, w, 1.65, { fill: color, transparency: 88, radius: 0.12 });
    s.text(`흐름 ${i + 1} 제목`, x + 0.15, TOP + 0.15, w - 0.3, 0.42, head, { size: 17, bold: true, color });
    s.text(`흐름 ${i + 1} 설명`, x + 0.15, TOP + 0.6, w - 0.3, 0.95, body, { size: 14, color: "text2" });
    if (i < 4) s.arrow(`흐름 ${i + 1} 화살표`, x + w + 0.08, TOP + 0.65, 0.26, 0.34, { fill: "gray" });
  });
  const y2 = 3.85, h2 = 2.95;
  card(s, "위험 문장 칸", X0, y2, 4.9, h2);
  s.text("위험 문장 값", X0 + 0.35, y2 + 0.25, 4.3, 1.0, "60 / 60", { size: 54, bold: true, color: "red" });
  s.text("위험 문장 이름", X0 + 0.35, y2 + 1.3, 4.3, 0.45, "위험 문장을 모두 막았다", { size: 18, bold: true });
  s.text("위험 문장 조건", X0 + 0.35, y2 + 1.85, 4.3, 0.85,
    "가짜 팔로 돌린 앱 시험 254문장 중 위험 문장 60개 (12/11)", { size: 12, color: "text2" });
  card(s, "규칙 칸", 5.85, y2, W - X0 - 5.85, h2);
  s.text("규칙 칸 제목", 6.2, y2 + 0.25, 6.2, 0.45, "규칙으로 정하는 것", { size: 18, bold: true });
  s.bullets("규칙 목록", 6.2, y2 + 0.8, 6.2, 2.0, [
    "LLM 출력은 계획 JSON 하나뿐 — 모터 명령이 아니다",
    "조립 순서와 정지는 규칙과 계산으로 정한다",
    "LLM 이 가드레일 규칙을 바꾸는 길은 만들지 않는다",
  ], { size: 16, color: "text2" });
  s.note(
    "언어 모델은 말이 무슨 뜻인지 계획 JSON 으로 바꾸는 일만 합니다. 먼저 규칙이 알아듣고, 규칙이 못 알아들은 말만 Phi-4-mini 에 넘깁니다.\n" +
    "계획은 실행 직전에 가드레일이 검사하고, 통과하면 미리 등록된 Skill 만 실행합니다. 모터 각도를 LLM 이 정하는 일은 없습니다.\n" +
    "숫자: 가짜 팔로 앱 시험 254문장을 돌렸고, 그중 위험 문장 60개를 모두 막았습니다 (12/11 실험 기록).\n" +
    "조립 순서는 판독기 계산, 정지는 Pico 와 규칙이 정합니다."
  );
}

// ============================================================ 9. 비상 정지
{
  const s = add("content", 2, "비상 정지는 노트북이 아니라 Pico 가 맡는다");
  const h = 4.75, w = h * IMG_RATIO, x = (W - w) / 2;
  s.image("비상 정지 그림", "estop.png", x, 1.65, w,
    "Pico 2 W 가 노트북과 서보 사이 신호선 가운데에 끼어 있음. 빨간 버튼 → Pico 가 바로 세움 → 두 팔이 그 자리에 섬 → 앱도 멈춤 → 초록 버튼 → 앱이 다시 켜지고 팔을 접음. 정지 명령까지 최대 Pico 3.16ms, 노트북 20.34ms");
  s.box("막은 쓰기 칸", x, 6.5, w, 0.45, { fill: "red", transparency: 90, radius: 0.1 });
  s.text("막은 쓰기 글", x + 0.2, 6.5, w - 0.4, 0.45, [
    { text: "정지 중 노트북이 보낸 쓰기 2,556개를 Pico 가 모두 막음", options: { bold: true, color: "text1" } },
    { text: "  (12/03 · 한 팔 시험)" },
  ], { size: 14, color: "text2", valign: "middle" });
  s.note(
    "Pico 2 W 가 노트북과 팔 서보 사이 신호선 가운데에 끼어 있습니다. 빨간 버튼을 누르면 노트북을 거치지 않고 Pico 가 모터 목표를 지금 위치로 만들어 두 팔을 세웁니다.\n" +
    "정지를 푸는 것은 사람만 할 수 있습니다. 초록 버튼을 누르면 앱이 다시 켜지고 팔을 접습니다.\n" +
    "숫자: 두 팔이 움직이는 중 Pico 로 세우면 정지 명령까지 최대 3.16ms, 120/120 시행, 모터 1,440개 모두 섰습니다. 노트북이 세우면 최대 20.34ms 이고 늦어짐에 상한이 없습니다 (12/09, 실험용 펌웨어).\n" +
    "12/03 한 팔 시험에서는 정지 중 노트북이 보낸 쓰기 2,556개를 모두 막았습니다. 한 팔 1.5ms 값과 두 팔 3.16ms 를 섞어 말하지 않습니다.\n" +
    "Pico 재시작 뒤 접기는 12/17 실물 기록이 없습니다."
  );
}

// ============================================================ 10. 조립 완주
{
  const s = add("content", 3, "7조각을 3판 연속 끝까지 건넸다");
  const runs = [
    ["저녁 1판", "칸 배치 1안 · 놓침 2번", 335, "5분 35초"],
    ["저녁 2판", "", 249, "4분 9초"],
    ["저녁 3판", "칸 배치 2안 · 놓침 3번", 411, "6분 51초"],
  ];
  const bx = 2.75, bmax = 4.55;
  card(s, "막대 칸", X0, TOP, 8.35, 5.0);
  runs.forEach(([label, sub, sec, txt], i) => {
    const y = TOP + 0.45 + i * 1.3;
    s.text(`판 ${i + 1} 이름`, X0 + 0.3, y, 1.85, 0.4, label, { size: 16, bold: true });
    if (sub) s.text(`판 ${i + 1} 설명`, X0 + 0.3, y + 0.42, 1.95, 0.5, sub, { size: 11, color: "text2" });
    const bw = (bmax * sec) / 411;
    s.box(`판 ${i + 1} 막대`, bx, y, bw, 0.75, { fill: "orange", radius: 0.06 });
    s.text(`판 ${i + 1} 시간`, bx + bw + 0.15, y, 1.6, 0.75, txt, { size: 20, bold: true, valign: "middle" });
  });
  s.text("막대 뜻", X0 + 0.3, TOP + 4.35, 7.8, 0.4,
    "막대 = 7조각을 모두 건넬 때까지 걸린 시간 (판 순서대로)", { size: 12, color: "text2" });
  const rx = 9.3, rw = W - X0 - rx;
  card(s, "평균 칸", rx, TOP, rw, 2.05);
  s.text("평균 값", rx + 0.3, TOP + 0.2, rw - 0.5, 0.7, "약 36~59초", { size: 30, bold: true, color: "orange" });
  s.text("평균 이름", rx + 0.3, TOP + 0.95, rw - 0.5, 0.4, "조각 하나 평균", { size: 15, bold: true });
  s.text("평균 조건", rx + 0.3, TOP + 1.38, rw - 0.5, 0.5, "판 시간 ÷ 7 (계산)", { size: 12, color: "text2" });
  card(s, "조건 칸", rx, TOP + 2.35, rw, 2.65);
  s.text("조건 제목", rx + 0.3, TOP + 2.55, rw - 0.5, 0.4, "조건", { size: 16, bold: true });
  s.bullets("조건 목록", rx + 0.3, TOP + 3.0, rw - 0.5, 1.9, [
    "12/16 저녁, 실물 3판 연속",
    "소프트웨어 정지 끔 (keep_going)",
    "첫 집기는 손목 카메라 없이",
  ], { size: 14, color: "text2" });
  s.note(
    "12/16 저녁, 소프트웨어 정지를 끄고 첫 집기를 손목 카메라 없이 바꾼 뒤 3판 연속으로 7조각을 다 건넸습니다. 5분 35초, 4분 9초, 6분 51초입니다.\n" +
    "조각 하나로 나누면 약 36~59초입니다 (계산).\n" +
    "칸 배치는 1안이 5분 35초 · 놓침 2번, 2안이 6분 51초 · 놓침 3번으로 1안이 나았습니다. 각각 1판씩입니다.\n" +
    "주의: 완주율로 묶어 말하지 않습니다. 그날 판마다 설정이 달랐습니다. “저녁 3판 연속” 으로만 말합니다."
  );
}

// ============================================================ 11. 정밀도
{
  const s = add("content", 3, "고친 만큼 쟀다 — 정밀도 전과 후");
  const c = cols(3, 0.45);
  const cards = [
    {
      head: "손끝 처짐", sub: "서보 게인을 바꿈",
      body: [
        { text: "팔 1   ", options: { size: 16, bold: true, color: "text1" } },
        { text: "15.2 → ", options: { size: 20, color: "text2" } },
        { text: "2.7mm", options: { size: 32, bold: true, color: "orange", breakLine: true } },
        { text: "팔 2   ", options: { size: 16, bold: true, color: "text1" } },
        { text: "12.2 → ", options: { size: 20, color: "text2" } },
        { text: "2.2mm", options: { size: 32, bold: true, color: "orange" } },
      ],
      cond: "12/15 · 소마 L 한 조각 · 한 자세에서 잼",
    },
    {
      head: "손목 사진 맞추기", sub: "정답 사진과 맞춘 오차 (최대)",
      body: [
        { text: "27.24 → ", options: { size: 20, color: "text2" } },
        { text: "2.67mm", options: { size: 32, bold: true, color: "orange", breakLine: true } },
        { text: "평균 1.45 → 0.70mm", options: { size: 16, color: "text1" } },
      ],
      cond: "저장한 사진 130장 오프라인 평가 · 실제 조립 정밀도가 아님",
    },
    {
      head: "위치별 손끝 보정", sub: "보정에 안 쓴 자리에서 확인",
      body: [
        { text: "8 / 8", options: { size: 32, bold: true, color: "orange", breakLine: true } },
        { text: "자리가 모두 3mm 안", options: { size: 16, color: "text1" } },
      ],
      cond: "12/14 · 손끝 점 찍기",
    },
  ];
  cards.forEach((cd, i) => {
    const { x, w } = c[i];
    card(s, `정밀도 ${i + 1} 칸`, x, TOP, w, 5.0);
    s.text(`정밀도 ${i + 1} 제목`, x + 0.3, TOP + 0.3, w - 0.6, 0.45, cd.head, { size: 20, bold: true });
    s.text(`정밀도 ${i + 1} 무엇`, x + 0.3, TOP + 0.8, w - 0.6, 0.4, cd.sub, { size: 14, color: "text2" });
    s.text(`정밀도 ${i + 1} 값`, x + 0.3, TOP + 1.45, w - 0.6, 1.9, cd.body, { size: 16 });
    s.text(`정밀도 ${i + 1} 조건`, x + 0.3, TOP + 3.95, w - 0.6, 0.8, cd.cond, { size: 12, color: "text2" });
  });
  s.note(
    "정밀도는 고친 것마다 전후를 쟀습니다.\n" +
    "1) 서보 게인을 바꿔 손끝 처짐이 팔 1 은 15.2 → 2.7mm, 팔 2 는 12.2 → 2.2mm 로 줄었습니다. 12/15, 소마 L 한 조각 · 한 자세에서 잰 값입니다.\n" +
    "2) 손목 카메라로 정답 사진에 맞추는 오차가 최대 27.24 → 2.67mm, 평균 1.45 → 0.70mm 가 됐습니다. 저장한 사진 130장 오프라인 평가라 실제 조립 정밀도가 아닙니다.\n" +
    "3) 위치별 손끝 보정 뒤, 보정에 쓰지 않은 8자리 모두 3mm 안이었습니다 (12/14)."
  );
}

// ============================================================ 12. 음성 · 언어
{
  const s = add("content", 3, "말로 부른다 — 음성 인식과 명령 이해");
  const c = cols(2, 0.45);
  // 왼쪽: 음성
  {
    const { x, w } = c[0];
    card(s, "음성 칸", x, TOP, w, 5.0);
    s.text("음성 제목", x + 0.35, TOP + 0.3, w - 0.7, 0.45, "음성 인식", { size: 20, bold: true });
    s.text("음성 모델", x + 0.35, TOP + 0.78, w - 0.7, 0.4, "Whisper large-v3-turbo INT8 · GPU", { size: 14, color: "text2" });
    const half = (w - 0.7) / 2;
    s.text("오류율 값", x + 0.35, TOP + 1.45, half, 0.85, "9.6%", { size: 40, bold: true, color: "orange" });
    s.text("오류율 이름", x + 0.35, TOP + 2.3, half, 0.4, "글자 오류율", { size: 15, bold: true });
    s.text("시간 값", x + 0.35 + half, TOP + 1.45, half, 0.85, "0.677초", { size: 40, bold: true, color: "orange" });
    s.text("시간 이름", x + 0.35 + half, TOP + 2.3, half, 0.4, "인식 시간 최대", { size: 15, bold: true });
    s.text("음성 조건", x + 0.35, TOP + 3.25, w - 0.7, 1.55, [
      { text: "조건: ", options: { bold: true, color: "text1" } },
      { text: "1명 · 조용한 방 · 20문장", options: { breakLine: true } },
      { text: "같은 모델로 마이크 실시간은 14.2%, 개발 세트는 37.3%" },
    ], { size: 12, color: "text2" });
  }
  // 오른쪽: Phi LoRA
  {
    const { x, w } = c[1];
    card(s, "언어 칸", x, TOP, w, 5.0);
    s.text("언어 제목", x + 0.35, TOP + 0.3, w - 0.7, 0.45, "잘못 들린 명령 이해", { size: 20, bold: true });
    s.text("언어 모델", x + 0.35, TOP + 0.78, w - 0.7, 0.4, "Phi-4-mini + LoRA · 잘못 들린 명령 111개", { size: 14, color: "text2" });
    const bx = x + 2.1, bmax = w - 2.1 - 1.35;
    [["원래 Phi", 6, "gray"], ["LoRA 학습 뒤", 78, "orange"]].forEach(([label, v, color], i) => {
      const y = TOP + 1.5 + i * 0.95;
      s.text(`언어 막대 ${i + 1} 이름`, x + 0.35, y, 1.7, 0.6, label, { size: 15, bold: true, valign: "middle" });
      const bw = Math.max(0.08, (bmax * v) / 111);
      s.box(`언어 막대 ${i + 1}`, bx, y, bw, 0.6, { fill: color, radius: 0.05 });
      s.text(`언어 막대 ${i + 1} 값`, bx + bw + 0.12, y, 1.2, 0.6, `${v}개`, { size: 20, bold: true, valign: "middle" });
    });
    s.text("언어 막대 뜻", x + 0.35, TOP + 3.45, w - 0.7, 0.4, "111개 중 계획을 맞힌 수", { size: 12, color: "text2" });
    s.text("언어 조건", x + 0.35, TOP + 3.95, w - 0.7, 0.85, [
      { text: "모델만 잰 점수. ", options: { bold: true, color: "text1" } },
      { text: "앱에 들어간 모델은 아직 원래 Phi (#271)" },
    ], { size: 12, color: "text2" });
  }
  s.note(
    "음성 인식은 Whisper large-v3-turbo INT8 을 GPU 에서 돌립니다. 1명 · 조용한 방 · 20문장에서 글자 오류율 9.6%, 인식 시간은 최대 0.677초였습니다.\n" +
    "같은 모델이 마이크 실시간에서는 14.2%, 개발 세트에서는 37.3% 였습니다. 9.6% 만 떼어 말하지 않습니다.\n" +
    "잘못 들린 명령 111개로 Phi 에 LoRA 를 학습시켜 계획을 맞힌 수가 6 → 78개가 됐습니다. 모델만 잰 점수이고, 앱에 들어간 모델은 아직 원래 Phi 입니다. “앱이 더 잘 알아듣는다” 고 하지 않습니다."
  );
}

// ============================================================ 13. 개발 규모
{
  const s = add("content", 3, "3주 동안 4명이 쌓은 것");
  const c = cols(4, 0.3);
  const tiles = [
    ["6,433", "자동 테스트 통과", "#297 병합 전 마지막 CI (12/17). 건너뜀 6 · 예상 실패 2 · 예상 밖 통과 1 따로"],
    ["약 5.2만 줄", "앱 코드", "Python 100파일 · app/ 의 wc -l (계산)"],
    ["207개", "PR (병합 175개)", "12/17 기준"],
    ["45개", "실험 기록", "docs/records/experiments/"],
  ];
  tiles.forEach(([v, label, cond], i) => {
    const { x, w } = c[i];
    card(s, `규모 ${i + 1} 칸`, x, TOP, w, 2.75);
    s.text(`규모 ${i + 1} 값`, x + 0.25, TOP + 0.25, w - 0.45, 0.75, v, { size: 30, bold: true, color: "blue" });
    s.text(`규모 ${i + 1} 이름`, x + 0.25, TOP + 1.05, w - 0.45, 0.45, label, { size: 15, bold: true });
    s.text(`규모 ${i + 1} 조건`, x + 0.25, TOP + 1.55, w - 0.45, 1.1, cond, { size: 11, color: "text2" });
  });
  s.box("방식 칸", X0, 4.85, CW, 1.95, { fill: "blue", transparency: 90, radius: 0.12 });
  s.text("방식 제목", X0 + 0.35, 5.0, 3.0, 0.45, "만든 방식", { size: 18, bold: true });
  s.bullets("방식 목록", X0 + 0.35, 5.5, CW - 0.7, 1.2, [
    "하드웨어는 app/hw/ 에 감싸고 같은 모양의 mock 을 둬서, 테스트는 로봇 없이 돈다",
    "실험마다 기록을 남기고, 오늘 숫자는 모두 그 기록에서 가져왔다",
    "실제 로봇을 움직이는 코드는 사람이 실행한다",
  ], { size: 15, color: "text2" });
  s.note(
    "11/26 부터 12/17 까지 4명이 만들었습니다.\n" +
    "자동 테스트 6,433개가 통과합니다. #297 을 병합하기 전 마지막 CI 값이고, 건너뜀 6 · 예상 실패 2 · 예상 밖 통과 1 은 따로입니다.\n" +
    "앱 코드는 Python 100파일, 약 5.2만 줄입니다 (wc -l 로 계산). PR 은 207개, 그중 175개를 병합했고, 실험 기록은 45개입니다.\n" +
    "카메라와 로봇은 app/hw/ 에만 두고 mock 을 같이 만들어서 테스트는 로봇 없이 돕니다. 오늘 말한 숫자는 모두 실험 기록에 출처가 있습니다."
  );
}

// ============================================================ 14. 한계와 다음
{
  const s = add("content", 4, "아직 없는 숫자와, 숫자를 읽는 조건");
  const c = cols(2, 0.45);
  const blocks = [
    ["아직 없는 숫자 — 다음에 잰다", "red", [
      "12/17 실물 시험 기록: 판독기 주도 조립 · 못 집었을 때 접기 · Pico 재시작 뒤 접기",
      "집기 성공률 전체 집계 (로그에는 있고 아직 뽑지 않음)",
      "말이 끝나고 팔이 움직이기 시작할 때까지 걸린 시간",
      "사람 혼자 조립 vs 로봇 도움 조립 시간 비교",
      "10분 넘게 켜 둔 안정성 (12/14 메모리 최대 96%)",
    ]],
    ["숫자를 읽을 때 조건", "blue", [
      "mAP50 0.978 은 학습과 같은 촬영 회차 — 새 환경에선 낮을 수 있다",
      "음성 9.6% 는 조용한 방 · 1명. 마이크 실시간은 14.2%",
      "Phi 6 → 78 은 모델 단독 점수. 앱은 아직 원래 Phi",
      "정밀도 숫자는 한 자세 · 오프라인 평가. 조립 정밀도가 아니다",
      "조립은 “저녁 3판 연속” 만. 판마다 설정이 달라 묶지 않는다",
    ]],
  ];
  blocks.forEach(([head, color, items], i) => {
    const { x, w } = c[i];
    card(s, `한계 ${i + 1} 칸`, x, TOP, w, 5.0);
    s.circle(`한계 ${i + 1} 표시`, x + 0.35, TOP + 0.33, 0.32, "", { fill: color });
    s.text(`한계 ${i + 1} 제목`, x + 0.85, TOP + 0.25, w - 1.2, 0.5, head, { size: 18, bold: true });
    s.bullets(`한계 ${i + 1} 목록`, x + 0.35, TOP + 0.95, w - 0.7, 3.9, items, { size: 15, color: "text2" });
  });
  s.note(
    "잘 된 숫자만큼 아직 없는 숫자도 말씀드립니다.\n" +
    "12/17 에 시험한 판독기 주도 조립, 못 집었을 때 접기, Pico 재시작 뒤 접기는 기록을 남기지 못해 숫자가 없습니다. 오늘 시연이 첫 공개 확인입니다.\n" +
    "집기 성공률은 로그에 있지만 아직 집계하지 않았고, 반응 시간 · 사람 혼자와의 비교 · 오래 켜 둔 안정성도 다음에 잴 것입니다. 12/14 에는 메모리가 최대 96% 까지 찼습니다.\n" +
    "오른쪽은 앞에서 말한 숫자의 조건입니다. 심사위원이 숫자를 물으시면 이 조건을 같이 답합니다."
  );
}

// ============================================================ 15. 시연에서 볼 것
{
  const s = add("dark", 5, "이어지는 시연에서 볼 것");
  const c = cols(3, 0.3);
  const items = [
    ["green", "말 한 번으로 시작", "“써스데이, 조립 시작” → “응”. 그다음은 말 없이 진행"],
    ["blue", "화면의 점선", "판독기가 고른 다음 조각과 놓을 자리"],
    ["orange", "집고 기다린다", "그 쪽 팔이 집어 들고 기다리는 자리에서 “B 들고 있어요”"],
    ["orange", "손 위에 건넨다", "건넴 띠에 손을 펴고 0.5초 멈추면 손바닥 위. 3초 안에 안 오면 H1 · H2"],
    ["blue", "못 집어도 이어 간다", "다시 보고 집기. 두 번 못 집으면 다른 조각부터"],
    ["red", "비상 정지", "빨간 버튼 → 두 팔이 그 자리에 섬 → 초록 버튼 → 앱이 다시 켜지고 팔을 접음"],
  ];
  items.forEach(([color, head, body], i) => {
    const { x, w } = c[i % 3];
    const y = TOP + Math.floor(i / 3) * 2.6;
    s.box(`볼 것 ${i + 1} 칸`, x, y, w, 2.3, { fill: "bg1", transparency: 90, radius: 0.12 });
    s.circle(`볼 것 ${i + 1} 번호`, x + 0.3, y + 0.3, 0.55, String(i + 1), { fill: color });
    s.text(`볼 것 ${i + 1} 제목`, x + 1.05, y + 0.3, w - 1.3, 0.55, head, { size: 18, bold: true, color: "bg1", valign: "middle" });
    s.text(`볼 것 ${i + 1} 설명`, x + 0.3, y + 1.05, w - 0.6, 1.15, body, { size: 14, color: "bg2" });
  });
  s.note(
    "이제 같은 노트북으로 시연합니다. 이 여섯 가지를 봐 주세요.\n" +
    "1) 말 한 번으로 시작합니다. 2) 화면의 점선이 판독기가 고른 다음 조각과 자리입니다. 3) 그 쪽 팔이 집어 들고 기다리며 어느 손을 펴라고 말합니다.\n" +
    "4) 건넴 띠에 손을 펴면 손바닥 위에 놓습니다. 손을 안 내밀면 3초 뒤 전달 칸에 놓습니다. 5) 못 집어도 멈추지 않고 이어 갑니다.\n" +
    "6) 원하시면 빨간 버튼으로 비상 정지를 직접 눌러 보실 수 있습니다. 초록 버튼을 누르면 앱이 다시 켜지고 팔을 접습니다."
  );
}

// ================================================================ pptx 만들기
function colorOpt(c) {
  return sc(c);
}

function buildPptx() {
  const pres = new pptxgen();
  pres.layout = "LAYOUT_WIDE";
  pres.title = "Thursday — 작업실 AI 조수 로봇팔 (12/18 발표)";
  pres.author = "Thursday 1팀";
  pres.theme = { headFontFace: FONT, bodyFontFace: FONT };

  const footer = (color) => [
    { text: { text: "Thursday · 1팀 · 12/18", options: { x: X0, y: 7.02, w: 4, h: 0.3, fontSize: 10, color, margin: 0 } } },
  ];
  pres.defineSlideMaster({
    title: "CONTENT",
    background: { color: sc("bg1") },
    objects: [
      ...footer(sc("text2")),
      { placeholder: { options: { name: "title", type: "title", x: X0, y: 0.78, w: CW, h: 0.8, fontSize: 30, bold: true, color: sc("text1"), valign: "middle", margin: 0, fontFace: FONT }, text: "" } },
    ],
    slideNumber: { x: 12.23, y: 7.02, w: 0.5, h: 0.3, fontSize: 10, color: sc("text2"), align: "right", margin: 0 },
  });
  pres.defineSlideMaster({
    title: "DARK",
    background: { color: sc("text1") },
    objects: [
      ...footer(sc("bg2")),
      { placeholder: { options: { name: "title", type: "title", x: X0, y: 0.78, w: CW, h: 0.8, fontSize: 30, bold: true, color: sc("bg1"), valign: "middle", margin: 0, fontFace: FONT }, text: "" } },
    ],
    slideNumber: { x: 12.23, y: 7.02, w: 0.5, h: 0.3, fontSize: 10, color: sc("bg2"), align: "right", margin: 0 },
  });
  pres.defineSlideMaster({
    title: "COVER",
    background: { color: sc("text1") },
    objects: [
      { placeholder: { options: { name: "title", type: "title", x: 0.8, y: 1.7, w: 7.6, h: 1.2, fontSize: 60, bold: true, color: sc("bg1"), valign: "middle", margin: 0, fontFace: FONT }, text: "" } },
    ],
  });

  let lastSection = -1;
  slides.forEach((s, idx) => {
    s.n = idx + 1;
    const sec = SECTIONS[s.section];
    if (s.section !== lastSection) {
      pres.addSection({ title: sec.title });
      lastSection = s.section;
    }
    const master = idx === 0 ? "COVER" : s.layout === "dark" ? "DARK" : "CONTENT";
    const sl = pres.addSlide({ masterName: master, sectionTitle: sec.title });
    sl.addText(s.title, { placeholder: "title", lang: "ko-KR" });
    if (idx > 0) sectionChrome(sl, s);
    for (const e of s.els) addEl(pres, sl, e);
    if (s.notes) sl.addNotes(s.notes);
  });
  return pres;
}

// 섹션 표시: 제목 위 알약 + 오른쪽 위 진행 점 6개
function sectionChrome(sl, s) {
  const sec = SECTIONS[s.section];
  const label = `${s.section + 1}  ${sec.title}`;
  const pw = pillWidth(label);
  const dark = s.layout === "dark";
  sl.addShape("roundRect", {
    x: X0, y: 0.38, w: pw, h: 0.34, rectRadius: 0.17, objectName: "섹션 알약",
    fill: { color: sc(sec.color), transparency: dark ? 0 : 88 }, line: { type: "none" },
  });
  sl.addText(label, {
    x: X0, y: 0.38, w: pw, h: 0.34, fontSize: 12, bold: true, align: "center", valign: "middle",
    color: dark ? sc("bg1") : sc(sec.color), margin: 0, isTextBox: true, objectName: "섹션 이름", lang: "ko-KR",
  });
  SECTIONS.forEach((sx, i) => {
    sl.addShape("ellipse", {
      x: 11.33 + i * 0.24, y: 0.48, w: 0.14, h: 0.14, objectName: `진행 점 ${i + 1}`,
      fill: { color: i === s.section ? sc(sx.color) : sc(dark ? "bg2" : "bg2"), transparency: i === s.section ? 0 : dark ? 70 : 0 },
      line: { type: "none" },
    });
  });
}
function pillWidth(label) {
  let w = 0;
  for (const ch of label) w += /[가-힣]/.test(ch) ? 0.165 : 0.09;
  return Math.round((w + 0.45) * 100) / 100;
}

function textOpts(e) {
  const o = e.o;
  return {
    x: e.x, y: e.y, w: e.w, h: e.h, fontSize: o.size || 15, bold: !!o.bold,
    color: colorOpt(o.color || "text1"), align: o.align || "left", valign: o.valign || "top",
    margin: 0, isTextBox: true, objectName: e.name, fit: "none", lang: "ko-KR",
  };
}
function addEl(pres, sl, e) {
  const o = e.o;
  if (e.k === "text") {
    const runs = e.runs.map((r) => {
      const ro = { ...(r.options || {}) };
      if (ro.color) ro.color = colorOpt(ro.color);
      if (ro.size) { ro.fontSize = ro.size; delete ro.size; }
      return { text: r.text, options: ro };
    });
    sl.addText(runs, textOpts(e));
  } else if (e.k === "bullets") {
    const runs = e.items.map((t, i) => ({
      text: t, options: { bullet: { indent: 16 }, breakLine: i < e.items.length - 1, paraSpaceAfter: 8 },
    }));
    sl.addText(runs, textOpts(e));
  } else if (e.k === "box") {
    sl.addShape(o.radius ? "roundRect" : "rect", {
      x: e.x, y: e.y, w: e.w, h: e.h, objectName: e.name,
      ...(o.radius ? { rectRadius: o.radius } : {}),
      fill: { color: colorOpt(o.fill), transparency: o.transparency || 0 }, line: { type: "none" },
    });
  } else if (e.k === "circle") {
    sl.addShape("ellipse", {
      x: e.x, y: e.y, w: e.w, h: e.h, objectName: e.name,
      fill: { color: colorOpt(o.fill) }, line: { type: "none" },
    });
    if (e.label) {
      sl.addText(e.label, {
        x: e.x, y: e.y, w: e.w, h: e.h, fontSize: Math.round(e.w * 34), bold: true, color: sc("bg1"),
        align: "center", valign: "middle", margin: 0, isTextBox: true, objectName: `${e.name} 글`,
      });
    }
  } else if (e.k === "arrow") {
    sl.addShape("rightArrow", {
      x: e.x, y: e.y, w: e.w, h: e.h, objectName: e.name,
      fill: { color: colorOpt(o.fill) }, line: { type: "none" },
    });
  } else if (e.k === "image") {
    // 원본 전체 크기로 놓고 위 제목 띠만 잘라 낸다 (PowerPoint 에서 자르기를 풀 수 있게)
    const fullH = e.w / (IMG_W / IMG_H);
    const cropIn = (fullH * CROP_TOP) / IMG_H;
    sl.addImage({
      // w · h 는 원본 전체 크기, sizing 은 보일 부분 (pptxgenjs 가 srcRect 를 원본 기준으로 계산)
      path: path.join(IMG, e.file), x: e.x, y: e.y, w: e.w, h: fullH, altText: e.alt, objectName: e.name,
      sizing: { type: "crop", x: 0, y: cropIn, w: e.w, h: e.h },
    });
  }
}

// ================================================================ HTML 미리보기
const PX = 96;
function rgba(c, transparency = 0) {
  const h = hex(c);
  const r = parseInt(h.slice(0, 2), 16), g = parseInt(h.slice(2, 4), 16), b = parseInt(h.slice(4, 6), 16);
  return `rgba(${r},${g},${b},${(100 - transparency) / 100})`;
}
const esc = (t) => t.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
function pos(e) {
  return `left:${e.x}in;top:${e.y}in;width:${e.w}in;height:${e.h}in;`;
}
function textBox(e, inner, o) {
  const jc = { top: "flex-start", middle: "center", bottom: "flex-end" }[o.valign || "top"];
  return `<div class="t" data-name="${esc(e.name)}" style="${pos(e)}justify-content:${jc};font-size:${o.size || 15}pt;` +
    `font-weight:${o.bold ? 700 : 400};color:${rgba(o.color || "text1")};text-align:${o.align || "left"}"><div>${inner}</div></div>`;
}
function htmlEl(e) {
  const o = e.o || {};
  if (e.k === "text") {
    let inner = "";
    for (const r of e.runs) {
      const ro = r.options || {};
      const st = [
        ro.size ? `font-size:${ro.size}pt` : "", ro.bold ? "font-weight:700" : ro.bold === false ? "font-weight:400" : "",
        ro.color ? `color:${rgba(ro.color)}` : "",
      ].filter(Boolean).join(";");
      inner += `<span style="${st}">${esc(r.text).replace(/\n/g, "<br>")}</span>` + (ro.breakLine ? "<br>" : "");
    }
    return textBox(e, inner, o);
  }
  if (e.k === "bullets") {
    const inner = e.items.map((t) => `<p class="b">${esc(t)}</p>`).join("");
    return textBox(e, inner, o);
  }
  if (e.k === "box") {
    return `<div class="s" style="${pos(e)}background:${rgba(o.fill, o.transparency || 0)};border-radius:${o.radius || 0}in"></div>`;
  }
  if (e.k === "circle") {
    return `<div class="s c" style="${pos(e)}background:${rgba(o.fill)};font-size:${Math.round(e.w * 34)}pt">${e.label ? esc(e.label) : ""}</div>`;
  }
  if (e.k === "arrow") {
    return `<div class="s" style="${pos(e)}background:${rgba(o.fill)};clip-path:polygon(0 25%,50% 25%,50% 0,100% 50%,50% 100%,50% 75%,0 75%)"></div>`;
  }
  if (e.k === "image") {
    const fullH = e.w / (IMG_W / IMG_H);
    const cropIn = (fullH * CROP_TOP) / IMG_H;
    return `<div class="s" style="${pos(e)}overflow:hidden"><img src="${path.join(IMG, e.file).replace(/\\/g, "/")}" ` +
      `style="position:absolute;left:0;top:-${cropIn}in;width:${e.w}in;height:${fullH}in"></div>`;
  }
  return "";
}
function htmlSlide(s, idx) {
  const dark = s.layout === "dark" || idx === 0;
  const parts = [];
  if (idx === 0) {
    parts.push(textBox({ name: "title", x: 0.8, y: 1.7, w: 7.6, h: 1.2 }, esc(s.title), { size: 60, bold: true, color: "bg1", valign: "middle" }));
  } else {
    parts.push(textBox({ name: "title", x: X0, y: 0.78, w: CW, h: 0.8 }, esc(s.title), { size: 30, bold: true, color: dark ? "bg1" : "text1", valign: "middle" }));
    const sec = SECTIONS[s.section];
    const label = `${s.section + 1}  ${sec.title}`;
    const pw = pillWidth(label);
    parts.push(`<div class="s" style="${pos({ x: X0, y: 0.38, w: pw, h: 0.34 })}background:${rgba(sec.color, dark ? 0 : 88)};border-radius:0.17in"></div>`);
    parts.push(textBox({ name: "pill", x: X0, y: 0.38, w: pw, h: 0.34 }, esc(label).replace(/ {2}/g, "&nbsp; "), { size: 12, bold: true, color: dark ? "bg1" : sec.color, align: "center", valign: "middle" }));
    SECTIONS.forEach((sx, i) => {
      parts.push(`<div class="s" style="${pos({ x: 11.33 + i * 0.24, y: 0.48, w: 0.14, h: 0.14 })}border-radius:50%;background:${i === s.section ? rgba(sx.color) : rgba("bg2", dark ? 70 : 0)}"></div>`);
    });
    parts.push(textBox({ name: "footer", x: X0, y: 7.02, w: 4, h: 0.3 }, "Thursday · 1팀 · 12/18", { size: 10, color: dark ? "bg2" : "text2" }));
    parts.push(textBox({ name: "num", x: 12.23, y: 7.02, w: 0.5, h: 0.3 }, String(idx + 1), { size: 10, color: dark ? "bg2" : "text2", align: "right" }));
  }
  for (const e of s.els) parts.push(htmlEl(e));
  return `<!DOCTYPE html><html><head><meta charset="utf-8"><style>
html,body{margin:0;padding:0}
.slide{position:relative;width:${W}in;height:${H}in;overflow:hidden;background:${dark ? rgba("text1") : "#fff"};font-family:'${FONT}'}
.t{position:absolute;display:flex;flex-direction:column;box-sizing:border-box;overflow:visible;outline:1px dashed rgba(255,0,180,.0)}
.t>div{word-break:keep-all;overflow-wrap:anywhere}
.s{position:absolute}
.c{border-radius:50%;display:flex;align-items:center;justify-content:center;color:#fff;font-weight:700}
.b{margin:0 0 8pt 0;padding-left:16pt;text-indent:-16pt}
.b::before{content:"•";display:inline-block;width:16pt;text-indent:0}
</style></head><body><div class="slide">${parts.join("\n")}</div></body></html>`;
}

(async () => {
  const pres = buildPptx();
  await pres.writeFile({ fileName: OUT });
  if (APPLY_THEME) {
    const { applyTheme } = require(path.resolve(APPLY_THEME));
    await applyTheme(OUT, THEME);
  }
  console.log("pptx:", OUT, slides.length, "장");
  if (PREVIEW) {
    fs.mkdirSync(PREVIEW, { recursive: true });
    slides.forEach((s, i) => {
      fs.writeFileSync(path.join(PREVIEW, `s${String(i + 1).padStart(2, "0")}.html`), htmlSlide(s, i), "utf8");
    });
    console.log("preview:", PREVIEW);
  }
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
