// desktop/main.js 의 정지 요청 부분(request · stopProblem)만 꺼내 가짜 서버로 시험한다
// (tests/test_desktop_launcher.py 가 부른다). Electron 은 필요 없다.
import fs from "node:fs";
import http from "node:http";

const src = fs.readFileSync(process.argv[2], "utf-8");
const part = src.slice(src.indexOf("function request ("), src.indexOf("// v1(Streamlit)"));
const { request, stopProblem } = new Function("http", `${part}; return { request, stopProblem }`)(http);

const REPLIES = {
  "/ok": { ok: true, failed: {} },
  "/failed": { ok: true, failed: { follower_1: "통신 오류" } },
  "/refused": { ok: false, error: "거절" },
};
const server = http.createServer((req, res) => {
  if (req.url === "/silent") return; // 답이 없다
  if (req.url === "/cut") {
    res.writeHead(200, { "Content-Length": 100 });
    res.write("{");
    setTimeout(() => res.socket.destroy(), 20); // 본문을 다 보내기 전에 끊긴다
    return;
  }
  res.end(req.url in REPLIES ? JSON.stringify(REPLIES[req.url]) : "이상한 답");
});
await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const { port } = server.address();

const out = {};
// 기다리는 시간: 0.5초는 느린 CI 컴퓨터에서 첫 요청이 넘겨 "/ok" 도 답 없음으로 셌다 (12/15 PR #275).
// 답이 오는 경우는 넉넉히 3초, 답이 없는 "/silent" 만 0.5초 (그 경우는 시간이 다 되는 것이 정답).
for (const path of ["/ok", "/failed", "/refused", "/cut", "/silent", "/garbage"]) {
  const reply = await request({ port, path, method: "POST" }, path === "/silent" ? 500 : 3000);
  out[path.slice(1)] = stopProblem(reply);
}
server.closeAllConnections();
server.close();
console.log(JSON.stringify(out));
