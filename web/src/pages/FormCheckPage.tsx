import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Drawer } from "vaul";
import { Camera, Check, ChevronRight, Trash2, Upload, X } from "lucide-react";
import { BackButton } from "../components/BackButton";
import {
  CameraAngleGuideDrawer,
  type FormCheckModeId,
  type FormCheckViewId,
} from "../components/formCheck/CameraAngleGuideDrawer";
import { api, apiUrl, getToken } from "../lib/api";
import {
  MODE_LABEL,
  formCheckErrorMessage,
  formatFormCheckTime,
  statusBadgeClass,
  statusLabel,
  type FormCheckTaskItem,
} from "../lib/formCheck";
import { hapticLight } from "../lib/native";
import { Spinner, toast } from "../feedback";
import {
  formatDisplayWeight,
  usePreferencesStore,
  weightUnitLabel,
  type WeightUnit,
} from "../store/preferences";
import { useSkinStore } from "../store/skin";

const GUIDE_KEY = "gym-form-check-guide-skip";
const PENDING_UPLOAD_KEY = "gym-form-check-pending-upload";
const MAX_WEIGHT_KG = 600;
type ViewOption = {
  id: FormCheckViewId;
  label: string;
  desc: string;
  guideSummary: string;
};

type ModeConfig = {
  id: FormCheckModeId;
  label: string;
  hint: string;
  defaultView: FormCheckViewId;
  viewOptions?: readonly ViewOption[];
  guideSummary: string;
};

const MODES: readonly ModeConfig[] = [
  {
    id: "squat",
    label: "深蹲",
    hint: "深度 · 躯干角 · 重心轨迹",
    defaultView: "side",
    guideSummary: "侧方视角评估深度、躯干倾角与杠铃轨迹；正背视角评估双膝对齐与对称度。",
    viewOptions: [
      {
        id: "side",
        label: "侧方视角",
        desc: "深度 · 躯干角 · 垂直轨迹",
        guideSummary: "侧方视角重点评估下蹲深度、躯干前倾变化、膝角与杠铃垂直轨迹。",
      },
      {
        id: "front",
        label: "正背视角",
        desc: "膝踝对齐 · 双侧对称",
        guideSummary: "正背视角重点评估膝内扣趋势与骨盆/双肩水平对称度。",
      },
    ],
  },
  {
    id: "deadlift",
    label: "硬拉",
    hint: "贴腿轨迹 · 起拉同步",
    defaultView: "side",
    guideSummary: "侧方或斜前 45° 视角评估杠铃贴腿轨迹、起拉髋肩同步与下放控制。",
  },
  {
    id: "bench",
    label: "卧推",
    hint: "斜 J 轨迹 · 停顿与速度",
    defaultView: "side",
    guideSummary: "侧方或斜前 45° 视角评估杠铃斜 J 轨迹、触胸停顿与向心速度。",
  },
  {
    id: "lat_pulldown",
    label: "高位下拉",
    hint: "对称度 · 肘角 · 后仰控制",
    defaultView: "oblique",
    guideSummary: "斜前视角评估躯干后仰与下拉路线；背面视角评估双臂对称与肘部角度。",
    viewOptions: [
      {
        id: "oblique",
        label: "斜前视角",
        desc: "后仰幅度 · 肘角 · 下拉轨迹",
        guideSummary: "斜前 45° 视角重点评估躯干后仰幅度、肘部角度与下拉行程轨迹。",
      },
      {
        id: "back",
        label: "背面视角",
        desc: "双臂对称 · 肘角 · 高低肩",
        guideSummary: "背面视角重点评估左右肘角对称度、双肘高度差与双肩稳定性。",
      },
    ],
  },
];

type ModeId = FormCheckModeId;
type TaskItem = FormCheckTaskItem;

function readGuideSkip(): boolean {
  try {
    return localStorage.getItem(GUIDE_KEY) === "1";
  } catch {
    return false;
  }
}

function readPendingUploadId(): string | null {
  try {
    const val = localStorage.getItem(PENDING_UPLOAD_KEY);
    return val && val.trim() ? val.trim() : null;
  } catch {
    return null;
  }
}

function writePendingUploadId(taskId: string): void {
  try {
    localStorage.setItem(PENDING_UPLOAD_KEY, taskId);
  } catch {
    /* ignore */
  }
}

function clearPendingUploadId(): void {
  try {
    localStorage.removeItem(PENDING_UPLOAD_KEY);
  } catch {
    /* ignore */
  }
}

