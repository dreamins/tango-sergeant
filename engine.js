// Web Audio playback: one context clock for music, voice and visuals (SPEC section 10).

import { packFetch } from "./packs.js?v=7c32153677e9";
import { planCues, TICK, tickTimes } from "./plan.js?v=7c32153677e9";

const DUCK = 10 ** (-8 / 20); // music 8 dB down under the voice
const ATTACK = 0.02;
const RELEASE = 0.25;
const PRE_ROLL = 3.0; // seconds of music before the first count-in

export class Engine {
  constructor() {
    this.ctx = null;
    this.buffers = new Map(); // url -> AudioBuffer
    this.sources = [];
    this.playing = false;
    this.onEnded = null;
    this.options = { tick: true, pan: true }; // SPEC section 10, rules 8 and 9
  }

  context() {
    if (!this.ctx) this.ctx = new AudioContext({ latencyHint: "interactive" });
    return this.ctx;
  }

  async buffer(url) {
    if (!this.buffers.has(url)) {
      const pending = packFetch(url) // a downloaded drill plays from the device
        .then((r) => {
          if (!r.ok) throw new Error(`${r.status} for ${url}`);
          return r.arrayBuffer();
        })
        .then((data) => this.context().decodeAudioData(data));
      this.buffers.set(url, pending);
      pending.catch(() => this.buffers.delete(url));
    }
    return this.buffers.get(url);
  }

  /**
   * Decode the music and every clip the plan needs; reports progress as 0..1.
   * `levels` is one level for all figures or an object figure id -> level.
   */
  async load(build, timeline, persona, levels, base, onProgress = () => {}, role = "leader", layer = "steps") {
    this.base = base;
    const cues = planCues(timeline, persona, levels, 0, role, layer);
    const ticks = tickTimes(timeline, levels, role);
    const urls = [`${base}${build.music}`, ...new Set(cues.map((c) => `${base}voice/${c.file}`))];
    let done = 0;
    await Promise.all(
      urls.map((u) =>
        this.buffer(u).then(() => onProgress(++done / urls.length)),
      ),
    );
    return { cues, ticks, music: await this.buffer(urls[0]) };
  }

  /**
   * Start playback at song time `from` (default: just before the first count-in), with
   * PRE_ROLL seconds of music before it. Returns the song time the music starts from.
   */
  /** The tick: a decaying low sine, the same as mix.tick_wave. */
  tickBuffer() {
    const ctx = this.context();
    if (!this.tick || this.tick.sampleRate !== ctx.sampleRate) {
      const n = Math.round(TICK.length * ctx.sampleRate);
      const buf = ctx.createBuffer(1, n, ctx.sampleRate);
      const d = buf.getChannelData(0);
      for (let i = 0; i < n; i++) {
        d[i] = TICK.level * Math.sin((2 * Math.PI * TICK.freq * i) / ctx.sampleRate) * Math.exp(-i / (TICK.decay * ctx.sampleRate));
      }
      this.tick = buf;
    }
    return this.tick;
  }

  /** Start a mono buffer at context time `when`, panned (equal power) unless pan is 0. */
  source(buf, when, pan) {
    const ctx = this.ctx;
    const s = ctx.createBufferSource();
    s.buffer = buf;
    if (pan && this.options.pan) {
      const p = ctx.createStereoPanner();
      p.pan.value = pan;
      s.connect(p);
      p.connect(ctx.destination);
    } else {
      s.connect(ctx.destination);
    }
    s.start(when);
    this.sources.push(s);
    return s;
  }

  /** The song time a run from `from` (null: the first count-in) starts its music at. */
  static startOf(timeline, from = null) {
    const first = timeline.events.find((e) => e.type === "count");
    return Math.max(0, (from ?? (first ? first.at : 0)) - PRE_ROLL);
  }

