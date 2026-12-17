// 12/18 발표 덱(.pptx, 대시보드형 9장)과 화면 검사용 HTML 미리보기를 같은 좌표로 만든다.
// 숫자는 docs/presentation/numbers.md 의 "쓸 숫자" 표만 쓰고, 조건을 같이 적는다.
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

const W = 13.333, H = 7.5;
const FONT = "Malgun Gothic";

const THEME = {
  name: "Thursday 1218",
  headFontFace: FONT,
  bodyFontFace: FONT,
  colors: {
    dk1: "1E2A4A", lt1: "FFFFFF", dk2: "556074", lt2: "ECF0F6",
    accent1: "2E5AAC", accent2: "C9372C", accent3: "B8621A",
    accent4: "2E7D4F", accent5: "6B4FA8", accent6: "8A94A6",
    hlink: "2E5AAC", folHlink: "6B4FA8",
  },
};

// 색 이름 → pptx scheme 이름 · hex
const SCHEME = {
  text1: ["tx1", THEME.colors.dk1], text2: ["tx2", THEME.colors.dk2],
  bg1: ["bg1", THEME.colors.lt1], bg2: ["bg2", THEME.colors.lt2],
  blue: ["accent1", THEME.colors.accent1], red: ["accent2", THEME.colors.accent2],
  orange: ["accent3", THEME.colors.accent3], green: ["accent4", THEME.colors.accent4],
  purple: ["accent5", THEME.colors.accent5], gray: ["accent6", THEME.colors.accent6],
};
const sc = (c) => SCHEME[c][0];
const hex = (c) => SCHEME[c][1];
const GRID = "DDE3EC"; // 차트 눈금선 (hex 만 받는 옵션)

// 차트 색: 주 계열 파랑, 비교 대상(전 · 노트북 · 95%)은 회색 (dataviz 검사 통과, 회색은 맥락 색)
const MAIN = "blue", CONTEXT = "gray";

// ---------------------------------------------------------------- 섹션
const SECTIONS = [
  { title: "시연 구성", color: "gray" },
  { title: "주요 성과", color: "blue" },
  { title: "조립", color: "orange" },
  { title: "안전", color: "red" },
  { title: "인식 · Edge AI", color: "green" },
  { title: "정밀도", color: "purple" },
  { title: "음성 · 언어", color: "orange" },
  { title: "검증 기록", color: "blue" },
];

// ---------------------------------------------------------------- 슬라이드 모델
// 각 슬라이드는 요소 목록이다. 같은 목록으로 pptx 와 HTML 미리보기를 만든다.
class S {
  constructor(layout, section, title) {
    Object.assign(this, { layout, section, title, els: [], notes: "" });
  }
  text(name, x, y, w, h, runs, o = {}) {
    if (typeof runs === "string") runs = [{ text: runs }];
    this.els.push({ k: "text", name, x, y, w, h, runs, o });
  }
  bullets(name, x, y, w, h, items, o = {}) {
    this.els.push({ k: "bullets", name, x, y, w, h, items, o });
  }
  box(name, x, y, w, h, o = {}) {
    this.els.push({ k: "box", name, x, y, w, h, o });
  }
  circle(name, x, y, d, o = {}) {
    this.els.push({ k: "circle", name, x, y, w: d, h: d, o });
  }
  chart(name, x, y, w, h, c) {
    this.els.push({ k: "chart", name, x, y, w, h, c });
  }
  table(name, x, y, w, rows, o = {}) {
    this.els.push({ k: "table", name, x, y, w, h: rows.length * (o.rowH || 0.45), rows, o });
  }
  note(t) {
    this.notes = t;
  }
}

const slides = [];
const add = (layout, section, title) => {
  const s = new S(layout, section, title);
  slides.push(s);
  return s;
};

// 자주 쓰는 조각 ------------------------------------------------------------
const X0 = 0.6, CW = W - 2 * X0; // 본문 왼쪽 · 너비
const TOP = 1.55, BOTTOM = 6.85; // 본문 위 · 아래
const R = (...a) => a; // 가독성용

function panel(s, name, x, y, w, h, title, cond, condH = 0.36) {
  s.box(`${name} 칸`, x, y, w, h, { fill: "bg1", radius: 0.1 });
  if (title) s.text(`${name} 제목`, x + 0.25, y + 0.18, w - 0.5, 0.36, title, { size: 14, bold: true });
  if (cond) s.text(`${name} 조건`, x + 0.25, y + h - 0.14 - condH, w - 0.5, condH, cond, { size: 11, color: "text2", valign: "bottom" });
  const top = title ? 0.62 : 0.2;
  return { x: x + 0.15, y: y + top, w: w - 0.3, h: h - top - (cond ? condH + 0.19 : 0.2) };
}

// 숫자 칸: 색 점 + 이름 / 큰 값 / 조건
function tile(s, name, x, y, w, h, color, label, value, sub, valueSize = 36) {
  s.box(`${name} 칸`, x, y, w, h, { fill: "bg1", radius: 0.1 });
  s.circle(`${name} 점`, x + 0.25, y + 0.29, 0.15, { fill: color });
  s.text(`${name} 이름`, x + 0.5, y + 0.18, w - 0.7, 0.36, label, { size: 14, bold: true, color: "text2" });
  const vh = valueSize * 0.0215;
  s.text(`${name} 값`, x + 0.25, y + 0.58, w - 0.45, vh, value, { size: valueSize, bold: true, valign: "middle" });
  if (sub) s.text(`${name} 조건`, x + 0.25, y + 0.58 + vh + 0.08, w - 0.45, h - 0.66 - vh - 0.12, sub, { size: 11, color: "text2" });
}

function cols(n, gap, x = X0, w = CW) {
  const cw = (w - gap * (n - 1)) / n;
  return Array.from({ length: n }, (_, i) => ({ x: x + i * (cw + gap), w: cw }));
}

