// AudioWorklet that converts the microphone stream to 16 kHz mono int16 PCM
// and posts ~100 ms chunks to the main thread, which forwards them over the WebSocket.
//
// The page asks for a 16 kHz AudioContext, so the browser's own high-quality resampler usually
// does the work and this processor just converts to int16. When the browser can't (Firefox with
// some devices, older Safari), audio arrives at 44.1/48 kHz and is low-pass filtered before
// decimation: without that filter, frequencies above 8 kHz fold back into the speech band as
// aliasing noise, which measurably hurts Whisper's accuracy.
const TARGET_RATE = 16000;
const CHUNK_SAMPLES = 1600; // 100 ms at 16 kHz
const TAPS = 63; // odd, so the filter has a centre tap

// Windowed-sinc (Blackman) low-pass FIR with unity DC gain.
function lowpass(cutoffHz, rate, taps) {
  const fc = cutoffHz / rate;
  const mid = (taps - 1) / 2;
  const h = new Float32Array(taps);
  let sum = 0;
  for (let n = 0; n < taps; n++) {
    const x = n - mid;
    const sinc = x === 0 ? 2 * fc : Math.sin(2 * Math.PI * fc * x) / (Math.PI * x);
    const w = 0.42 - 0.5 * Math.cos((2 * Math.PI * n) / (taps - 1)) + 0.08 * Math.cos((4 * Math.PI * n) / (taps - 1));
    h[n] = sinc * w;
    sum += h[n];
  }
  for (let n = 0; n < taps; n++) h[n] /= sum;
  return h;
}

class PcmRecorder extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / TARGET_RATE; // sampleRate is a global in the worklet scope
    this.filter = this.ratio > 1 ? lowpass(TARGET_RATE * 0.45, sampleRate, TAPS) : null;
    this.history = new Float32Array(TAPS - 1); // tail of the previous block, for the FIR
    this.pos = 0; // fractional read position carried across blocks
    this.prev = 0; // last filtered sample of the previous block, for interpolation
    this.out = new Int16Array(CHUNK_SAMPLES);
    this.outLen = 0;
    this.stopped = false;
    this.port.onmessage = ({ data }) => {
      if (data !== 'flush' && data !== 'stop') return;
      this.flush();
      if (data === 'stop') this.stopped = true;
      // Messages from this port are ordered, so this follows the final PCM buffer.
      this.port.postMessage(data);
    };
  }

  flush() {
    if (this.outLen > 0) {
      const chunk = this.out.slice(0, this.outLen);
      this.port.postMessage(chunk.buffer, [chunk.buffer]);
      this.outLen = 0;
    }
  }

  push(s) {
    s = Math.max(-1, Math.min(1, s));
    this.out[this.outLen++] = s < 0 ? s * 0x8000 : s * 0x7fff;
    if (this.outLen === CHUNK_SAMPLES) this.flush();
  }

  filtered(ch) {
    if (!this.filter) return ch;
    const h = this.filter, hist = this.history, n = ch.length, k = TAPS - 1;
    const out = new Float32Array(n);
    for (let i = 0; i < n; i++) {
      let acc = 0;
      for (let j = 0; j < TAPS; j++) {
        const idx = i - j;
        acc += h[j] * (idx >= 0 ? ch[idx] : hist[k + idx]);
      }
      out[i] = acc;
    }
    // Keep the last TAPS-1 input samples for the next block.
    if (n >= k) hist.set(ch.subarray(n - k));
    else { hist.copyWithin(0, n); hist.set(ch, k - n); }
    return out;
  }

  process(inputs) {
    if (this.stopped) return false;
    const input = inputs[0];
    if (!input || input.length === 0) return true;
    const raw = input[0];
    if (this.ratio === 1) { // the browser already resampled to 16 kHz
      for (let i = 0; i < raw.length; i++) this.push(raw[i]);
      return true;
    }
    const ch = this.filtered(raw);
    // Linear interpolation of the band-limited signal down to 16 kHz.
    while (this.pos < ch.length) {
      const i = Math.floor(this.pos);
      const frac = this.pos - i;
      const a = i === 0 ? this.prev : ch[i - 1];
      const b = ch[i];
      this.push(a + (b - a) * frac);
      this.pos += this.ratio;
    }
    this.pos -= ch.length;
    this.prev = ch[ch.length - 1];
    return true;
  }
}

registerProcessor('pcm-recorder', PcmRecorder);
