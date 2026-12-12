// AudioWorklet: microphone (any sample rate) -> 16 kHz mono PCM16, posted in 20 ms frames
// together with the frame's RMS level (int16 scale) for voice activity detection.
class MicCapture extends AudioWorkletProcessor {
  constructor(options) {
    super();
    this.target = (options.processorOptions && options.processorOptions.targetRate) || 16000;
    this.ratio = sampleRate / this.target;
    this.frame = new Int16Array(this.target / 50); // 20 ms
    this.fill = 0;
    // Read position in the virtual buffer [prev, ...input]: index 0 is the last sample of
    // the previous block, index k is input[k - 1].
    this.pos = 1;
    this.prev = 0;
  }

  process(inputs) {
    const input = inputs[0] && inputs[0][0];
    if (!input) return true;
    while (this.pos < input.length) {
      const i = Math.floor(this.pos);
      const frac = this.pos - i;
      const a = i === 0 ? this.prev : input[i - 1];
      const b = input[i];
      const v = Math.max(-1, Math.min(1, a + (b - a) * frac));
      this.frame[this.fill++] = v < 0 ? v * 0x8000 : v * 0x7fff;
      if (this.fill === this.frame.length) {
        let sum = 0;
        for (let k = 0; k < this.frame.length; k++) sum += this.frame[k] * this.frame[k];
        const rms = Math.sqrt(sum / this.frame.length);
        const out = this.frame.slice();
        this.port.postMessage({ pcm: out.buffer, rms }, [out.buffer]);
        this.fill = 0;
      }
      this.pos += this.ratio;
    }
    this.pos -= input.length;
    this.prev = input[input.length - 1];
    return true;
  }
}

registerProcessor("mic-capture", MicCapture);