// ============================================================ 1. 표지
{
  const s = add("cover", 0, "Thursday");
  s.text("행사", 0.8, 1.35, 8, 0.4, "최종 프로젝트 · 1팀 · 2026-12-18", { size: 14, color: "bg2" });
  s.text("부제", 0.8, 3.0, 9, 0.7, "작업실 AI 조수 로봇팔: 기술 성과", { size: 30, bold: true, color: "bg1" });
  s.text("안내", 0.8, 3.95, 9, 0.5, "실물 시험 및 모델 검증 결과", { size: 18, color: "bg2" });
  s.text("팀원", 0.8, 6.1, 8, 0.45, "신재석 · 구경윤 · 박휘성 · 김효신", { size: 16, color: "bg1" });
  s.note(
    "[20초] Thursday 1팀입니다. 기능과 사용 장면은 옆 포스터에 있어서, 오늘은 실물 시험과 모델 검증 결과를 중심으로 말씀드리겠습니다. 설명 뒤 같은 노트북으로 바로 시연합니다."
  );
}

// ============================================================ 2. 현재 시연 구성
{
  const s = add("content", 0, "현재 시연 구성 및 변경 사항");
  s.text("머리 포스터", 2.6, TOP, 3.9, 0.4, "포스터 (12/10)", { size: 14, bold: true, color: "text2" });
  s.text("머리 지금", 7.25, TOP, 5.48, 0.4, "현재 시연 (12/18)", { size: 14, bold: true, color: "blue" });
  const rows = [
    ["조립 안내", "3D 안내", [["판독기 기반", true], [" 다음 조각 및 배치 위치 표시", false]]],
    ["정지", "손 감지 기반 자동 정지 (기존 계획)", [["손 감지 자동 정지 비활성화 (12/16). ", false], ["Pico 비상 버튼, 화면 정지, 음성 명령", true]]],
    ["물체 인식", "NPU 기반 물체 인식", [["기본값 CPU", true], [" / 12/14 실물 시험: 조각 분할 NPU 설정", false]]],
    ["정리 배치", "사용 기록 기반 배치 최적화", [["가까운 빈 슬롯", true], ["에 배치", false]]],
  ];
  rows.forEach(([label, poster, now], i) => {
    const y = 2.05 + i * 1.2;
    s.text(`행 ${i + 1} 이름`, X0, y, 1.85, 1.0, label, { size: 17, bold: true, valign: "middle" });
    s.box(`행 ${i + 1} 포스터 칸`, 2.6, y, 3.9, 1.0, { fill: "bg1", radius: 0.1 });
    s.text(`행 ${i + 1} 포스터 글`, 2.85, y, 3.45, 1.0, poster, { size: 15, color: "text2", valign: "middle" });
    s.box(`행 ${i + 1} 화살표`, 6.67, y + 0.33, 0.42, 0.34, { fill: "gray", shape: "rightArrow" });
    s.box(`행 ${i + 1} 지금 칸`, 7.25, y, 5.48, 1.0, { fill: "bg1", radius: 0.1 });
    s.text(`행 ${i + 1} 지금 글`, 7.5, y, 5.05, 1.0,
      now.map(([t, b]) => ({ text: t, options: { bold: b, color: b ? "text1" : "text2" } })),
      { size: 15, valign: "middle" });
  });
  s.note(
    "[50초] 옆 포스터는 12/10 판이고, 오늘 숫자와 시연은 12/18 현재 동작 기준입니다. 달라진 곳은 네 군데입니다.\n" +
    "조립 안내는 3D 안내 대신 판독기가 다음 조각과 놓을 위치를 화면에 표시합니다.\n" +
    "정지: 손 감지 자동 정지는 12/16 에 껐습니다. 자동 정지가 자주 걸려 조립이 끝까지 가지 못했기 때문입니다. 지금 정지 수단은 Pico 비상 버튼, 화면 정지 버튼, 음성 명령 “멈춰” 입니다. 손이 들어오면 멈춘다고 말하지 않습니다.\n" +
    "물체 인식 기본값은 CPU 이고, 12/14 실물 시험에서만 조각 분할을 NPU 로 설정했습니다.\n" +
    "정리 배치는 사용 기록 기반 최적화 대신 가까운 빈 슬롯에 놓습니다."
  );
}

// ============================================================ 3. 주요 기술 성과
{
  const s = add("content", 1, "주요 기술 성과");
  const c = cols(3, 0.3);
  const th = (BOTTOM - TOP - 0.3) / 2;
  const kpis = [
    ["orange", "조립", "7조각", "12/16 실물 시험 3회 연속 전달 완료 · 4분 9초 ~ 6분 51초"],
    ["red", "비상 정지 (Pico)", [["3.16", 40], [" ms", 22]], "12/09 양팔 동작 중 정지 명령 전달 최대 시간 · 노트북 경유 최대 20.34 ms"],
    ["blue", "가드레일", "60 / 60", "위험 명령 차단 · 모의 로봇팔 앱 시험, 전체 254문장"],
    ["green", "조각 분할 지연시간", [["31.8", 40], [" ms", 22]], "12/14 실물 시험 중앙값, NPU 설정 · 저장소 기본값 CPU"],
    ["purple", "손끝 처짐 (팔 1)", [["15.2 → ", 24, "text2"], ["2.7", 40], [" mm", 22]], "서보 게인 조정 전후 · 12/15, 소마 L 조각 1개 · 동일 자세"],
    ["blue", "자동 테스트", "6,433", "12/17 CI 통과, #297 병합 전"],
  ];
  kpis.forEach(([color, label, value, sub], i) => {
    const { x, w } = c[i % 3];
    const y = TOP + Math.floor(i / 3) * (th + 0.3);
    const v = typeof value === "string" ? value
      : value.map(([t, size, col]) => ({ text: t, options: { size, color: col || "text1" } }));
    tile(s, `요약 ${i + 1}`, x, y, w, th, color, label, v, sub, 40);
  });
  s.note(
    "[40초] 대표 결과 여섯 가지입니다. 숫자를 다 읽지 않고 대표만 소개한 뒤 다음 장부터 시험별로 보여 드리겠습니다.\n" +
    "실물 시험에서 7조각을 3회 연속 끝까지 전달했고, Pico 비상 정지는 양팔 동작 중 정지 명령 전달이 최대 3.16 ms 였습니다.\n" +
    "가드레일과 테스트는 모의 로봇팔 · CI 결과라 실물 시험과 구분해서 말씀드립니다."
  );
}

