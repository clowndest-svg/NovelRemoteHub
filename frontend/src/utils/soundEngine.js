// Offline Web Audio API Tang Dynasty ambient soundscape + pentatonic transition chimes
class TangSoundEngine {
  constructor() {
    this.ctx = null;
    this.enabled = false;
    this.currentMood = null;
    this.ambientNodes = [];
  }

  init() {
    if (!this.ctx) {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (AudioCtx) {
        this.ctx = new AudioCtx();
      }
    }
    if (this.ctx && this.ctx.state === "suspended") {
      this.ctx.resume().catch(() => {});
    }
  }

  setEnabled(flag, mood = "winter_wind") {
    this.enabled = flag;
    if (!flag) {
      this.stopAmbient();
      return;
    }
    this.init();
    this.playAmbient(mood);
  }

  stopAmbient() {
    for (const node of this.ambientNodes) {
      try {
        if (node.stop) node.stop();
        if (node.disconnect) node.disconnect();
      } catch {}
    }
    this.ambientNodes = [];
    this.currentMood = null;
  }

  playAmbient(mood = "winter_wind") {
    if (!this.enabled) return;
    this.init();
    if (!this.ctx || this.currentMood === mood) return;
    this.stopAmbient();
    this.currentMood = mood;

    // Gentle filtered noise for wind / hearth / breeze
    const bufferSize = this.ctx.sampleRate * 2;
    const buffer = this.ctx.createBuffer(1, bufferSize, this.ctx.sampleRate);
    const data = buffer.getChannelData(0);
    let lastOut = 0.0;
    for (let i = 0; i < bufferSize; i++) {
      const white = Math.random() * 2 - 1;
      data[i] = (lastOut + 0.02 * white) / 1.02;
      lastOut = data[i];
      data[i] *= 2.5;
    }

    const noise = this.ctx.createBufferSource();
    noise.buffer = buffer;
    noise.loop = true;

    const filter = this.ctx.createBiquadFilter();
    const gain = this.ctx.createGain();

    if (mood === "hearth_fire") {
      filter.type = "bandpass";
      filter.frequency.value = 340;
      filter.Q.value = 1.1;
      gain.gain.value = 0.055;
    } else if (mood === "mystic_hum") {
      filter.type = "lowpass";
      filter.frequency.value = 210;
      gain.gain.value = 0.045;
      // Add subtle mystic drone
      const osc = this.ctx.createOscillator();
      const oscGain = this.ctx.createGain();
      osc.type = "sine";
      osc.frequency.value = 146.83; // D3
      oscGain.gain.value = 0.015;
      osc.connect(oscGain).connect(this.ctx.destination);
      osc.start();
      this.ambientNodes.push(osc, oscGain);
    } else {
      filter.type = "lowpass";
      filter.frequency.value = 420;
      gain.gain.value = 0.045;
    }

    noise.connect(filter).connect(gain).connect(this.ctx.destination);
    noise.start();
    this.ambientNodes.push(noise, filter, gain);
  }

  playPageChime(step = 0) {
    if (!this.enabled) return;
    this.init();
    if (!this.ctx) return;
    // Chinese pentatonic scale (Gong Shang Jiao Zhi Yu: D4, E4, F#4, A4, B4, D5)
    const scale = [293.66, 329.63, 369.99, 440.0, 493.88, 587.33];
    const freq = scale[step % scale.length];

    const now = this.ctx.currentTime;
    const osc = this.ctx.createOscillator();
    const gain = this.ctx.createGain();
    osc.type = "triangle";
    osc.frequency.setValueAtTime(freq, now);

    gain.gain.setValueAtTime(0.001, now);
    gain.gain.exponentialRampToValueAtTime(0.05, now + 0.04);
    gain.gain.exponentialRampToValueAtTime(0.0008, now + 0.9);

    osc.connect(gain).connect(this.ctx.destination);
    osc.start(now);
    osc.stop(now + 0.95);
  }

  playCompletionFanfare() {
    this.init();
    if (!this.ctx) return;
    const notes = [293.66, 369.99, 440.0, 587.33];
    notes.forEach((freq, idx) => {
      const now = this.ctx.currentTime + idx * 0.12;
      const osc = this.ctx.createOscillator();
      const gain = this.ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(freq, now);
      gain.gain.setValueAtTime(0.001, now);
      gain.gain.exponentialRampToValueAtTime(0.07, now + 0.03);
      gain.gain.exponentialRampToValueAtTime(0.0008, now + 0.8);
      osc.connect(gain).connect(this.ctx.destination);
      osc.start(now);
      osc.stop(now + 0.85);
    });
  }
}

export const soundEngine = new TangSoundEngine();
