// Buffer small blocks locally. No network or speaker output.
class FamilyRecorder extends AudioWorkletProcessor {
  constructor() { super(); this.buffer = new Float32Array(2048); this.used = 0; }
  process(inputs) {
    const channel = inputs[0]?.[0];
    if (channel) for (const value of channel) {
      this.buffer[this.used++] = value;
      if (this.used === this.buffer.length) {
        this.port.postMessage(this.buffer);
        this.used = 0;
      }
    }
    return true;
  }
}
registerProcessor('family-recorder', FamilyRecorder);
