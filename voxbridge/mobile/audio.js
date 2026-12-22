/* Pure mobile audio helpers, shared with the AudioWorklet. */
export const FRAME_SAMPLES = 320;
export const MAX_FRAMES = 200;  // four seconds, matching the desktop segmenter cap
export const MAX_PCM_BYTES = 128000;

export class Resampler {
  constructor(inputRate) {
    if (!Number.isFinite(inputRate) || inputRate < 16000 || inputRate > 192000) throw Error("Unsupported input sample rate");
    this.rate = inputRate; this.phase = 0; this.sum = 0; this.count = 0;
  }
  feed(input, emit) {
    for (const raw of input) {
      this.sum += Number.isFinite(raw) ? Math.max(-1, Math.min(1, raw)) : 0;
      this.count++; this.phase += 16000;
      if (this.phase >= this.rate) {
        this.phase -= this.rate;
        emit(Math.round(Math.max(-1, Math.min(1, this.sum / this.count)) * 32767));
        this.sum = 0; this.count = 0;
      }
    }
  }
}

export class Segmenter {
  constructor(threshold = 350) {
    this.threshold = threshold; this.frame = new Int16Array(FRAME_SAMPLES); this.index = 0;
    this.pre = []; this.frames = []; this.voiced = 0; this.quiet = 0;
  }
  sample(value, emit) {
    this.frame[this.index++] = value;
    if (this.index === FRAME_SAMPLES) {
      this.feed(this.frame, emit); this.frame = new Int16Array(FRAME_SAMPLES); this.index = 0;
    }
  }
  feed(frame, emit) {
    if (frame.length !== FRAME_SAMPLES) throw Error("Invalid frame");
    let energy = 0;
    for (const x of frame) energy += x * x;
    const active = Math.sqrt(energy / FRAME_SAMPLES) >= this.threshold;
    if (!this.frames.length) {
      if (!active) {
        this.pre.push(frame.slice()); if (this.pre.length > 5) this.pre.shift(); return;
      }
      this.frames = this.pre; this.pre = [];
    }
    this.frames.push(frame.slice()); this.voiced += Number(active); this.quiet = active ? 0 : this.quiet + 1;
    if (this.frames.length >= MAX_FRAMES || this.quiet >= 20) {
      if (this.voiced >= 8) {
        const bytes = new ArrayBuffer(this.frames.length * FRAME_SAMPLES * 2);
        const view = new DataView(bytes);
        let offset = 0;
        for (const samples of this.frames) for (const value of samples) { view.setInt16(offset, value, true); offset += 2; }
        emit(bytes);
      }
      this.frames = []; this.pre = []; this.voiced = 0; this.quiet = 0;
    }
  }
}

export function toBase64(bytes) {
  const view = new Uint8Array(bytes);
  if (!view.length || view.length > MAX_PCM_BYTES || view.length % 640) throw Error("Invalid phrase");
  let s = "";
  for (let i = 0; i < view.length; i += 8192) s += String.fromCharCode(...view.subarray(i, i + 8192));
  return btoa(s);
}

export function decodePCM(text) {
  if (typeof text !== "string" || text.length > 1066700) throw Error("Invalid audio response");
  const raw = atob(text);
  if (raw.length % 2 || raw.length > 800000) throw Error("Invalid audio response");
  const result = new Float32Array(raw.length / 2);
  for (let i = 0; i < result.length; i++) {
    let n = raw.charCodeAt(2 * i) | (raw.charCodeAt(2 * i + 1) << 8);
    if (n >= 32768) n -= 65536;
    result[i] = n / 32768;
  }
  return result;
}

export function route(source, target, mode) {
  if (!["en", "es"].includes(source) || !["en", "es"].includes(target) ||
      !["original", "captions", "translate", "normalize", "mute"].includes(mode) ||
      (mode === "translate" && source === target) || (mode === "normalize" && source !== target)) throw Error("Idiomas y ruta incompatibles");
  return {source, target, mode};
}

export const requiresInference = r => ["captions", "translate", "normalize"].includes(r.mode);
export const originalAudio = r => ["original", "captions"].includes(r.mode);
