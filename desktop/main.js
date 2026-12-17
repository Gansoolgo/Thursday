// Thursday 데스크톱 껍데기 (Electron)
// - Thursday 화면 서버(python -m app.ui.v2)를 뒤에서 켜고, 준비되면 이 창에 띄운다.
// - 창을 닫으면 ■ 정지를 보낸 뒤 서버를 정상 종료한다 (녹화 마감 · 장치 닫기, 토크는 유지).
// - 서버가 RELAUNCH 코드로 끝나면(Pico 초록 버튼) 서버만 다시 켠다. 짧은 시간에 너무 자주면 멈춘다.
// - 앱 코드는 저장소에 그대로 있다. 설정(config.json)이 없으면 이 폴더의 위 폴더를 저장소로 본다.
const { app, BrowserWindow, shell, dialog } = require('electron')
const { spawn, execFile } = require('node:child_process')
const fs = require('node:fs')
const path = require('node:path')
const http = require('node:http')

const TITLE = 'Thursday'
const PORT_BUSY = 3 // run_v2.py 와 맞춘 종료 코드
// Pico 초록 버튼으로 비상 정지를 풀면 앱이 ■ 정지 뒤 이 코드로 끝난다 → 서버를 다시 켠다
const RELAUNCH = 75 // app/ui/v2/server.py RESTART_EXIT 와 맞춤
const RELAUNCH_LIMIT = 3 // RELAUNCH_WINDOW_MS 안에 이만큼 다시 켰으면 더 켜지 않고 사람에게 알린다
const RELAUNCH_WINDOW_MS = 60000
// 정상 종료를 기다리는 시간. 녹화 마감 · 장치 닫기가 끝나기 전에 강제 종료하지 않게 넉넉히 둔다
const STOP_WAIT_MS = 60000
const STOP_REQUEST_MS = 5000 // ■ 정지 요청의 답을 기다리는 시간

let win = null
let introEnd = null // 시작 화면이 끝나면 부른다
let server = null // 화면 서버 python 프로세스
let port = null
let logFile = null
let closing = null // 끄는 중이면 Promise
let stopping = null // 서버를 끄는 중이면 Promise (한 번만 끈다)
let abandoned = false // 조작 화면을 잃어 서버를 껐다
let mayClose = false
let relaunches = [] // 다시 켠 시각 (RELAUNCH_WINDOW_MS 안의 것만 남긴다)
const logLines = []

// 이 desktop 폴더. 빌드한 exe 는 desktop\dist\win-unpacked 에 있다.
function desktopDir () {
  return app.isPackaged ? path.resolve(path.dirname(app.getPath('exe')), '..', '..') : __dirname
}

// 설정은 없어도 된다. 설정에 적은 상대 경로는 설정 파일이 있는 폴더 기준.
function loadConfig () {
  const fallback = path.join(desktopDir(), 'config.json')
  const found = [
    process.env.THURSDAY_CONFIG,
    path.join(path.dirname(app.getPath('exe')), 'config.json'),
    fallback
  ].filter(Boolean).find(f => fs.existsSync(f))
  const file = path.resolve(found || fallback)
  const c = found ? JSON.parse(fs.readFileSync(file, 'utf8').replace(/^﻿/, '')) : {}
  const dir = path.dirname(file)
  const repo = c.repo ? path.resolve(dir, c.repo) : path.resolve(desktopDir(), '..')
  const python = c.python ? path.resolve(dir, c.python) : path.join(repo, '.venv', 'Scripts', 'python.exe')
  return { v1_port: 8601, ...c, repo, python, _file: file }
}

function splash (msg, err = false) {
  if (!win) return
  const q = new URLSearchParams({ msg, ...(err ? { err: '1' } : {}) })
  return win.loadFile(path.join(__dirname, 'splash.html'), { search: q.toString() })
}

function note (text) {
  if (logFile) try { fs.appendFileSync(logFile, `[런처] ${text}\n`) } catch {}
}

