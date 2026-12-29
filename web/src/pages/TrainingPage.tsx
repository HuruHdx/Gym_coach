import { useMemo, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AnimatePresence, motion } from "framer-motion";
import {
  BookOpen,
  ChevronRight,
  ClipboardList,
  Layers,
  Sparkles,
  Video,
} from "lucide-react";
import { api } from "../lib/api";
import { Sparkline } from "../components/dashboard/TrainingDashboard";
import type { DashboardPeriod } from "../components/dashboard/TrainingDashboard";
import { MuscleHeatmapCard } from "../components/dashboard/MuscleHeatmapCard";
import {
  PeriodBarChart,
  type DailyBarPoint,
} from "../components/dashboard/PeriodBarChart";
import { SessionDetailSheet } from "../components/training/SessionDetailSheet";
import {
  formatDisplayWeight,
  usePreferencesStore,
  weightUnitLabel,
} from "../store/preferences";
import type { TrainingDashboard as DashboardData, TrainingSession } from "../types";

const PILL_SPRING = { type: "spring" as const, stiffness: 420, damping: 32 };

export function TrainingPage() {
  const navigate = useNavigate();
  const { weightUnit } = usePreferencesStore();
  const unitLabel = weightUnitLabel(weightUnit);
  const weightFactor = weightUnit === "jin" ? 2 : 1;

  const [period, setPeriod] = useState<DashboardPeriod>("week");
  const [chartMetric, setChartMetric] = useState<"volume" | "sets">("volume");
  const [detailId, setDetailId] = useState<number | null>(null);

  const { data: sessions = [] } = useQuery({
    queryKey: ["training-sessions", "training-60"],
    queryFn: () => api<TrainingSession[]>("/api/training/sessions?limit=60&exclude_rest=true"),
  });
  const { data: dashboard } = useQuery({
    queryKey: ["training-dashboard", period],
    queryFn: () => api<DashboardData>(`/api/training/dashboard?period=${period}`),
    placeholderData: (previous) => previous,
  });

  const periodDates = useMemo(() => {
    if (!dashboard) return new Set<string>();
    return new Set(dashboard.week.days.map((day) => day.date));
  }, [dashboard]);

  const periodSessions = useMemo(
    () =>
      sessions.filter(
        (item) =>
          (item.status === "done" || item.status === "active") &&
          item.source !== "rest" &&
          periodDates.has(item.session_date),
      ),
    [sessions, periodDates],
  );

  const metrics = useMemo(() => {
    const doneSets = periodSessions.flatMap((item) =>
      item.sets.filter((set) => set.completed && !set.is_warmup),
    );
    const minutes = periodSessions.reduce(
      (sum, item) =>
        sum +
        (item.duration_minutes != null && item.duration_minutes >= 1
          ? item.duration_minutes
          : 0),
      0,
    );
    const prLifts = (dashboard?.key_lifts || []).filter((lift) => lift.is_pr);
    const computedVolume = doneSets.reduce((sum, s) => {
      const w = s.actual_weight ?? s.target_weight ?? 0;
      const r = s.actual_reps ?? 0;
      return w > 0 && r > 0 ? sum + w * r : sum;
    }, 0);
    const volumeKg = dashboard?.week.volume_kg ?? Math.round(computedVolume);
    return {
      minutes,
      sets: doneSets.length,
      sessionCount: periodSessions.filter((item) => item.status === "done").length,
      prCount: prLifts.length,
      volumeKg,
      volumeDeltaPct: dashboard?.week.volume_delta_pct ?? null,
    };
  }, [periodSessions, dashboard]);

  const dailyBars = useMemo<DailyBarPoint[]>(() => {
    const days = dashboard?.week.days || [];
    if (!days.length) return [];
    const byDate = new Map<string, { volume: number; sets: number }>();
    for (const s of periodSessions) {
      const prev = byDate.get(s.session_date) || { volume: 0, sets: 0 };
      for (const set of s.sets) {
        if (!set.completed || set.is_warmup) continue;
        prev.sets += 1;
        const w = set.actual_weight ?? set.target_weight ?? 0;
        const r = set.actual_reps ?? 0;
        if (w > 0 && r > 0) prev.volume += w * r;
      }
      byDate.set(s.session_date, prev);
    }
    return days.map((d) => {
      const stat = byDate.get(d.date) || { volume: 0, sets: 0 };
      return {
        date: d.date,
        label: d.label,
        volumeKg: stat.volume,
        sets: stat.sets,
        muscles: d.muscles || [],
        trained: d.trained,
        isToday: d.is_today,
      };
    });
  }, [dashboard, periodSessions]);

  const detailSession = useMemo(
    () => sessions.find((item) => item.id === detailId) ?? null,
    [sessions, detailId],
  );

  function handleSelectBarDay(day: DailyBarPoint) {
    const hit =
      sessions.find(
        (s) =>
          s.session_date === day.date && (s.status === "done" || s.status === "active"),
      ) ?? null;
    if (hit) {
      setDetailId(hit.id);
    } else {
      navigate("/training/records");
    }
  }

  const keyLifts = (dashboard?.key_lifts || []).slice(0, 4);
  const hasOverview = Boolean(
    dashboard &&
      (dashboard.week.trained_days > 0 || metrics.sets > 0 || metrics.minutes > 0),
  );
  const displayVolume = formatVolume(metrics.volumeKg * weightFactor);

  return (
    <div className="flex min-h-full flex-col px-4 pb-8 pt-3 rise-in">
      <div className="flex items-center justify-between gap-3">
        <h1 className="font-display text-[26px] font-extrabold tracking-tight">训练</h1>
        <div className="relative flex rounded-[12px] bg-[var(--line)]/60 p-[3px]">
          {(["week", "month"] as const).map((item) => (
            <button
              key={item}
              type="button"
              onClick={() => setPeriod(item)}
              className={`pressable relative rounded-[9px] px-3 py-1 text-[11.5px] font-bold ${
                period === item ? "text-ink" : "text-muted"
              }`}
            >
              {period === item ? (
                <motion.span
                  layoutId="training-period-pill"
                  className="smoked-glass absolute inset-0 rounded-[9px]"
                  transition={PILL_SPRING}
                />
              ) : null}
              <span className="relative z-10">{item === "week" ? "周" : "月"}</span>
            </button>
          ))}
        </div>
      </div>

      {/* 顶部 4 格轻量线性快捷条（去重块边框与染色底，视觉焦点让给下方容量主卡） */}
      <div className="smoked-glass mt-3 grid grid-cols-4 rounded-2xl py-2.5">
        <QuickEntry
          icon={<Layers className="h-[18px] w-[18px]" strokeWidth={1.85} />}
          label="计划库"
          onClick={() => navigate("/plans")}
        />
        <QuickEntry
          icon={<BookOpen className="h-[18px] w-[18px]" strokeWidth={1.85} />}
          label="动作库"
          onClick={() => navigate("/exercises")}
        />
        <QuickEntry
          icon={<ClipboardList className="h-[18px] w-[18px]" strokeWidth={1.85} />}
          label="训练记录"
          onClick={() => navigate("/training/records")}
        />
        <QuickEntry
          icon={<Video className="h-[18px] w-[18px]" strokeWidth={1.85} />}
          label="动作分析"
          onClick={() => navigate("/training/form-check")}
        />
      </div>

      {/* 训记风数据总览卡 */}
      <section className="hero-glass mt-3.5 overflow-hidden rounded-2xl">
        <div className="p-3.5">
          <AnimatePresence mode="wait">
            <motion.div
              key={period}
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -4 }}
              transition={{ duration: 0.18 }}
            >
              {dashboard && hasOverview ? (
                <>
                  <div className="flex items-center justify-between gap-3">
                    <div className="min-w-0 flex-1">
                      <div className="flex items-baseline gap-1.5">
                        <span className="num text-[28px] font-extrabold leading-none tracking-tight text-ink">
                          {displayVolume ?? "—"}
                        </span>
                        {displayVolume && (
                          <span className="text-[12px] font-bold text-muted">{unitLabel}</span>
                        )}
                        {metrics.volumeDeltaPct != null && (
                          <span
                            className={`num ml-1 rounded-md px-1.5 py-0.5 text-[10.5px] font-bold ${
                              metrics.volumeDeltaPct > 0
                                ? "bg-done-bg text-ok"
                                : metrics.volumeDeltaPct < 0
                                  ? "bg-bg text-muted"
                                  : "bg-bg text-muted"
                            }`}
                          >
                            {metrics.volumeDeltaPct > 0 ? "+" : ""}
                            {metrics.volumeDeltaPct}%
                          </span>
                        )}
                      </div>
                      <p className="mt-1 text-[11px] font-semibold text-muted">
                        {period === "month" ? "本月总容量" : "本周总容量"}
                      </p>
                    </div>

                    <WeekRing
                      trained={dashboard.week.trained_days}
                      target={dashboard.week.target_days || 3}
                    />
                  </div>

                  <div className="mt-3 grid grid-cols-4 border-y border-line py-2 text-center">
                    <StatCell label="场次" value={String(metrics.sessionCount)} unit="场" />
                    <StatCell label="组数" value={String(metrics.sets)} unit="组" bordered />
                    <StatCell
                      label="时长"
                      value={metrics.minutes > 0 ? String(metrics.minutes) : null}
                      unit="分"
                      bordered
                    />
                    <StatCell
                      label="突破"
                      value={metrics.prCount > 0 ? String(metrics.prCount) : "0"}
                      unit="PR"
                      highlight={metrics.prCount > 0}
                      bordered
                    />
                  </div>

                  <div className="mt-2.5 flex items-center justify-between">
                    <span className="text-[10.5px] text-muted">点柱子看当天明细</span>
                    <div className="relative flex rounded-lg bg-bg/70 p-0.5">
                      {(
                        [
                          ["volume", "容量"],
                          ["sets", "组数"],
                        ] as const
                      ).map(([k, text]) => (
                        <button
                          key={k}
                          type="button"
                          onClick={() => setChartMetric(k)}
                          className={`pressable relative rounded-md px-2 py-0.5 text-[10.5px] font-bold ${
                            chartMetric === k ? "text-ink" : "text-muted"
                          }`}
                        >
                          {chartMetric === k ? (
                            <motion.span
                              layoutId="training-metric-pill"
                              className="smoked-glass absolute inset-0 rounded-md"
                              transition={PILL_SPRING}
                            />
                          ) : null}
                          <span className="relative z-10">{text}</span>
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="mt-1">
                    <PeriodBarChart
                      days={dailyBars}
                      metric={chartMetric}
                      period={period}
                      weightUnit={weightUnit}
                      onSelectDay={handleSelectBarDay}
                    />
                  </div>
                </>
              ) : (
                <div className="py-5 text-center">
                  <p className="text-[13px] text-muted">
                    {period === "month"
                      ? "本月还没开练，去今日页开始第一场吧。"
                      : "本周还没开练，去今日页开始第一场吧。"}
                  </p>
                </div>
              )}
            </motion.div>
          </AnimatePresence>
        </div>

        {/* 极简一行 AI 周/月报入口（去整条重色底，与饮食 Hero 底部保持统一轻盈感） */}
        <button
          type="button"
          onClick={() => navigate(`/training/report?period=${period}`)}
          className="pressable flex w-full items-center justify-between gap-2 border-t border-[var(--border-subtle)] px-3.5 py-2.5 text-left"
        >
          <span className="flex items-center gap-1.5 text-[12px] font-bold text-[var(--text-primary)]">
            <Sparkles className="h-3.5 w-3.5 shrink-0 text-accent-text" />
            {period === "month" ? "AI 教练月报" : "AI 教练周报"}
          </span>
          <span className="inline-flex items-center gap-0.5 rounded-full bg-[rgb(var(--accent-rgb)/0.14)] px-2.5 py-0.5 text-[11px] font-bold text-accent-text">
            周期诊断
            <ChevronRight className="h-3 w-3" />
          </span>
        </button>
      </section>

      {/* 瘦身版部位热力分布 */}
      <MuscleHeatmapCard pulse={dashboard?.muscle_pulse} />

      {/* 核心动作走势 */}
      <section className="smoked-glass mt-3.5 rounded-2xl p-3.5">
        <div className="flex items-center justify-between">
          <p className="text-[11px] font-bold text-muted">核心动作走势</p>
          {keyLifts.length > 0 && (
            <button
              type="button"
              onClick={() => navigate("/training/lifts")}
              className="pressable text-[11.5px] font-bold text-accent-text"
            >
              全部 ›
            </button>
          )}
        </div>
        {keyLifts.length > 0 ? (
          <div className="mt-2 divide-y divide-line/70">
            {keyLifts.map((lift) => {
              const displayLoad =
                lift.weight != null
                  ? `${formatDisplayWeight(lift.weight, weightUnit)} ${unitLabel}${lift.reps != null ? ` × ${lift.reps}` : ""}`
                  : lift.load;
              const deltaTone =
                lift.delta_kg > 0.01
                  ? "text-ok"
                  : lift.delta_kg < -0.01
                    ? "text-danger"
                    : "text-muted";
              const deltaText =
                lift.has_baseline === false
                  ? "首次"
                  : lift.delta_kg !== 0
                    ? `${lift.delta_kg > 0 ? "+" : ""}${formatDisplayWeight(lift.delta_kg, weightUnit)}${unitLabel}`
                    : lift.delta_label || "持平";
              return (
                <button
                  key={lift.exercise_name}
                  type="button"
                  onClick={() =>
                    navigate(
                      `/training/exercise/${encodeURIComponent(lift.exercise_name)}`,
                    )
                  }
                  className="pressable flex w-full items-center gap-3 py-2.5 text-left"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5 text-[13.5px] font-bold">
                      <span className="truncate">{lift.exercise_name}</span>
                      {lift.is_pr && (
                        <span className="rounded bg-accent px-1.5 py-0.5 text-[9px] font-extrabold text-accent-ink">
                          PR
                        </span>
                      )}
                    </div>
                    <p className="mt-0.5 flex items-center gap-1.5 text-[10.5px] text-muted">
                      {lift.muscle && <span>{lift.muscle}</span>}
                      <span className="num font-semibold text-ink">{displayLoad}</span>
                      <span className={`num font-bold ${deltaTone}`}>{deltaText}</span>
                    </p>
                  </div>
                  <Sparkline values={lift.history} />
                  <ChevronRight size={16} className="shrink-0 text-muted/50" />
                </button>
              );
            })}
          </div>
        ) : (
          <p className="mt-2 text-[12.5px] text-muted">
            练过几次后，这里会出现核心动作走势。
          </p>
        )}
      </section>

      {detailSession &&
        createPortal(
          <SessionDetailSheet
            session={detailSession}
            sessions={sessions}
            onClose={() => setDetailId(null)}
            onOpenExercise={(name) => {
              setDetailId(null);
              navigate(`/training/exercise/${encodeURIComponent(name)}`);
            }}
          />,
          document.body,
        )}
    </div>
  );
}

function QuickEntry({
  icon,
  label,
  badge,
  muted,
  onClick,
}: {
  icon: ReactNode;
  label: string;
  badge?: string;
  muted?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`pressable relative flex flex-col items-center justify-center gap-1.5 px-1 py-0.5 ${
        muted ? "opacity-65" : ""
      }`}
    >
      {badge && (
        <span className="absolute right-1 top-0 rounded border border-line/60 bg-bg/80 px-1 py-[1px] text-[8.5px] font-bold text-muted">
          {badge}
        </span>
      )}
      <span className="text-[var(--text-primary)] opacity-85">{icon}</span>
      <span className="text-[11px] font-semibold text-[var(--text-secondary)]">{label}</span>
    </button>
  );
}

