// desktop/main.js 를 가짜 Electron · 파일 · 서버 위에서 돌려 순서를 시험한다
// (tests/test_desktop_launcher.py 가 부른다). 장비 · Electron · 네트워크는 쓰지 않는다.
import fs from "node:fs";
import path from "node:path";
import { EventEmitter } from "node:events";

const src = fs.readFileSync(process.argv[2], "utf-8");
const tick = (ms = 50) => new Promise((resolve) => setTimeout(resolve, ms));

// scenario: 가짜 환경 하나를 만들고 main.js 를 올린다
function load({ spawnFails = false, replyDelay = 5 } = {}) {
  const seen = { spawned: 0, quit: 0, asked: [], splashes: [], stdinEnded: 0 };
  const app = Object.assign(new EventEmitter(), {
    isPackaged: false,
    getPath: () => "/fake/exe",
    requestSingleInstanceLock: () => true,
    whenReady: () => ({ then: (f) => queueMicrotask(f) }),
    quit: () => { seen.quit += 1; },
  });
  let win = null;
  class BrowserWindow extends EventEmitter {
    constructor() {
      super();
      win = this;
      this.webContents = Object.assign(new EventEmitter(), {
        setWindowOpenHandler() {},
        executeJavaScript: async () => {},
      });
    }
    loadFile(_f, opts) { seen.splashes.push(new URLSearchParams(opts.search).get("msg")); return Promise.resolve(); }
    loadURL(url) { seen.url = url; return Promise.resolve(); }
  }
  let child = null;
  const spawn = () => {
    seen.spawned += 1;
    const stream = () => Object.assign(new EventEmitter(), { setEncoding() { return this; } });
    child = Object.assign(new EventEmitter(), {
      pid: spawnFails ? undefined : 1234,
      exitCode: null,
      signalCode: null,
      stdout: stream(),
      stderr: stream(),
      stdin: Object.assign(new EventEmitter(), { end: () => { seen.stdinEnded += 1; } }),
    });
    if (spawnFails) queueMicrotask(() => child.emit("error", new Error("EACCES")));
    return child;
  };
  // 모든 요청은 replyDelay 뒤 연결 실패
  const http = {
    request: (options) => {
      seen.asked.push(options.port);
      const req = new EventEmitter();
      req.end = () => setTimeout(() => req.emit("error", new Error("ECONNREFUSED")), replyDelay);
      req.destroy = () => {};
      return req;
    },
  };
  const fakeFs = {
    existsSync: (f) => !String(f).includes("sounds"),
    readFileSync: () => "{}",
    writeFileSync() {},
    appendFileSync() {},
  };
  const modules = {
    electron: { app, BrowserWindow, shell: {}, dialog: { showMessageBox: async () => {}, showErrorBox() {} } },
    "node:child_process": { spawn, execFile() {} },
    "node:fs": fakeFs,
    "node:path": path,
    "node:http": http,
  };
  const fakeProcess = { env: {}, on() {}, resourcesPath: "/fake/resources" };
  new Function("require", "__dirname", "process", src)((name) => modules[name], "/fake/desktop", fakeProcess);
  return { seen, window: () => win, child: () => child };
}

const out = {};

// 1) v1 을 확인하는 동안 화면이 죽으면 서버를 켜지 않는다
{
  const t = load({ replyDelay: 80 });
  await tick(20);
  t.window().webContents.emit("render-process-gone", {}, { reason: "crashed" });
  await tick(250);
  out.spawnedAfterLostScreen = t.seen.spawned;
}

// 2) 포트 알림이 두 조각으로 와도 다 받은 번호만 쓴다
{
  const t = load();
  await tick(150);
  const before = t.seen.asked.length;
  t.child().stdout.emit("data", "음성 준비\r\nTHURSDAY_PORT=185");
  await tick(700);
  out.askedBeforeLineEnd = t.seen.asked.slice(before);
  t.child().stdout.emit("data", "02\r\n");
  await tick(700);
  out.askedAfterLineEnd = [...new Set(t.seen.asked.slice(before))];
}

// 3) Python 을 켜지 못해도 창을 닫으면 앱이 끝난다
{
  const t = load({ spawnFails: true });
  await tick(150);
  let prevented = false;
  t.window().emit("close", { preventDefault: () => { prevented = true; } });
  await tick(150);
  out.quitAfterSpawnFailure = t.seen.quit;
  out.closeWasHandled = prevented;
}

// 4) 서버가 75 (Pico 초록 버튼) 로 끝나면 다시 켠다. 1분에 3번 넘으면 멈추고 알린다.
{
  const t = load();
  await tick(150);
  t.child().emit("exit", 75);
  await tick(150);
  out.spawnedAfterRelaunch = t.seen.spawned;
  out.relaunchSplash = t.seen.splashes.at(-1);
  for (let i = 0; i < 3; i += 1) {
    t.child().emit("exit", 75);
    await tick(150);
  }
  out.spawnedAfterTooMany = t.seen.spawned;
  out.tooManySplash = t.seen.splashes.at(-1);
}

// 5) 다른 종료 코드는 다시 켜지 않는다
{
  const t = load();
  await tick(150);
  t.child().emit("exit", 1);
  await tick(150);
  out.spawnedAfterCrash = t.seen.spawned;
}

console.log(JSON.stringify(out));
process.exit(0);
