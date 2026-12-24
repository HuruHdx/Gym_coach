import { useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Drawer } from "vaul";
import { motion } from "framer-motion";
import { Camera, Check, Trash2, Video, X } from "lucide-react";
import { BackButton } from "../components/BackButton";
import { CameraAngleGuideDrawer } from "../components/formCheck/CameraAngleGuideDrawer";
import { api, apiUrl, getToken } from "../lib/api";
import { hapticLight } from "../lib/native";
import { Spinner, toast } from "../feedback";
import { useSkinStore } from "../store/skin";

const GUIDE_KEY = "gym-form-check-guide-skip";
const MODES = [
  {
    id: "squat",
    label: "深蹲",
    hint: "推荐侧方 45°～90°，看深度与轨迹",
    angleTip: "推荐侧方 45°～90° 全身入镜（正面拍也可测对称与节奏，会自动跳过前后偏移项）",
  },
  {
    id: "deadlift",
    label: "硬拉",
    hint: "推荐侧方 45°～90°，看贴腿与起拉",
    angleTip: "推荐侧方 45°～90° 拍全杠铃与全身，手机放稳不晃动",
  },
  {
    id: "bench",
    label: "卧推",
    hint: "推荐侧方或前侧 45°，拍全杠铃片",
    angleTip: "推荐正侧或前侧 45° 拍全杠铃片与胸口；有保护者站后方也可自动锁定本人",
  },
  {
    id: "lat_pulldown",
    label: "高位下拉",
    hint: "推荐前侧 45°，看落点与后仰",
    angleTip: "推荐前侧 45°（斜前方）看下拉落点、手肘与后仰幅度；背面拍则自动切为双侧对称评估",
  },
] as const;

type ModeId = (typeof MODES)[number]["id"];

type TaskItem = {
  id: string;
  status: string;
  exercise_mode: string;
  exercise_name: string | null;
  weight_kg: number | null;
  created_at: string | null;
  precheck_level: string | null;
  error_message: string | null;
};

const MODE_LABEL: Record<string, string> = {
  squat: "深蹲",
  deadlift: "硬拉",
  bench: "卧推",
  lat_pulldown: "高位下拉",
};

function readGuideSkip(): boolean {
  try {
    return localStorage.getItem(GUIDE_KEY) === "1";
  } catch {
    return false;
  }
}

const MAX_BYTES = 150 * 1024 * 1024;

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

function statusLabel(status: string): string {
  return (
    {
      uploading: "未传完",
      queued: "排队中",
      running: "分析中",
      done: "已完成",
      rejected: "需重拍",
      failed: "失败",
    }[status] || status
  );
}

function statusBadgeClass(status: string): string {
  if (status === "done") return "bg-done-bg text-ok";
  if (status === "rejected" || status === "uploading") return "bg-warn/15 text-warn";
  if (status === "failed") return "bg-danger/15 text-danger";
  return "bg-[var(--accent-soft)] text-accent-text";
}