function isNotFoundError(err: unknown): boolean {
  const msg = err instanceof Error ? err.message : String(err);
  return /^404\b/.test(msg.trim()) || msg.includes("404:");
}

function parseWeightKgInput(
  rawText: string,
  unit: WeightUnit,
): { value: number | null; error?: string } {
  const trimmed = rawText.trim();
  if (!trimmed) return { value: null };
  const parsed = Number(trimmed);
  const kg = unit === "jin" ? parsed / 2 : parsed;
  if (!Number.isFinite(parsed) || parsed <= 0 || kg > MAX_WEIGHT_KG) {
    return {
      value: null,
      error:
        unit === "jin"
          ? "负重请填写 0～1200 斤之间的有效数字"
          : "负重请填写 0～600 kg 之间的有效数字",
    };
  }
  return { value: Math.round(kg * 100) / 100 };
}

const MAX_BYTES = 300 * 1024 * 1024;

function formatMb(bytes: number): string {
  return `${(bytes / (1024 * 1024)).toFixed(1)}MB`;
}

function isSupportedVideo(file: File): boolean {
  const name = (file.name || "").toLowerCase();
  const type = (file.type || "").toLowerCase();
  if (/\.(mp4|mov|webm|m4v)$/.test(name)) return true;
  if (
    type === "video/mp4" ||
    type === "video/quicktime" ||
    type === "video/webm" ||
    type === "video/x-m4v"
  ) {
    return true;
  }
  // 部分安卓相册返回无后缀文件名但 MIME 为 video/*
  if (!/\.[a-z0-9]{2,5}$/.test(name) && type.startsWith("video/")) return true;
  return false;
}

function safeVideoFilename(file: File): string {
  const name = (file.name || "").trim();
  if (/\.(mp4|mov|webm)$/i.test(name)) return name;
  const type = (file.type || "").toLowerCase();
  if (type.includes("quicktime")) return `${name || "clip"}.mov`;
  if (type.includes("webm")) return `${name || "clip"}.webm`;
  return `${name || "clip"}.mp4`;
}

/** 手机端探测视频时长：加 muted/playsInline + 4 秒超时兜底，绝不永久卡死 */
function probeDuration(file: File, timeoutMs = 4000): Promise<number | null> {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file);
    const video = document.createElement("video");
    let settled = false;

    const finish = (val: number | null) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      video.onloadedmetadata = null;
      video.ondurationchange = null;
      video.onerror = null;
      video.removeAttribute("src");
      try {
        video.load();
      } catch {
        /* ignore */
      }
      URL.revokeObjectURL(url);
      resolve(val);
    };

    const readDur = () => {
      const d = Number(video.duration);
      if (Number.isFinite(d) && d > 0) finish(d);
    };

    const timer = window.setTimeout(() => finish(null), timeoutMs);
    video.preload = "metadata";
    video.muted = true;
    video.playsInline = true;
    video.onloadedmetadata = readDur;
    video.ondurationchange = readDur;
    video.onerror = () => finish(null);
    video.src = url;
    try {
      video.load();
    } catch {
      /* ignore */
    }
  });
}

function putFileWithProgress(
  url: string,
  file: File,
  headers: Record<string, string>,
  onProgress: (loaded: number, total: number) => void,
  signal?: AbortSignal,
): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const onAbort = () => xhr.abort();
    if (signal) {
      if (signal.aborted) {
        reject(new DOMException("aborted", "AbortError"));
        return;
      }
      signal.addEventListener("abort", onAbort, { once: true });
    }
    const cleanup = () => {
      if (signal) signal.removeEventListener("abort", onAbort);
    };
    xhr.open("PUT", url, true);
    xhr.timeout = 120_000;
    for (const [k, v] of Object.entries(headers)) {
      xhr.setRequestHeader(k, v);
    }
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && e.total > 0) {
        onProgress(e.loaded, e.total);
      } else {
        onProgress(e.loaded, file.size || 1);
      }
    };
    xhr.onload = () => {
      cleanup();
      if (xhr.status >= 200 && xhr.status < 300) {
        onProgress(file.size, file.size);
        resolve();
      } else {
        reject(new Error(`${xhr.status}: ${xhr.responseText || "上传失败"}`));
      }
    };
    xhr.onabort = () => {
      cleanup();
      reject(new DOMException("aborted", "AbortError"));
    };
    xhr.onerror = () => {
      cleanup();
      reject(new Error("网络中断，视频上传失败，请确认手机与电脑在同一网络"));
    };
    xhr.ontimeout = () => {
      cleanup();
      reject(new Error("上传超时，请缩短视频或换更稳定的网络重试"));
    };
    xhr.send(file);
  });
}

