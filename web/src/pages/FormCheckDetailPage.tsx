import { useEffect, useMemo, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion } from "framer-motion";
import { Drawer } from "vaul";
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  Circle,
  Film,
  RotateCcw,
  Sparkles,
  Trash2,
} from "lucide-react";
import { BackButton, goBackOr } from "../components/BackButton";
import { api, resolveMediaUrl } from "../lib/api";
import { MODE_LABEL, formCheckErrorMessage, viewLabel } from "../lib/formCheck";
import { hapticLight, saveOrShareMediaUrl } from "../lib/native";
import { PageState, Spinner, toast } from "../feedback";
import {
  formatDisplayWeight,
  usePreferencesStore,
  weightUnitLabel,
} from "../store/preferences";

type RepMetric = {
  index: number;
  eccentric_sec?: number | null;
  pause_sec?: number | null;
  concentric_sec?: number | null;
  concentric_speed?: number | null;
  eccentric_speed?: number | null;
  concentric_mps?: number | null;
  eccentric_mps?: number | null;
  peak_accel_mps2?: number | null;
};

type Detail = {
  id: string;
  status: string;
  exercise_mode: string;
  exercise_name: string | null;
  weight_kg: number | null;
  camera_view?: string | null;
  rendered_video_url: string | null;
  precheck_level: string | null;
  precheck_notes: string[];
  error_code?: string | null;
  error_message: string | null;
  suggested_mode?: "squat" | "deadlift" | "bench" | "lat_pulldown" | null;
  suggested_reason?: string | null;
  elapsed_ms?: number | null;
  created_at?: string | null;
  keyframes: { label: string; url: string }[];
  metrics: {
    rep_count?: number;
    reps?: RepMetric[];
    mean_eccentric_sec?: number | null;
    mean_pause_sec?: number | null;
    mean_concentric_sec?: number | null;
    mean_concentric_mps?: number | null;
    mean_eccentric_mps?: number | null;
    peak_accel_mps2?: number | null;
    velocity_loss_pct?: number;
    fatigue_band?: string;
    track?: string;
    camera_view?: string;
  };
  diagnosis: {
    headline?: string;
    summary?: string;
    load_decision?: string;
    highlights?: string[];
    cautions?: string[];
  } | null;
  progress: { pct: number; stage_label: string; queue_pos: number };
};

const BAND_LABEL: Record<string, string> = {
  reserve: "还有余量",
  moderate: "接近有效区",
  stimulus: "刺激到位",
  high: "比较吃力",
  near_failure: "接近力竭",
};

const KF_LABEL: Record<string, string> = {
  top: "顶部锁定",
  bottom: "最低点",
  lockout: "结束位",
  last: "末次对比",
  mid: "中间帧",
};

const SUGGEST_VIEW_OPTIONS: Record<
  string,
  readonly { id: "side" | "oblique" | "front" | "back"; label: string }[]
> = {
  squat: [
    { id: "side", label: "侧方视角" },
    { id: "front", label: "正背视角" },
  ],
  lat_pulldown: [
    { id: "oblique", label: "斜前视角" },
    { id: "back", label: "背面视角" },
  ],
};

const PIPELINE_STEPS = [
  { key: "queue", label: "视频校验与排队", minPct: 0, donePct: 18 },
  { key: "pose", label: "提取姿态与运动指标", minPct: 18, donePct: 65 },
  { key: "render", label: "生成分析回放视频", minPct: 65, donePct: 88 },
  { key: "ai", label: "生成教练诊断", minPct: 88, donePct: 100 },
] as const;

