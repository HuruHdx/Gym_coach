/**
 * /coach 语音输入前端录音与 16kHz 16-bit 单声道 WAV 编码：
 * - 统一在浏览器侧转为标准 16kHz/16-bit/mono WAV（剥去 44B 头即纯 PCM），
 *   消除 iOS Safari(mp4/aac) 与 Chrome(webm/opus) 差异，后端零 ffmpeg 依赖。
 * - 同时通过 AnalyserNode 实时回调 5 根归一化音量柱供液态玻璃声波条展示。
 * - 任意结束/取消/异常均严格释放全部 MediaStreamTrack 与 AudioContext，绝不遗留麦克风小红点。
 */

import { api } from "./api";

export const VOICE_MAX_SEC = 60;
export const VOICE_MIN_MS = 600;
const TARGET_SAMPLE_RATE = 16000;
const LEVEL_BAR_COUNT = 5;

export type VoiceRecordingResult = {
  blob: Blob;
  durationMs: number;
};

export type AsrTranscribeResponse = {
  text: string;
  duration_sec?: number;
  mock?: boolean;
};

function getAudioContextCtor(): typeof AudioContext | null {
  if (typeof window === "undefined") return null;
  const w = window as unknown as {
    AudioContext?: typeof AudioContext;
    webkitAudioContext?: typeof AudioContext;
  };
  return w.AudioContext || w.webkitAudioContext || null;
}

function getOfflineAudioContextCtor(): typeof OfflineAudioContext | null {
  if (typeof window === "undefined") return null;
  const w = window as unknown as {
    OfflineAudioContext?: typeof OfflineAudioContext;
    webkitOfflineAudioContext?: typeof OfflineAudioContext;
  };
  return w.OfflineAudioContext || w.webkitOfflineAudioContext || null;
}

function linearResampleMono(input: Float32Array, fromRate: number, toRate: number): Float32Array {
  if (fromRate === toRate || input.length === 0) return input;
  const ratio = fromRate / toRate;
  const outLen = Math.max(1, Math.round(input.length / ratio));
  const out = new Float32Array(outLen);
  for (let i = 0; i < outLen; i++) {
    const pos = i * ratio;
    const idx = Math.floor(pos);
    const frac = pos - idx;
    const s0 = input[idx] ?? 0;
    const s1 = input[Math.min(idx + 1, input.length - 1)] ?? s0;
    out[i] = s0 + (s1 - s0) * frac;
  }
  return out;
}

function mixToMono(buffer: AudioBuffer): Float32Array {
  const channels = buffer.numberOfChannels;
  if (channels <= 1) {
    return new Float32Array(buffer.getChannelData(0));
  }
  const len = buffer.length;
  const out = new Float32Array(len);
  for (let c = 0; c < channels; c++) {
    const data = buffer.getChannelData(c);
    for (let i = 0; i < len; i++) {
      out[i] += data[i] / channels;
    }
  }
  return out;
}

function encodeWav16kMono(samples: Float32Array, sampleRate = TARGET_SAMPLE_RATE): Blob {
  const numSamples = samples.length;
  const dataSize = numSamples * 2;
  const buffer = new ArrayBuffer(44 + dataSize);
  const view = new DataView(buffer);

  const writeStr = (offset: number, s: string) => {
    for (let i = 0; i < s.length; i++) {
      view.setUint8(offset + i, s.charCodeAt(i));
    }
  };

  writeStr(0, "RIFF");
  view.setUint32(4, 36 + dataSize, true);
  writeStr(8, "WAVE");
  writeStr(12, "fmt ");
  view.setUint32(16, 16, true); // PCM fmt chunk size
  view.setUint16(20, 1, true); // PCM format
  view.setUint16(22, 1, true); // Mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true); // byte rate
  view.setUint16(32, 2, true); // block align
  view.setUint16(34, 16, true); // bits per sample
  writeStr(36, "data");
  view.setUint32(40, dataSize, true);

  let offset = 44;
  for (let i = 0; i < numSamples; i++) {
    const clamped = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(offset, clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff, true);
    offset += 2;
  }

  return new Blob([buffer], { type: "audio/wav" });
}

async function decodeBlobTo16kMonoWav(rawBlob: Blob): Promise<Blob> {
  const AudioCtx = getAudioContextCtor();
  if (!AudioCtx) {
    throw new Error("当前浏览器不支持音频解码");
  }
  const arrayBuf = await rawBlob.arrayBuffer();
  const decodeCtx = new AudioCtx();
  try {
    const decoded = await decodeCtx.decodeAudioData(arrayBuf.slice(0));
    const OfflineCtx = getOfflineAudioContextCtor();
    if (OfflineCtx && decoded.sampleRate !== TARGET_SAMPLE_RATE) {
      try {
        const targetFrames = Math.max(1, Math.ceil(decoded.duration * TARGET_SAMPLE_RATE));
        const offline = new OfflineCtx(1, targetFrames, TARGET_SAMPLE_RATE);
        const src = offline.createBufferSource();
        src.buffer = decoded;
        src.connect(offline.destination);
        src.start(0);
        const rendered = await offline.startRendering();
        return encodeWav16kMono(rendered.getChannelData(0), TARGET_SAMPLE_RATE);
      } catch {
        // 回退纯 JS 线性重采样
      }
    }
    const mono = mixToMono(decoded);
    const resampled = linearResampleMono(mono, decoded.sampleRate, TARGET_SAMPLE_RATE);
    return encodeWav16kMono(resampled, TARGET_SAMPLE_RATE);
  } finally {
    await decodeCtx.close().catch(() => undefined);
  }
}

