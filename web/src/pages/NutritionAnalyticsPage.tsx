import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AnimatePresence, motion } from "framer-motion";
import NumberFlow from "@number-flow/react";
import { ChevronLeft, ChevronRight, Droplets, Flame, Sparkles, Target } from "lucide-react";
import { BackButton } from "../components/BackButton";
import {
  MACRO_COLOR_CARBS,
  MACRO_COLOR_FAT,
  MACRO_COLOR_PROTEIN,
  MacroRing,
} from "../components/nutrition/MacroRing";
import { PageState } from "../feedback";
import { hapticLight } from "../lib/native";
import {
  fetchNutritionSummary,
  formatDateKeyShort,
  shiftDateKey,
  todayCnDateKey,
} from "../lib/nutritionApi";
import type { NutritionDailyPoint, NutritionSummaryPeriod } from "../types";

type TrendMetric = "kcal" | "carb_g" | "protein_g" | "fat_g";

const SPRING = { type: "spring" as const, stiffness: 420, damping: 32 };

const PERIOD_TABS: { key: NutritionSummaryPeriod; label: string }[] = [
  { key: "day", label: "按天" },
  { key: "week", label: "按周" },
  { key: "month", label: "按月" },
];

const METRIC_TABS: { key: TrendMetric; label: string; unit: string; color: string }[] = [
  { key: "kcal", label: "热量", unit: "kcal", color: "var(--accent-primary)" },
  { key: "carb_g", label: "碳水", unit: "g", color: MACRO_COLOR_CARBS },
  { key: "protein_g", label: "蛋白质", unit: "g", color: MACRO_COLOR_PROTEIN },
  { key: "fat_g", label: "脂肪", unit: "g", color: MACRO_COLOR_FAT },
];

function weekdayOf(dateKey: string): string {
  const [y, m, d] = dateKey.split("-").map(Number);
  return ["日", "一", "二", "三", "四", "五", "六"][new Date(Date.UTC(y, m - 1, d)).getUTCDay()];
}

function dayNumOf(dateKey: string): string {
  return String(Number(dateKey.split("-")[2] || "0"));
}

function metricValue(point: NutritionDailyPoint, metric: TrendMetric): number {
  return Number(point[metric] || 0);
}