// 설정의 startup_sound, 없으면 설정 폴더의 sounds\startup.* (둘 다 없으면 조용히 켠다)
function findSound (cfg) {
  const dir = path.dirname(cfg._file)
  const files = cfg.startup_sound
    ? [path.resolve(dir, cfg.startup_sound)]
    : ['mp3', 'm4a', 'wav', 'ogg', 'flac'].map(ext => path.join(dir, 'sounds', `startup.${ext}`))
  return files.find(f => fs.existsSync(f))
}

const MIME = { '.mp3': 'audio/mpeg', '.m4a': 'audio/mp4', '.wav': 'audio/wav', '.ogg': 'audio/ogg', '.flac': 'audio/flac' }

// 시작 화면에서 음악을 한 번 튼다. 끝나거나 건너뛰면 resolve (음악이 없으면 바로).
// 음성 명령("멈춰")을 가리지 않게 기본은 앞 20초만 튼다.
async function playIntro (cfg, loaded) {
  const file = findSound(cfg)
  if (!file) return
  const volume = Math.min(1, Math.max(0, cfg.startup_sound_volume ?? 0.6))
  const seconds = Number(cfg.startup_sound_seconds ?? 20) || 0
  try {
    const src = `data:${MIME[path.extname(file).toLowerCase()] || 'audio/mpeg'};base64,${fs.readFileSync(file).toString('base64')}`
    await loaded
    if (!win || closing) return
    const done = new Promise(resolve => {
      const limit = setTimeout(() => end('시간 초과'), (seconds || 600) * 1000 + 5000)
      const onTitle = (_e, title) => {
        if (title === 'intro-playing') note(`시작 음악 재생: ${path.basename(file)}`)
        else if (title.startsWith('intro-done')) end(title.slice('intro-done '.length))
      }
      const end = how => {
        clearTimeout(limit)
        introEnd = null
        if (win) win.webContents.removeListener('page-title-updated', onTitle)
        if (how) note(`시작 화면 ${how}`)
        resolve()
      }
      introEnd = end
      win.webContents.on('page-title-updated', onTitle)
    })
    await win.webContents.executeJavaScript(`playSound(${JSON.stringify(src)}, ${volume}, ${seconds})`)
    await done
  } catch (e) {
    note(`시작 음악을 재생하지 못했습니다: ${e.message}`)
    if (introEnd) introEnd()
  }
}

function lastLog () {
  return `마지막 로그:\n${logLines.slice(-12).join('\n')}${logFile ? `\n\n전체: ${logFile}` : ''}`
}

// 답이 중간에 끊기거나 늦어도 limit 안에 반드시 끝난다. {status, body}, 실패하면 status 0.
function request (options, limit = 2000) {
  return new Promise(resolve => {
    let done = false
    let timer = null
    let req = null
    const finish = (status, body = '') => {
      if (done) return
      done = true
      clearTimeout(timer)
      if (req) req.destroy()
      resolve({ status, body })
    }
    timer = setTimeout(() => finish(0), limit)
    req = http.request({ host: '127.0.0.1', ...options }, res => {
      let body = ''
      res.setEncoding('utf8')
      res.on('data', d => { body += d })
      res.on('end', () => finish(res.statusCode, body))
      res.on('error', () => finish(0))
      res.on('close', () => finish(0)) // end 없이 닫히면 실패
    })
    req.on('error', () => finish(0))
    req.end()
  })
}

// ■ 정지 요청의 답을 보고, 팔이 멈췄다고 볼 수 없으면 까닭을 돌려준다 (괜찮으면 빈 글자).
function stopProblem (reply) {
  if (reply.status !== 200) return '정지 요청에 답이 없습니다.'
  try {
    const r = JSON.parse(reply.body)
    if (r.ok !== true) return r.error || '정지 요청이 거절됐습니다.'
    const failed = Object.keys(r.failed || {})
    return failed.length ? `정지 명령이 실패한 팔: ${failed.join(', ')}` : ''
  } catch {
    return '정지 요청의 답을 읽지 못했습니다.'
  }
}