// ============================================================ 4. 조립
{
  const s = add("content", 2, "7조각 전달 완료: 연속 실물 시험");
  const lw = 7.7, rx = X0 + lw + 0.3, rw = W - X0 - rx;
  const a = panel(s, "조립 시간", X0, TOP, lw, 4.0, "7조각 전체 전달 소요 시간 (분)");
  s.chart("조립 시간 차트", a.x, a.y, a.w, a.h, {
    dir: "bar", labels: ["시험 1차 · 5분 35초", "시험 2차 · 4분 9초", "시험 3차 · 6분 51초"],
    series: [{ name: "분", values: [335 / 60, 249 / 60, 411 / 60] }], colors: [MAIN],
    max: 7, major: 1, valAxis: true, showValue: false,
  });
  tile(s, "조각 평균", rx, TOP, rw, 1.85, "orange", "조각당 평균 소요 시간", "약 36~59초", "전체 전달 시간 ÷ 7조각 (계산)", 32);
  const t = panel(s, "칸 배치", rx, TOP + 2.1, rw, 1.9, "슬롯 배치 비교 (각 1회)");
  s.table("칸 배치 표", t.x + 0.1, t.y + 0.05, t.w - 0.2, [
    R("", "1안", "2안"),
    R("소요 시간", "5분 35초", "6분 51초"),
    R("집기 실패", "2번", "3번"),
  ], { rowH: 0.36, colW: [1.15, (t.w - 1.35) / 2, (t.w - 1.35) / 2] });
  const b = panel(s, "조립 조건", X0, TOP + 4.25, CW, BOTTOM - TOP - 4.25);
  s.text("조립 조건 글", b.x + 0.1, b.y, b.w - 0.2, b.h, [
    { text: "조건  ", options: { bold: true, color: "text1" } },
    { text: "12/16 실물 시험 3회 연속 · 손 감지 정지 OFF (keep_going) · 첫 집기 손목 카메라 미사용 · 차수별 설정 상이" },
  ], { size: 13, color: "text2", valign: "middle" });
  s.note(
    "[1분 30초] 측정 목적은 사람 손 위에 7조각을 끝까지 전달할 수 있는지였습니다.\n" +
    "12/16 손 감지 자동 정지를 끄고(keep_going) 첫 집기에서 손목 카메라를 쓰지 않도록 바꾼 뒤, 실물 시험 3회 연속으로 7조각을 모두 전달했습니다. 소요 시간은 5분 35초, 4분 9초, 6분 51초이고, 조각당 약 36~59초입니다 (계산).\n" +
    "슬롯 배치는 계산으로 고른 두 안을 1회씩 돌렸습니다. 1안은 5분 35초 · 집기 실패 2번, 2안은 6분 51초 · 집기 실패 3번이었고, 실패한 조각은 순서를 미룬 뒤 다시 집어 전달했습니다. 각 1회이고 차수별 설정이 달라 어느 안이 낫다고 결론 내리지 않습니다.\n" +
    "성공률로 묶어 말하지 않습니다. 12/17 실물 시험은 기록이 없어 넣지 않았습니다."
  );
}

// ============================================================ 5. 안전
{
  const s = add("content", 3, "비상 정지 및 명령 검증");
  const lw = 7.7, rx = X0 + lw + 0.3, rw = W - X0 - rx;
  const a = panel(s, "정지 시간", X0, TOP, lw, 3.75, "정지 명령 전달 최대 시간 (ms), 양팔 동작 중",
    "12/09 실험용 펌웨어 (#194) · 노트북 경유 중앙값 3.55~10.03 ms, 지연 상한 미확정 · 서보가 실제로 멈추는 물리적 정지 시간은 이 값에 포함되지 않음", 0.6);
  s.chart("정지 시간 차트", a.x, a.y, a.w, a.h, {
    dir: "bar", labels: ["Pico 직접 정지", "노트북 경유 정지"],
    series: [{ name: "최대 ms", values: [3.16, 20.34] }], colors: [MAIN, CONTEXT], perPoint: true,
    max: 25, major: 5, valAxis: false, showValue: true, fmt: '0.00" ms"',
  });
  const b = panel(s, "정지 수단", X0, TOP + 4.0, lw, BOTTOM - TOP - 4.0, "현재 시연의 정지 수단");
  s.bullets("정지 수단 목록", b.x + 0.1, b.y, b.w - 0.2, b.h, [
    "Pico 비상 버튼 · 화면 정지 · 음성 명령 / 해제는 초록 버튼으로 사람이 직접",
    "손 감지 기반 소프트웨어 정지는 비활성화 (12/16)",
  ], { size: 14, color: "text2" });
  const th = (BOTTOM - TOP - 0.5) / 3;
  [
    ["red", "양팔 비상 정지 시험", "120 / 120회", "모터 정지 1,440/1,440 (12개 × 120회)"],
    ["red", "정지 상태 쓰기 차단", "2,556건", "12/03 단일 팔 시험 · 쓰기 요청 전량 차단"],
    ["blue", "가드레일 (모의 로봇팔)", "60 / 60", "위험 명령 차단 · 앱 시험 전체 254문장"],
  ].forEach(([color, label, value, sub], i) => {
    tile(s, `안전 ${i + 1}`, rx, TOP + i * (th + 0.25), rw, th, color, label, value, sub, 30);
  });
  s.note(
    "[2분] 하드웨어 정지(빨강)와 소프트웨어 명령 검증(파랑)을 나눠 봤습니다.\n" +
    "Pico 2 W 가 노트북과 서보 사이 신호선에 있어서, 비상 정지 때 노트북을 거치지 않고 두 팔에 정지 명령을 보냅니다. 양팔 동작 중 정지 신호부터 정지 명령 전송 끝까지 Pico 직접은 최대 3.16 ms, 노트북 경유는 최대 20.34 ms 였습니다. 노트북 경유는 중앙값이 3.55~10.03 ms 이고 지연에 상한이 없습니다 (12/09, 실험용 펌웨어).\n" +
    "이 값은 정지 명령 전달 시간입니다. 서보가 실제로 멈추기까지의 물리적 정지 시간은 포함하지 않습니다.\n" +
    "120회 시행 모두 12개 모터 정지를 확인했습니다 (1,440/1,440). 12/03 단일 팔 시험에서는 정지 상태에서 노트북이 보낸 쓰기 2,556건을 모두 막았습니다. 단일 팔 값과 양팔 3.16 ms 를 섞어 말하지 않습니다.\n" +
    "가드레일은 모의 로봇팔 앱 시험 254문장 중 위험 명령 60개를 모두 차단했습니다. 실물 안전 시험이나 인증이 아닙니다.\n" +
    "현재 시연의 정지 수단은 Pico 비상 버튼, 화면 정지, 음성 명령이고, 해제는 사람이 초록 버튼으로만 합니다."
  );
}