export function NutritionAnalyticsPage() {
  const navigate = useNavigate();
  const today = todayCnDateKey();
  const [period, setPeriod] = useState<NutritionSummaryPeriod>("day");
  // 按天模式固定展示 [windowEnd-6 .. windowEnd] 7 天窗口；点击窗内日期不整体左移
  const [windowEnd, setWindowEnd] = useState(today);
  const [focusDate, setFocusDate] = useState(today);
  const [metric, setMetric] = useState<TrendMetric>("kcal");
  const [pickedBarDate, setPickedBarDate] = useState<string | null>(today);

  const queryAnchor = period === "day" ? windowEnd : today;
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["nutrition-summary", period, queryAnchor],
    queryFn: () => fetchNutritionSummary(period, queryAnchor),
    placeholderData: (prev) => prev,
  });

  const daily = data?.daily ?? [];
  const targets = data?.targets;
  const activeMetric = METRIC_TABS.find((m) => m.key === metric) ?? METRIC_TABS[0];

  function shiftDayWindow(deltaDays: number) {
    void hapticLight();
    const raw = shiftDateKey(windowEnd, deltaDays);
    const nextEnd = raw > today ? today : raw;
    setWindowEnd(nextEnd);
    setFocusDate(nextEnd);
    setPickedBarDate(nextEnd);
  }

  function backToToday() {
    void hapticLight();
    setWindowEnd(today);
    setFocusDate(today);
    setPickedBarDate(today);
  }

  function askCoachNutrition() {
    void hapticLight();
    const prompt =
      period === "day"
        ? focusDate === today
          ? "帮我看看今天目前的饮食摄入和还剩多少热量、蛋白质，接下来怎么吃更合适？"
          : `帮我看看我 ${formatDateKeyShort(focusDate)} 和最近几天的饮食摄入情况，给点调整建议。`
        : period === "week"
          ? "帮我结合训练目标，分析一下我近 7 天的饮食热量和蛋白质达标情况，给点具体调整建议。"
          : "帮我结合训练目标，分析一下我近 30 天的饮食热量和蛋白质执行情况，给点下阶段建议。";
    try {
      sessionStorage.setItem("coach_prefill", `__INPUT__:${prompt}`);
    } catch {
      /* ignore */
    }
    navigate("/coach");
  }

  // 概览主数字：按天看焦点日（从 7 天 daily 中直接命中，0 额外请求不跳窗），按周/按月看有效记录日均
  const primaryStats = useMemo(() => {
    if (!data) return { kcal: 0, protein: 0, carbs: 0, fat: 0 };
    if (period === "day") {
      const hit = daily.find((d) => d.date === focusDate) ?? data.selected_day;
      return {
        kcal: hit.kcal,
        protein: hit.protein_g,
        carbs: hit.carb_g,
        fat: hit.fat_g,
      };
    }
    return {
      kcal: data.averages.kcal,
      protein: data.averages.protein_g,
      carbs: data.averages.carb_g,
      fat: data.averages.fat_g,
    };
  }, [data, daily, period, focusDate]);

  const targetForMetric = useMemo(() => {
    if (!targets) return null;
    if (metric === "kcal") return targets.calorie_target ?? null;
    if (metric === "carb_g") return targets.carbs_target_g ?? null;
    if (metric === "protein_g") return targets.protein_target_g ?? null;
    return targets.fat_target_g ?? null;
  }, [targets, metric]);

  const activeBarPoint = useMemo(() => {
    if (!daily.length) return null;
    if (pickedBarDate) {
      const hit = daily.find((d) => d.date === pickedBarDate);
      if (hit) return hit;
    }
    return daily[daily.length - 1];
  }, [daily, pickedBarDate]);

  // 热量缺口 / 盈余（对比日消耗 TDEE 优先，无则对比目标热量）；无记录日不虚报满额缺口
  const tdee = targets?.formula_reference?.tdee ?? null;
  const baseEnergy = tdee ?? targets?.calorie_target ?? null;
  const baseLabel = tdee ? "日消耗" : "目标";
  const selectedDayPoint = useMemo(
    () => (data ? (daily.find((d) => d.date === focusDate) ?? data.selected_day) : null),
    [data, daily, focusDate],
  );
  const hasEnergyLog =
    period === "day"
      ? Boolean(selectedDayPoint && selectedDayPoint.entry_count > 0)
      : Boolean(data && data.logged_days > 0);
  const deficitVal =
    baseEnergy != null && hasEnergyLog ? Math.round(baseEnergy - primaryStats.kcal) : null;
  const cumulativeDeficitVal =
    baseEnergy != null && period !== "day" && data && data.logged_days > 0
      ? Math.round(baseEnergy * data.logged_days - data.totals.kcal)
      : null;

  return (
    <div className="flex min-h-full flex-col pb-[max(24px,env(safe-area-inset-bottom))]">
      {/* 无框紧凑顶栏 */}
      <header className="sticky top-0 z-20 flex items-center justify-between gap-3 bg-bg/95 px-4 pb-2.5 pt-3">
        <div className="flex items-center gap-2.5">
          <BackButton variant="glass" to="/nutrition" />
          <h1 className="font-display text-[19px] font-extrabold tracking-tight text-[var(--text-primary)]">
            饮食分析
          </h1>
        </div>

        {/* 按天 / 按周 / 按月 弹性胶囊 */}
        <div className="inline-flex rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-0.5">
          {PERIOD_TABS.map((t) => {
            const active = period === t.key;
            return (
              <button
                key={t.key}
                type="button"
                onClick={() => {
                  void hapticLight();
                  setPeriod(t.key);
                  setPickedBarDate(t.key === "day" ? focusDate : null);
                }}
                className={`relative rounded-full px-3 py-1 text-[11.5px] font-bold ${
                  active ? "text-accent-text" : "text-[var(--text-secondary)]"
                }`}
              >
                {active ? (
                  <motion.span
                    layoutId="nut-analytics-period"
                    transition={SPRING}
                    className="smoked-glass absolute inset-0 rounded-full"
                  />
                ) : null}
                <span className="relative z-10">{t.label}</span>
              </button>
            );
          })}
        </div>
      </header>

      <div className="flex-1 px-4 pt-1">
        {isLoading && !data ? (
          <PageState kind="loading" title="统计饮食趋势…" />
        ) : isError && !data ? (
          <PageState
            kind="error"
            title="分析加载失败"
            action={
              <button
                type="button"
                onClick={() => void refetch()}
                className="pressable text-[13px] font-bold text-accent-text"
              >
                重试
              </button>
            }
          />
        ) : data ? (
          <AnimatePresence mode="wait">
            <motion.div
              key={period}
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -4 }}
              transition={{ duration: 0.18 }}
              className="space-y-3.5"
            >
              {/* 按天模式：固定 7 日窗 + 左右翻周；按周/按月：区间说明 */}
              {period === "day" && daily.length > 0 ? (
                <div className="space-y-1">
                  <div className="flex items-center justify-between px-1">
                    <button
                      type="button"
                      onClick={() => shiftDayWindow(-7)}
                      className="pressable inline-flex items-center gap-0.5 text-[11.5px] font-bold text-muted"
                    >
                      <ChevronLeft size={14} />
                      前 7 天
                    </button>
                    <div className="flex items-center gap-2">
                      <span className="num text-[11.5px] font-bold text-[var(--text-secondary)]">
                        {formatDateKeyShort(data.start_date)} – {formatDateKeyShort(data.end_date)}
                      </span>
                      {windowEnd < today ? (
                        <button
                          type="button"
                          onClick={backToToday}
                          className="pressable rounded-full bg-tint px-2 py-0.5 text-[10px] font-bold text-accent-text"
                        >
                          回今天
                        </button>
                      ) : null}
                    </div>
                    <button
                      type="button"
                      disabled={windowEnd >= today}
                      onClick={() => shiftDayWindow(7)}
                      className="pressable inline-flex items-center gap-0.5 text-[11.5px] font-bold text-muted disabled:opacity-30"
                    >
                      后 7 天
                      <ChevronRight size={14} />
                    </button>
                  </div>
                  <div className="grid grid-cols-7 gap-1 py-0.5">
                    {daily.map((d) => {
                      const active = d.date === focusDate;
                      const hasLog = d.entry_count > 0;
                      return (
                        <button
                          key={d.date}
                          type="button"
                          onClick={() => {
                            void hapticLight();
                            setFocusDate(d.date);
                            setPickedBarDate(d.date);
                          }}
                          className="pressable relative flex flex-col items-center py-1.5"
                        >
                          {active ? (
                            <motion.span
                              layoutId="nut-analytics-day"
                              transition={SPRING}
                              className="smoked-glass absolute inset-x-0.5 inset-y-0 rounded-2xl"
                            />
                          ) : null}
                          <span
                            className={`relative z-10 text-[10px] font-semibold ${
                              active ? "text-accent-text" : "text-muted"
                            }`}
                          >
                            {d.date === today ? "今" : weekdayOf(d.date)}
                          </span>
                          <span
                            className={`num relative z-10 mt-0.5 text-[13px] font-extrabold ${
                              active ? "text-ink" : "text-[var(--text-secondary)]"
                            }`}
                          >
                            {dayNumOf(d.date)}
                          </span>
                          <span
                            aria-hidden
                            className={`relative z-10 mt-1 h-1 w-1 rounded-full ${
                              active
                                ? "bg-[var(--accent-primary)]"
                                : hasLog
                                  ? "bg-[var(--line-strong)]"
                                  : "bg-transparent"
                            }`}
                          />
                        </button>
                      );
                    })}
                  </div>
                </div>
              ) : (
                <div className="flex items-center justify-between px-1 text-[11.5px] font-semibold text-muted">
                  <span className="num">
                    {formatDateKeyShort(data.start_date)} – {formatDateKeyShort(data.end_date)}
                  </span>
                  <span className="num">
                    有效记录{" "}
                    <strong className="text-ink">
                      {data.logged_days}/{data.total_days}
                    </strong>{" "}
                    天
                  </span>
                </div>
              )}

              {/* 核心圆环 + 碳蛋脂占比分析卡（对标视频 00:21） */}
              <section className="hero-glass rounded-[24px] p-4">
                <div className="flex items-center justify-between">
                  <p className="text-[12px] font-extrabold text-muted">
                    {period === "day"
                      ? focusDate === today
                        ? "今日摄入"
                        : `${formatDateKeyShort(focusDate)} 摄入`
                      : period === "week"
                        ? "近 7 天日均摄入"
                        : "近 30 天日均摄入"}
                  </p>
                  {period !== "day" && data.logged_days === 0 ? (
                    <span className="text-[11px] font-semibold text-muted">暂无记录</span>
                  ) : null}
                </div>

                <div className="mt-3.5 flex items-center gap-4">
                  <MacroRing
                    carbs={primaryStats.carbs}
                    protein={primaryStats.protein}
                    fat={primaryStats.fat}
                    centerValue={primaryStats.kcal}
                    centerUnit="kcal"
                    centerSubLabel={
                      targets?.calorie_target ? `目标 ${targets.calorie_target}` : undefined
                    }
                    size={116}
                  />

                  <div className="min-w-0 flex-1 space-y-2.5">
                    <MacroRatioRow
                      label="碳水"
                      value={primaryStats.carbs}
                      target={targets?.carbs_target_g}
                      color={MACRO_COLOR_CARBS}
                    />
                    <MacroRatioRow
                      label="蛋白质"
                      value={primaryStats.protein}
                      target={targets?.protein_target_g}
                      color={MACRO_COLOR_PROTEIN}
                    />
                    <MacroRatioRow
                      label="脂肪"
                      value={primaryStats.fat}
                      target={targets?.fat_target_g}
                      color={MACRO_COLOR_FAT}
                    />
                  </div>
                </div>
              </section>

              {/* 摄入趋势柱状图（对标视频 00:21 / 00:23） */}
              <section className="smoked-glass rounded-[24px] p-4">
                <div className="flex items-center justify-between gap-2">
                  <p className="text-[13px] font-extrabold text-ink">摄入趋势</p>
                  {activeBarPoint ? (
                    <span className="num text-[11.5px] font-semibold text-muted">
                      {formatDateKeyShort(activeBarPoint.date)} ·{" "}
                      <strong className="text-ink">
                        {Math.round(metricValue(activeBarPoint, metric))}
                      </strong>{" "}
                      {activeMetric.unit}
                    </span>
                  ) : null}
                </div>

                {/* 4 指标切换 */}
                <div className="mt-3 grid grid-cols-4 gap-1 rounded-full border border-[var(--border-subtle)] bg-[var(--surface-subtle)] p-0.5">
                  {METRIC_TABS.map((tab) => {
                    const active = metric === tab.key;
                    return (
                      <button
                        key={tab.key}
                        type="button"
                        onClick={() => {
                          void hapticLight();
                          setMetric(tab.key);
                        }}
                        className="relative rounded-full py-1.5 text-[11px] font-bold"
                      >
                        {active ? (
                          <motion.span
                            layoutId="nut-trend-metric"
                            transition={SPRING}
                            className="smoked-glass absolute inset-0 rounded-full"
                          />
                        ) : null}
                        <span
                          className={`relative z-10 flex items-center justify-center gap-1 ${
                            active ? "text-ink" : "text-muted"
                          }`}
                        >
                          <span
                            className="h-1.5 w-1.5 rounded-full"
                            style={{ backgroundColor: tab.color }}
                            aria-hidden
                          />
                          {tab.label}
                        </span>
                      </button>
                    );
                  })}
                </div>

                {/* 柱状图主体 */}
                <TrendBarChart
                  points={daily}
                  metric={metric}
                  color={activeMetric.color}
                  targetValue={targetForMetric}
                  selectedDate={activeBarPoint?.date ?? null}
                  compact={period === "month"}
                  onSelect={(d) => {
                    void hapticLight();
                    setPickedBarDate(d);
                    if (period === "day") setFocusDate(d);
                  }}
                />
              </section>

              {/* 热量缺口 & 达标概览 */}
              <section className="grid grid-cols-2 gap-2.5">
                <div className="smoked-glass flex flex-col justify-between rounded-[22px] p-3.5">
                  <div className="flex items-center justify-between">
                    <span className="text-[11px] font-semibold text-muted">
                      {period === "day"
                        ? deficitVal != null && deficitVal < 0
                          ? "当日热量盈余"
                          : "当日热量缺口"
                        : deficitVal != null && deficitVal < 0
                          ? "日均热量盈余"
                          : "日均热量缺口"}
                    </span>
                    <Flame size={14} className="text-accent-text" />
                  </div>
                  {baseEnergy == null ? (
                    <>
                      <p className="mt-2 text-[13px] font-bold text-ink">待计算</p>
                      <Link
                        to="/me/settings"
                        className="mt-1.5 text-[11px] font-bold text-accent-text"
                      >
                        补全资料解锁 ›
                      </Link>
                    </>
                  ) : !hasEnergyLog ? (
                    <>
                      <p className="mt-2 text-[15px] font-bold text-muted">暂无记录</p>
                      <p className="mt-2 text-[10.5px] text-muted">
                        {period === "day" ? "当日记餐后自动计算" : "记录饮食后自动统计"}
                      </p>
                    </>
                  ) : (
                    <>
                      <p
                        className={`num mt-2 font-display text-[22px] font-extrabold leading-none ${
                          deficitVal! < 0 ? "text-danger" : "text-[var(--text-primary)]"
                        }`}
                      >
                        <NumberFlow value={Math.abs(deficitVal!)} />
                        <span className="ml-1 text-[11px] font-semibold text-muted">
                          {period === "day" ? "kcal" : "kcal/天"}
                        </span>
                      </p>
                      {period === "day" ? (
                        <p className="num mt-2 text-[10.5px] text-muted">
                          {baseLabel} {Math.round(baseEnergy)} · 摄入 {Math.round(primaryStats.kcal)}
                        </p>
                      ) : (
                        <p className="num mt-2 text-[10.5px] text-muted">
                          已记 {data.logged_days} 天 · 累计
                          {cumulativeDeficitVal != null && cumulativeDeficitVal < 0 ? "盈余 " : "缺口 "}
                          {Math.abs(cumulativeDeficitVal ?? 0)} kcal
                        </p>
                      )}
                    </>
                  )}
                </div>

                <div className="smoked-glass flex flex-col justify-between rounded-[22px] p-3.5">
                  <div className="flex items-center justify-between">
                    <span className="text-[11px] font-semibold text-muted">
                      {period === "month" ? "本月达标" : "本周达标"}
                    </span>
                    <Target size={14} className="text-accent-text" />
                  </div>
                  <p className="num mt-2 font-display text-[22px] font-extrabold leading-none text-[var(--text-primary)]">
                    {data.target_hit_days != null ? (
                      <>
                        <NumberFlow value={data.target_hit_days} />
                        <span className="ml-0.5 text-[12px] font-semibold text-muted">
                          /{data.total_days} 天
                        </span>
                      </>
                    ) : (
                      <span className="text-[15px] text-muted">—</span>
                    )}
                  </p>
                  <p className="num mt-2 flex items-center gap-1 text-[10.5px] text-muted">
                    <Droplets size={11} className="text-accent-text" />
                    日均饮水 {data.averages.avg_water_ml} ml
                  </p>
                </div>
              </section>
              {/* AI 教练饮食复盘（纯饮食语境，不跨跳训练周报） */}
              <button
                type="button"
                onClick={askCoachNutrition}
                className="smoked-glass pressable flex w-full items-center justify-between gap-3 rounded-[22px] p-3.5 text-left"
              >
                <div className="flex min-w-0 flex-1 items-center gap-2.5">
                  <span className="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-tint text-accent-text">
                    <Sparkles size={17} />
                  </span>
                  <div className="min-w-0 flex-1">
                    <p className="text-[13px] font-extrabold text-ink">
                      让 AI 教练分析近期饮食
                    </p>
                    <p className="mt-0.5 truncate text-[11px] text-muted">
                      结合训练目标看热量、蛋白缺口与下餐搭配
                    </p>
                  </div>
                </div>
                <ChevronRight size={16} className="shrink-0 text-muted" />
              </button>
            </motion.div>
          </AnimatePresence>
        ) : null}
      </div>
    </div>
  );
}

