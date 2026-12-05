// Microphone capture: resamples to 16 kHz mono PCM16 and posts ~100 ms chunks,
// with the chunk's loudness so the page can time "end of speech -> reply".
class CaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 16000;
    this.buffer = [];
    this.pos = 0;
    this.chunk = 1600; // 100 ms at 16 kHz
  }
  process(inputs) {
    const input = inputs[0] && inputs[0][0];
    if (!input) return true;
    // Linear-interpolating downsampler.
    while (this.pos < input.length) {
      const i = Math.floor(this.pos);
      const frac = this.pos - i;
      const a = input[i];
      const b = i + 1 < input.length ? input[i + 1] : a;
      this.buffer.push(a + (b - a) * frac);
      this.pos += this.ratio;
    }
    this.pos -= input.length;
    while (this.buffer.length >= this.chunk) {
      const frame = this.buffer.splice(0, this.chunk);
      const pcm = new Int16Array(frame.length);
      let sum = 0;
      for (let k = 0; k < frame.length; k++) {
        const s = Math.max(-1, Math.min(1, frame[k]));
        pcm[k] = s < 0 ? s * 0x8000 : s * 0x7fff;
        sum += s * s;
      }
      this.port.postMessage({ pcm: pcm.buffer, rms: Math.sqrt(sum / frame.length) }, [pcm.buffer]);
    }
    return true;
  }
}
registerProcessor("capture-processor", CaptureProcessor);