// ============================================================ 6. 인식 · Edge AI
{
  const s = add("content", 4, "노트북 단일 환경의 온디바이스 AI");
  const c = cols(3, 0.3);
  const ch = 3.5;
  const a = panel(s, "조각 분할", c[0].x, TOP, c[0].w, ch, "조각 분할 지연시간 (ms)", "12/14 실물 시험 6회 · 196건 · NPU 설정");
  s.chart("조각 분할 차트", a.x, a.y, a.w, a.h, {
    dir: "col", labels: ["중앙값", "P95"], series: [{ name: "ms", values: [31.8, 44.9] }],
    colors: [MAIN, CONTEXT], perPoint: true, max: 50, major: 10, valAxis: false, showValue: true, fmt: "0.0",
  });
  const b = panel(s, "작업대 상태", c[1].x, TOP, c[1].w, ch, "작업대 상태 생성 시간 (초)", "분할 · 깊이 · 슬롯 판정 전체");
  s.chart("작업대 상태 차트", b.x, b.y, b.w, b.h, {
    dir: "col", labels: ["중앙값", "P95"], series: [{ name: "초", values: [1.12, 1.94] }],
    colors: [MAIN, CONTEXT], perPoint: true, max: 2.5, major: 0.5, valAxis: false, showValue: true, fmt: "0.00",
  });
  const th = (ch - 0.3) / 2;
  tile(s, "손바닥 분할", c[2].x, TOP, c[2].w, th, "green", "손바닥 분할 (CPU)", "38.1 ms", "중앙값 · 약 14회/초, 총 14,109건 측정", 30);
  tile(s, "mAP", c[2].x, TOP + th + 0.3, c[2].w, th, "green", "조각 분할 mask mAP50", "0.978", "검증 150장 (학습과 동일 촬영 회차)", 30);
  const t = panel(s, "칩 배치", X0, TOP + ch + 0.25, CW, BOTTOM - TOP - ch - 0.25, "장치 배치 — Intel Core Ultra 5 225H / OpenVINO");
  const cc = cols(3, 0.3, t.x + 0.1, t.w - 0.2);
  [
    ["iGPU", "Whisper · Phi"],
    ["CPU (기본값)", "조각 · 손바닥 분할, 판독기"],
    ["NPU (별도 시험)", "12/14 조각 분할 설정, 기본값 미사용"],
  ].forEach(([chip, what], i) => {
    s.text(`칩 ${i + 1}`, cc[i].x, t.y, cc[i].w, t.h, [
      { text: chip, options: { bold: true, color: "text1", size: 15, breakLine: true } },
      { text: what },
    ], { size: 13, color: "text2", valign: "middle" });
  });
  s.note(
    "[2분] 모든 모델은 인터넷 없이 노트북 한 대에서 OpenVINO 로 돌립니다. 기본 배치는 iGPU 에 Whisper 와 Phi, CPU 에 조각 · 손바닥 분할과 판독기입니다. NPU 는 기본값에서 쓰지 않고, 12/14 실물 시험에서만 조각 분할을 NPU 로 설정했습니다.\n" +
    "P95 는 95번째 백분위 지연시간, 즉 100번 중 느린 쪽 5번을 뺀 경계값입니다.\n" +
    "조각 분할 한 번은 중앙값 31.8 ms, P95 44.9 ms 입니다 (12/14 실물 시험 6회, 196건, NPU 설정). 반면 작업대 상태 하나를 만드는 데는 분할 · 깊이 · 슬롯 판정까지 중앙값 1.12초, P95 1.94초가 걸립니다. 모델 추론보다 전체 상태 생성이 훨씬 길다는 점이 다음 개선 대상입니다.\n" +
    "손바닥 분할은 CPU 에서 중앙값 38.1 ms, 약 14회/초입니다.\n" +
    "mAP50 0.978 은 학습과 같은 촬영 회차의 검증 150장 결과라 높게 나왔을 수 있습니다. 정확도 97.8% 라고 하지 않습니다."
  );
}

// ============================================================ 7. 정밀도
{
  const s = add("content", 5, "로봇팔 정밀도 개선 결과");
  const c = cols(3, 0.3);
  const cond2 = 0.6;
  const a = panel(s, "처짐", c[0].x, TOP, c[0].w, BOTTOM - TOP, "서보 게인 조정 — 손끝 처짐 (mm)", "12/15 · 소마 L 조각 1개 · 동일 자세", cond2);
  s.chart("처짐 차트", a.x, a.y, a.w, a.h, {
    dir: "col", labels: ["팔 1", "팔 2"],
    series: [{ name: "개선 전", values: [15.2, 12.2] }, { name: "개선 후", values: [2.7, 2.2] }],
    colors: [CONTEXT, MAIN], max: 20, major: 5, valAxis: true, showValue: true, fmt: "0.0", legend: true,
  });
  const b = panel(s, "정합", c[1].x, TOP, c[1].w, BOTTOM - TOP, "손목 카메라 정합 오차 (mm)", "저장 이미지 130장 오프라인 평가 · 실제 조립 오차가 아님", cond2);
  s.chart("정합 차트", b.x, b.y, b.w, b.h, {
    dir: "col", labels: ["최대", "평균"],
    series: [{ name: "개선 전", values: [27.24, 1.45] }, { name: "개선 후", values: [2.67, 0.7] }],
    colors: [CONTEXT, MAIN], max: 30, major: 5, valAxis: true, showValue: true, fmt: "0.0#", legend: true,
  });
  tile(s, "위치 보정", c[2].x, TOP, c[2].w, 2.45, "purple", "위치별 손끝 보정", "8 / 8 위치", "12/14 · 보정에 사용하지 않은 검증 위치 모두 3mm 이내 (손끝 위치 측정)", 32);
  const d = panel(s, "개선 항목", c[2].x, TOP + 2.7, c[2].w, BOTTOM - TOP - 2.7, "주요 개선 항목");
  s.bullets("개선 항목 목록", d.x + 0.1, d.y, d.w - 0.2, d.h, [
    "서보 게인 조정 (#284)",
    "손목 카메라 기준 이미지 정합 (#283)",
    "위치별 손끝 보정",
  ], { size: 14, color: "text2" });
  s.note(
    "[2분] 발견한 문제 순서대로 설명합니다. 세 시험은 대상과 환경이 달라 합쳐서 전체 조립 정밀도를 말하지 않습니다.\n" +
    "1) 팔이 조각을 들면 손끝이 처졌습니다. 서보 게인을 조정해 손끝 처짐이 팔 1 은 15.2 → 2.7 mm, 팔 2 는 12.2 → 2.2 mm 로 줄었습니다. 12/15, 소마 L 조각 1개 · 동일 자세에서 잰 값입니다 (#284).\n" +
    "2) 손목 카메라로 기준 이미지에 맞출 때 오차가 컸습니다. 정합 방법을 고쳐 최대 오차 27.24 → 2.67 mm, 평균 1.45 → 0.70 mm 가 됐습니다. 저장 이미지 130장 오프라인 평가라 실제 조립 오차가 아닙니다 (#283).\n" +
    "3) 위치마다 손끝 보정 값을 두었고, 보정에 쓰지 않은 검증 위치 8곳 모두 3 mm 이내였습니다 (12/14)."
  );
}