function formatLocalTime(iso: string | null): string {
  if (!iso) return "";
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return iso.replace("T", " ").replace("Z", "");
  const d = new Date(ms);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function apiErrorMessage(err: unknown): string {
  const raw = err instanceof Error ? err.message : String(err);
  const jsonStart = raw.indexOf("{");
  if (jsonStart >= 0) {
    try {
      const parsed = JSON.parse(raw.slice(jsonStart)) as { detail?: string };
      if (parsed.detail) return parsed.detail;
    } catch {
      /* ignore */
    }
  }
  return raw.replace(/^\d+:\s*/, "") || "上传失败，请稍后重试";
}

export function FormCheckPage() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const skin = useSkinStore((s) => s.skin);
  const fileRef = useRef<HTMLInputElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const activeTaskIdRef = useRef<string | null>(null);
  const [mode, setMode] = useState<ModeId | null>(null);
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

  const { data } = useQuery({
    queryKey: ["form-check-tasks"],
    queryFn: () => api<{ items: TaskItem[] }>("/api/form-check/tasks?limit=20"),
    refetchInterval: (query) => {
      const list = query.state.data?.items ?? [];
      const hasActive = list.some((it) => it.status === "queued" || it.status === "running");
      return hasActive ? 2000 : false;
    },
  });
  const items = data?.items ?? [];
  const selected = useMemo(
    () => (mode ? MODES.find((m) => m.id === mode) ?? null : null),
    [mode],
  );

  function startPick() {
    void hapticLight();
    setInlineError("");
    if (!selected) {
      toast.info("请先在上方选择这次要分析的动作");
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
      toast.err(apiErrorMessage(err));
    } finally {
      setDeletingId(null);
    }
  }

  async function onFile(file: File | undefined) {
    if (!file || !selected) return;
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    activeTaskIdRef.current = null;

    setInlineError("");
    setBusy(true);
    setUploadPct(null);
    setUploadDetail(`${file.name || "视频"} · ${formatMb(file.size)}`);
    setStage("正在检查视频…");

    try {
      if (!isSupportedVideo(file)) {
        reportFail("请选择 mp4、mov 或 webm 视频");
        return;
      }
      if (file.size > MAX_BYTES) {
        reportFail(
          `这段视频有 ${formatMb(file.size)}，超过 H5 150MB 上限，请先在相册裁短或降为 1080p`,
        );
        return;
      }

      setStage("正在读取视频时长…");
      const probed = await probeDuration(file);
      if (ctrl.signal.aborted) return;
      if (probed != null) {
        if (probed < 5) {
          reportFail(`视频约 ${Math.round(probed)} 秒，太短了，请拍完整的一组动作（5～60 秒）`);
          return;
        }
        if (probed > 60) {
          reportFail(`视频约 ${Math.round(probed)} 秒，超过 1 分钟，请先裁出这一组动作`);
          return;
        }
      }
      // 手机端个别编码（如 HEVC .mov）读不到元数据时长时，回落 15s 交由后端 ffmpeg 实测时长
      const durationSec = probed != null ? Number(probed.toFixed(2)) : 15;

      setStage(`正在申请上传「${selected.label}」…`);
      const weightKg = weight.trim() ? Number(weight) : null;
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
          weight_kg: Number.isFinite(weightKg) ? weightKg : null,
          theme: skin,
          filename: safeVideoFilename(file),
          file_size: file.size,
          duration_sec: durationSec,
          content_type: file.type || "video/mp4",
        }),
      });
      activeTaskIdRef.current = intent.task_id;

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
          setStage(`正在上传「${selected.label}」 ${pct}%`);
          setUploadDetail(`${formatMb(loaded)} / ${formatMb(total)}`);
        },
        ctrl.signal,
      );

      setUploadPct(100);
      setStage("上传完成，正在提交分析队列…");
      await api(`/api/form-check/tasks/${intent.task_id}/submit`, {
        method: "POST",
        signal: ctrl.signal,
      });
      activeTaskIdRef.current = null;
      await qc.invalidateQueries({ queryKey: ["form-check-tasks"] });
      toast.ok("已提交分析，马上出结果");
      navigate(`/training/form-check/${intent.task_id}`);
    } catch (err) {
      const aborted =
        ctrl.signal.aborted || (err instanceof DOMException && err.name === "AbortError");
      const orphanId = activeTaskIdRef.current;
      if (orphanId) {
        activeTaskIdRef.current = null;
        // 清理上传中断留下的 uploading 僵尸任务，同时释放后端并发锁
        void api(`/api/form-check/tasks/${orphanId}`, { method: "DELETE" })
          .then(() => qc.invalidateQueries({ queryKey: ["form-check-tasks"] }))
          .catch(() => {
            /* ignore */
          });
      }
      if (aborted) {
        toast.info("已取消上传");
      } else {
        reportFail(apiErrorMessage(err));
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
    <div className="flex min-h-full flex-col px-4 pb-6 pt-3">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <BackButton to="/training" />
          <div>
            <h1 className="font-display text-[24px] font-bold tracking-tight">动作分析</h1>
            <p className="text-[12px] text-muted">拍完一组，看次数、节奏和速度衰减</p>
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
          机位示例
        </button>
      </div>

      <section className="hero-glass mt-4 rounded-2xl p-3.5">
        <div className="flex items-center justify-between gap-2">
          <p className="text-[12px] font-semibold text-muted">
            第一步：选择本次动作模式
          </p>
          {selected ? (
            <span className="rounded-full bg-[var(--accent-soft)] px-2.5 py-0.5 text-[11px] font-bold text-accent-text">
              已选 · {selected.label}
            </span>
          ) : (
            <span className="text-[11px] font-medium text-warn">请先点选动作</span>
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
                  setMode(item.id);
                  setInlineError("");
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
        <label className="mt-3 block text-[12px] font-semibold text-muted">
          本组重量（可选）
          <input
            value={weight}
            disabled={busy}
            onChange={(e) => setWeight(e.target.value)}
            inputMode="decimal"
            placeholder="例如 80"
            className="mt-1 w-full rounded-xl border border-line bg-[var(--bg-elevated)] px-3 py-2.5 text-[16px] text-ink outline-none disabled:opacity-60"
          />
        </label>
        <button
          type="button"
          disabled={busy || !selected}
          onClick={startPick}
          className="cta-primary pressable mt-3 flex w-full items-center justify-center gap-2 rounded-full py-3 text-[15px] font-bold disabled:opacity-50"
        >
          {busy ? <Spinner size={16} /> : <Video className="h-4 w-4" />}
          {busy
            ? stage || "处理中…"
            : selected
              ? `拍摄或选择「${selected.label}」视频`
              : "请先选择上面的动作模式"}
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

        <p className="mt-2 text-center text-[11px] text-muted">时长 5～60 秒，体积不超过 150MB</p>
        <input
          ref={fileRef}
          type="file"
          accept="video/*,.mp4,.mov,.webm"
          className="sr-only"
          onChange={(e) => void onFile(e.target.files?.[0])}
        />
      </section>

      <section className="mt-4">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-[13px] font-bold text-ink">最近分析</h2>
          {items.length > 0 && (
            <span className="num text-[11px] text-muted">共 {items.length} 条</span>
          )}
        </div>
        <div className="mt-2 grid max-h-[360px] gap-2 overflow-y-auto overscroll-contain pr-0.5">
          {items.length === 0 && (
            <div className="smoked-glass rounded-2xl px-4 py-8 text-center text-[13px] text-muted">
              还没有分析记录。练完一组后，先在上面点选动作再上传即可。
            </div>
          )}
          {items.map((item, idx) => (
            <motion.div
              key={item.id}
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.18, delay: Math.min(idx, 6) * 0.04 }}
              onClick={() => navigate(`/training/form-check/${item.id}`)}
              role="button"
              tabIndex={0}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  navigate(`/training/form-check/${item.id}`);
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
                    <span className="num">{item.weight_kg}kg · </span>
                  ) : null}
                  {formatLocalTime(item.created_at)}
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
                className="pressable flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-muted hover:text-danger disabled:opacity-40"
                aria-label="删除这条记录"
              >
                <Trash2 className="h-4 w-4" />
              </button>
            </motion.div>
          ))}
        </div>
      </section>

      <Drawer.Root open={guideOpen} onOpenChange={setGuideOpen}>
        <Drawer.Portal>
          <Drawer.Overlay className="fixed inset-0 z-40 bg-[var(--mask)] backdrop-blur-md" />
          <Drawer.Content className="smoked-glass-float fixed inset-x-0 bottom-0 z-50 mx-auto flex max-w-md flex-col rounded-t-[28px] px-4 pb-[max(20px,env(safe-area-inset-bottom))] pt-3 outline-none">
            <Drawer.Handle className="mx-auto mb-3 h-1 w-10 rounded-full bg-[var(--handle-bg)]" />
            <Drawer.Title className="text-[17px] font-semibold text-[var(--text-primary)]">
              {selected ? `${selected.label} · 拍摄站位` : "拍摄站位"}
            </Drawer.Title>
            <Drawer.Description className="mt-1 text-[13px] text-[var(--text-secondary)]">
              {selected
                ? selected.angleTip
                : "选好黄金机位效果更全；其他角度系统也会自动识别并按可见维度分析。"}
            </Drawer.Description>
            <div className="smoked-glass mt-3 space-y-1.5 rounded-2xl px-3.5 py-3.5 text-[12px] leading-relaxed text-muted">
              <p>· <strong className="text-ink">时长限制</strong>：5～60 秒（只保留这一组完整动作即可）</p>
              <p>· <strong className="text-ink">体积限制</strong>：网页版 ≤ 150MB（手机 1080p/4K 拍一组 20～40 秒基本都能直接传）</p>
              <p>· <strong className="text-ink">机位提醒</strong>：横屏竖屏均可，手机架稳、光线均匀；单机位直传，系统会按画面角度自动适配可测指标</p>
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
              查看「{selected?.label ?? "各动作"}」拍摄角度示意图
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
              {selected ? `继续选择「${selected.label}」视频` : "继续选视频"}
            </button>
          </Drawer.Content>
        </Drawer.Portal>
      </Drawer.Root>

      {/* 四动作俯视拍摄角度示例图抽屉 */}
      <CameraAngleGuideDrawer
        open={angleGuideOpen}
        onOpenChange={setAngleGuideOpen}
        initialMode={mode}
        onPickMode={(picked) => {
          if (!busy) setMode(picked);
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
              (deleteTarget.status === "queued" || deleteTarget.status === "running")
                ? "取消并删除这次分析？"
                : "删除这条分析记录？"}
            </Drawer.Title>
            <Drawer.Description className="mt-1.5 text-[13px] leading-relaxed text-[var(--text-secondary)]">
              {deleteTarget
                ? `「${deleteTarget.exercise_name || MODE_LABEL[deleteTarget.exercise_mode] || "动作分析"}」删除后，对应的回放视频与教练诊断将一并清理，无法恢复。`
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
