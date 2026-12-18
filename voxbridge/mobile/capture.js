import {Resampler, Segmenter} from "./audio.js";
class Capture extends AudioWorkletProcessor {
  constructor() {
    super(); this.resampler = new Resampler(sampleRate); this.segmenter = new Segmenter();
    this.enabled = true;
    this.port.onmessage = event => { if (event.data === "stop") this.enabled = false; };
  }
  process(inputs) {
    if (!this.enabled) return false;
    const channel = inputs[0]?.[0];
    if (channel) this.resampler.feed(channel, value => this.segmenter.sample(value, bytes => this.port.postMessage(bytes, [bytes])));
    // Output intentionally remains silent. Only synthesized PCM reaches the send destination.
    return true;
  }
}
registerProcessor("vox-capture", Capture);