function StatCell({
  label,
  value,
  unit,
  highlight = false,
  bordered = false,
}: {
  label: string;
  value: string | null;
  unit: string;
  highlight?: boolean;
  bordered?: boolean;
}) {
  return (
    <div className={bordered ? "border-l border-line px-1" : "px-1"}>
      <p className="text-[10px] font-semibold text-muted">{label}</p>
      {value != null ? (
        <p
          className={`num mt-0.5 text-[15px] font-extrabold leading-tight ${
            highlight ? "text-ok" : "text-ink"
          }`}
        >
          {value}
          <small className="ml-0.5 text-[9.5px] font-semibold text-muted">{unit}</small>
        </p>
      ) : (
        <p className="mt-0.5 text-[14px] font-bold leading-tight text-muted">—</p>
      )}
    </div>
  );
}

function WeekRing({ trained, target }: { trained: number; target: number }) {
  const pct = target > 0 ? Math.min(trained / target, 1) : 0;
  const R = 19;
  const C = 2 * Math.PI * R;
  const filled = C * pct;
  return (
    <div className="relative h-14 w-14 shrink-0">
      <svg width="56" height="56" viewBox="0 0 48 48" className="-rotate-90">
        <circle cx="24" cy="24" r={R} stroke="var(--line)" strokeWidth="5" fill="none" />
        <circle
          cx="24"
          cy="24"
          r={R}
          stroke="var(--accent)"
          strokeWidth="5"
          fill="none"
          strokeLinecap="round"
          strokeDasharray={`${filled} ${C - filled}`}
        />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center">
        <span className="num text-[15px] font-extrabold leading-none">{trained}</span>
        <span className="mt-0.5 text-[8.5px] font-semibold text-muted">/ {target} 天</span>
      </div>
    </div>
  );
}

function formatVolume(val: number): string | null {
  if (!val || val <= 0) return null;
  return Math.round(val).toLocaleString("zh-CN");
}
