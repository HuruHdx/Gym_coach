import { useMemo, useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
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
import { toast } from "../feedback";
import type { TrainingDashboard as DashboardData, TrainingSession } from "../types";

export function TrainingPage() {
  const navigate = useNavigate();
  const [period, setPeriod] = useState<DashboardPeriod>("week");
  const [chartMetric, setChartMetric] = useState<"volume" | "sets">("volume");

  const { data: sessions = [] } = useQuery({
    queryKey: ["training-sessions"],
    queryFn: () => api<TrainingSession[]>("/api/training/sessions?limit=60"),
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
          periodDates.has(item.session_date),
      ),
    [sessions, periodDates],
  );

  const metrics = useMemo(() => {
    const doneSets = periodSessions.flatMap((item) =>
      item.sets.filter((set) => set.completed),
    );
    const minutes = periodSessions.reduce(
      (sum, item) =>
        sum +
        (item.duration_minutes != null && item.duration_minutes >= 1
          ? item.duration_minutes
          : 0),
      0,
    );
    const moves = new Set(doneSets.map((set) => set.exercise_name)).size;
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
      moves,
      sessionCount: periodSessions.filter((item) => item.status === "done").length,
      prCount: prLifts.length,
      prLabel: prLifts[0] ? `${shortName(prLifts[0].exercise_name)} ${prLifts[0].load}` : null,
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
        if (!set.completed) continue;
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

  const keyLifts = (dashboard?.key_lifts || []).slice(0, 4);
  const hasOverview = Boolean(
    dashboard &&
      (dashboard.week.trained_days > 0 || metrics.sets > 0 || metrics.minutes > 0),
  );

  return (
    <div className="flex min-h-full flex-col px-4 pb-8 pt-3 rise-in">
      <p className="font-display text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">
        Gym Coach
      </p>
      <div className="mt-1 flex items-center justify-between gap-3">
        <h1 className="font-display text-[26px] font-extrabold tracking-tight">训练</h1>
        <div className="flex rounded-[10px] bg-[color-mix(in_srgb,var(--line)_80%,transparent)] p-[3px]">
          {(["week", "month"] as const).map((item) => (
            <button
              key={item}
              type="button"
              onClick={() => setPeriod(item)}
              className={`pressable rounded-lg px-3 py-1 text-[11.5px] font-bold ${
                period === item ? "bg-elevated text-ink shadow-sm" : "text-muted"
              }`}
            >
              {item === "week" ? "周" : "月"}
            </button>
          ))}
        </div>
      </div>

      {/* 顶部 4 格快捷入口 */}
      <div className="mt-3 grid grid-cols-4 gap-2">
        <QuickEntry
          icon={<Layers className="h-4 w-4 text-accent-text" />}
          label="计划库"
          onClick={() => navigate("/plans")}
        />
        <QuickEntry
          icon={<BookOpen className="h-4 w-4 text-accent-text" />}
          label="动作库"
          onClick={() => navigate("/exercises")}
        />
        <QuickEntry
          icon={<ClipboardList className="h-4 w-4 text-accent-text" />}
          label="训练记录"
          onClick={() => navigate("/training/records")}
        />
        <QuickEntry
          icon={<Video className="h-4 w-4 text-muted" />}
          label="动作分析"
          badge="待上线"
          muted
          onClick={() => toast.ok("动作视频分析正在准备中")}
        />
      </div>

      {/* 本周/本月训练数据总览卡 */}
      <section className="mt-3.5 overflow-hidden rounded-2xl border border-line bg-elevated">
        <div className="p-3.5">
          <div className="flex items-center justify-between">
            <p className="text-[11px] font-bold text-muted">
              {period === "month" ? "本月训练数据" : "本周训练数据"}
            </p>
            {hasOverview && (
              <div className="flex rounded-lg bg-bg p-0.5">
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
                    className={`pressable rounded-md px-2 py-0.5 text-[10.5px] font-bold ${
                      chartMetric === k ? "bg-elevated text-ink shadow-sm" : "text-muted"
                    }`}
                  >
                    {text}
                  </button>
                ))}
              </div>
            )}
          </div>

          {dashboard && hasOverview ? (
            <>
              <div className="mt-2.5 flex items-center gap-3.5">
                <WeekRing
                  trained={dashboard.week.trained_days}
                  target={dashboard.week.target_days || 3}
                />
                <div className="min-w-0 flex-1">
                  <p className="text-[14px] font-bold leading-snug text-ink">
                    {dashboard.headline}
                  </p>
                  <p className="mt-0.5 text-[11px] text-muted">
                    {metrics.sessionCount} 场完成 · {metrics.moves} 个动作
                    {metrics.prCount > 0 && metrics.prLabel
                      ? ` · ${metrics.prLabel} PR`
                      : ""}
                  </p>
                </div>
              </div>

              <div className="mt-3 grid grid-cols-3 border-y border-line py-2">
                <Metric
                  label="总容量"
                  value={formatVolume(metrics.volumeKg)}
                  unit="kg"
                  sub={
                    metrics.volumeDeltaPct != null
                      ? `${metrics.volumeDeltaPct >= 0 ? "+" : ""}${metrics.volumeDeltaPct}%`
                      : null
                  }
                  subTone={
                    metrics.volumeDeltaPct != null && metrics.volumeDeltaPct > 0
                      ? "up"
                      : "flat"
                  }
                />
                <Metric
                  label="训练时长"
                  value={metrics.minutes > 0 ? String(metrics.minutes) : null}
                  unit="分钟"
                />
                <Metric
                  label="完成组数"
                  value={metrics.sets > 0 ? String(metrics.sets) : null}
                  unit="组"
                  sub={metrics.prCount > 0 ? `${metrics.prCount} 个 PR` : null}
                  subTone="up"
                />
              </div>

              <div className="mt-2">
                <PeriodBarChart
                  days={dailyBars}
                  metric={chartMetric}
                  period={period}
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
        </div>

        {/* AI 教练周/月报高亮入口（随顶部周/月联动） */}
        <button
          type="button"
          onClick={() => navigate(`/training/report?period=${period}`)}
          className="pressable flex w-full items-center justify-between gap-2 border-t border-line bg-tint/60 px-3.5 py-2.5 text-left"
        >
          <div className="flex items-center gap-2 min-w-0">
            <Sparkles className="h-4 w-4 shrink-0 text-accent-text" />
            <div className="min-w-0">
              <p className="text-[12.5px] font-bold text-accent-text">
                {period === "month" ? "查看 AI 教练月报" : "查看 AI 教练周报"}
              </p>
              <p className="truncate text-[10.5px] text-muted">
                {period === "month"
                  ? "整月总结 · 肌肉分布 · 周期诊断"
                  : "部位平衡 · 负荷走势 · 下周建议"}
              </p>
            </div>
          </div>
          <ChevronRight className="h-4 w-4 shrink-0 text-accent-text" />
        </button>
      </section>

      {/* 近期部位分布 */}
      <section className="mt-3.5 rounded-2xl border border-line bg-elevated p-3.5">
        <p className="text-[11px] font-bold text-muted">近期部位分布</p>
        <div className="mt-2">
          <MuscleHeatmapCard pulse={dashboard?.muscle_pulse} />
        </div>
      </section>

      {/* 核心动作走势 */}
      <section className="mt-3.5 rounded-2xl border border-line bg-elevated p-3.5">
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
          <div className="mt-2 divide-y divide-line">
            {keyLifts.map((lift) => (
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
                      <span className="rounded bg-ink px-1 py-0.5 text-[9px] font-extrabold text-[color:var(--accent-ink,#ece7fb)]">
                        PR
                      </span>
                    )}
                  </div>
                  <p className="mt-0.5 text-[10.5px] text-muted">
                    {[lift.muscle, lift.load].filter(Boolean).join(" · ")}
                  </p>
                </div>
                <Sparkline values={lift.history} />
                <ChevronRight size={16} className="shrink-0 text-muted/50" />
              </button>
            ))}
          </div>
        ) : (
          <p className="mt-2 text-[12.5px] text-muted">
            练过几次后，这里会出现核心动作走势。
          </p>
        )}
      </section>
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
      className={`pressable relative flex flex-col items-center justify-center gap-1.5 rounded-xl border border-line bg-elevated px-1.5 py-2.5 ${
        muted ? "opacity-65" : ""
      }`}
    >
      {badge && (
        <span className="absolute right-1 top-1 rounded bg-bg px-1 py-[1px] text-[8.5px] font-bold text-muted">
          {badge}
        </span>
      )}
      <span className="grid h-7 w-7 place-items-center rounded-lg bg-tint">
        {icon}
      </span>
      <span className="text-[11.5px] font-bold text-ink">{label}</span>
    </button>
  );
}

function Metric({
  label,
  value,
  unit,
  sub,
  subTone = "flat",
}: {
  label: string;
  value: string | null;
  unit: string;
  sub?: string | null;
  subTone?: "up" | "flat";
}) {
  return (
    <div className="min-w-0 border-l border-line px-2.5 py-1 first:border-l-0 first:pl-0">
      <p className="text-[10.5px] font-semibold text-muted">{label}</p>
      {value != null ? (
        <p className="num mt-0.5 text-[16px] font-extrabold tracking-tight">
          {value}
          <small className="ml-0.5 text-[10px] font-semibold text-muted">{unit}</small>
        </p>
      ) : (
        <p className="mt-0.5 text-[13px] font-bold text-muted">—</p>
      )}
      {sub && (
        <p
          className={`num mt-0.5 text-[10px] font-bold ${
            subTone === "up" ? "text-ok" : "text-muted"
          }`}
        >
          {sub}
        </p>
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

function formatVolume(kg: number): string | null {
  if (!kg || kg <= 0) return null;
  return Math.round(kg).toLocaleString("zh-CN");
}

function shortName(name: string) {
  return name.length > 6 ? name.slice(0, 6) : name;
}
