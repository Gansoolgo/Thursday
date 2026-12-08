/* 화면 마이크 (작업 3.4, 설정 voice.mic_source: browser).
   Chrome 이 잡음 제거 · 자동 음량 · 반향 제거를 켠 마이크 소리를 16 kHz 16비트로
   WebSocket /ws/mic 에 보낸다 (v1 의 브라우저 녹음과 같은 소리). 소리는 저장하지 않는다.
   Chrome 은 사람이 누르기 전에는 마이크를 켜지 못하므로 "마이크 켜기" 버튼을 쓴다. */
(function () {
  "use strict";
  const HB = window.HB;
  let ctx = null;
  let stream = null;
  let ws = null;
  let on = false;

  function btn() {
    return document.getElementById("mic-btn");
  }

  function wanted() {
    const v = HB && HB.state && HB.state.voice;
    return !!(v && v.mic_source === "browser");
  }

  function render() {
    const b = btn();
    if (!b) return;
    b.hidden = !wanted();
    b.textContent = on ? "마이크 끄기 (화면)" : "마이크 켜기 (화면)";
    b.dataset.on = on ? "yes" : "no";
  }

  function openSocket() {
    const url = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/mic`;
    ws = new WebSocket(url);
    ws.binaryType = "arraybuffer";
    ws.onclose = () => {
      ws = null;
      if (on) setTimeout(openSocket, 1000); // 서버가 다시 켜지면 이어서 보낸다
    };
    ws.onerror = () => ws && ws.close();
  }

  async function start() {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    });
    ctx = new AudioContext({ sampleRate: 16000 });
    await ctx.audioWorklet.addModule("/static/mic-worklet.js");
    const src = ctx.createMediaStreamSource(stream);
    const node = new AudioWorkletNode(ctx, "mic-chunker");
    node.port.onmessage = (ev) => {
      if (ws && ws.readyState === WebSocket.OPEN) ws.send(ev.data);
    };
    src.connect(node); // 스피커로는 내보내지 않는다 (node 를 destination 에 잇지 않음)
    on = true;
    openSocket();
  }

  function stop() {
    on = false;
    if (ws) ws.close();
    if (stream) stream.getTracks().forEach((t) => t.stop());
    if (ctx) ctx.close();
    ws = stream = ctx = null;
  }

  document.addEventListener("DOMContentLoaded", () => {
    const b = btn();
    if (!b) return;
    b.addEventListener("click", async () => {
      if (on) {
        stop();
      } else {
        try {
          await start();
        } catch (e) {
          stop();
          const note = document.getElementById("voice-note");
          if (note) note.textContent = `화면 마이크를 켜지 못했어요: ${e.message || e}`;
        }
      }
      render();
    });
    setInterval(render, 500); // 설정(mic_source)은 서버 상태로 안다
    render();
  });
})();