// ============================================================ 8. 음성 · 언어
{
  const s = add("content", 6, "음성 인식 및 명령 계획 성능");
  const c = cols(2, 0.3);
  const ch = 3.4;
  const a = panel(s, "CER", c[0].x, TOP, c[0].w, ch, "조건별 문자 오류율 (CER, %)", "Whisper large-v3-turbo INT8 · GPU · 조건마다 문장 세트가 다름");
  s.chart("CER 차트", a.x, a.y, a.w, a.h, {
    dir: "bar", labels: ["조용한 환경 (20문장)", "실시간 마이크", "개발 데이터셋"],
    series: [{ name: "%", values: [9.6, 14.2, 37.3] }], colors: [MAIN],
    max: 45, major: 10, valAxis: false, showValue: true, fmt: '0.0"%"',
  });
  const b = panel(s, "Phi", c[1].x, TOP, c[1].w, ch, "오인식 명령 111개 중 계획 일치 건수", "Phi-4-mini 모델 단독 평가 (#271)");
  s.chart("Phi 차트", b.x, b.y, b.w, b.h, {
    dir: "bar", labels: ["기존 Phi-4-mini", "LoRA 학습 후"],
    series: [{ name: "건", values: [6, 78] }], colors: [CONTEXT, MAIN], perPoint: true,
    max: 111, major: 20, valAxis: false, showValue: true, fmt: '0"개"',
  });
  const th = BOTTOM - TOP - ch - 0.25;
  tile(s, "인식 시간", c[0].x, TOP + ch + 0.25, c[0].w, th, "orange", "음성 인식 최대 소요 시간", "0.677초", "조용한 환경 · 1명 · 20문장", 30);
  tile(s, "앱 모델", c[1].x, TOP + ch + 0.25, c[1].w, th, "orange", "현재 시연 모델", "기존 Phi", "LoRA 모델은 단독 평가만, 앱 미적용", 30);
  s.note(
    "[1분 30초] 음성 인식과 명령 계획은 서로 다른 평가입니다.\n" +
    "음성 인식은 Whisper large-v3-turbo INT8 을 GPU 에서 돌립니다. 같은 모델이라도 조건에 따라 문자 오류율이 다릅니다: 조용한 환경 1명 · 새 녹음 20문장 9.6%, 실시간 마이크 14.2%, 개발 데이터셋 37.3%. 조용한 환경에서 가장 오래 걸린 인식은 0.677초였습니다.\n" +
    "명령 계획은 잘못 들린 명령 111개로 Phi-4-mini 에 LoRA 를 학습시켜, 계획 일치가 6 → 78건이 됐습니다. 모델 단독 평가이고, 현재 시연 앱에는 기존 Phi 가 들어 있습니다. 앱 성능이 좋아졌다고 말하지 않습니다."
  );
}

// ============================================================ 9. 개발 및 검증 기록
{
  const s = add("content", 7, "개발 및 검증 기록");
  const c = cols(4, 0.3);
  const th = 2.6;
  [
    ["blue", "자동 테스트 통과", "6,433", "12/17 CI, #297 병합 전"],
    ["blue", "실험 기록", "45개", "docs/records/experiments/"],
    ["blue", "PR", "207개", "12/17 기준, 175개 병합"],
    ["blue", "앱 코드", "약 5.2만 줄", "Python 100파일, app/ 기준 줄 수 (계산)"],
  ].forEach(([color, label, value, sub], i) => {
    tile(s, `규모 ${i + 1}`, c[i].x, TOP, c[i].w, th, color, label, value, sub, 32);
  });
  const c3 = cols(3, 0.3);
  const y2 = TOP + th + 0.3, h2 = BOTTOM - y2;
  [
    ["gray", "CI 추가 결과", "Skipped 6 / Xfail 2", "Xpass 1 (동일 CI 기준)"],
    ["gray", "개발 기간 및 인원", "11/26 ~ 12/17", "4명, 12/17 구현 마감"],
    ["gray", "측정 근거", "numbers.md", "docs/presentation/, 실험 조건 및 원본 기록"],
  ].forEach(([color, label, value, sub], i) => {
    tile(s, `세부 ${i + 1}`, c3[i].x, y2, c3[i].w, h2, color, label, value, sub, 24);
  });
  s.note(
    "[40초] 검증 근거입니다. 12/17 CI 에서 자동 테스트 6,433개가 통과했고 (#297 병합 전, Skipped 6 · Xfail 2 · Xpass 1 별도), 실험 기록 45개에 시험 조건과 원본 결과를 남겼습니다.\n" +
    "코드 규모는 참고로만 말씀드립니다: PR 207개 중 175개 병합, 앱 코드 약 5.2만 줄입니다.\n" +
    "오늘 숫자는 모두 numbers.md 에 출처와 조건이 있습니다. 이제 시연으로 넘어가겠습니다."
  );
}