export function FormCheckDetailPage() {
  const { id = "" } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { weightUnit } = usePreferencesStore();
  const unitLabel = weightUnitLabel(weightUnit);
  const backTo =
    ((location.state as { from?: string } | null)?.from as string | undefined) ||
    "/training/form-check";
  const [deleting, setDeleting] = useState(false);
  const [savingVideo, setSavingVideo] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [confirmView, setConfirmView] = useState<"side" | "oblique" | "front" | "back" | null>(
    null,
  );
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [pendingStartMs, setPendingStartMs] = useState<number | null>(null);

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["form-check-task", id],
    queryFn: () => api<Detail>(`/api/form-check/tasks/${id}`),
    enabled: Boolean(id),
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === "queued" || status === "running" || status === "rendering" ? 1500 : false;
    },
  });

  // 详情状态变化时原地同步列表缓存，返回列表页既实时准确又零闪烁
  useEffect(() => {
    if (!data?.id) return;
    qc.setQueryData<{ items: Array<Record<string, unknown>> }>(
      ["form-check-tasks"],
      (prev) => {
        if (!prev?.items) return prev;
        let changed = false;
        const next = prev.items.map((it) => {
          if (it.id !== data.id) return it;
          if (
            it.status === data.status &&
            it.exercise_mode === data.exercise_mode &&
            it.exercise_name === data.exercise_name &&
            it.error_message === data.error_message
          ) {
            return it;
          }
          changed = true;
          return {
            ...it,
            status: data.status,
            exercise_mode: data.exercise_mode,
            exercise_name: data.exercise_name,
            precheck_level: data.precheck_level,
            error_message: data.error_message,
          };
        });
        return changed ? { ...prev, items: next } : prev;
      },
    );
  }, [
    qc,
    data?.id,
    data?.status,
    data?.exercise_mode,
    data?.exercise_name,
    data?.precheck_level,
    data?.error_message,
  ]);

  const videoUrl = resolveMediaUrl(data?.rendered_video_url);
  const posterUrl = resolveMediaUrl(data?.keyframes?.[0]?.url);
  const metrics = data?.metrics || {};
  const diagnosis = data?.diagnosis;
  const uploadAbandoned = Boolean(data && data.status === "uploading");
  const needsConfirm = Boolean(data && data.status === "needs_confirm");
  const isRendering = Boolean(data && data.status === "rendering");
  const hasPartialReport = Boolean(
    data &&
      (data.status === "done" ||
        isRendering ||
        (data.status === "running" && (Boolean(diagnosis) || metrics.rep_count != null))),
  );
  // 全页等待卡仅在「尚无任何可读结论/指标」的排队或前期分析阶段展示
  const pending = Boolean(
    data && (data.status === "queued" || data.status === "running") && !hasPartialReport,
  );
  const isActiveTask = Boolean(
    data &&
      (data.status === "queued" || data.status === "running" || data.status === "rendering"),
  );
  const failedOrRejected = Boolean(
    data && (data.status === "rejected" || data.status === "failed"),
  );
  const suggestedMode = data?.suggested_mode || null;
  const suggestedViewChoices = suggestedMode ? SUGGEST_VIEW_OPTIONS[suggestedMode] ?? null : null;

  const effectiveCameraView = data?.camera_view || metrics.camera_view || null;
  const headerViewText = viewLabel(data?.exercise_mode, effectiveCameraView);

  useEffect(() => {
    if (!needsConfirm || !suggestedMode) {
      setConfirmView(null);
      return;
    }
    const choices = SUGGEST_VIEW_OPTIONS[suggestedMode];
    if (!choices) {
      setConfirmView("side");
      return;
    }
    const detected = data?.camera_view || data?.metrics?.camera_view;
    const matched = choices.find((c) => c.id === detected);
    setConfirmView(matched ? matched.id : choices[0].id);
  }, [needsConfirm, suggestedMode, data?.camera_view, data?.metrics?.camera_view]);

  useEffect(() => {
    if (!isActiveTask) {
      setElapsedSec(0);
      return;
    }
    const createdMs = data?.created_at ? Date.parse(data.created_at) : Number.NaN;
    const baseMs = pendingStartMs ?? (Number.isFinite(createdMs) ? createdMs : Date.now());
    const tick = () => setElapsedSec(Math.max(0, Math.floor((Date.now() - baseMs) / 1000)));
    tick();
    const t = window.setInterval(tick, 1000);
    return () => window.clearInterval(t);
  }, [isActiveTask, data?.created_at, pendingStartMs]);

  const reps = metrics.reps ?? [];
  const maxRepSpeed = useMemo(() => {
    const vals = reps
      .map((r) => r.concentric_mps ?? r.concentric_speed ?? 0)
      .filter((v) => Number.isFinite(v) && v > 0);
    return vals.length > 0 ? Math.max(...vals) : 0;
  }, [reps]);
  const hasMps = useMemo(
    () => reps.some((r) => typeof r.concentric_mps === "number" && r.concentric_mps > 0),
    [reps],
  );
  const pct = Math.max(0, Math.min(100, data?.progress?.pct ?? 0));

  const title = useMemo(
    () => data?.exercise_name || "动作分析",
    [data?.exercise_name],
  );

  async function saveVideo() {
    if (!videoUrl || savingVideo) return;
    void hapticLight();
    const filename = `gymcoach-form-check-${id}.mp4`;
    setSavingVideo(true);
    try {
      const outcome = await saveOrShareMediaUrl(videoUrl, filename);
      if (outcome === "saved") {
        toast.ok("已开始保存");
      } else if (outcome === "shared") {
        toast.ok("已打开保存与分享");
      }
    } catch {
      toast.err("保存失败，请稍后重试");
    } finally {
      setSavingVideo(false);
    }
  }

  async function confirmAnalyze(useSuggested: boolean) {
    if (!id || !data || confirming) return;
    const targetMode = useSuggested && suggestedMode ? suggestedMode : data.exercise_mode;
    const targetName = useSuggested
      ? MODE_LABEL[targetMode] || targetMode
      : data.exercise_name || MODE_LABEL[targetMode] || targetMode;
    const targetView = useSuggested
      ? confirmView || (SUGGEST_VIEW_OPTIONS[targetMode]?.[0]?.id ?? "side")
      : data.camera_view || data.metrics?.camera_view || null;
    setConfirming(true);
    try {
      await api(`/api/form-check/tasks/${id}/confirm`, {
        method: "POST",
        body: JSON.stringify({
          exercise_mode: targetMode,
          exercise_name: targetName,
          camera_view: targetView,
          skip_mismatch_check: true,
        }),
      });
      setPendingStartMs(Date.now());
      await Promise.all([
        qc.invalidateQueries({ queryKey: ["form-check-task", id] }),
        qc.invalidateQueries({ queryKey: ["form-check-tasks"] }),
      ]);
      toast.ok(`已按「${targetName}」继续分析`);
    } catch (err) {
      toast.err(formCheckErrorMessage(err, "提交失败，请稍后重试"));
    } finally {
      setConfirming(false);
    }
  }

  async function deleteTask() {
    if (!id || deleting) return;
    setDeleting(true);
    try {
      await api(`/api/form-check/tasks/${id}`, { method: "DELETE" });
      qc.setQueryData<{ items: Array<{ id: string }> }>(["form-check-tasks"], (prev) =>
        prev ? { ...prev, items: prev.items.filter((x) => x.id !== id) } : prev,
      );
      await qc.invalidateQueries({ queryKey: ["form-check-tasks"] });
      toast.ok(isActiveTask ? "已取消并删除" : "已删除记录");
      goBackOr(navigate, backTo);
    } catch (err) {
      const msg = err instanceof Error ? err.message.replace(/^\d+:\s*/, "") : "操作失败，请稍后重试";
      toast.err(msg);
    } finally {
      setDeleting(false);
    }
  }

  if (isLoading) {
    return (
      <div className="px-4 pt-3">
        <PageState kind="loading" title="加载分析…" />
      </div>
    );
  }
  if (isError || !data) {
    return (
      <div className="px-4 pt-3">
        <BackButton variant="glass" to={backTo} />
        <PageState
          kind="error"
          title="记录不存在"
          action={
            <button
              type="button"
              className="pressable text-[13px] font-bold text-accent-text"
              onClick={() => void refetch()}
            >
              重试
            </button>
          }
        />
      </div>
    );
  }

  return (
    <div className="flex min-h-full flex-col pb-[max(28px,env(safe-area-inset-bottom))]">
      {/* 顶部统一吸顶导航栏 */}
      <header className="sticky top-0 z-20 flex items-center justify-between gap-2 bg-[var(--bg-canvas)] px-4 pb-2.5 pt-3">
        <div className="flex items-center gap-2.5">
          <BackButton variant="glass" to={backTo} />
          <div>
            <h1 className="font-display text-[18px] font-bold leading-tight text-ink">
              {title}
            </h1>
            <p className="text-[11px] text-muted">
              {data.weight_kg != null ? (
                <span className="num">
                  {formatDisplayWeight(data.weight_kg, weightUnit)}
                  {unitLabel} ·{" "}
                </span>
              ) : null}
              {headerViewText ? `${headerViewText} · ` : ""}
              {isRendering || (hasPartialReport && isActiveTask)
                ? "指标与结论已就绪 · 视频渲染中"
                : pending
                  ? "分析处理中"
                  : needsConfirm
                    ? "等待确认动作"
                    : uploadAbandoned
                      ? "上传未完成"
                      : data.status === "done"
                        ? "动作分析报告"
                        : data.status === "rejected"
                          ? "视频预检未通过"
                          : "分析异常"}
            </p>
          </div>
        </div>
        <button
          type="button"
          disabled={deleting}
          onClick={() => {
            void hapticLight();
            setConfirmDeleteOpen(true);
          }}
          className="smoked-glass pressable flex h-9 w-9 items-center justify-center rounded-full text-muted disabled:opacity-50"
          aria-label={isActiveTask ? "取消并删除" : "删除记录"}
        >
          <Trash2 className="h-4 w-4" />
        </button>
      </header>

      {/* 渐进式视频区域：渲染中展示首帧封面 + 实时渲染条，出片后原地平滑切入播放器 */}
      {hasPartialReport && (videoUrl || isActiveTask) && (
        <div className="px-4 pt-1">
          <AnimatePresence mode="wait">
            {videoUrl ? (
              <motion.div
                key="video-ready"
                initial={{ opacity: 0, scale: 0.985 }}
                animate={{ opacity: 1, scale: 1 }}
                exit={{ opacity: 0 }}
                transition={{ duration: 0.22 }}
                className="smoked-glass overflow-hidden rounded-2xl bg-black"
              >
                <video
                  key={videoUrl}
                  className="block max-h-[58dvh] w-full object-contain"
                  src={videoUrl}
                  poster={posterUrl || undefined}
                  preload="metadata"
                  controls
                  playsInline
                />
              </motion.div>
            ) : (
              <motion.div
                key="video-rendering"
                initial={{ opacity: 0, y: 6 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0 }}
                transition={{ duration: 0.2 }}
                className="smoked-glass relative overflow-hidden rounded-2xl bg-[var(--bg-elevated)]"
              >
                {posterUrl ? (
                  <img
                    src={posterUrl}
                    alt="关键帧预览"
                    className="block max-h-[42dvh] w-full object-contain opacity-45"
                  />
                ) : (
                  <div className="h-44 w-full" />
                )}
                <div className="absolute inset-0 flex flex-col items-center justify-center bg-[var(--mask)] px-5 text-center">
                  <div className="smoked-glass-float flex w-full max-w-[260px] flex-col items-center rounded-2xl px-4 py-3.5">
                    <div className="flex items-center gap-2 text-[13px] font-bold text-ink">
                      <Film className="h-4 w-4 text-accent-text" />
                      <span>回放视频渲染中</span>
                      <span className="num text-accent-text">{pct}%</span>
                    </div>
                    <div className="mt-2.5 h-1.5 w-full overflow-hidden rounded-full bg-[var(--bg-elevated)]">
                      <motion.div
                        className="h-full rounded-full bg-[var(--accent-primary)]"
                        initial={false}
                        animate={{ width: `${Math.max(12, pct)}%` }}
                        transition={{ duration: 0.35, ease: "easeOut" }}
                      />
                    </div>
                    <p className="mt-2 text-[11px] text-muted">
                      下方教练结论与核心数据已就绪，可先浏览
                    </p>
                  </div>
                </div>
              </motion.div>
            )}
          </AnimatePresence>
        </div>
      )}

      {/* 等待中：液态玻璃进度卡片 + 4 阶段步骤条 */}
      {pending && (
        <div className="px-4 pt-2">
          <section className="hero-glass rounded-2xl p-5">
            <div className="flex items-center justify-between gap-3">
              <div className="flex items-center gap-3">
                <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-[var(--accent-soft)] text-[var(--accent-primary)]">
                  <Spinner size={22} />
                </div>
                <div>
                  <p className="text-[16px] font-bold text-ink">
                    {data.progress?.stage_label || "正在准备分析"}
                  </p>
                  <p className="num mt-0.5 text-[12px] text-muted">
                    已等待 {elapsedSec}s
                    {data.status === "queued" && (data.progress?.queue_pos ?? 0) > 0
                      ? ` · 前方排队 ${data.progress.queue_pos} 位`
                      : " · 正在分析处理"}
                  </p>
                </div>
              </div>
              <span className="num text-[22px] font-extrabold text-accent-text">{pct}%</span>
            </div>

            <div className="mt-4 h-2 w-full overflow-hidden rounded-full bg-[var(--bg-elevated)]">
              <div
                className="h-full rounded-full bg-[var(--accent-primary)] transition-[width] duration-300"
                style={{ width: `${Math.max(6, pct)}%` }}
              />
            </div>

            <div className="mt-5 space-y-2.5">
              {PIPELINE_STEPS.map((step) => {
                const isDone = pct >= step.donePct;
                const isActive = !isDone && pct >= step.minPct;
                return (
                  <div
                    key={step.key}
                    className="flex items-center justify-between text-[13px]"
                  >
                    <div className="flex items-center gap-2.5">
                      {isDone ? (
                        <CheckCircle2 className="h-4 w-4 text-accent-text" />
                      ) : isActive ? (
                        <Spinner size={15} />
                      ) : (
                        <Circle className="h-4 w-4 text-muted/40" />
                      )}
                      <span
                        className={
                          isDone || isActive ? "font-semibold text-ink" : "text-muted"
                        }
                      >
                        {step.label}
                      </span>
                    </div>
                    <span className="text-[11px] text-muted">
                      {isDone ? "完成" : isActive ? "进行中" : "待处理"}
                    </span>
                  </div>
                );
              })}
            </div>

            <p className="mt-4 rounded-xl bg-[var(--bg-elevated)] px-3 py-2 text-[11px] leading-relaxed text-muted">
              分析通常耗时 20～40 秒，可先切回其他页面，完成后将在记录列表中展示。
            </p>

            <button
              type="button"
              disabled={deleting}
              onClick={() => {
                void hapticLight();
                setConfirmDeleteOpen(true);
              }}
              className="smoked-glass pressable mt-3 flex w-full items-center justify-center gap-1.5 rounded-full py-2.5 text-[13px] font-semibold text-muted disabled:opacity-50"
            >
              <Trash2 className="h-3.5 w-3.5" />
              {deleting ? "正在取消…" : "取消分析并删除"}
            </button>
          </section>
        </div>
      )}

      {/* 预检检测到动作不匹配：暂停确认（免重传，0 额外 LLM 消耗） */}
      {needsConfirm && (
        <div className="px-4 pt-2">
          <section className="hero-glass rounded-2xl p-5">
            <div className="flex items-start gap-3">
              <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-warn/15 text-warn">
                <AlertTriangle className="h-5 w-5" />
              </div>
              <div className="min-w-0 flex-1">
                <h2 className="text-[16px] font-bold text-ink">请确认分析动作</h2>
                <p className="mt-1.5 text-[13px] leading-relaxed text-ink">
                  {data.suggested_reason ||
                    data.error_message ||
                    (suggestedMode
                      ? `检测到视频动作更接近「${MODE_LABEL[suggestedMode] || suggestedMode}」（当前选择：${MODE_LABEL[data.exercise_mode] || data.exercise_mode}），可直接切换继续分析，无需重新上传。`
                      : "检测到视频与当前所选动作可能不一致，请确认继续方式。")}
                </p>
                <p className="mt-2 text-[12px] text-muted">
                  当前仅完成快速预检，尚未消耗当日分析额度。
                </p>
              </div>
            </div>

            {suggestedViewChoices && (
              <div className="mt-4 border-t border-line/50 pt-3">
                <p className="text-[12px] font-semibold text-muted">
                  切换后视角（{MODE_LABEL[suggestedMode || ""] || suggestedMode}）
                </p>
                <div className="mt-2 grid grid-cols-2 gap-2">
                  {suggestedViewChoices.map((opt) => {
                    const active = opt.id === confirmView;
                    return (
                      <button
                        key={opt.id}
                        type="button"
                        disabled={confirming}
                        onClick={() => {
                          setConfirmView(opt.id);
                          void hapticLight();
                        }}
                        className={`pressable rounded-xl px-3 py-2 text-center text-[13px] font-semibold transition-colors disabled:opacity-50 ${
                          active
                            ? "border-2 border-[var(--accent-primary)] bg-[var(--accent-soft)] text-accent-text"
                            : "smoked-glass border border-transparent text-ink"
                        }`}
                      >
                        {opt.label}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            <div className="mt-4 flex flex-col gap-2.5">
              {suggestedMode && (
                <button
                  type="button"
                  disabled={confirming || deleting}
                  onClick={() => {
                    void hapticLight();
                    void confirmAnalyze(true);
                  }}
                  className="cta-primary pressable flex w-full items-center justify-center gap-1.5 rounded-full py-3 text-[14px] font-bold disabled:opacity-50"
                >
                  {confirming ? <Spinner size={15} /> : null}
                  {confirming
                    ? "正在提交…"
                    : `按「${MODE_LABEL[suggestedMode] || suggestedMode}」继续分析`}
                </button>
              )}
              <button
                type="button"
                disabled={confirming || deleting}
                onClick={() => {
                  void hapticLight();
                  void confirmAnalyze(false);
                }}
                className="smoked-glass pressable flex w-full items-center justify-center rounded-full py-2.5 text-[13px] font-semibold text-ink disabled:opacity-50"
              >
                按原选「{MODE_LABEL[data.exercise_mode] || data.exercise_mode}」继续
              </button>
            </div>
          </section>
        </div>
      )}

      {/* 上传中断的僵尸记录：直接提示删除/重传，不再死等 */}
      {uploadAbandoned && (
        <div className="px-4 pt-2">
          <section className="hero-glass rounded-2xl p-5">
            <div className="flex items-start gap-3">
              <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-warn/15 text-warn">
                <AlertTriangle className="h-5 w-5" />
              </div>
              <div className="min-w-0 flex-1">
                <h2 className="text-[16px] font-bold text-ink">上传未完成</h2>
                <p className="mt-1.5 text-[13px] leading-relaxed text-muted">
                  网络中断或页面提前退出，未收到完整视频，请删除后重新上传。
                </p>
              </div>
            </div>
            <div className="mt-4 flex gap-2.5">
              <button
                type="button"
                disabled={deleting}
                onClick={() => {
                  void hapticLight();
                  setConfirmDeleteOpen(true);
                }}
                className="cta-primary pressable flex flex-1 items-center justify-center gap-1.5 rounded-full py-2.5 text-[14px] font-bold disabled:opacity-50"
              >
                <Trash2 className="h-4 w-4" />
                {deleting ? "删除中…" : "删除并重新上传"}
              </button>
            </div>
          </section>
        </div>
      )}

      {/* 预检退回 / 失败：紧凑清晰的操作卡（不再占 62% 空白，不重复文案） */}
      {failedOrRejected && (
        <div className="px-4 pt-2">
          <section className="hero-glass rounded-2xl p-5">
            <div className="flex items-start gap-3">
              <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-danger/15 text-danger">
                <AlertTriangle className="h-5 w-5" />
              </div>
              <div className="min-w-0 flex-1">
                <h2 className="text-[16px] font-bold text-ink">
                  {data.status === "rejected" ? "视频未通过预检" : "分析未完成"}
                </h2>
                <p className="mt-1.5 text-[13px] leading-relaxed text-ink">
                  {data.error_message || "视频画面暂不满足分析条件，请参考视角示例后重新上传"}
                </p>
                <p className="mt-2 text-[12px] text-muted">
                  {data.status === "rejected"
                    ? "本次分析额度已自动退还。"
                    : "分析异常，本次额度已自动退还，请稍后重试。"}
                </p>
              </div>
            </div>

            {data.precheck_notes?.length > 1 && (
              <ul className="mt-3 space-y-1 rounded-xl bg-[var(--bg-elevated)] px-3 py-2.5 text-[12px] text-muted">
                {data.precheck_notes.slice(1).map((note, idx) => (
                  <li key={idx}>· {note}</li>
                ))}
              </ul>
            )}

            <div className="mt-4 flex gap-2.5">
              <button
                type="button"
                onClick={() => {
                  void hapticLight();
                  navigate("/training/form-check");
                }}
                className="cta-primary pressable flex flex-1 items-center justify-center gap-1.5 rounded-full py-2.5 text-[14px] font-bold"
              >
                <RotateCcw className="h-4 w-4" />
                重新上传
              </button>
              <button
                type="button"
                disabled={deleting}
                onClick={() => {
                  void hapticLight();
                  setConfirmDeleteOpen(true);
                }}
                className="smoked-glass pressable rounded-full px-4 py-2.5 text-[13px] font-semibold text-muted disabled:opacity-50"
              >
                删除
              </button>
            </div>
          </section>
        </div>
      )}

      {/* 已完成：指标 + 关键帧 + 教练诊断 */}
      <div className="px-4 pt-3">
        {hasPartialReport &&
          data.precheck_notes?.length > 0 &&
          (data.precheck_level === "yellow" || (!videoUrl && data.status === "done")) && (
            <div className="smoked-glass mb-3 space-y-1.5 rounded-2xl px-3.5 py-2.5 text-[12px] leading-relaxed text-muted">
              {data.precheck_notes.map((note, idx) => (
                <div key={idx} className="flex items-start gap-2">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warn" />
                  <span>{note}</span>
                </div>
              ))}
            </div>
          )}

        {hasPartialReport && (
          <>
            {/* 1. AI 教练人话结论（首屏最核心：先出先读，支持渐进淡入） */}
            {diagnosis ? (
              <motion.section
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.22, ease: "easeOut" }}
                className="hero-glass rounded-2xl p-4"
              >
                <div className="flex items-center gap-1.5 text-[12px] font-semibold text-muted">
                  <Sparkles className="h-3.5 w-3.5 text-accent-text" />
                  <span>教练结论</span>
                </div>
                <h2 className="mt-1.5 text-[17px] font-bold leading-snug text-ink">
                  {diagnosis.headline}
                </h2>
                <p className="mt-1.5 text-[13px] leading-relaxed text-ink">
                  {diagnosis.summary}
                </p>
                {diagnosis.load_decision && (
                  <p className="mt-3 rounded-xl bg-[var(--accent-soft)] px-3 py-2.5 text-[13px] font-semibold leading-snug text-accent-text">
                    {diagnosis.load_decision}
                  </p>
                )}
                {((diagnosis.highlights && diagnosis.highlights.length > 0) ||
                  (diagnosis.cautions && diagnosis.cautions.length > 0)) && (
                  <div className="mt-3 space-y-2 border-t border-line/50 pt-3 text-[12px] leading-relaxed">
                    {diagnosis.highlights?.map((item, idx) => (
                      <div key={`h-${idx}`} className="flex items-start gap-2 text-muted">
                        <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ok" />
                        <span>{item}</span>
                      </div>
                    ))}
                    {diagnosis.cautions?.map((item, idx) => (
                      <div key={`c-${idx}`} className="flex items-start gap-2 text-ink">
                        <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warn" />
                        <span>{item}</span>
                      </div>
                    ))}
                  </div>
                )}
              </motion.section>
            ) : isActiveTask ? (
              <motion.section
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.2 }}
                className="hero-glass rounded-2xl p-4"
              >
                <div className="flex items-center gap-2 text-[13px] font-semibold text-muted">
                  <Spinner size={15} />
                  <span>正在生成教练诊断…</span>
                </div>
              </motion.section>
            ) : null}

            {/* 2. 极简核心数据卡（3 秒看完：次数 + 节奏 + 向心均速/停顿 + 速度衰减） */}
            <motion.section
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.22, delay: 0.05, ease: "easeOut" }}
              className="smoked-glass mt-3 rounded-2xl p-3.5"
            >
              <div className="grid grid-cols-3 gap-2">
                <Metric label="有效次数" value={metrics.rep_count ?? "—"} />
                <Metric
                  label="节奏 (离/向)"
                  value={
                    metrics.mean_eccentric_sec != null && metrics.mean_concentric_sec != null
                      ? `${metrics.mean_eccentric_sec.toFixed(1)}/${metrics.mean_concentric_sec.toFixed(1)}s`
                      : "—"
                  }
                />
                {metrics.mean_concentric_mps != null ? (
                  <Metric
                    label="向心均速"
                    value={`${metrics.mean_concentric_mps.toFixed(2)}m/s`}
                  />
                ) : (
                  <Metric
                    label="底部停顿"
                    value={
                      metrics.mean_pause_sec != null
                        ? `${metrics.mean_pause_sec.toFixed(1)}s`
                        : "—"
                    }
                  />
                )}
              </div>
              <div className="mt-3 flex items-end justify-between border-t border-line/60 pt-3">
                <div>
                  <p className="text-[11px] text-muted">速度衰减 (VL%)</p>
                  <p className="num text-[22px] font-extrabold leading-tight text-ink">
                    {metrics.velocity_loss_pct != null ? `${metrics.velocity_loss_pct}%` : "—"}
                  </p>
                </div>
                <span className="rounded-full bg-[var(--accent-soft)] px-3 py-1 text-[12px] font-bold text-accent-text">
                  {BAND_LABEL[metrics.fatigue_band || ""] ||
                    (metrics.velocity_loss_pct == null || (metrics.rep_count ?? 0) < 3
                      ? "样本不足"
                      : "已完成")}
                </span>
              </div>
            </motion.section>

            {/* 3. 默认折叠：逐次节奏明细与关键帧（想复盘细节时点开） */}
            {(reps.length > 0 || (data.keyframes && data.keyframes.length > 0)) && (
              <section className="smoked-glass mt-3 overflow-hidden rounded-2xl">
                <button
                  type="button"
                  onClick={() => {
                    void hapticLight();
                    setDetailsOpen((v) => !v);
                  }}
                  className="pressable flex w-full items-center justify-between gap-2 px-3.5 py-3 text-left"
                >
                  <div className="flex items-center gap-2">
                    <span className="text-[13px] font-bold text-ink">逐次明细与关键帧</span>
                    <span className="num rounded-full bg-[var(--bg-elevated)] px-2 py-0.5 text-[11px] text-muted">
                      {reps.length > 0 ? `${reps.length} 次` : ""}
                      {reps.length > 0 && data.keyframes?.length ? " · " : ""}
                      {data.keyframes?.length ? `${data.keyframes.length} 帧` : ""}
                    </span>
                  </div>
                  <ChevronDown
                    className={`h-4 w-4 text-muted transition-transform duration-200 ${
                      detailsOpen ? "rotate-180" : ""
                    }`}
                  />
                </button>

                {detailsOpen && (
                  <div className="space-y-4 border-t border-line/60 px-3.5 pb-3.5 pt-3">
                    {reps.length > 0 && (
                      <div>
                        <div className="flex items-center justify-between gap-2">
                          <p className="text-[11px] font-semibold text-muted">逐次节奏与向心速度</p>
                          <span className="text-[10px] text-muted">
                            {hasMps ? "按标准杠铃片估算" : "以最快一次为 100%"}
                          </span>
                        </div>
                        <div className="mt-2 space-y-1.5">
                          {reps.map((rep) => {
                            const spd = rep.concentric_mps ?? rep.concentric_speed ?? 0;
                            const pctBar =
                              maxRepSpeed > 0
                                ? Math.max(8, Math.round((spd / maxRepSpeed) * 100))
                                : 0;
                            const slow = pctBar > 0 && pctBar < 65;
                            return (
                              <div
                                key={rep.index}
                                className="rounded-xl bg-[var(--bg-elevated)] px-3 py-2"
                              >
                                <div className="flex items-center justify-between gap-2 text-[12px]">
                                  <span className="num font-bold text-ink">第 {rep.index} 次</span>
                                  <span className="num text-[11px] text-muted">
                                    离 {rep.eccentric_sec != null ? `${rep.eccentric_sec.toFixed(1)}s` : "—"}
                                    {" · "}停 {rep.pause_sec != null ? `${rep.pause_sec.toFixed(1)}s` : "—"}
                                    {" · "}向 {rep.concentric_sec != null ? `${rep.concentric_sec.toFixed(1)}s` : "—"}
                                  </span>
                                </div>
                                <div className="mt-1.5 flex items-center gap-2">
                                  <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-[var(--bg-canvas)]">
                                    <div
                                      className={`h-full rounded-full ${
                                        slow ? "bg-warn" : "bg-[var(--accent-primary)]"
                                      }`}
                                      style={{ width: `${pctBar}%` }}
                                    />
                                  </div>
                                  <span
                                    className={`num shrink-0 text-[11px] font-bold ${
                                      slow ? "text-warn" : "text-accent-text"
                                    }`}
                                  >
                                    {rep.concentric_mps != null
                                      ? `${rep.concentric_mps.toFixed(2)} m/s`
                                      : `${pctBar}%`}
                                  </span>
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    )}

                    {data.keyframes?.length > 0 && (
                      <div>
                        <p className="text-[11px] font-semibold text-muted">关键帧</p>
                        <div className="mt-2 grid grid-cols-3 gap-2">
                          {data.keyframes.map((kf) => (
                            <figure key={kf.url} className="overflow-hidden rounded-xl">
                              <img
                                src={resolveMediaUrl(kf.url)}
                                alt={KF_LABEL[kf.label] || kf.label}
                                className="aspect-[4/3] w-full rounded-lg bg-black/90 object-contain"
                              />
                              <figcaption className="mt-1 text-center text-[11px] text-muted">
                                {KF_LABEL[kf.label] || kf.label}
                              </figcaption>
                            </figure>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </section>
            )}

            {videoUrl && (
              <button
                type="button"
                disabled={savingVideo}
                onClick={() => void saveVideo()}
                className="cta-primary pressable mt-4 flex w-full items-center justify-center gap-2 rounded-full py-3 text-[15px] font-bold disabled:opacity-60"
              >
                {savingVideo ? <Spinner size={16} /> : null}
                {savingVideo ? "正在保存…" : "保存分析视频"}
              </button>
            )}
          </>
        )}
      </div>

      {/* 删除 / 取消二次确认抽屉 */}
      <Drawer.Root
        open={confirmDeleteOpen}
        onOpenChange={(open) => {
          if (!open && !deleting) setConfirmDeleteOpen(false);
        }}
      >
        <Drawer.Portal>
          <Drawer.Overlay className="fixed inset-0 z-40 bg-[var(--mask)] backdrop-blur-md" />
          <Drawer.Content className="smoked-glass-float fixed inset-x-0 bottom-0 z-50 mx-auto flex max-w-md flex-col rounded-t-[28px] px-4 pb-[max(20px,env(safe-area-inset-bottom))] pt-3 outline-none">
            <Drawer.Handle className="mx-auto mb-3 h-1 w-10 rounded-full bg-[var(--handle-bg)]" />
            <Drawer.Title className="text-[17px] font-bold text-[var(--text-primary)]">
              {isActiveTask ? "取消分析并删除？" : "删除分析记录？"}
            </Drawer.Title>
            <Drawer.Description className="mt-1.5 text-[13px] leading-relaxed text-[var(--text-secondary)]">
              {isActiveTask
                ? "取消后将终止本次后台分析并自动退还当日额度，记录不会保留。"
                : "删除后对应的回放视频、关键帧与诊断数据将同步清除且不可恢复。"}
            </Drawer.Description>
            <div className="mt-4 flex gap-2.5">
              <button
                type="button"
                disabled={deleting}
                onClick={() => setConfirmDeleteOpen(false)}
                className="smoked-glass pressable flex-1 rounded-full py-3 text-[14px] font-semibold text-ink disabled:opacity-50"
              >
                暂不删除
              </button>
              <button
                type="button"
                disabled={deleting}
                onClick={() => void deleteTask()}
                className="pressable flex-1 rounded-full bg-danger py-3 text-[14px] font-bold text-bg disabled:opacity-50"
              >
                {deleting ? "处理中…" : isActiveTask ? "确认取消并删除" : "确认删除"}
              </button>
            </div>
          </Drawer.Content>
        </Drawer.Portal>
      </Drawer.Root>
    </div>
  );
}

function Metric({ label, value }: { label: string; value: string | number }) {
  return (
    <div className="rounded-xl bg-[var(--bg-elevated)] px-2.5 py-2">
      <p className="truncate text-[11px] text-muted">{label}</p>
      <p className="num mt-0.5 whitespace-nowrap text-[16px] font-extrabold text-ink">{value}</p>
    </div>
  );
}