function MacroRatioRow({
  label,
  value,
  target,
  color,
}: {
  label: string;
  value: number;
  target?: number | null;
  color: string;
}) {
  const hasTarget = target != null && target > 0;
  const pct = hasTarget ? Math.round((value / target!) * 100) : null;
  const barWidth = hasTarget ? Math.min(100, Math.max(0, (value / target!) * 100)) : 0;
  return (
    <div>
      <div className="flex items-baseline justify-between gap-2">
        <span className="flex items-center gap-1.5 text-[11.5px] font-semibold text-muted">
          <span
            className="h-2 w-2 shrink-0 rounded-full"
            style={{ backgroundColor: color }}
            aria-hidden
          />
          {label}
        </span>
        <span className="num text-[11.5px]">
          <strong className="font-extrabold text-ink">{Math.round(value)}</strong>
          {hasTarget ? (
            <>
              <span className="text-muted"> / {target}g</span>
              <span className="ml-1.5 font-bold text-accent-text">{pct}%</span>
            </>
          ) : (
            <span className="text-muted">g</span>
          )}
        </span>
      </div>
      <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-[var(--line)]">
        <div
          className="h-full rounded-full transition-[width] duration-300"
          style={{ width: `${barWidth}%`, backgroundColor: color }}
        />
      </div>
    </div>
  );
}