  /**
   * `when`: the context time at which the music's start is to play (two phones in sync start
   * together at one); null: at once. Started late, the run joins where the music is by then.
   */
  async play({ cues, ticks = [], music }, timeline, from = null, { when = null } = {}) {
    const ctx = this.context();
    await ctx.resume();
    this.stop();
    let offset = Engine.startOf(timeline, from);
    let t0 = when ?? ctx.currentTime + 0.25; // context time at which song time `offset` plays
    const late = ctx.currentTime + 0.05 - t0;
    if (late > 0) {
      offset += late;
      t0 += late;
    }
    this.late = Math.max(0, late);

    const gain = ctx.createGain();
    gain.connect(ctx.destination);
    const src = ctx.createBufferSource();
    src.buffer = music;
    src.connect(gain);
    src.start(t0, offset);
    src.onended = () => {
      if (this.music === src) {
        this.playing = false;
        if (this.onEnded) this.onEnded();
      }
    };
    this.music = src;
    this.sources = [src];

    const at = (songTime) => t0 + songTime - offset;
    for (const cue of cues) {
      if (cue.start < offset) continue;
      const buf = await this.buffer(this.voiceUrl(cue));
      this.source(buf, at(cue.start), cue.pan || 0); // rule 9: step calls lean to their foot
      gain.gain.setTargetAtTime(DUCK, at(cue.start), ATTACK);
      gain.gain.setTargetAtTime(1, at(cue.start + buf.duration), RELEASE);
    }
    if (this.options.tick) {
      // under the voice, ducking nothing: it marks "now"
      const tick = this.tickBuffer();
      for (const [time, pan] of ticks) if (time >= offset) this.source(tick, at(time), pan);
    }
    this.t0 = t0;
    this.offset = offset;
    this.gain = gain;
    this.playing = true;
    return offset;
  }

  /**
   * Fade the music out and stop everything at song time `songTime` (WHAT? pauses on a phrase
   * boundary). Resolves true when stopped there, false if playback was stopped or replaced first.
   */
  stopAt(songTime, fade = 0.4) {
    const ctx = this.ctx;
    if (!ctx || !this.playing) return Promise.resolve(false);
    const when = Math.max(ctx.currentTime + 0.05, this.t0 + songTime - this.offset);
    this.gain.gain.cancelScheduledValues(Math.max(ctx.currentTime, when - fade));
    this.gain.gain.setTargetAtTime(0, Math.max(ctx.currentTime, when - fade), fade / 3);
    const music = this.music;
    music.onended = null; // a pause is not the end of the drill
    for (const s of this.sources) {
      // voice clips that would start after the pause are not played
      try {
        s.stop(when);
      } catch {
        /* already stopped */
      }
    }
    return new Promise((resolve) => {
      setTimeout(
        () => {
          const same = this.music === music;
          if (same) this.stop();
          resolve(same);
        },
        (when - ctx.currentTime) * 1000 + 30,
      );
    });
  }

  /**
   * One clip during the run at song time `songTime` (or now, if that has passed), over the
   * music, ducking it ("Link lost" in a rest). Resolves false when not playing.
   */
  async clipAt(url, songTime) {
    if (!this.playing) return false;
    const buf = await this.buffer(url);
    if (!this.playing) return false;
    const when = Math.max(this.ctx.currentTime + 0.05, this.t0 + songTime - this.offset);
    this.source(buf, when, 0);
    this.gain.gain.setTargetAtTime(DUCK, when, ATTACK);
    this.gain.gain.setTargetAtTime(1, when + buf.duration, RELEASE);
    return true;
  }

  /** Play voice clips one after another without music (explanations). Resolves when done. */
  async playClips(urls, gap = 0.45) {
    const ctx = this.context();
    await ctx.resume();
    this.stop();
    const buffers = await Promise.all(urls.map((u) => this.buffer(u)));
    let t = ctx.currentTime + 0.1;
    for (const buf of buffers) {
      const s = ctx.createBufferSource();
      s.buffer = buf;
      s.connect(ctx.destination);
      s.start(t);
      this.sources.push(s);
      t += buf.duration + gap;
    }
    const token = (this.clipToken = {});
    await new Promise((resolve) => setTimeout(resolve, (t - ctx.currentTime) * 1000));
    return token === this.clipToken; // false if stopped or replaced meanwhile
  }

  voiceUrl(cue) {
    return `${this.base}voice/${cue.file}`;
  }

  stop() {
    for (const s of this.sources) {
      try {
        s.onended = null;
        s.stop();
      } catch {
        /* already stopped */
      }
    }
    this.sources = [];
    this.music = null;
    this.playing = false;
    this.clipToken = null;
  }

  /**
   * Song time currently reaching the listener's ears: the context's output timestamp
   * (or currentTime minus output latency) shifted by the user's calibration.
   */
  songTime(calibrationMs = 0) {
    const ctx = this.ctx;
    if (!ctx || !this.playing) return null;
    let audible;
    if (ctx.getOutputTimestamp) {
      const ts = ctx.getOutputTimestamp();
      audible = ts.contextTime + (performance.now() - ts.performanceTime) / 1000;
    } else {
      audible = ctx.currentTime - (ctx.outputLatency || ctx.baseLatency || 0);
    }
    return audible - this.t0 + this.offset - calibrationMs / 1000;
  }
}