function pickSupportedMimeType(): string | undefined {
  if (typeof MediaRecorder === "undefined" || typeof MediaRecorder.isTypeSupported !== "function") {
    return undefined;
  }
  const candidates = [
    "audio/webm;codecs=opus",
    "audio/webm",
    "audio/mp4",
    "audio/ogg;codecs=opus",
  ];
  return candidates.find((t) => MediaRecorder.isTypeSupported(t));
}

function mapMicError(err: unknown): Error {
  const name = err instanceof Error ? err.name : "";
  if (name === "NotAllowedError" || name === "PermissionDeniedError") {
    return new Error("未获得麦克风权限，请在浏览器设置中允许麦克风访问");
  }
  if (name === "NotFoundError" || name === "DevicesNotFoundError") {
    return new Error("未检测到可用麦克风设备");
  }
  if (name === "NotReadableError" || name === "TrackStartError") {
    return new Error("麦克风正被其他应用占用，请关闭后重试");
  }
  return err instanceof Error ? err : new Error("无法启动录音，请稍后重试");
}

export class VoiceRecorder {
  private stream: MediaStream | null = null;
  private audioCtx: AudioContext | null = null;
  private analyser: AnalyserNode | null = null;
  private mediaRecorder: MediaRecorder | null = null;
  private chunks: Blob[] = [];
  private fallbackPcmChunks: Float32Array[] = [];
  private fallbackProcessor: ScriptProcessorNode | null = null;
  private fallbackSampleRate = 48000;
  private rafId: number | null = null;
  private startedAt = 0;
  private stopped = false;

  async start(onLevels?: (bars: number[]) => void): Promise<void> {
    if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
      const insecure =
        typeof window !== "undefined" &&
        window.isSecureContext === false &&
        window.location.hostname !== "localhost" &&
        window.location.hostname !== "127.0.0.1";
      throw new Error(
        insecure
          ? "当前非 HTTPS 连接，手机浏览器禁用麦克风；请改用 HTTPS 或本机 localhost 访问"
          : "当前浏览器不支持语音录制",
      );
    }

    // 允许同实例再次 start；必须在 getUserMedia 之前清零，
    // 以便授权弹窗期间 cancel() 能把 stopped 置 true 并在 await 后被检测到。
    this.stopped = false;
    this.chunks = [];
    this.fallbackPcmChunks = [];