// ================================================================ pptx 만들기
function buildPptx() {
  const pres = new pptxgen();
  pres.layout = "LAYOUT_WIDE";
  pres.title = "Thursday — 작업실 AI 조수 로봇팔: 기술 성과 (12/18)";
  pres.author = "Thursday 1팀";
  pres.theme = { headFontFace: FONT, bodyFontFace: FONT };

  pres.defineSlideMaster({
    title: "CONTENT",
    background: { color: sc("bg2") },
    objects: [
      { text: { text: "Thursday · 1팀 · 12/18", options: { x: X0, y: 7.02, w: 4, h: 0.3, fontSize: 10, color: sc("text2"), margin: 0 } } },
      { placeholder: { options: { name: "title", type: "title", x: X0, y: 0.68, w: CW, h: 0.7, fontSize: 28, bold: true, color: sc("text1"), valign: "middle", margin: 0, fontFace: FONT }, text: "" } },
    ],
    slideNumber: { x: 12.23, y: 7.02, w: 0.5, h: 0.3, fontSize: 10, color: sc("text2"), align: "right", margin: 0 },
  });
  pres.defineSlideMaster({
    title: "COVER",
    background: { color: sc("text1") },
    objects: [
      { placeholder: { options: { name: "title", type: "title", x: 0.8, y: 1.8, w: 8, h: 1.2, fontSize: 60, bold: true, color: sc("bg1"), valign: "middle", margin: 0, fontFace: FONT }, text: "" } },
    ],
  });

  let lastSection = -1;
  slides.forEach((s, idx) => {
    const sec = SECTIONS[s.section];
    if (s.section !== lastSection) {
      pres.addSection({ title: sec.title });
      lastSection = s.section;
    }
    const sl = pres.addSlide({ masterName: s.layout === "cover" ? "COVER" : "CONTENT", sectionTitle: sec.title });
    sl.addText(s.title, { placeholder: "title", lang: "ko-KR" });
    if (s.layout !== "cover") sectionChrome(sl, s);
    for (const e of s.els) addEl(pres, sl, e);
    if (s.notes) sl.addNotes(s.notes);
  });
  return pres;
}