// v1(Streamlit)이 켜져 있으면 그 포트. v1 과 v2 는 같은 COM 포트 · 카메라 · 마이크를 잡는다.
async function findV1 (start) {
  const ports = [8501, ...Array.from({ length: 20 }, (_, i) => start + i)] // 8501 = streamlit 기본값
  const replies = await Promise.all(ports.map(p => request({ port: p, path: '/_stcore/health' })))
  return ports[replies.findIndex(r => r.status === 200)] ?? null
}

// pid 가 없으면 켜지 못한 것이다 (exit 가 오지 않으므로 기다리면 창이 안 닫힌다)
const alive = () => server !== null && server.pid !== undefined && server.exitCode === null && server.signalCode === null

// 포트 알림은 한 줄이 다 온 뒤에만 읽는다 (잘린 숫자를 포트로 보지 않게)
function portReader (onPort) {
  let rest = ''
  return chunk => {
    const lines = (rest + chunk).split('\n')
    rest = lines.pop()
    for (const line of lines) {
      const m = line.match(/THURSDAY_PORT=(\d+)\r?$/)
      if (m) onPort(Number(m[1]))
    }
  }
}

// child: 기다리는 서버. 그사이 다시 켜서 지금 서버가 바뀌면 그만 기다린다 (새 서버를 잘못 끄지 않게)
async function waitHealthy (child, timeoutMs = 180000) {
  const until = Date.now() + timeoutMs
  while (Date.now() < until) {
    if (server !== child) throw new Error('다시 켜서 이전 서버는 기다리지 않습니다')
    if (!alive()) throw new Error('Thursday 가 시작하다 꺼졌습니다')
    // port 는 우리 서버가 그 포트를 잡은 뒤에만 알려 온다 (run_v2.py)
    if (port && (await request({ port, path: '/api/health' })).status === 200) return
    await new Promise(resolve => setTimeout(resolve, 500))
  }
  throw new Error('Thursday 가 3분 안에 준비되지 않았습니다')
}

function runner () {
  // python 은 app.asar 안을 읽지 못하므로 묶은 앱에서는 resources 에 따로 복사한 것을 쓴다
  return app.isPackaged ? path.join(process.resourcesPath, 'run_v2.py') : path.join(__dirname, 'run_v2.py')
}

async function start () {
  let cfg
  try {
    cfg = loadConfig()
  } catch (e) {
    return splash(`설정 파일 오류: ${e.message}`, true)
  }
  if (!fs.existsSync(cfg.python)) return splash(`Python 이 없습니다:\n${cfg.python}\n\n저장소에 .venv 를 먼저 만들어 주세요 (desktop\\README.md).`, true)
  const entry = path.join(cfg.repo, 'app', 'ui', 'v2', '__main__.py')
  if (!fs.existsSync(entry)) return splash(`실행할 코드가 없습니다:\n${entry}\n\n설정: ${cfg._file}`, true)

  if (cfg.v1_port) {
    const v1 = await findV1(cfg.v1_port)
    if (v1) return splash(`이전 버전(v1)이 켜져 있습니다 (포트 ${v1}).\n같은 팔 · 카메라를 쓰므로 v1 창을 닫고 다시 켜 주세요.`, true)
  }
  if (closing || abandoned) return // 확인하는 사이에 창을 닫았거나 화면을 잃었으면 켜지 않는다

  logFile = path.join(path.dirname(cfg._file), 'last-run.log')
  try { fs.writeFileSync(logFile, '') } catch { logFile = null }
  const intro = playIntro(cfg, splash('Thursday 켜는 중… (처음엔 10~30초)'))
  await launch(cfg, intro)
}