    try {
      this.stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          channelCount: 1,
        },
      });
    } catch (e) {
      throw mapMicError(e);
    }

    // 授权弹窗期间若已 cancel / 切页：立刻停掉全部 track，绝不把 stopped 重置回 false
    if (this.stopped) {
      if (this.stream) {
        for (const track of this.stream.getTracks()) {
          try {
            track.stop();
          } catch {
            /* ignore */
          }
        }
        this.stream = null;
      }
      throw new Error("录音已取消");
    }

    this.startedAt = Date.now();

    const AudioCtx = getAudioContextCtor();
    if (AudioCtx) {
      try {
        const ctx = new AudioCtx();
        if (ctx.state === "suspended") {
          await ctx.resume().catch(() => undefined);
        }
        const source = ctx.createMediaStreamSource(this.stream);
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 128;
        analyser.smoothingTimeConstant = 0.75;
        source.connect(analyser);

        this.audioCtx = ctx;
        this.analyser = analyser;
        this.fallbackSampleRate = ctx.sampleRate || 48000;

        if (onLevels) {
          const data = new Uint8Array(analyser.frequencyBinCount);
          const tick = () => {
            if (this.stopped || !this.analyser) return;
            this.analyser.getByteFrequencyData(data);
            const bars: number[] = [];
            const usable = Math.min(data.length, 30);
            const step = Math.max(1, Math.floor(usable / LEVEL_BAR_COUNT));
            for (let i = 0; i < LEVEL_BAR_COUNT; i++) {
              let sum = 0;
              for (let j = 0; j < step; j++) {
                sum += data[i * step + j] || 0;
              }
              const avg = sum / step / 255;
              bars.push(Math.max(0.18, Math.min(1, avg * 1.85)));
            }
            onLevels(bars);
            this.rafId = window.requestAnimationFrame(tick);
          };
          this.rafId = window.requestAnimationFrame(tick);
        }
      } catch {
        // 音量可视化初始化失败不阻断录音
      }
    }

    if (typeof MediaRecorder !== "undefined") {
      try {
        const mimeType = pickSupportedMimeType();
        const rec = mimeType
          ? new MediaRecorder(this.stream, { mimeType })
          : new MediaRecorder(this.stream);
        rec.ondataavailable = (ev) => {
          if (ev.data && ev.data.size > 0) {
            this.chunks.push(ev.data);
          }
        };
        rec.start(200);
        this.mediaRecorder = rec;
        return;
      } catch {
        // 回落 Web Audio PCM 采集
      }
    }

    if (this.audioCtx) {
      const source = this.audioCtx.createMediaStreamSource(this.stream);
      const processor = this.audioCtx.createScriptProcessor(4096, 1, 1);
      const zeroGain = this.audioCtx.createGain();
      zeroGain.gain.value = 0;
      processor.onaudioprocess = (ev) => {
        if (this.stopped) return;
        this.fallbackPcmChunks.push(new Float32Array(ev.inputBuffer.getChannelData(0)));
      };
      source.connect(processor);
      processor.connect(zeroGain);
      zeroGain.connect(this.audioCtx.destination);
      this.fallbackProcessor = processor;
      return;
    }

    this.cleanup();
    throw new Error("当前浏览器不支持语音录制");
  }

  async stop(): Promise<VoiceRecordingResult> {
    if (this.stopped) {
      throw new Error("录音已结束");
    }
    this.stopped = true;
    const durationMs = Math.max(0, Date.now() - this.startedAt);

    if (this.rafId != null) {
      window.cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }

    let wavBlob: Blob;
    try {
      if (this.mediaRecorder) {
        const rec = this.mediaRecorder;
        const rawBlob = await new Promise<Blob>((resolve, reject) => {
          const mime = rec.mimeType || "audio/webm";
          rec.onerror = () => reject(new Error("录音中断，请重试"));
          rec.onstop = () => resolve(new Blob(this.chunks, { type: mime }));
          if (rec.state === "inactive") {
            resolve(new Blob(this.chunks, { type: mime }));
          } else {
            rec.stop();
          }
        });
        if (durationMs < VOICE_MIN_MS || rawBlob.size === 0) {
          throw new Error("说话时间太短，请靠近麦克风多说两句");
        }
        wavBlob = await decodeBlobTo16kMonoWav(rawBlob);
      } else {
        if (durationMs < VOICE_MIN_MS || this.fallbackPcmChunks.length === 0) {
          throw new Error("说话时间太短，请靠近麦克风多说两句");
        }
        const total = this.fallbackPcmChunks.reduce((acc, c) => acc + c.length, 0);
        const merged = new Float32Array(total);
        let offset = 0;
        for (const chunk of this.fallbackPcmChunks) {
          merged.set(chunk, offset);
          offset += chunk.length;
        }
        const resampled = linearResampleMono(merged, this.fallbackSampleRate, TARGET_SAMPLE_RATE);
        wavBlob = encodeWav16kMono(resampled, TARGET_SAMPLE_RATE);
      }
    } finally {
      this.cleanup();
    }

    return { blob: wavBlob, durationMs };
  }

  cancel(): void {
    this.stopped = true;
    if (this.mediaRecorder && this.mediaRecorder.state !== "inactive") {
      try {
        this.mediaRecorder.ondataavailable = null;
        this.mediaRecorder.onstop = null;
        this.mediaRecorder.onerror = null;
        this.mediaRecorder.stop();
      } catch {
        /* ignore */
      }
    }
    this.cleanup();
  }

  private cleanup(): void {
    if (this.rafId != null) {
      window.cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
    if (this.fallbackProcessor) {
      try {
        this.fallbackProcessor.disconnect();
      } catch {
        /* ignore */
      }
      this.fallbackProcessor = null;
    }
    if (this.stream) {
      for (const track of this.stream.getTracks()) {
        try {
          track.stop();
        } catch {
          /* ignore */
        }
      }
      this.stream = null;
    }
    if (this.audioCtx) {
      void this.audioCtx.close().catch(() => undefined);
      this.audioCtx = null;
    }
    this.analyser = null;
    this.mediaRecorder = null;
    this.chunks = [];
    this.fallbackPcmChunks = [];
  }
}

export async function transcribeVoiceAudio(
  wavBlob: Blob,
  opts?: { signal?: AbortSignal },
): Promise<AsrTranscribeResponse> {
  const fd = new FormData();
  fd.append("file", wavBlob, "voice.wav");
  return await api<AsrTranscribeResponse>("/api/chat/asr", {
    method: "POST",
    body: fd,
    signal: opts?.signal,
    timeoutMs: 25_000,
    timeoutMessage: "语音识别超时，请检查网络后重试",
  });
}