// 섹션 표시: 제목 위 알약 + 오른쪽 위 진행 점
const DOT0 = W - X0 - (SECTIONS.length - 1) * 0.24 - 0.14;
function sectionChrome(sl, s) {
  const sec = SECTIONS[s.section];
  const pw = pillWidth(sec.title);
  sl.addShape("roundRect", {
    x: X0, y: 0.3, w: pw, h: 0.32, rectRadius: 0.16, objectName: "섹션 알약",
    fill: { color: sc(sec.color), transparency: 85 }, line: { type: "none" },
  });
  sl.addText(sec.title, {
    x: X0, y: 0.3, w: pw, h: 0.32, fontSize: 12, bold: true, align: "center", valign: "middle",
    color: sc(sec.color), margin: 0, isTextBox: true, objectName: "섹션 이름", lang: "ko-KR",
  });
  SECTIONS.forEach((sx, i) => {
    sl.addShape("ellipse", {
      x: DOT0 + i * 0.24, y: 0.39, w: 0.14, h: 0.14, objectName: `진행 점 ${i + 1}`,
      fill: { color: i === s.section ? sc(sx.color) : sc("bg1") }, line: { type: "none" },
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
    color: sc(o.color || "text1"), align: o.align || "left", valign: o.valign || "top",
    margin: 0, isTextBox: true, objectName: e.name, fit: "none", lang: "ko-KR",
  };
}
function addEl(pres, sl, e) {
  const o = e.o || {};
  if (e.k === "text") {
    const runs = e.runs.map((r) => {
      const ro = { ...(r.options || {}) };
      if (ro.color) ro.color = sc(ro.color);
      if (ro.size) { ro.fontSize = ro.size; delete ro.size; }
      return { text: r.text, options: ro };
    });
    sl.addText(runs, textOpts(e));
  } else if (e.k === "bullets") {
    sl.addText(e.items.map((t, i) => ({
      text: t, options: { bullet: { indent: 16 }, breakLine: i < e.items.length - 1, paraSpaceAfter: 8 },
    })), textOpts(e));
  } else if (e.k === "box") {
    const shape = o.shape || (o.radius ? "roundRect" : "rect");
    sl.addShape(shape, {
      x: e.x, y: e.y, w: e.w, h: e.h, objectName: e.name,
      ...(shape === "roundRect" ? { rectRadius: o.radius } : {}),
      fill: { color: sc(o.fill), transparency: o.transparency || 0 }, line: { type: "none" },
    });
  } else if (e.k === "circle") {
    sl.addShape("ellipse", {
      x: e.x, y: e.y, w: e.w, h: e.h, objectName: e.name, fill: { color: sc(o.fill) }, line: { type: "none" },
    });
  } else if (e.k === "chart") {
    const c = e.c;
    const horizontal = c.dir === "bar";
    sl.addChart(pres.ChartType.bar, c.series.map((sr) => ({ name: sr.name, labels: c.labels, values: sr.values })), {
      x: e.x, y: e.y, w: e.w, h: e.h, objectName: e.name, altText: chartAlt(e),
      barDir: c.dir, barGrouping: "clustered", barGapWidthPct: c.series.length > 1 ? 60 : 80,
      chartColors: c.colors.map(hex),
      catAxisLabelColor: hex("text1"), catAxisLabelFontSize: 13, catAxisLabelFontFace: FONT,
      catAxisLineShow: true, catAxisLineColor: GRID, catAxisMajorTickMark: "none",
      catAxisOrientation: horizontal ? "maxMin" : "minMax",
      valAxisHidden: !c.valAxis, valAxisMinVal: 0, valAxisMaxVal: c.max, valAxisMajorUnit: c.major,
      valAxisLabelColor: hex("text2"), valAxisLabelFontSize: 11, valAxisLabelFontFace: FONT, valAxisLineShow: false,
      valGridLine: c.valAxis ? { color: GRID, size: 0.75 } : { style: "none" }, catGridLine: { style: "none" },
      showValue: !!c.showValue, dataLabelPosition: "outEnd", dataLabelFormatCode: c.fmt || "General",
      dataLabelColor: hex("text1"), dataLabelFontSize: 14, dataLabelFontFace: FONT, dataLabelFontBold: true,
      showLegend: !!c.legend, legendPos: "t", legendFontSize: 12, legendFontFace: FONT, legendColor: hex("text2"),
      showTitle: false,
    });
  } else if (e.k === "table") {
    const rows = e.rows.map((r, ri) => r.map((cell, ci) => ({
      text: cell,
      options: {
        bold: ri === 0 || ci === 0, color: ri === 0 || ci === 0 ? sc("text2") : sc("text1"),
        align: ci === 0 ? "left" : "center", fontSize: ri === 0 ? 12 : 14,
      },
    })));
    sl.addTable(rows, {
      x: e.x, y: e.y, w: e.w, colW: o.colW, rowH: o.rowH, fontFace: FONT, valign: "middle", margin: 0.04,
      border: { type: "solid", pt: 0.75, color: GRID }, objectName: e.name,
    });
  }
}
function chartAlt(e) {
  return e.c.series.map((sr) => `${sr.name}: ` + e.c.labels.map((l, i) => `${l} ${Math.round(sr.values[i] * 100) / 100}`).join(", ")).join(" / ");
}

// ================================================================ HTML 미리보기
function rgba(c, transparency = 0) {
  const h = hex(c);
  const r = parseInt(h.slice(0, 2), 16), g = parseInt(h.slice(2, 4), 16), b = parseInt(h.slice(4, 6), 16);
  return `rgba(${r},${g},${b},${(100 - transparency) / 100})`;
}
const esc = (t) => String(t).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const pos = (e) => `left:${e.x}in;top:${e.y}in;width:${e.w}in;height:${e.h}in;`;
function textBox(e, inner, o) {
  const jc = { top: "flex-start", middle: "center", bottom: "flex-end" }[o.valign || "top"];
  return `<div class="t" style="${pos(e)}justify-content:${jc};font-size:${o.size || 15}pt;` +
    `font-weight:${o.bold ? 700 : 400};color:${rgba(o.color || "text1")};text-align:${o.align || "left"}"><div>${inner}</div></div>`;
}
function fmtVal(v, fmt) {
  if (!fmt || fmt === "General") return String(Math.round(v * 100) / 100);
  const m = fmt.match(/^0(?:\.(0+)(#*))?(?:"(.*)")?$/);
  const fixed = m && m[1] ? m[1].length : 0, opt = m && m[2] ? m[2].length : 0;
  let s = v.toFixed(fixed + opt);
  if (opt) s = s.replace(new RegExp(`0{1,${opt}}$`), "");
  return s + (m && m[3] ? m[3] : "");
}
// 차트 미리보기: PowerPoint 와 같은 값 · 색 · 순서로 간단히 그린다 (글자 위치는 대략)
function htmlChart(e) {
  const c = e.c, PX = 96;
  const w = e.w * PX, h = e.h * PX, n = c.labels.length, ns = c.series.length;
  const col = (si, pi) => "#" + hex(c.perPoint ? c.colors[pi % c.colors.length] : c.colors[si % c.colors.length]);
  const parts = [];
  let top = 4;
  if (c.legend) {
    top = 30;
    c.series.forEach((sr, si) => {
      const lx = w / 2 - 110 + si * 120;
      parts.push(`<rect x="${lx}" y="8" width="10" height="10" fill="${col(si, 0)}"/><text x="${lx + 15}" y="17" font-size="12pt" fill="#${hex("text2")}">${esc(sr.name)}</text>`);
    });
  }
  if (c.dir === "bar") {
    const labelW = Math.min(w * 0.42, 210), axisH = c.valAxis ? 22 : 0;
    const px0 = labelW + 8, pw = w - px0 - 70, py0 = top + axisH, ph = h - py0 - 6;
    const band = ph / n, bh = band / (1 + (c.series.length > 1 ? 0.6 : 0.8)) / ns;
    if (c.valAxis) for (let v = 0; v <= c.max + 1e-9; v += c.major) {
      const gx = px0 + (v / c.max) * pw;
      parts.push(`<line x1="${gx}" x2="${gx}" y1="${py0}" y2="${py0 + ph}" stroke="#${GRID}"/><text x="${gx}" y="${py0 - 6}" font-size="11pt" text-anchor="middle" fill="#${hex("text2")}">${fmtVal(v)}</text>`);
    }
    parts.push(`<line x1="${px0}" x2="${px0}" y1="${py0}" y2="${py0 + ph}" stroke="#${GRID}"/>`);
    c.labels.forEach((l, pi) => {
      const cy = py0 + band * pi + band / 2;
      parts.push(`<text x="${labelW}" y="${cy + 5}" font-size="13pt" text-anchor="end" fill="#${hex("text1")}">${esc(l)}</text>`);
      c.series.forEach((sr, si) => {
        const bw = (sr.values[pi] / c.max) * pw, by = cy - (bh * ns) / 2 + si * bh;
        parts.push(`<rect x="${px0}" y="${by}" width="${bw}" height="${bh - 2}" fill="${col(si, pi)}"/>`);
        if (c.showValue) parts.push(`<text x="${px0 + bw + 6}" y="${by + bh / 2 + 5}" font-size="14pt" font-weight="700" fill="#${hex("text1")}">${esc(fmtVal(sr.values[pi], c.fmt))}</text>`);
      });
    });
  } else {
    const axisW = c.valAxis ? 34 : 0, labelH = 40;
    const px0 = axisW + 4, pw = w - px0 - 4, py0 = top + 26, ph = h - py0 - labelH;
    const band = pw / n, bw = band / (1 + (ns > 1 ? 0.6 : 0.8)) / ns;
    if (c.valAxis) for (let v = 0; v <= c.max + 1e-9; v += c.major) {
      const gy = py0 + ph - (v / c.max) * ph;
      parts.push(`<line x1="${px0}" x2="${px0 + pw}" y1="${gy}" y2="${gy}" stroke="#${GRID}"/><text x="${px0 - 6}" y="${gy + 4}" font-size="11pt" text-anchor="end" fill="#${hex("text2")}">${fmtVal(v)}</text>`);
    }
    parts.push(`<line x1="${px0}" x2="${px0 + pw}" y1="${py0 + ph}" y2="${py0 + ph}" stroke="#${GRID}"/>`);
    c.labels.forEach((l, pi) => {
      const cx = px0 + band * pi + band / 2;
      parts.push(`<foreignObject x="${cx - band / 2}" y="${py0 + ph + 4}" width="${band}" height="${labelH}"><div style="font-size:13pt;text-align:center;color:#${hex("text1")};line-height:1.15;word-break:keep-all">${esc(l)}</div></foreignObject>`);
      c.series.forEach((sr, si) => {
        const bh = (sr.values[pi] / c.max) * ph, bx = cx - (bw * ns) / 2 + si * bw;
        parts.push(`<rect x="${bx}" y="${py0 + ph - bh}" width="${bw - 2}" height="${bh}" fill="${col(si, pi)}"/>`);
        if (c.showValue) parts.push(`<text x="${bx + bw / 2}" y="${py0 + ph - bh - 6}" font-size="14pt" font-weight="700" text-anchor="middle" fill="#${hex("text1")}">${esc(fmtVal(sr.values[pi], c.fmt))}</text>`);
      });
    });
  }
  return `<svg class="s" style="${pos(e)}" viewBox="0 0 ${w} ${h}" font-family="${FONT}">${parts.join("")}</svg>`;
}
function htmlEl(e) {
  const o = e.o || {};
  if (e.k === "text") {
    let inner = "";
    for (const r of e.runs) {
      const ro = r.options || {};
      const st = [ro.size ? `font-size:${ro.size}pt` : "", ro.bold ? "font-weight:700" : ro.bold === false ? "font-weight:400" : "",
        ro.color ? `color:${rgba(ro.color)}` : ""].filter(Boolean).join(";");
      inner += `<span style="${st}">${esc(r.text)}</span>` + (ro.breakLine ? "<br>" : "");
    }
    return textBox(e, inner, o);
  }
  if (e.k === "bullets") return textBox(e, e.items.map((t) => `<p class="b">${esc(t)}</p>`).join(""), o);
  if (e.k === "box") {
    const clip = o.shape === "rightArrow" ? "clip-path:polygon(0 25%,50% 25%,50% 0,100% 50%,50% 100%,50% 75%,0 75%);" : "";
    return `<div class="s" style="${pos(e)}${clip}background:${rgba(o.fill, o.transparency || 0)};border-radius:${o.radius || 0}in"></div>`;
  }
  if (e.k === "circle") return `<div class="s" style="${pos(e)}border-radius:50%;background:${rgba(o.fill)}"></div>`;
  if (e.k === "chart") return htmlChart(e);
  if (e.k === "table") {
    const rows = e.rows.map((r, ri) => `<tr style="height:${o.rowH}in">` + r.map((cell, ci) =>
      `<td style="width:${o.colW[ci]}in;font-weight:${ri === 0 || ci === 0 ? 700 : 400};color:${rgba(ri === 0 || ci === 0 ? "text2" : "text1")};` +
      `text-align:${ci === 0 ? "left" : "center"};font-size:${ri === 0 ? 12 : 14}pt">${esc(cell)}</td>`).join("") + "</tr>").join("");
    return `<table class="s" style="left:${e.x}in;top:${e.y}in;width:${e.w}in">${rows}</table>`;
  }
  return "";
}
function htmlSlide(s, idx) {
  const cover = s.layout === "cover";
  const parts = [];
  if (cover) {
    parts.push(textBox({ x: 0.8, y: 1.8, w: 8, h: 1.2 }, esc(s.title), { size: 60, bold: true, color: "bg1", valign: "middle" }));
  } else {
    parts.push(textBox({ x: X0, y: 0.68, w: CW, h: 0.7 }, esc(s.title), { size: 28, bold: true, valign: "middle" }));
    const sec = SECTIONS[s.section], pw = pillWidth(sec.title);
    parts.push(`<div class="s" style="${pos({ x: X0, y: 0.3, w: pw, h: 0.32 })}background:${rgba(sec.color, 85)};border-radius:0.16in"></div>`);
    parts.push(textBox({ x: X0, y: 0.3, w: pw, h: 0.32 }, esc(sec.title), { size: 12, bold: true, color: sec.color, align: "center", valign: "middle" }));
    SECTIONS.forEach((sx, i) => parts.push(`<div class="s" style="${pos({ x: DOT0 + i * 0.24, y: 0.39, w: 0.14, h: 0.14 })}border-radius:50%;background:${i === s.section ? rgba(sx.color) : "#fff"}"></div>`));
    parts.push(textBox({ x: X0, y: 7.02, w: 4, h: 0.3 }, "Thursday · 1팀 · 12/18", { size: 10, color: "text2" }));
    parts.push(textBox({ x: 12.23, y: 7.02, w: 0.5, h: 0.3 }, String(idx + 1), { size: 10, color: "text2", align: "right" }));
  }
  for (const e of s.els) parts.push(htmlEl(e));
  return `<!DOCTYPE html><html><head><meta charset="utf-8"><style>
html,body{margin:0;padding:0}
.slide{position:relative;width:${W}in;height:${H}in;overflow:hidden;background:${cover ? rgba("text1") : rgba("bg2")};font-family:'${FONT}'}
.t{position:absolute;display:flex;flex-direction:column;box-sizing:border-box}
.t>div{word-break:keep-all;overflow-wrap:anywhere}
.s{position:absolute;overflow:visible}
table.s{border-collapse:collapse;font-family:'${FONT}'}
table.s td{border:1px solid #${GRID};padding:0 4pt}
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
    for (const f of fs.readdirSync(PREVIEW)) if (/^s\d+\.(html|png)$/.test(f)) fs.unlinkSync(path.join(PREVIEW, f));
    slides.forEach((s, i) => {
      fs.writeFileSync(path.join(PREVIEW, `s${String(i + 1).padStart(2, "0")}.html`), htmlSlide(s, i), "utf8");
    });
    console.log("preview:", PREVIEW);
  }
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