// 서버를 켜고, 준비되면 앱 화면을 띄운다. intro: 처음 켤 때의 시작 화면 (다시 켤 때는 없음)
async function launch (cfg, intro = null) {
  if (closing || abandoned) return
  port = null // 새 서버가 포트를 잡으면 다시 알려 온다
  const child = spawn(cfg.python, ['-X', 'utf8', '-u', runner(), cfg.repo, ...(cfg.args || [])],
    { cwd: cfg.repo, windowsHide: true, env: { ...process.env, PYTHONUTF8: '1', THURSDAY_LAUNCHER_CONFIG: cfg._file } })
  server = child
  const current = () => server === child // 다시 켠 뒤 늦게 오는 이전 서버의 알림은 쓰지 않는다
  const keep = d => {
    const text = String(d)
    if (logFile) try { fs.appendFileSync(logFile, text) } catch {}
    logLines.push(...text.split(/\r?\n/).filter(Boolean))
    logLines.splice(0, Math.max(0, logLines.length - 200))
  }
  child.stdout.setEncoding('utf8').on('data', keep)
  child.stdout.on('data', portReader(p => { if (current()) port = p }))
  child.stderr.setEncoding('utf8').on('data', keep)
  child.stdin.on('error', () => {})
  child.on('error', e => { if (current()) splash(`Python 을 켜지 못했습니다: ${e.message}`, true) })
  child.on('exit', code => {
    if (logFile) try { fs.appendFileSync(logFile, `[런처] 서버 종료 (코드 ${code})\n`) } catch {}
    if (!current() || closing || abandoned) return
    if (code === RELAUNCH) return relaunch(cfg)
    if (code === PORT_BUSY) return splash(`Thursday 가 이미 켜져 있는 것 같습니다.\n터미널에서 켠 것이 있으면 끄고 다시 켜 주세요.\n\n${lastLog()}`, true)
    const power = port ? '\n팔이 움직이는 중이었다면 멀티탭을 꺼 주세요.' : ''
    splash(`Thursday 가 꺼졌습니다 (코드 ${code}).${power}\n\n${lastLog()}`, true)
  })

  try {
    await waitHealthy(child)
  } catch (e) {
    if (current() && alive()) await abandon(`${e.message}.`)
    return
  }
  await intro // 시작 화면이 끝난 뒤에 앱 화면으로
  if (!closing && !abandoned && current() && alive() && win) win.loadURL(`http://127.0.0.1:${port}/`).catch(() => {}) // 실패는 did-fail-load 가 처리
}

// 앱이 RELAUNCH 로 끝났다 (Pico 초록 버튼, 앱이 ■ 정지를 보낸 뒤). 서버만 다시 켠다.
// 짧은 시간에 되풀이되면 무언가 잘못된 것이라 멈추고 사람에게 알린다.
function relaunch (cfg) {
  const now = Date.now()
  relaunches = relaunches.filter(t => now - t < RELAUNCH_WINDOW_MS)
  if (relaunches.length >= RELAUNCH_LIMIT) {
    note(`${RELAUNCH_WINDOW_MS / 1000}초 안에 ${RELAUNCH_LIMIT}번 넘게 다시 켜려 해서 멈춤`)
    return splash(`짧은 시간에 너무 자주 다시 켜져서 멈췄습니다 (1분에 ${RELAUNCH_LIMIT}번 넘게).\nPico 와 앱 상태를 확인한 뒤 창을 닫고 다시 켜 주세요.\n\n${lastLog()}`, true)
  }
  relaunches.push(now)
  note(`비상 정지가 풀려 서버를 다시 켭니다 (1분 안 ${relaunches.length}번째)`)
  splash('다시 켜는 중… (비상 정지를 풀고 앱을 새로 켭니다)')
  launch(cfg)
}

