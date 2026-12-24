import { useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Drawer } from "vaul";
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  Circle,
  RotateCcw,
  Sparkles,
  Trash2,
} from "lucide-react";
import { BackButton } from "../components/BackButton";
import { api, resolveMediaUrl } from "../lib/api";
import { hapticLight, saveOrShareDataUrl } from "../lib/native";
import { PageState, Spinner, toast } from "../feedback";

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
  rendered_video_url: string | null;
  precheck_level: string | null;
  precheck_notes: string[];
  error_code?: string | null;
  error_message: string | null;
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
  bottom: "最低点",
  lockout: "结束位",
  last: "末次对比",
  mid: "中间帧",
};

const PIPELINE_STEPS = [
  { key: "queue", label: "视频校验与排队", minPct: 0, donePct: 18 },
  { key: "pose", label: "识别关键点与动作轨迹", minPct: 18, donePct: 65 },
  { key: "render", label: "渲染霓虹轨迹回放", minPct: 65, donePct: 88 },
  { key: "ai", label: "生成 AI 教练诊断", minPct: 88, donePct: 100 },
] as const;

export function FormCheckDetailPage() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [deleting, setDeleting] = useState(false);
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [elapsedSec, setElapsedSec] = useState(0);

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["form-check-task", id],
    queryFn: () => api<Detail>(`/api/form-check/tasks/${id}`),
    enabled: Boolean(id),
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === "queued" || status === "running" ? 1500 : false;
    },
  });

  const videoUrl = resolveMediaUrl(data?.rendered_video_url);
  const posterUrl = resolveMediaUrl(data?.keyframes?.[0]?.url);
  const uploadAbandoned = Boolean(data && data.status === "uploading");
  const pending = Boolean(data && (data.status === "queued" || data.status === "running"));
  const failedOrRejected = Boolean(
    data && (data.status === "rejected" || data.status === "failed"),
  );

  useEffect(() => {
    if (!pending) {
      setElapsedSec(0);
      return;
    }
    const createdMs = data?.created_at ? Date.parse(data.created_at) : Number.NaN;
    const baseMs = Number.isFinite(createdMs) ? createdMs : Date.now();
    const tick = () => setElapsedSec(Math.max(0, Math.floor((Date.now() - baseMs) / 1000)));
    tick();
    const t = window.setInterval(tick, 1000);
    return () => window.clearInterval(t);
  }, [pending, data?.created_at]);

  const metrics = data?.metrics || {};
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
  const diagnosis = data?.diagnosis;
  const pct = Math.max(0, Math.min(100, data?.progress?.pct ?? 0));

  const title = useMemo(
    () => data?.exercise_name || "动作分析",
    [data?.exercise_name],
  );

  async function saveVideo() {
    if (!videoUrl) return;
    try {
      const res = await fetch(videoUrl);
      const blob = await res.blob();
      const dataUrl = await blobToDataUrl(blob);
      await saveOrShareDataUrl(dataUrl, `gymcoach-form-check-${id}.mp4`);
      toast.ok("已开始保存回放");
    } catch {
      toast.err("保存失败，请稍后重试");
    }
  }

  async function deleteTask() {
    if (!id || deleting) return;
    setDeleting(true);
    try {
      await api(`/api/form-check/tasks/${id}`, { method: "DELETE" });
      await qc.invalidateQueries({ queryKey: ["form-check-tasks"] });
      toast.ok(pending ? "已取消并删除" : "已删除记录");
      navigate("/training/form-check", { replace: true });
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
        <BackButton to="/training/form-check" />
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
    <div className="flex min-h-full flex-col pb-8">
      {/* 顶部统一导航栏 */}
      <header className="flex items-center justify-between gap-2 px-4 pt-3 pb-2">
        <div className="flex items-center gap-2.5">
          <BackButton to="/training/form-check" />
          <div>
            <h1 className="font-display text-[18px] font-bold leading-tight text-ink">
              {title}
            </h1>
            <p className="text-[11px] text-muted">
              {data.weight_kg != null ? <span className="num">{data.weight_kg}kg · </span> : null}
              {pending
                ? "后台分析中"
                : uploadAbandoned
                  ? "上传未完成"
                  : data.status === "done"
                    ? "轨迹与诊断报告"
                    : data.status === "rejected"
                      ? "拍摄预检未通过"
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
          aria-label={pending ? "取消并删除" : "删除记录"}
        >
          <Trash2 className="h-4 w-4" />
        </button>
      </header>

      {/* 已完成：视频播放器（自适应横竖屏 + 首帧封面，杜绝刚出结果时白屏只剩播放键） */}
      {data.status === "done" && videoUrl && (
        <div className="px-4 pt-1">
          <div className="smoked-glass overflow-hidden rounded-2xl bg-black">
            <video
              key={videoUrl}
              className="block max-h-[58dvh] w-full object-contain"
              src={videoUrl}
              poster={posterUrl || undefined}
              preload="metadata"
              controls
              playsInline
            />
          </div>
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
                    {(data.progress?.queue_pos ?? 0) > 0
                      ? ` · 前方排队 ${data.progress.queue_pos} 位`
                      : " · 正在本机处理"}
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
              视频识别与轨迹渲染通常需要 20～40 秒。你可以先切回其他页面，处理完会自动出现在「最近分析」列表里。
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
              {deleting ? "正在取消…" : "选错动作了 / 取消并删除"}
            </button>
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
                <h2 className="text-[16px] font-bold text-ink">这条视频尚未完成上传</h2>
                <p className="mt-1.5 text-[13px] leading-relaxed text-muted">
                  可能中途退出页面或切了网络，后台没有收到完整视频。删掉这条记录重新选片即可。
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
                  {data.status === "rejected" ? "这段视频暂未通过预检" : "视频分析未完成"}
                </h2>
                <p className="mt-1.5 text-[13px] leading-relaxed text-ink">
                  {data.error_message || "这段视频暂时没法分析，请按侧身全身重新拍"}
                </p>
                <p className="mt-2 text-[12px] text-muted">
                  {data.status === "rejected"
                    ? "已自动退还本次额度，不扣今日次数。"
                    : "系统异常已自动退还本次额度，可重新上传试试。"}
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
                重新选一段视频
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
        {data.precheck_level === "yellow" && data.precheck_notes?.[0] && (
          <div className="smoked-glass mb-3 flex items-start gap-2 rounded-2xl px-3.5 py-2.5 text-[12px] leading-relaxed text-muted">
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-500" />
            <span>{data.precheck_notes[0]}</span>
          </div>
        )}

        {data.status === "done" && (
          <>
            {/* 1. AI 教练人话结论（首屏最核心：练到位没 + 下组怎么调） */}
            {diagnosis && (
              <section className="hero-glass rounded-2xl p-4">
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
                        <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-500" />
                        <span>{item}</span>
                      </div>
                    ))}
                  </div>
                )}
              </section>
            )}

            {/* 2. 极简核心数据卡（3 秒看完：次数 + 节奏 + 向心均速/停顿 + 速度衰减） */}
            <section className="smoked-glass mt-3 rounded-2xl p-3.5">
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
                  {BAND_LABEL[metrics.fatigue_band || ""] || "已完成"}
                </span>
              </div>
            </section>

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
                onClick={() => void saveVideo()}
                className="cta-primary pressable mt-4 w-full rounded-full py-3 text-[15px] font-bold"
              >
                保存回放到相册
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
              {pending ? "取消并删除这次分析？" : "删除这条分析记录？"}
            </Drawer.Title>
            <Drawer.Description className="mt-1.5 text-[13px] leading-relaxed text-[var(--text-secondary)]">
              {pending
                ? "取消后将终止本次后台分析，并自动退还今日额度，记录不会保留。"
                : "删除后对应的轨迹回放视频、关键帧与教练诊断将一并清除，无法恢复。"}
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
                {deleting ? "处理中…" : pending ? "确认取消并删除" : "确认删除"}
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

function blobToDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(blob);
  });
}
