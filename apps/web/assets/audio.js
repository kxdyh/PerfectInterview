export function pcmBase64(pcm) {
  return btoa(String.fromCharCode(...new Uint8Array(pcm.buffer, pcm.byteOffset, pcm.byteLength)));
}

export class InterviewAudio {
  constructor(onPlayback) {
    this.onPlayback = onPlayback;
    this.sources = new Set();
    this.playhead = 0;
    this.captureGeneration = 0;
  }

  async unlock() {
    this.context ||= new AudioContext({ latencyHint: "interactive", sampleRate: 48000 });
    if (this.context.state !== "running") await this.context.resume();
  }

  async startCapture(onFrame) {
    const generation = ++this.captureGeneration;
    const context = this.context;
    if (!navigator.mediaDevices?.getUserMedia || !context?.audioWorklet) {
      throw new Error("此浏览器无法采集麦克风。请用 Chrome 或 Edge 打开本机页面。");
    }
    await this.unlock();
    this.workletReady ||= context.audioWorklet
      .addModule(new URL("./pcm-worklet.js", import.meta.url))
      .catch((error) => { this.workletReady = null; throw error; });
    await this.workletReady;
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    if (generation !== this.captureGeneration) {
      stream.getTracks().forEach((track) => track.stop());
      return false;
    }
    let input, worklet, muted;
    try {
      input = context.createMediaStreamSource(stream);
      worklet = new AudioWorkletNode(context, "interview-pcm", { outputChannelCount: [1] });
      muted = context.createGain();
      muted.gain.value = 0;
      input.connect(worklet).connect(muted).connect(context.destination);
      const capture = { stream, input, worklet, muted, flush: null };
      this.capture = capture;
      worklet.port.onmessage = ({ data }) => {
        if (data.done) capture.flush?.();
        else onFrame(data.pcm, data.level);
      };
      return true;
    } catch (error) {
      input?.disconnect();
      worklet?.disconnect();
      muted?.disconnect();
      stream.getTracks().forEach((track) => track.stop());
      throw error;
    }
  }

  async stopCapture(flush = false) {
    this.captureGeneration += 1;
    const capture = this.capture;
    if (!capture) return;
    this.capture = null;
    try {
      if (flush) {
        await new Promise((resolve) => {
          const timer = setTimeout(resolve, 140);
          capture.flush = () => { clearTimeout(timer); resolve(); };
          capture.worklet.port.postMessage("flush");
        });
      }
    } finally {
      capture.worklet.port.onmessage = null;
      capture.worklet.port.close();
      capture.input.disconnect();
      capture.worklet.disconnect();
      capture.muted.disconnect();
      capture.stream.getTracks().forEach((track) => track.stop());
    }
  }

  play(encoded) {
    if (!this.context || !encoded) return;
    const data = atob(encoded);
    const length = Math.floor(data.length / 2);
    if (!length) return;
    const buffer = this.context.createBuffer(1, length, 24000);
    const floats = buffer.getChannelData(0);
    for (let index = 0; index < length; index += 1) {
      const sample = data.charCodeAt(index * 2) + 256 * data.charCodeAt(index * 2 + 1);
      floats[index] = (sample >= 32768 ? sample - 65536 : sample) / 32768;
    }
    const source = this.context.createBufferSource();
    source.buffer = buffer;
    source.connect(this.context.destination);
    source.onended = () => {
      this.sources.delete(source);
      source.disconnect();
      if (!this.sources.size) this.onPlayback(false);
    };
    if (!this.sources.size) this.onPlayback(true);
    this.sources.add(source);
    const now = this.context.currentTime;
    const next = this.playhead > now ? this.playhead : now + .035;
    source.start(next);
    this.playhead = next + buffer.duration;
  }

  stopPlayback() {
    for (const source of this.sources) {
      source.onended = null;
      source.stop();
      source.disconnect();
    }
    this.sources.clear();
    this.playhead = 0;
    this.onPlayback(false);
  }
}
