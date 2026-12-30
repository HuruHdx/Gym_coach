import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion } from "framer-motion";
import { Drawer } from "vaul";
import { ChevronLeft, ChevronRight, Download, ImageIcon, MessageSquare } from "lucide-react";
import { BackButton } from "../components/BackButton";
import { toPng } from "html-to-image";
import { BODY_MUSCLES, BodyAnatomySvg, type BodyFace, type BodyMuscle } from "../components/BodyAnatomySvg";
import { ReportPoster } from "../components/ReportPoster";
import { api, fetchPeriodReport, resetCoachChat } from "../lib/api";
import { saveOrShareDataUrl } from "../lib/native";
import { feedbackError, toast } from "../feedback";
import { usePreferencesStore, weightUnitLabel } from "../store/preferences";
import type { TrainingSession } from "../types";

const PILL_SPRING = { type: "spring" as const, stiffness: 420, damping: 32 };

export function TrainingReportPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const qc = useQueryClient();
  const { weightUnit } = usePreferencesStore();
  const unitLabel = weightUnitLabel(weightUnit);
  const weightFactor = weightUnit === "jin" ? 2 : 1;
  const initialPeriod = searchParams.get("period") === "month" ? "month" : "week";
  const [period, setPeriod] = useState<"week" | "month">(initialPeriod);
  const [offset, setOffset] = useState(0);
  const [face, setFace] = useState<BodyFace>("front");
  const [saving, setSaving] = useState(false);
  const [polls, setPolls] = useState(0);
  const [retrying, setRetrying] = useState(false);
  const [posterOpen, setPosterOpen] = useState(false);
  const reportRef = useRef<HTMLDivElement>(null);

  const { data: report, isLoading, isFetching, dataUpdatedAt } = useQuery({
    queryKey: ["training-report", period, offset],
    queryFn: () => fetchPeriodReport(period, offset),
    staleTime: 60_000,
    refetchInterval: (query) => {
      const status = query.state.data?.ai_status;
      if (status === "pending" && polls < 12) return 1500;
      return false;
    },
  });

  useEffect(() => {
    setPolls(0);
  }, [period, offset]);

  useEffect(() => {
    if (report?.ai_status === "pending") setPolls((n) => n + 1);
  }, [dataUpdatedAt, report?.ai_status]);

  async function regenerateDiagnosis() {
    setRetrying(true);
    setPolls(0);
    try {
      const next = await fetchPeriodReport(period, offset, true);
      qc.setQueryData(["training-report", period, offset], next);
    } catch (e) {
      toast.err(feedbackError(e));
    } finally {
      setRetrying(false);
    }
  }

  const { data: sessions = [] } = useQuery({
    queryKey: ["training-sessions", "records-150"],
    queryFn: () => api<TrainingSession[]>("/api/training/sessions?limit=150&exclude_rest=true"),
  });

  const periodVolumeKg = useMemo(() => {
    if (!report) return 0;
    let total = 0;
    for (const s of sessions) {
      if ((s.status !== "done" && s.status !== "active") || s.source === "rest") continue;
      if (s.session_date < report.start_date || s.session_date > report.end_date) continue;
      for (const set of s.sets) {
        if (!set.completed || set.is_warmup) continue;
        const w = set.actual_weight ?? set.target_weight ?? 0;
        const r = set.actual_reps ?? 0;
        if (w > 0 && r > 0) total += w * r;
      }
    }
    return Math.round(total);
  }, [report, sessions]);

  const sortedMuscles = useMemo(() => {
    const rows = report?.muscle_pulse || [];
    const list = BODY_MUSCLES.map((m) => {
      const hit = rows.find((r) => r.muscle === m);
      const count = hit
        ? ((hit as unknown as { count_period?: number }).count_period ?? hit.count_30d ?? 0)
        : 0;
      return { muscle: m, count };
    });
    const maxCount = Math.max(1, ...list.map((i) => i.count));
    return list
      .sort((a, b) => b.count - a.count)
      .map((item) => ({
        ...item,
        pct: item.count > 0 ? Math.max(10, Math.round((item.count / maxCount) * 100)) : 0,
      }));
  }, [report?.muscle_pulse]);

  const diagnosisStalled = report?.ai_status === "failed" || (report?.ai_status === "pending" && polls >= 12);

  const levels = useMemo(() => {
    const out: Partial<Record<BodyMuscle, number>> = {};
    const rows = report?.muscle_pulse || [];
    const maxCount = Math.max(
      0,
      ...rows.map((r) => ((r as unknown as { count_period?: number }).count_period ?? r.count_30d ?? 0)),
    );
    for (const m of BODY_MUSCLES) {
      const hit = rows.find((r) => r.muscle === m);
      const val = hit ? ((hit as unknown as { count_period?: number }).count_period ?? hit.count_30d ?? 0) : 0;
      out[m] = maxCount > 0 ? val / maxCount : 0;
    }
    return out;
  }, [report?.muscle_pulse]);

  async function saveImage() {
    const node = reportRef.current;
    if (!node || !report || saving) return;
    setSaving(true);
    try {
      const posterImg = node.querySelector("img");
      if (posterImg && !posterImg.complete) {
        await posterImg.decode().catch(() => undefined);
      }
      const dataUrl = await toPng(node, { pixelRatio: 2, cacheBust: true });
      const mode = await saveOrShareDataUrl(dataUrl, `训练报告-${report.period_key}.png`);
      toast.ok(mode === "shared" ? "已调起系统分享" : "已保存训练战报海报");
    } catch (e) {
      toast.err(feedbackError(e));
    } finally {
      setSaving(false);
    }
  }

  async function talkWithCoach() {
    if (!report) return;
    try {
      const next = await resetCoachChat();
      qc.setQueriesData({ queryKey: ["chat-conversation"] }, next);
    } catch {
      /* ignore */
    }
    const ai = report.ai_summary;
    const summary = ai?.headline ? `（${ai.headline}）` : "";
    const prompt = `我刚看了${report.period_label}的训练报告${summary}，下个周期怎么安排更合理？`;
    try {
      sessionStorage.setItem("coach_prefill", `__INPUT__:${prompt}`);
    } catch {
      /* ignore */
    }
    navigate("/coach");
  }

  const unlocked = Boolean(report && !report.locked);

  return (
    <div className="flex min-h-full flex-col px-4 pb-[max(28px,env(safe-area-inset-bottom))]">
      {/* 吸顶顶栏 + 周/月切期栏 */}
      <div className="sticky top-0 z-20 -mx-4 border-b border-line/40 bg-[var(--bg-canvas)] px-4 pb-2.5 pt-3">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <BackButton variant="glass" to="/training" />
            <h1 className="font-display text-lg font-bold tracking-tight">
              {period === "week" ? "教练周报" : "教练月报"}
            </h1>
          </div>

          <div className="relative flex rounded-[10px] bg-line/80 p-[3px]">
            {(["week", "month"] as const).map((p) => (
              <button
                key={p}
                type="button"
                onClick={() => {
                  setPeriod(p);
                  setOffset(0);
                }}
                className={`pressable relative rounded-lg px-3 py-1 text-[11.5px] font-bold ${
                  period === p ? "text-ink" : "text-muted"
                }`}
              >
                {period === p ? (
                  <motion.span
                    layoutId="report-period-pill"
                    className="smoked-glass absolute inset-0 rounded-lg"
                    transition={PILL_SPRING}
                  />
                ) : null}
                <span className="relative z-10">{p === "week" ? "周报" : "月报"}</span>
              </button>
            ))}
          </div>
        </div>

        <div className="smoked-glass mt-2.5 flex items-center justify-between rounded-2xl px-3 py-2">
          <button
            type="button"
            disabled={offset <= -12}
            onClick={() => setOffset((v) => Math.max(-12, v - 1))}
            className="pressable inline-flex items-center gap-0.5 text-[12px] font-bold text-ink disabled:opacity-35"
          >
            <ChevronLeft size={16} />
            {period === "week" ? "上一周" : "上一月"}
          </button>
          <span className="text-[12.5px] font-extrabold text-ink">
            {report?.period_label || (period === "week" ? "本周" : "本月")}
          </span>
          <button
            type="button"
            disabled={offset >= 0}
            onClick={() => setOffset((v) => Math.min(0, v + 1))}
            className="pressable inline-flex items-center gap-0.5 text-[12px] font-bold text-ink disabled:opacity-35"
          >
            {period === "week" ? "下一周" : "下一月"}
            <ChevronRight size={16} />
          </button>
        </div>
      </div>

      <AnimatePresence mode="wait">
        <motion.div
          key={`${period}-${offset}-${report?.locked ? "locked" : report ? "ready" : isLoading ? "loading" : "empty"}`}
          initial={{ opacity: 0, y: 6 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -4 }}
          transition={{ duration: 0.18 }}
        >
          {isLoading ? (
            <div className="mt-4 space-y-3" aria-busy="true">
              <p className="text-[12px] text-muted">正在汇总本期训练数据…</p>
              <div className="hero-glass h-36 animate-pulse rounded-2xl" />
              <div className="smoked-glass h-44 animate-pulse rounded-2xl" />
            </div>
          ) : !report ? (
            <p className="mt-8 text-center text-sm text-muted">报告加载失败，请稍后重试。</p>
          ) : report.locked ? (
            <div className="smoked-glass mt-4 rounded-2xl p-5 text-center">
              <span className="rounded-full bg-tint px-3 py-1 text-[11px] font-extrabold text-accent-text">
                暂未解锁报告
              </span>
              <h2 className="mt-3 font-display text-[19px] font-extrabold text-ink">
                {report.period_label}
              </h2>
              <p className="mt-1.5 text-[12.5px] leading-relaxed text-muted">
                {report.stats.sessions === 0
                  ? "这个周期还没有已完成的训练记录。"
                  : `近 30 天已完成 ${report.completed_count}/${report.min_required} 场，练满 ${report.min_required} 场即可解锁完整教练周期诊断，避免数据太少瞎分析。`}
              </p>
              <div className="mx-auto mt-4 h-2 w-48 overflow-hidden rounded-full bg-line">
                <div
                  className="h-full rounded-full bg-accent transition-all"
                  style={{
                    width: `${Math.min(100, Math.round((report.completed_count / report.min_required) * 100))}%`,
                  }}
                />
              </div>
              <button
                type="button"
                onClick={() => navigate("/")}
                className="cta-primary pressable mt-5 w-full rounded-xl py-3 text-[13px] font-extrabold"
              >
                去今日页开练 ›
              </button>
            </div>
          ) : (
            <>
              <div className="hero-glass mt-3 rounded-2xl p-4">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px] font-bold uppercase tracking-[0.12em] text-muted">
                    GYM COACH · {period === "week" ? "WEEKLY REPORT" : "MONTHLY REPORT"}
                  </span>
                  <span className="rounded-md bg-tint px-2 py-0.5 text-[10px] font-bold text-accent-text">
                    {report.is_sealed ? "已封板" : "进行中"}
                  </span>
                </div>
                <h1 className="mt-2 font-display text-[21px] font-extrabold leading-snug text-ink">
                  {report.ai_summary?.headline || report.period_label}
                </h1>
                <p className="mt-1 text-[11.5px] font-semibold text-muted">
                  {report.start_date} 至 {report.end_date}
                  {report.stats.total_minutes > 0 ? ` · ${report.stats.total_minutes} 分钟` : ""}
                </p>

                <div className="mt-4 grid grid-cols-4 gap-2 border-t border-line/70 pt-3 text-center">
                  <StatBox label="完成" value={String(report.stats.sessions)} unit="场" />
                  <StatBox
                    label="总容量"
                    value={
                      periodVolumeKg > 0
                        ? Math.round(periodVolumeKg * weightFactor).toLocaleString("zh-CN")
                        : "—"
                    }
                    unit={periodVolumeKg > 0 ? unitLabel : ""}
                  />
                  <StatBox label="组数" value={String(report.stats.total_sets)} unit="组" />
                  <StatBox label="PR" value={String(report.stats.pr_count)} unit="个" highlight />
                </div>
              </div>

              <div className="smoked-glass mt-3 rounded-2xl p-4">
                <div className="flex items-center justify-between">
                  <p className="text-[13px] font-extrabold text-ink">周期部位分布</p>
                  <div className="relative flex rounded-full bg-bg/70 p-0.5">
                    {(
                      [
                        ["front", "正面"],
                        ["back", "背面"],
                      ] as const
                    ).map(([id, label]) => (
                      <button
                        key={id}
                        type="button"
                        onClick={() => setFace(id)}
                        className={`pressable relative rounded-full px-2.5 py-0.5 text-[10.5px] font-bold ${
                          face === id ? "text-ink" : "text-muted"
                        }`}
                      >
                        {face === id ? (
                          <motion.span
                            layoutId="report-face-pill"
                            className="smoked-glass absolute inset-0 rounded-full"
                            transition={PILL_SPRING}
                          />
                        ) : null}
                        <span className="relative z-10">{label}</span>
                      </button>
                    ))}
                  </div>
                </div>
                <div className="mt-3 flex items-center gap-3.5">
                  <BodyAnatomySvg mode="heatmap" face={face} levels={levels} />
                  <div className="min-w-0 flex-1 space-y-2">
                    {sortedMuscles.map((item) => (
                      <div key={item.muscle} className="flex items-center gap-2">
                        <span className="w-7 shrink-0 text-[11.5px] font-bold text-ink">
                          {item.muscle}
                        </span>
                        <div className="h-2.5 min-w-0 flex-1 overflow-hidden rounded-full bg-bg">
                          {item.count > 0 && (
                            <div
                              className="h-full rounded-full bg-gradient-to-r from-[var(--accent)] to-[var(--accent-text)] transition-all"
                              style={{ width: `${item.pct}%` }}
                            />
                          )}
                        </div>
                        <span
                          className={`num w-7 shrink-0 text-right text-[11px] font-bold ${
                            item.count > 0 ? "text-ink" : "text-muted/60"
                          }`}
                        >
                          {item.count}场
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>

              <div className="smoked-glass mt-3 rounded-2xl p-4">
                <span className="rounded-full bg-tint px-2.5 py-0.5 text-[10.5px] font-extrabold text-accent-text">
                  教练周期诊断
                </span>
                {report.ai_status === "failed" && !report.ai_summary ? (
                  <p className="mt-3 text-[12.5px] leading-relaxed text-muted">
                    这次周期诊断没有写完。
                  </p>
                ) : report.ai_summary ? (
                  <ul className="mt-3 space-y-2.5 text-[12.5px] leading-relaxed">
                    <li className="flex items-start gap-2">
                      <span className="mt-0.5 shrink-0 rounded bg-done-bg px-1.5 py-0.5 text-[10px] font-extrabold text-ok">
                        节奏
                      </span>
                      <span className="text-ink">{report.ai_summary.volume_comment}</span>
                    </li>
                    <li className="flex items-start gap-2">
                      <span className="mt-0.5 shrink-0 rounded bg-tint px-1.5 py-0.5 text-[10px] font-extrabold text-accent-text">
                        平衡
                      </span>
                      <span className="text-ink">{report.ai_summary.balance_comment}</span>
                    </li>
                    {report.ai_summary.progress_comment && (
                      <li className="flex items-start gap-2">
                        <span className="mt-0.5 shrink-0 rounded bg-tint px-1.5 py-0.5 text-[10px] font-extrabold text-accent-text">
                          负荷
                        </span>
                        <span className="text-ink">{report.ai_summary.progress_comment}</span>
                      </li>
                    )}
                    {report.nutrition &&
                      report.nutrition.recorded_days >= 3 &&
                      report.ai_summary.nutrition_comment && (
                        <li className="flex items-start gap-2">
                          <span className="mt-0.5 shrink-0 rounded bg-done-bg px-1.5 py-0.5 text-[10px] font-extrabold text-ok">
                            饮食
                          </span>
                          <span className="text-ink">{report.ai_summary.nutrition_comment}</span>
                        </li>
                      )}
                    <li className="flex items-start gap-2">
                      <span className="mt-0.5 shrink-0 rounded bg-bg px-1.5 py-0.5 text-[10px] font-extrabold text-muted">
                        下期
                      </span>
                      <span className="text-ink">{report.ai_summary.next_period_focus}</span>
                    </li>
                  </ul>
                ) : (
                  <div className="mt-3 space-y-2" aria-busy="true">
                    <div className="h-3.5 w-11/12 animate-pulse rounded bg-line" />
                    <div className="h-3.5 w-4/5 animate-pulse rounded bg-line" />
                    <div className="h-3.5 w-3/5 animate-pulse rounded bg-line" />
                    <p className="text-[11px] text-muted">
                      {isFetching ? "教练正在结合本期训练数据撰写周期诊断…" : "正在准备周期诊断…"}
                    </p>
                  </div>
                )}
                {diagnosisStalled && (
                  <button
                    type="button"
                    disabled={retrying}
                    onClick={() => void regenerateDiagnosis()}
                    className="pressable mt-3 text-[12px] font-bold text-accent-text disabled:opacity-50"
                  >
                    {retrying ? "正在重新生成…" : "重新生成诊断"}
                  </button>
                )}
              </div>

              {report.nutrition && report.nutrition.recorded_days >= 3 && (
                <div className="smoked-glass mt-3 rounded-2xl p-4">
                  <div className="flex items-center justify-between gap-2">
                    <p className="text-[13px] font-extrabold text-ink">本周期饮食概况</p>
                    <button
                      type="button"
                      onClick={() => navigate("/nutrition")}
                      className="pressable rounded-full bg-tint px-2.5 py-0.5 text-[10.5px] font-bold text-accent-text"
                    >
                      已记 {report.nutrition.recorded_days}/{report.nutrition.period_days} 天 ›
                    </button>
                  </div>
                  <div className="mt-3 grid grid-cols-3 gap-2 text-center">
                    <div className="rounded-xl bg-bg/65 px-2 py-2.5">
                      <p className="text-[10.5px] font-semibold text-muted">日均热量</p>
                      <p className="font-num mt-0.5 text-[17px] font-extrabold text-ink">
                        {report.nutrition.avg_kcal}
                        <small className="ml-0.5 text-[10px] font-semibold text-muted">kcal</small>
                      </p>
                      {report.nutrition.calorie_target != null && (
                        <p className="mt-0.5 text-[10px] text-muted">
                          目标 {report.nutrition.calorie_target}
                        </p>
                      )}
                    </div>
                    <div className="rounded-xl bg-bg/65 px-2 py-2.5">
                      <p className="text-[10.5px] font-semibold text-muted">日均蛋白</p>
                      <p className="font-num mt-0.5 text-[17px] font-extrabold text-ink">
                        {report.nutrition.avg_protein_g}
                        <small className="ml-0.5 text-[10px] font-semibold text-muted">g</small>
                      </p>
                      {report.nutrition.protein_target_g != null && (
                        <p className="mt-0.5 text-[10px] text-muted">
                          目标 {report.nutrition.protein_target_g}g
                        </p>
                      )}
                    </div>
                    <div className="rounded-xl bg-bg/65 px-2 py-2.5">
                      <p className="text-[10.5px] font-semibold text-muted">热量达标</p>
                      <p
                        className={`font-num mt-0.5 text-[17px] font-extrabold ${
                          report.nutrition.target_hit_rate_pct != null &&
                          report.nutrition.target_hit_rate_pct >= 70
                            ? "text-ok"
                            : "text-ink"
                        }`}
                      >
                        {report.nutrition.target_hit_rate_pct != null
                          ? `${report.nutrition.target_hit_rate_pct}%`
                          : "—"}
                      </p>
                      <p className="mt-0.5 text-[10px] text-muted">
                        {report.nutrition.target_hit_rate_pct != null ? "±15% 区间" : "未设目标"}
                      </p>
                    </div>
                  </div>
                  <p className="mt-2.5 text-center text-[11px] font-medium text-muted">
                    日均碳水 <span className="font-num font-bold text-ink">{report.nutrition.avg_carb_g}g</span>
                    {" · "}
                    脂肪 <span className="font-num font-bold text-ink">{report.nutrition.avg_fat_g}g</span>
                  </p>
                </div>
              )}

              {report.key_lifts.length > 0 && (
                <div className="smoked-glass mt-3 rounded-2xl p-4">
                  <p className="text-[13px] font-extrabold text-ink">核心动作表现</p>
                  <ul className="mt-2.5 divide-y divide-line/70">
                    {report.key_lifts.map((lift) => (
                      <li key={lift.exercise_name}>
                        <button
                          type="button"
                          onClick={() =>
                            navigate(`/training/exercise/${encodeURIComponent(lift.exercise_name)}`)
                          }
                          className="pressable flex w-full items-center justify-between gap-2 py-2 text-left"
                        >
                          <div className="min-w-0">
                            <p className="truncate text-[13px] font-bold text-ink">
                              {lift.exercise_name}
                            </p>
                            <p className="text-[11px] text-muted">{lift.load}</p>
                          </div>
                          <span
                            className={`shrink-0 text-[11.5px] font-extrabold ${
                              lift.is_pr ? "text-ok" : "text-accent-text"
                            }`}
                          >
                            {lift.is_pr ? "PR · " : ""}
                            {lift.delta_label} ›
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              <div className="mt-4 flex gap-2.5">
                <button
                  type="button"
                  onClick={() => setPosterOpen(true)}
                  className="cta-primary pressable inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl py-3 text-[13px] font-extrabold"
                >
                  <ImageIcon size={15} />
                  生成战报海报
                </button>
                <button
                  type="button"
                  onClick={() => void talkWithCoach()}
                  className="smoked-glass pressable inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl py-3 text-[13px] font-bold text-ink"
                >
                  <MessageSquare size={15} />
                  问 AI 教练
                </button>
              </div>
            </>
          )}
        </motion.div>
      </AnimatePresence>

      <Drawer.Root open={posterOpen && unlocked} onOpenChange={setPosterOpen}>
        <Drawer.Portal>
          <Drawer.Overlay className="fixed inset-0 z-40 bg-[var(--mask)] backdrop-blur-md" />
          <Drawer.Content className="smoked-glass-float fixed inset-x-0 bottom-0 z-50 mx-auto flex max-h-[92dvh] max-w-md flex-col overflow-y-auto rounded-t-[28px] px-4 pb-[max(1.25rem,env(safe-area-inset-bottom))] pt-3 outline-none">
            <Drawer.Handle className="mx-auto mb-3 h-1 w-10 rounded-full bg-[var(--handle-bg)]" />
            <Drawer.Title className="text-[15px] font-extrabold text-[var(--text-primary)]">
              战报海报
            </Drawer.Title>
            <Drawer.Description className="mt-1 text-[12px] text-muted">
              保存或分享本期训练战报高清图。
            </Drawer.Description>
            {report && unlocked ? (
              <div className="mt-3" data-vaul-no-drag>
                <ReportPoster
                  ref={reportRef}
                  report={report}
                  sessions={sessions}
                  periodVolumeKg={periodVolumeKg}
                  sortedMuscles={sortedMuscles}
                />
              </div>
            ) : null}
            <button
              type="button"
              disabled={saving || !unlocked}
              onClick={() => void saveImage()}
              className="cta-primary pressable mt-4 inline-flex w-full items-center justify-center gap-1.5 rounded-xl py-3 text-[13px] font-extrabold disabled:opacity-50"
            >
              <Download size={15} />
              {saving ? "导出中…" : "保存/分享海报"}
            </button>
          </Drawer.Content>
        </Drawer.Portal>
      </Drawer.Root>
    </div>
  );
}

function StatBox({
  label,
  value,
  unit,
  highlight = false,
}: {
  label: string;
  value: string;
  unit: string;
  highlight?: boolean;
}) {
  return (
    <div>
      <p className="text-[10.5px] font-semibold text-muted">{label}</p>
      <p className={`font-num mt-0.5 text-[18px] font-extrabold ${highlight ? "text-ok" : "text-ink"}`}>
        {value}
        {unit ? <small className="ml-0.5 text-[10px] font-semibold text-muted">{unit}</small> : null}
      </p>
    </div>
  );
}