export function FormCheckPage() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const skin = useSkinStore((s) => s.skin);
  const { weightUnit } = usePreferencesStore();
  const unitLabel = weightUnitLabel(weightUnit);
  const fileRef = useRef<HTMLInputElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const activeTaskIdRef = useRef<string | null>(null);
  const mountedRef = useRef(true);
  const [mode, setMode] = useState<ModeId | null>(null);
  const [cameraView, setCameraView] = useState<FormCheckViewId | null>(null);
  const [weight, setWeight] = useState("");
  const [guideOpen, setGuideOpen] = useState(false);
  const [neverGuide, setNeverGuide] = useState(false);
  const [busy, setBusy] = useState(false);
  const [stage, setStage] = useState("");
  const [uploadPct, setUploadPct] = useState<number | null>(null);
  const [uploadDetail, setUploadDetail] = useState("");
  const [inlineError, setInlineError] = useState("");
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [angleGuideOpen, setAngleGuideOpen] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<TaskItem | null>(null);

  async function cleanupAbandonedPendingUpload(): Promise<void> {
    const staleId = readPendingUploadId();
    if (!staleId || staleId === activeTaskIdRef.current) return;
    try {
      await api(`/api/form-check/tasks/${staleId}`, { method: "DELETE" });
      clearPendingUploadId();
      await qc.invalidateQueries({ queryKey: ["form-check-tasks"] });
    } catch (err) {
      // 404 说明后端已无该条，清掉本地标记；若是断网失败则保留标记待下次重试清理
      if (isNotFoundError(err)) {
        clearPendingUploadId();
      }
    }
  }

  useEffect(() => {
    mountedRef.current = true;
    void cleanupAbandonedPendingUpload();
    return () => {
      mountedRef.current = false;
    };
    // 仅在进入页面时回收上次划掉/断网残留的未完成上传任务
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const { data, isLoading } = useQuery({
    queryKey: ["form-check-tasks"],
    queryFn: () => api<{ items: TaskItem[] }>("/api/form-check/tasks?limit=50"),
    staleTime: 30_000,
    refetchOnWindowFocus: false,
    refetchInterval: (query) => {
      const list = query.state.data?.items ?? [];
      const hasActive = list.some(
        (it) => it.status === "queued" || it.status === "running" || it.status === "rendering",
      );
      return hasActive ? 2000 : false;
    },
  });
  const items = data?.items ?? [];
  const recentItems = items.slice(0, 3);
  const selected = useMemo(
    () => (mode ? MODES.find((m) => m.id === mode) ?? null : null),
    [mode],
  );
  const viewOptions = selected?.viewOptions ?? null;
  const effectiveView: FormCheckViewId | null = useMemo(() => {
    if (!selected) return null;
    if (!selected.viewOptions) return selected.defaultView;
    return cameraView && selected.viewOptions.some((v) => v.id === cameraView)
      ? cameraView
      : null;
  }, [selected, cameraView]);
  const selectedViewOption = useMemo(
    () => viewOptions?.find((v) => v.id === effectiveView) ?? null,
    [viewOptions, effectiveView],
  );
  const canUpload = Boolean(selected && effectiveView);

  function selectMode(nextMode: ModeId, presetView?: FormCheckViewId) {
    setMode(nextMode);
    setInlineError("");
    const cfg = MODES.find((m) => m.id === nextMode);
    if (!cfg?.viewOptions) {
      setCameraView(cfg?.defaultView ?? null);
      return;
    }
    if (presetView && cfg.viewOptions.some((v) => v.id === presetView)) {
      setCameraView(presetView);
    } else if (nextMode !== mode) {
      setCameraView(null);
    }
  }

  function startPick() {
    void hapticLight();
    setInlineError("");
    if (!selected) {
      toast.info("请先选择动作模式");
      return;
    }
    if (!effectiveView) {
      toast.info("请先选择视频视角");
      return;
    }
    const parsedWeight = parseWeightKgInput(weight, weightUnit);
    if (parsedWeight.error) {
      reportFail(parsedWeight.error);
      return;
    }
    if (!readGuideSkip()) {
      setGuideOpen(true);
      return;
    }
    fileRef.current?.click();
  }

  function confirmGuide() {
    if (neverGuide) {
      try {
        localStorage.setItem(GUIDE_KEY, "1");
      } catch {
        /* ignore */
      }
    }
    setGuideOpen(false);
    fileRef.current?.click();
  }

  function reportFail(msg: string) {
    setInlineError(msg);
    toast.err(msg);
  }

  function cancelUpload() {
    void hapticLight();
    abortRef.current?.abort();
  }

  function requestDeleteItem(e: React.MouseEvent, item: TaskItem) {
    e.stopPropagation();
    if (deletingId) return;
    void hapticLight();
    setDeleteTarget(item);
  }

  async function confirmDeleteItem() {
    if (!deleteTarget || deletingId) return;
    const taskId = deleteTarget.id;
    setDeletingId(taskId);
    try {
      await api(`/api/form-check/tasks/${taskId}`, { method: "DELETE" });
      await qc.invalidateQueries({ queryKey: ["form-check-tasks"] });
      toast.ok("已删除记录");
      setDeleteTarget(null);
    } catch (err) {
      toast.err(formCheckErrorMessage(err, "删除失败，请稍后重试"));
    } finally {
      setDeletingId(null);
    }
  }

  async function onFile(file: File | undefined) {
    if (!file || !selected || !effectiveView) return;
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    activeTaskIdRef.current = null;

    setInlineError("");
    setBusy(true);
    setUploadPct(null);
    setUploadDetail(`${file.name || "视频"} · ${formatMb(file.size)}`);
    setStage("正在校验视频…");

    try {
      if (!isSupportedVideo(file)) {
        reportFail("仅支持 mp4、mov 或 webm 格式视频");
        return;
      }
      if (file.size > MAX_BYTES) {
        reportFail(
          `视频体积 ${formatMb(file.size)}，超过 300MB 上限，请裁剪或降低分辨率后重试`,
        );
        return;
      }

      setStage("正在读取视频时长…");
      const probed = await probeDuration(file);
      if (ctrl.signal.aborted) return;
      if (probed != null) {
        if (probed < 5) {
          reportFail(`视频时长约 ${Math.round(probed)} 秒，需在 5～60 秒范围内`);
          return;
        }
        if (probed > 60) {
          reportFail(`视频时长约 ${Math.round(probed)} 秒，单次分析不超过 60 秒`);
          return;
        }
      }
      // 手机端个别编码（如 HEVC .mov）读不到元数据时长时，回落 15s 交由后端 ffmpeg 实测时长
      const durationSec = probed != null ? Number(probed.toFixed(2)) : 15;

      setStage(`正在创建「${selected.label}」分析任务…`);
      const parsedWeight = parseWeightKgInput(weight, weightUnit);
      if (parsedWeight.error) {
        reportFail(parsedWeight.error);
        return;
      }
      // 弱网断传后恢复网络重传时，先清掉上次未清理掉的 uploading 僵尸记录并释放锁
      await cleanupAbandonedPendingUpload();
      if (ctrl.signal.aborted) return;
      const intent = await api<{
        task_id: string;
        upload_url: string;
        upload_headers: Record<string, string>;
      }>("/api/form-check/upload-intent", {
        method: "POST",
        signal: ctrl.signal,
        body: JSON.stringify({
          exercise_mode: selected.id,
          exercise_name: selected.label,
          camera_view: effectiveView,
          weight_kg: parsedWeight.value,
          theme: skin,
          filename: safeVideoFilename(file),
          file_size: file.size,
          duration_sec: durationSec,
          content_type: file.type || "video/mp4",
        }),
      });
      activeTaskIdRef.current = intent.task_id;
      writePendingUploadId(intent.task_id);

      setStage(`正在上传「${selected.label}」视频…`);
      setUploadPct(0);
      const putUrl = intent.upload_url.startsWith("http")
        ? intent.upload_url
        : apiUrl(intent.upload_url);
      const headers: Record<string, string> = { ...(intent.upload_headers || {}) };
      if (!intent.upload_url.startsWith("http")) {
        const token = getToken();
        if (token) headers["Authorization"] = `Bearer ${token}`;
      }
      await putFileWithProgress(
        putUrl,
        file,
        headers,
        (loaded, total) => {
          const pct = Math.min(100, Math.max(0, Math.round((loaded / Math.max(1, total)) * 100)));
          setUploadPct(pct);
          setStage(`正在上传 ${pct}%`);
          setUploadDetail(`${formatMb(loaded)} / ${formatMb(total)}`);
        },
        ctrl.signal,
      );

      setUploadPct(100);
      setStage("正在提交分析队列…");
      await api(`/api/form-check/tasks/${intent.task_id}/submit`, {
        method: "POST",
        signal: ctrl.signal,
      });
      activeTaskIdRef.current = null;
      clearPendingUploadId();
      await qc.invalidateQueries({ queryKey: ["form-check-tasks"] });
      toast.ok("已提交分析");
      // 仅当用户仍停留在当前页时跳转，避免切去打卡后被强行拉走
      if (mountedRef.current) {
        navigate(`/training/form-check/${intent.task_id}`);
      }
    } catch (err) {
      const aborted =
        ctrl.signal.aborted || (err instanceof DOMException && err.name === "AbortError");
      const orphanId = activeTaskIdRef.current;
      if (orphanId) {
        activeTaskIdRef.current = null;
        // 清理上传中断留下的 uploading 僵尸任务；仅在成功/404 时才清本地标记，断网失败留待下次重传自清理
        void api(`/api/form-check/tasks/${orphanId}`, { method: "DELETE" })
          .then(() => {
            clearPendingUploadId();
            return qc.invalidateQueries({ queryKey: ["form-check-tasks"] });
          })
          .catch((delErr) => {
            if (isNotFoundError(delErr)) {
              clearPendingUploadId();
            }
          });
      }
      if (aborted) {
        toast.info("已取消上传");
      } else {
        reportFail(formCheckErrorMessage(err, "上传失败，请稍后重试"));
      }
    } finally {
      abortRef.current = null;
      setBusy(false);
      setStage("");
      setUploadPct(null);
      setUploadDetail("");
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  return (
    <div className="flex min-h-full flex-col px-4 pb-[max(28px,env(safe-area-inset-bottom))]">
      <header className="sticky top-0 z-20 -mx-4 flex items-center justify-between gap-2 bg-[var(--bg-canvas)] px-4 pb-2.5 pt-3">
        <div className="flex items-center gap-2">
          <BackButton variant="glass" to="/training" />
          <div>
            <h1 className="font-display text-[22px] font-bold leading-tight tracking-tight">
              动作分析
            </h1>
            <p className="text-[11.5px] text-muted">上传训练视频，评估动作质量与负荷状态</p>
          </div>
        </div>
        <button
          type="button"
          onClick={() => {
            void hapticLight();
            setAngleGuideOpen(true);
          }}
          className="smoked-glass pressable inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-[12px] font-semibold text-accent-text"
        >
          <Camera className="h-3.5 w-3.5" />
          视角参考
        </button>
      </header>

      <section className="hero-glass mt-2 rounded-2xl p-3.5">
        <div className="flex items-center justify-between gap-2">
          <p className="text-[12px] font-semibold text-muted">动作模式</p>
          {selected ? (
            <span className="rounded-full bg-[var(--accent-soft)] px-2.5 py-0.5 text-[11px] font-bold text-accent-text">
              {selected.label}
            </span>
          ) : (
            <span className="text-[11px] font-medium text-warn">必选</span>
          )}
        </div>
        <div className="mt-2 grid grid-cols-2 gap-2">
          {MODES.map((item) => {
            const active = item.id === mode;
            return (
              <button
                key={item.id}
                type="button"
                disabled={busy}
                onClick={() => {
                  selectMode(item.id);
                  void hapticLight();
                }}
                className={`pressable relative rounded-2xl px-3 py-2.5 text-left transition-colors disabled:opacity-60 ${
                  active
                    ? "border-2 border-[var(--accent-primary)] bg-[var(--accent-soft)]"
                    : "smoked-glass border border-transparent"
                }`}
              >
                {active && (
                  <span className="absolute right-2.5 top-2.5 flex h-5 w-5 items-center justify-center rounded-full bg-[var(--accent-primary)] text-accent-ink">
                    <Check className="h-3 w-3" strokeWidth={3} />
                  </span>
                )}
                <span
                  className={`block pr-6 text-[14px] font-bold ${
                    active ? "text-accent-text" : "text-ink"
                  }`}
                >
                  {item.label}
                </span>
                <span className="mt-0.5 block text-[11px] text-muted">{item.hint}</span>
              </button>
            );
          })}
        </div>

        {viewOptions && (
          <div className="mt-3 border-t border-line/50 pt-3">
            <div className="flex items-center justify-between gap-2">
              <p className="text-[12px] font-semibold text-muted">视频视角</p>
              {selectedViewOption ? (
                <span className="rounded-full bg-[var(--accent-soft)] px-2.5 py-0.5 text-[11px] font-bold text-accent-text">
                  {selectedViewOption.label}
                </span>
              ) : (
                <span className="text-[11px] font-medium text-warn">必选</span>
              )}
            </div>
            <div className="mt-2 grid grid-cols-2 gap-2">
              {viewOptions.map((opt) => {
                const active = opt.id === effectiveView;
                return (
                  <button
                    key={opt.id}
                    type="button"
                    disabled={busy}
                    onClick={() => {
                      setCameraView(opt.id);
                      setInlineError("");
                      void hapticLight();
                    }}
                    className={`pressable relative rounded-2xl px-3 py-2 text-left transition-colors disabled:opacity-60 ${
                      active
                        ? "border-2 border-[var(--accent-primary)] bg-[var(--accent-soft)]"
                        : "smoked-glass border border-transparent"
                    }`}
                  >
                    {active && (
                      <span className="absolute right-2.5 top-2 flex h-4 w-4 items-center justify-center rounded-full bg-[var(--accent-primary)] text-accent-ink">
                        <Check className="h-2.5 w-2.5" strokeWidth={3} />
                      </span>
                    )}
                    <span
                      className={`block pr-5 text-[13px] font-bold ${
                        active ? "text-accent-text" : "text-ink"
                      }`}
                    >
                      {opt.label}
                    </span>
                    <span className="mt-0.5 block text-[11px] text-muted">{opt.desc}</span>
                  </button>
                );
              })}
            </div>
          </div>
        )}

        <label className="mt-3 block text-[12px] font-semibold text-muted">
          负重 {unitLabel}（可选）
          <input
            value={weight}
            disabled={busy}
            onChange={(e) => {
              setWeight(e.target.value);
              if (inlineError) setInlineError("");
            }}
            inputMode="decimal"
            placeholder={weightUnit === "jin" ? "如 160" : "如 80"}
            className="mt-1 w-full rounded-xl border border-line bg-[var(--bg-elevated)] px-3 py-2.5 text-[16px] text-ink outline-none disabled:opacity-60"
          />
        </label>
        <button
          type="button"
          disabled={busy || !canUpload}
          onClick={startPick}
          className="cta-primary pressable mt-3 flex w-full items-center justify-center gap-2 rounded-full py-3 text-[15px] font-bold disabled:opacity-50"
        >
          {busy ? <Spinner size={16} /> : <Upload className="h-4 w-4" />}
          {busy
            ? stage || "处理中…"
            : !selected
              ? "请选择动作模式"
              : !effectiveView
                ? "请选择视频视角"
                : selectedViewOption
                  ? `上传「${selected.label} · ${selectedViewOption.label}」视频`
                  : `上传「${selected.label}」视频`}
        </button>

        {busy && (
          <div className="smoked-glass mt-3 rounded-2xl px-3.5 py-3">
            <div className="flex items-center justify-between gap-2 text-[12px]">
              <span className="font-semibold text-ink">{stage || "处理中…"}</span>
              <div className="flex items-center gap-2">
                {uploadPct != null ? (
                  <span className="num font-bold text-accent-text">{uploadPct}%</span>
                ) : null}
                <button
                  type="button"
                  onClick={cancelUpload}
                  className="pressable inline-flex items-center gap-0.5 rounded-full bg-[var(--bg-elevated)] px-2.5 py-1 text-[11px] font-semibold text-muted"
                >
                  <X className="h-3 w-3" />
                  取消
                </button>
              </div>
            </div>
            <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-[var(--bg-elevated)]">
              <div
                className="h-full rounded-full bg-[var(--accent-primary)] transition-[width] duration-200"
                style={{
                  width: `${uploadPct != null ? Math.max(4, uploadPct) : 24}%`,
                }}
              />
            </div>
            {uploadDetail && (
              <p className="num mt-1.5 truncate text-[11px] text-muted">{uploadDetail}</p>
            )}
          </div>
        )}

        {!busy && inlineError && (
          <div
            role="alert"
            className="mt-3 flex items-start justify-between gap-2 rounded-2xl border border-danger/30 bg-danger/10 px-3.5 py-2.5 text-[12px] leading-relaxed text-danger"
          >
            <span>{inlineError}</span>
            <button
              type="button"
              onClick={() => setInlineError("")}
              className="shrink-0 opacity-75"
              aria-label="关闭提示"
            >
              ✕
            </button>
          </div>
        )}

        <p className="mt-2 text-center text-[11px] text-muted">支持 5～60 秒视频，单文件不超过 300MB</p>
        <input
          ref={fileRef}
          type="file"
          accept="video/mp4,video/quicktime,video/webm,video/*,.mp4,.mov,.webm"
          className="sr-only"
          onChange={(e) => void onFile(e.target.files?.[0])}
        />
      </section>

      <section className="mt-4">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-[13px] font-bold text-ink">最近分析</h2>
          {items.length > 3 ? (
            <button
              type="button"
              onClick={() => {
                void hapticLight();
                navigate("/training/form-check/history");
              }}
              className="pressable inline-flex items-center gap-0.5 text-[12px] font-semibold text-accent-text"
            >
              查看全部（{items.length}）
              <ChevronRight className="h-3.5 w-3.5" />
            </button>
          ) : items.length > 0 ? (
            <span className="num text-[11px] text-muted">共 {items.length} 条</span>
          ) : null}
        </div>
        <div className="mt-2 grid gap-2">
          {!isLoading && items.length === 0 && (
            <div className="smoked-glass rounded-2xl px-4 py-8 text-center text-[13px] text-muted">
              暂无分析记录，选择动作并上传训练视频即可开始。
            </div>
          )}
          {recentItems.map((item) => (
            <div
              key={item.id}
              onClick={() =>
                navigate(`/training/form-check/${item.id}`, {
                  state: { from: "/training/form-check" },
                })
              }
              role="button"
              tabIndex={0}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  navigate(`/training/form-check/${item.id}`, {
                    state: { from: "/training/form-check" },
                  });
                }
              }}
              className="pressable smoked-glass flex cursor-pointer items-center justify-between gap-2 rounded-2xl px-3.5 py-3 text-left"
            >
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <p className="truncate text-[14px] font-bold text-ink">
                    {item.exercise_name || MODE_LABEL[item.exercise_mode] || "动作分析"}
                  </p>
                  <span
                    className={`shrink-0 rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${statusBadgeClass(item.status)}`}
                  >
                    {statusLabel(item.status)}
                  </span>
                </div>
                <p className="mt-1 text-[12px] text-muted">
                  {item.weight_kg != null ? (
                    <span className="num">
                      {formatDisplayWeight(item.weight_kg, weightUnit)}
                      {unitLabel} ·{" "}
                    </span>
                  ) : null}
                  {formatFormCheckTime(item.created_at)}
                </p>
                {item.error_message &&
                  (item.status === "rejected" || item.status === "failed") && (
                    <p className="mt-1 line-clamp-1 text-[11px] text-danger">
                      {item.error_message}
                    </p>
                  )}
              </div>
              <button
                type="button"
                disabled={deletingId === item.id}
                onClick={(e) => requestDeleteItem(e, item)}
                className="pressable flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-muted disabled:opacity-40"
                aria-label="删除记录"
              >
                <Trash2 className="h-4 w-4" />
              </button>
            </div>
          ))}
          {items.length > 3 && (
            <button
              type="button"
              onClick={() => {
                void hapticLight();
                navigate("/training/form-check/history");
              }}
              className="smoked-glass pressable mt-0.5 flex w-full items-center justify-center gap-1 rounded-2xl py-2.5 text-[12.5px] font-semibold text-accent-text"
            >
              查看全部 {items.length} 条分析记录
              <ChevronRight className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </section>

      <Drawer.Root open={guideOpen} onOpenChange={setGuideOpen}>
        <Drawer.Portal>
          <Drawer.Overlay className="fixed inset-0 z-40 bg-[var(--mask)] backdrop-blur-md" />
          <Drawer.Content className="smoked-glass-float fixed inset-x-0 bottom-0 z-50 mx-auto flex max-w-md flex-col rounded-t-[28px] px-4 pb-[max(20px,env(safe-area-inset-bottom))] pt-3 outline-none">
            <Drawer.Handle className="mx-auto mb-3 h-1 w-10 rounded-full bg-[var(--handle-bg)]" />
            <Drawer.Title className="text-[17px] font-semibold text-[var(--text-primary)]">
              {selected
                ? selectedViewOption
                  ? `${selected.label} · ${selectedViewOption.label}`
                  : `${selected.label} · 上传须知`
                : "上传须知"}
            </Drawer.Title>
            <Drawer.Description className="mt-1 text-[13px] text-[var(--text-secondary)]">
              {selectedViewOption?.guideSummary ??
                selected?.guideSummary ??
                "请确认视频画面清晰、主体完整入镜，以便准确提取姿态与节奏指标。"}
            </Drawer.Description>
            <div className="smoked-glass mt-3 space-y-1.5 rounded-2xl px-3.5 py-3.5 text-[12px] leading-relaxed text-muted">
              <p>· <strong className="text-ink">时长范围</strong>：5～60 秒（建议保留单组完整动作）</p>
              <p>· <strong className="text-ink">文件上限</strong>：不超过 300MB（支持 mp4 / mov / webm）</p>
              <p>· <strong className="text-ink">画面要求</strong>：横竖屏均可，保持画面稳定与光线充足</p>
            </div>
            <button
              type="button"
              onClick={() => {
                setGuideOpen(false);
                setAngleGuideOpen(true);
              }}
              className="smoked-glass pressable mt-3 flex w-full items-center justify-center gap-1.5 rounded-full py-2.5 text-[13px] font-semibold text-accent-text"
            >
              <Camera className="h-3.5 w-3.5" />
              查看「{selected?.label ?? "各动作"}」视角参考图
            </button>
            <label className="mt-3 flex items-center gap-2 text-[13px] text-muted">
              <input
                type="checkbox"
                checked={neverGuide}
                onChange={(e) => setNeverGuide(e.target.checked)}
              />
              不再提示
            </label>
            <button
              type="button"
              onClick={confirmGuide}
              className="cta-primary pressable mt-3 rounded-full py-3 text-[15px] font-bold"
            >
              选择视频文件
            </button>
          </Drawer.Content>
        </Drawer.Portal>
      </Drawer.Root>

      {/* 四动作视角参考图抽屉 */}
      <CameraAngleGuideDrawer
        open={angleGuideOpen}
        onOpenChange={setAngleGuideOpen}
        initialMode={mode}
        onPickMode={(picked, presetView) => {
          if (!busy) selectMode(picked, presetView);
        }}
      />

      {/* 删除二次确认抽屉 */}
      <Drawer.Root
        open={deleteTarget !== null}
        onOpenChange={(open) => {
          if (!open && !deletingId) setDeleteTarget(null);
        }}
      >
        <Drawer.Portal>
          <Drawer.Overlay className="fixed inset-0 z-40 bg-[var(--mask)] backdrop-blur-md" />
          <Drawer.Content className="smoked-glass-float fixed inset-x-0 bottom-0 z-50 mx-auto flex max-w-md flex-col rounded-t-[28px] px-4 pb-[max(20px,env(safe-area-inset-bottom))] pt-3 outline-none">
            <Drawer.Handle className="mx-auto mb-3 h-1 w-10 rounded-full bg-[var(--handle-bg)]" />
            <Drawer.Title className="text-[17px] font-bold text-[var(--text-primary)]">
              {deleteTarget &&
              (deleteTarget.status === "queued" ||
                deleteTarget.status === "running" ||
                deleteTarget.status === "rendering")
                ? "取消分析并删除？"
                : "删除分析记录？"}
            </Drawer.Title>
            <Drawer.Description className="mt-1.5 text-[13px] leading-relaxed text-[var(--text-secondary)]">
              {deleteTarget
                ? `删除「${deleteTarget.exercise_name || MODE_LABEL[deleteTarget.exercise_mode] || "动作分析"}」后，对应的回放视频与诊断数据将同步清除且不可恢复。`
                : ""}
            </Drawer.Description>
            <div className="mt-4 flex gap-2.5">
              <button
                type="button"
                disabled={Boolean(deletingId)}
                onClick={() => setDeleteTarget(null)}
                className="smoked-glass pressable flex-1 rounded-full py-3 text-[14px] font-semibold text-ink disabled:opacity-50"
              >
                暂不删除
              </button>
              <button
                type="button"
                disabled={Boolean(deletingId)}
                onClick={() => void confirmDeleteItem()}
                className="pressable flex-1 rounded-full bg-danger py-3 text-[14px] font-bold text-bg disabled:opacity-50"
              >
                {deletingId ? "删除中…" : "确认删除"}
              </button>
            </div>
          </Drawer.Content>
        </Drawer.Portal>
      </Drawer.Root>
    </div>
  );
}
