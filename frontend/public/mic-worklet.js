// Runs on the audio thread: microphone samples to 16 kHz, 16-bit PCM, in chunks of 100 ms.
class Mic extends AudioWorkletProcessor {
  constructor() {
    super();
    this.step = sampleRate / 16000;
    this.position = 0;
    this.chunk = new Int16Array(1600);
    this.filled = 0;
  }

  process(inputs) {
    const samples = inputs[0][0];
    if (!samples) return true;
    for (; this.position < samples.length; this.position += this.step) {
      // The average over one step, so high sounds do not turn into noise.
      const from = Math.floor(this.position);
      const to = Math.min(samples.length, Math.max(from + 1, Math.floor(this.position + this.step)));
      let sum = 0;
      for (let i = from; i < to; i += 1) sum += samples[i];
      this.chunk[this.filled++] = Math.max(-1, Math.min(1, sum / (to - from))) * 32767;
      if (this.filled === this.chunk.length) {
        this.port.postMessage(this.chunk.slice().buffer);
        this.filled = 0;
      }
    }
    this.position -= samples.length;
    return true;
  }
}

registerProcessor("mic", Mic);