function TrendBarChart({
  points,
  metric,
  color,
  targetValue,
  selectedDate,
  compact,
  onSelect,
}: {
  points: NutritionDailyPoint[];
  metric: TrendMetric;
  color: string;
  targetValue: number | null;
  selectedDate: string | null;
  compact: boolean;
  onSelect: (date: string) => void;
}) {
  if (!points.length) {
    return <p className="py-10 text-center text-[12px] text-muted">暂无趋势数据</p>;
  }

  const values = points.map((p) => metricValue(p, metric));
  const rawMax = Math.max(...values, targetValue ?? 0, 1);
  const scaleMax = rawMax * 1.15;
  const targetPct =
    targetValue != null && targetValue > 0
      ? Math.min(96, Math.max(8, (targetValue / scaleMax) * 100))
      : null;

  return (
    <div className="mt-4">
      <div className="relative h-[156px] w-full pt-4">
        {/* 目标虚线 */}
        {targetPct != null ? (
          <div
            className="pointer-events-none absolute inset-x-0 border-t border-dashed border-[var(--line-strong)]"
            style={{ bottom: `${targetPct}%` }}
          >
            <span className="num absolute -top-4 right-0 rounded bg-[var(--bg-elevated)] px-1.5 py-0.5 text-[9.5px] font-bold text-muted">
              目标 {Math.round(targetValue!)}
            </span>
          </div>
        ) : null}

        {/* 柱子行 */}
        <div
          className={`flex h-full items-end ${compact ? "gap-[3px]" : "gap-2"}`}
        >
          {points.map((pt) => {
            const val = metricValue(pt, metric);
            const hPct = val > 0 ? Math.max(5, Math.min(100, (val / scaleMax) * 100)) : 0;
            const active = pt.date === selectedDate;
            return (
              <button
                key={pt.date}
                type="button"
                onClick={() => onSelect(pt.date)}
                className="group relative flex h-full flex-1 flex-col items-center justify-end"
              >
                {!compact && val > 0 ? (
                  <span
                    className={`num mb-1 text-[9.5px] font-bold ${
                      active ? "text-ink" : "text-muted"
                    }`}
                  >
                    {Math.round(val)}
                  </span>
                ) : null}
                <div className="relative flex w-full flex-1 items-end justify-center">
                  {hPct > 0 ? (
                    <motion.div
                      initial={{ scaleY: 0 }}
                      animate={{ scaleY: 1 }}
                      transition={{ duration: 0.38, ease: "easeOut" }}
                      style={{
                        height: `${hPct}%`,
                        transformOrigin: "bottom",
                        backgroundColor: color,
                        opacity: active ? 1 : 0.48,
                        boxShadow: active ? `0 0 12px ${color}` : undefined,
                      }}
                      className={`w-full ${
                        compact ? "rounded-t-[3px]" : "max-w-[26px] rounded-t-[8px]"
                      }`}
                    />
                  ) : (
                    <div
                      className={`h-[3px] w-full rounded-full bg-[var(--line)] ${
                        compact ? "" : "max-w-[26px]"
                      }`}
                    />
                  )}
                </div>
              </button>
            );
          })}
        </div>
      </div>

      {/* X 轴日期标签 */}
      <div className="mt-2 flex items-center justify-between text-[10px] font-semibold text-muted">
        {compact ? (
          <>
            <span className="num">{formatDateKeyShort(points[0].date)}</span>
            <span className="num">
              {formatDateKeyShort(points[Math.floor(points.length / 2)].date)}
            </span>
            <span className="num">{formatDateKeyShort(points[points.length - 1].date)}</span>
          </>
        ) : (
          points.map((pt) => {
            const active = pt.date === selectedDate;
            return (
              <span
                key={pt.date}
                className={`num flex-1 text-center ${
                  active ? "font-extrabold text-accent-text" : "text-muted"
                }`}
              >
                {weekdayOf(pt.date)}
              </span>
            );
          })
        )}
      </div>
    </div>
  );
}
