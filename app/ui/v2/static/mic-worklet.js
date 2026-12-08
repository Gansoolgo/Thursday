/* 화면 마이크 소리 → 16비트 조각 (작업 3.4).
   AudioContext 를 16 kHz 로 만들면 Chrome 이 알아서 16 kHz 로 바꿔 준다.
   0.1초(1600 표본)씩 모아 Int16 로 바꿔 화면 쪽(mic.js)으로 보낸다. */
class MicChunker extends AudioWorkletProcessor {
  constructor() {
    super();
    this.size = 1600;
    this.buf = new Int16Array(this.size);
    this.n = 0;
  }

  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    for (let i = 0; i < ch.length; i++) {
      const v = Math.max(-1, Math.min(1, ch[i]));
      this.buf[this.n++] = v < 0 ? v * 0x8000 : v * 0x7fff;
      if (this.n === this.size) {
        this.port.postMessage(this.buf.buffer, [this.buf.buffer]);
        this.buf = new Int16Array(this.size);
        this.n = 0;
      }
    }
    return true;
  }
}

registerProcessor("mic-chunker", MicChunker);