async function stopServer () {
  if (!alive()) return
  const exited = new Promise(resolve => server.once('exit', resolve))
  let warned = null
  // 먼저 화면의 ■ 정지와 같은 요청 (움직이는 중에 창을 닫아도 팔이 서게)
  if (port) {
    const reply = await request({ port, path: '/api/stop', method: 'POST', headers: { Origin: `http://127.0.0.1:${port}`, 'Content-Length': 0 } }, STOP_REQUEST_MS)
    const why = stopProblem(reply)
    if (why) {
      note(`정지 확인 실패: ${why}`)
      const box = { type: 'warning', title: TITLE, message: '팔이 멈췄는지 확인하지 못했습니다', detail: `${why}\n멀티탭 스위치를 꺼 주세요.` }
      warned = win ? dialog.showMessageBox(win, box) : dialog.showMessageBox(box)
    }
  }
  server.stdin.end() // run_v2.py 가 알아채고 Ctrl+C 와 같은 길로 끝낸다
  const timer = setTimeout(() => {
    note('제때 꺼지지 않아 강제 종료')
    execFile('taskkill', ['/PID', String(server.pid), '/T', '/F'], () => {})
  }, STOP_WAIT_MS)
  await exited
  clearTimeout(timer)
  await warned // 경고를 사람이 닫을 때까지 앱을 끝내지 않는다
}

const stopOnce = () => (stopping ??= stopServer())

// 조작 화면을 잃으면(준비 실패 · 화면 열기 실패 · 화면 프로세스 종료) 정지를 보내고 서버를 끈다
async function abandon (reason) {
  if (closing || abandoned) return
  abandoned = true
  note(reason)
  await stopOnce()
  if (!closing) splash(`${reason}\n서버를 껐습니다. 창을 닫고 다시 켜 주세요.\n\n${lastLog()}`, true)
}

// 서버가 다 꺼진 뒤에 창과 앱을 닫는다
function shutdown () {
  if (closing) return
  if (introEnd) introEnd()
  if (alive()) splash('끄는 중… (녹화 마감 · 장치 닫기)')
  closing = stopOnce().finally(() => { mayClose = true; app.quit() })
}

function createWindow () {
  win = new BrowserWindow({
    width: 1400,
    height: 900,
    title: TITLE,
    backgroundColor: '#01060a',
    autoHideMenuBar: true,
    // 시작 음악은 누르지 않아도 나와야 한다. 창이 뒤에 있어도 소리·원이 멈추지 않게 한다.
    webPreferences: { contextIsolation: true, nodeIntegration: false, sandbox: true, autoplayPolicy: 'no-user-gesture-required', backgroundThrottling: false }
  })
  win.on('page-title-updated', e => e.preventDefault()) // 창 제목 고정
  win.on('close', e => { if (!mayClose) { e.preventDefault(); shutdown() } })
  win.on('closed', () => { win = null })
  win.webContents.on('render-process-gone', (_e, d) => abandon(`화면이 멈췄습니다 (${d.reason}).`))
  win.webContents.on('did-fail-load', (_e, code, desc, url, isMainFrame) => {
    // -3 은 다른 화면으로 넘어가며 취소된 것
    if (isMainFrame && code !== -3 && port && url.startsWith(`http://127.0.0.1:${port}/`)) abandon(`화면을 열지 못했습니다: ${desc}.`)
  })
  // 앱 화면 밖 링크는 기본 브라우저로
  const own = url => url.startsWith('file:') || (port && url.startsWith(`http://127.0.0.1:${port}/`))
  const external = url => { if (/^https?:/.test(url)) shell.openExternal(url) }
  win.webContents.setWindowOpenHandler(({ url }) => { external(url); return { action: 'deny' } })
  win.webContents.on('will-navigate', (e, url) => { if (!own(url)) { e.preventDefault(); external(url) } })
  start()
}

if (!app.requestSingleInstanceLock()) {
  // 이미 켜져 있으면 그 창을 앞으로
  app.quit()
} else {
  app.on('second-instance', () => { if (win) { if (win.isMinimized()) win.restore(); win.focus() } })
  app.whenReady().then(createWindow)
  app.on('before-quit', e => { if (!mayClose) { e.preventDefault(); shutdown() } })
  app.on('window-all-closed', () => app.quit())
  process.on('uncaughtException', e => dialog.showErrorBox(TITLE, String(e && e.stack || e)))
}
