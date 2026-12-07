const SAMPLE_TARGET = 16_000;
const PACKET_SAMPLES = 640;

class PcmCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.packet = new Int16Array(PACKET_SAMPLES);
    this.offset = 0;
    this.phase = 0;
    this.sum = 0;
    this.count = 0;
    this.energy = 0;
    this.port.onmessage = ({ data }) => {
      if (data === "flush") {
        if (this.offset) this.send();
        this.port.postMessage({ done: true });
      }
    };
  }

  send() {
    const pcm = this.offset === PACKET_SAMPLES ? this.packet : this.packet.slice(0, this.offset);
    this.port.postMessage({ pcm, level: Math.sqrt(this.energy / this.offset) }, [pcm.buffer]);
    this.packet = new Int16Array(PACKET_SAMPLES);
    this.offset = 0;
    this.energy = 0;
  }

  process(inputs) {
    const input = inputs[0]?.[0];
    if (!input) return true;
    for (const value of input) {
      this.sum += value;
      this.count += 1;
      this.phase += SAMPLE_TARGET;
      if (this.phase >= sampleRate) {
        const averaged = this.sum / this.count;
        this.energy += averaged * averaged;
        this.packet[this.offset++] = Math.round(Math.max(-32768, Math.min(32767, averaged * 32768)));
        this.phase -= sampleRate;
        this.sum = 0;
        this.count = 0;
        if (this.offset === PACKET_SAMPLES) this.send();
      }
    }
    return true;
  }
}

registerProcessor("interview-pcm", PcmCapture);
