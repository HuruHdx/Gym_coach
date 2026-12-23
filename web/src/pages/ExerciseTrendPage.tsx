import { useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AnimatePresence, motion } from "framer-motion";
import {
  BookOpen,
  ChevronRight,
  MessageSquare,
  Sparkles,
} from "lucide-react";
import { BackButton } from "../components/BackButton";
import { api } from "../lib/api";
import { WeightTrendChart } from "../components/dashboard/WeightTrendChart";
import {
  buildExerciseCoaching,
  buildVerdict,
  formatDaysAgo,
  fromApiExerciseHistory,
  type VerdictTone,
} from "../components/training/exerciseHistory";
import {
  formatDisplayWeight,
  usePreferencesStore,
  weightUnitLabel,
} from "../store/preferences";
import type { ExerciseHistoryResponse } from "../types";

type ChartMetric = "weight" | "1rm" | "volume" | "reps";

const PILL_SPRING = { type: "spring" as const, stiffness: 420, damping: 34 };

function calcEpley1Rm(weight: number | null, reps: number | null): number | null {
  if (weight == null || weight <= 0) return null;
  const r = reps && reps > 1 ? reps : 1;
  return r === 1 ? weight : Math.round(weight * (1 + r / 30) * 10) / 10;
}

const VERDICT_BADGE_CLS: Record<VerdictTone, string> = {
  pr: "bg-accent text-accent-ink",
  up: "bg-done-bg text-ok",
  plateau: "bg-tint text-accent-text",
  down: "bg-danger/15 text-danger",
  flat: "bg-bg text-muted",
};

export function ExerciseTrendPage() {
  const { name: raw = "" } = useParams();
  const name = decodeName(raw);
  const navigate = useNavigate();
  const { weightUnit } = usePreferencesStore();
  const unitLabel = weightUnitLabel(weightUnit);

  const { data: historyResp, isLoading } = useQuery({
    queryKey: ["exercise-history", name],
    queryFn: () =>
      api<ExerciseHistoryResponse>(
        `/api/training/exercise-history?name=${encodeURIComponent(name)}`,
      ),
    enabled: Boolean(name),
  });

  const { data: resolvedInfo } = useQuery({
    queryKey: ["exercise-resolve", name],
    queryFn: () =>
      api<{ items: Record<string, { id?: string }> }>(
        `/api/exercises/resolve?names=${encodeURIComponent(name)}`,
      ),
    enabled: Boolean(name),
    staleTime: 10 * 60 * 1000,
  });

  const [range, setRange] = useState<"10" | "all">("10");
  const [activeTab, setActiveTab] = useState<"trend" | "history">("trend");

  const stat = historyResp?.stat ?? null;
  const muscle = historyResp?.muscle ?? stat?.muscle ?? null;
  const resolvedId = resolvedInfo?.items?.[name]?.id ?? null;

  const history = useMemo(
    () => fromApiExerciseHistory(historyResp?.sessions ?? []),
    [historyResp?.sessions],
  );

  const hasWeight = history.some((p) => p.weight != null && p.weight > 0);
  const hasVolume = history.some((p) => p.volume != null && p.volume > 0);
  const hasReps = history.some((p) => p.reps != null && p.reps > 0);
  const isBodyweightOnly = !hasWeight && hasReps;

  const [metric, setMetric] = useState<ChartMetric>("weight");
  const chartMetric: ChartMetric = isBodyweightOnly
    ? "reps"
    : metric === "volume" && hasVolume
      ? "volume"
      : metric === "1rm" && hasWeight
        ? "1rm"
        : "weight";

  const chartPoints = useMemo(() => {
    const ordered = [...history].reverse();
    const sliced = range === "10" && ordered.length > 10 ? ordered.slice(-10) : ordered;
    if (chartMetric === "reps") {
      return sliced
        .filter((p) => p.reps != null && p.reps > 0)
        .map((p) => ({
          date: p.date,
          weight: 0,
          reps: p.reps,
          volume: p.volume,
          oneRm: null,
        }));
    }
    if (chartMetric === "volume") {
      return sliced
        .filter((p) => p.volume != null && p.volume > 0)
        .map((p) => ({
          date: p.date,
          weight: p.weight ?? 0,
          reps: p.reps,
          volume: p.volume,
          oneRm: calcEpley1Rm(p.weight, p.reps),
        }));
    }
    return sliced
      .filter((p) => p.weight != null && p.weight > 0)
      .map((p) => ({
        date: p.date,
        weight: p.weight!,
        reps: p.reps,
        volume: p.volume,
        oneRm: calcEpley1Rm(p.weight, p.reps),
      }));
  }, [history, chartMetric, range]);

  // 带锚点日期的顶部战绩统计
  const records = useMemo(() => {
    let bestW: number | null = null;
    let bestWReps: number | null = null;
    let bestWDate: string | null = null;
    let best1Rm: number | null = stat?.best_estimate_1rm ?? stat?.estimate_1rm ?? null;
    let bestVol: number | null = null;
    let bestVolDate: string | null = null;
    let bestSetReps: number | null = null;
    let bestSetRepsDate: string | null = null;
    let bestSessionReps: number | null = null;
    let bestSessionRepsDate: string | null = null;

    for (const p of history) {
      if (p.weight != null && p.weight > 0) {
        if (bestW == null || p.weight > bestW) {
          bestW = p.weight;
          bestWReps = p.reps;
          bestWDate = p.date.slice(5);
        }
        const rm = calcEpley1Rm(p.weight, p.reps);
        if (rm != null && (best1Rm == null || rm > best1Rm)) best1Rm = rm;
      }
      if (p.volume != null && p.volume > 0 && (bestVol == null || p.volume > bestVol)) {
        bestVol = p.volume;
        bestVolDate = p.date.slice(5);
      }
      let sessionTotalReps = 0;
      for (const s of p.sets) {
        if (s.isWarmup || s.reps == null || s.reps <= 0) continue;
        sessionTotalReps += s.reps;
        if (bestSetReps == null || s.reps > bestSetReps) {
          bestSetReps = s.reps;
          bestSetRepsDate = p.date.slice(5);
        }
      }
      if (sessionTotalReps > 0 && (bestSessionReps == null || sessionTotalReps > bestSessionReps)) {
        bestSessionReps = sessionTotalReps;
        bestSessionRepsDate = p.date.slice(5);
      }
    }
    return {
      bestW,
      bestWReps,
      bestWDate,
      best1Rm,
      bestVol,
      bestVolDate,
      bestSetReps,
      bestSetRepsDate,
      bestSessionReps,
      bestSessionRepsDate,
    };
  }, [history, stat]);

  const verdict = useMemo(
    () => buildVerdict(history, stat, weightUnit),
    [history, stat, weightUnit],
  );
  const coaching = useMemo(
    () => buildExerciseCoaching(history, name, stat, verdict, weightUnit),
    [history, name, stat, verdict, weightUnit],
  );

  function askCoach(promptText: string) {
    try {
      sessionStorage.setItem("coach_prefill", promptText);
    } catch {
      /* ignore */
    }
    navigate("/coach");
  }

  const guideTo = resolvedId
    ? `/exercises/${encodeURIComponent(resolvedId)}`
    : `/exercises?q=${encodeURIComponent(name)}`;

  return (
    <div className="flex min-h-full flex-col px-4 pb-8 pt-3 rise-in">
      {/* 顶栏 */}
      <div className="flex items-center justify-between gap-2">
        <BackButton variant="glass" onClick={() => navigate(-1)} />
        <Link
          to={guideTo}
          className="smoked-glass pressable inline-flex items-center gap-1 rounded-full px-2.5 py-1.5 text-[11.5px] font-bold text-ink"
        >
          <BookOpen className="h-3.5 w-3.5 text-accent-text" />
          动作要领
        </Link>
      </div>

      {/* 标题与部位 */}
      <div className="mt-3">
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="font-display text-[22px] font-extrabold tracking-tight text-ink">
            {name}
          </h1>
          {muscle && (
            <span className="rounded-md bg-tint px-2 py-0.5 text-[11px] font-bold text-accent-text">
              {muscle}
            </span>
          )}
          {stat?.is_new_pr && (
            <span className="rounded bg-accent px-1.5 py-0.5 text-[9.5px] font-extrabold text-accent-ink">
              PR
            </span>
          )}
        </div>
        {history.length > 0 && (
          <p className="mt-1 text-[11.5px] text-muted">
            最近 {formatDaysAgo(history[0].date) ?? history[0].date} · 累计 {history.length} 场
          </p>
        )}
      </div>

      {/* 方案 A：顶部 2 格轻 Tab（数据趋势 | 历史记录） */}
      <div className="smoked-glass mt-3.5 flex rounded-full p-[3px]">
        {(
          [
            ["trend", "数据趋势"],
            ["history", "做组记录"],
          ] as const
        ).map(([key, label]) => {
          const on = activeTab === key;
          return (
            <button
              key={key}
              type="button"
              onClick={() => setActiveTab(key)}
              className={`pressable relative flex-1 rounded-full py-1.5 text-[12.5px] font-bold ${
                on ? "text-ink" : "text-muted"
              }`}
            >
              {on ? (
                <motion.span
                  layoutId="exercise-trend-tab-pill"
                  className="smoked-glass absolute inset-0 rounded-full"
                  transition={PILL_SPRING}
                />
              ) : null}
              <span className="relative z-10">
                {label}
                {key === "history" && history.length > 0 && (
                  <span className="num font-num ml-1 text-[11px] opacity-70">({history.length})</span>
                )}
              </span>
            </button>
          );
        })}
      </div>

      {activeTab === "trend" ? (
        <>
          {/* 1. 顶部 3 格战绩卡（区分负重 / 纯徒手） */}
          {isBodyweightOnly ? (
            <div className="mt-3.5 grid grid-cols-3 gap-2">
              <StatTile
                label="单组最高"
                value={records.bestSetReps != null ? String(records.bestSetReps) : "—"}
                unit="次"
                sub={records.bestSetRepsDate ? `${records.bestSetRepsDate} 达成` : null}
              />
              <StatTile
                label="单场最多"
                value={records.bestSessionReps != null ? String(records.bestSessionReps) : "—"}
                unit="次"
                accent
                sub={records.bestSessionRepsDate ? `${records.bestSessionRepsDate} 达成` : null}
              />
              <StatTile
                label="累计训练"
                value={String(history.length)}
                unit="场"
                sub={history[0] ? `近场 ${history[0].setsDone} 组` : null}
              />
            </div>
          ) : (
            <div className="mt-3.5 grid grid-cols-3 gap-2">
              <StatTile
                label="历史最高"
                value={records.bestW != null ? formatDisplayWeight(records.bestW, weightUnit) : "—"}
                unit={records.bestW != null ? unitLabel : ""}
                sub={
                  records.bestWDate
                    ? `${records.bestWReps != null ? `×${records.bestWReps} · ` : ""}${records.bestWDate}`
                    : null
                }
              />
              <StatTile
                label="估算 1RM"
                value={records.best1Rm != null ? formatDisplayWeight(records.best1Rm, weightUnit) : "—"}
                unit={records.best1Rm != null ? unitLabel : ""}
                accent
                sub={history.length > 0 ? `累计 ${history.length} 场` : null}
              />
              <StatTile
                label="最佳容量"
                value={records.bestVol != null ? formatDisplayWeight(records.bestVol, weightUnit) : "—"}
                unit={records.bestVol != null ? unitLabel : ""}
                sub={records.bestVolDate ? `${records.bestVolDate} 达成` : null}
              />
            </div>
          )}

          {/* 2. 直白状态判定 + 趋势图 */}
          {verdict && (
            <div className="smoked-glass mt-3.5 flex items-center gap-2.5 rounded-2xl px-3.5 py-2.5">
              <span
                className={`shrink-0 rounded-md px-2 py-0.5 text-[10.5px] font-extrabold ${VERDICT_BADGE_CLS[verdict.tone]}`}
              >
                {verdict.badge}
              </span>
              <div className="min-w-0 flex-1">
                <p className="truncate text-[13px] font-bold text-ink">{verdict.title}</p>
                {verdict.sub && (
                  <p className="mt-0.5 truncate text-[11px] text-muted">{verdict.sub}</p>
                )}
              </div>
            </div>
          )}

          {chartPoints.length > 0 && (
            <section className="smoked-glass mt-3 rounded-2xl p-3.5">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5">
                  <p className="text-[12px] font-bold text-ink">
                    {chartMetric === "reps"
                      ? "单组最高次数"
                      : chartMetric === "volume"
                        ? "单场容量走势"
                        : chartMetric === "1rm"
                          ? "估算 1RM 走势"
                          : "最大重量走势"}
                  </p>
                  {history.length > 10 && (
                    <div className="smoked-glass flex rounded-full p-0.5">
                      {(
                        [
                          ["10", "近10场"],
                          ["all", "全部"],
                        ] as const
                      ).map(([key, label]) => {
                        const on = range === key;
                        return (
                          <button
                            key={key}
                            type="button"
                            onClick={() => setRange(key)}
                            className={`pressable relative rounded-full px-1.5 py-0.5 text-[10px] font-bold ${
                              on ? "text-ink" : "text-muted"
                            }`}
                          >
                            {on ? (
                              <motion.span
                                layoutId="exercise-trend-range-pill"
                                className="smoked-glass absolute inset-0 rounded-full"
                                transition={PILL_SPRING}
                              />
                            ) : null}
                            <span className="relative z-10">{label}</span>
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>

                {!isBodyweightOnly && (
                  <div className="smoked-glass flex shrink-0 rounded-full p-0.5">
                    {(
                      [
                        ...(hasWeight
                          ? ([
                              ["weight", "重量"],
                              ["1rm", "1RM"],
                            ] as const)
                          : []),
                        ...(hasVolume ? ([["volume", "容量"]] as const) : []),
                      ] as const
                    ).map(([key, label]) => {
                      const on = chartMetric === key;
                      return (
                        <button
                          key={key}
                          type="button"
                          onClick={() => setMetric(key)}
                          className={`pressable relative rounded-full px-2 py-1 text-[10.5px] font-bold ${
                            on ? "text-ink" : "text-muted"
                          }`}
                        >
                          {on ? (
                            <motion.span
                              layoutId="exercise-trend-metric-pill"
                              className="smoked-glass absolute inset-0 rounded-full"
                              transition={PILL_SPRING}
                            />
                          ) : null}
                          <span className="relative z-10">{label}</span>
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>

              <div className="mt-2">
                {isLoading ? (
                  <p className="py-8 text-center text-sm text-muted">加载中…</p>
                ) : (
                  <AnimatePresence mode="wait">
                    <motion.div
                      key={`${chartMetric}-${range}`}
                      initial={{ opacity: 0 }}
                      animate={{ opacity: 1 }}
                      exit={{ opacity: 0 }}
                      transition={{ duration: 0.18 }}
                    >
                      <WeightTrendChart
                        points={chartPoints}
                        metric={chartMetric}
                        unit={weightUnit}
                      />
                    </motion.div>
                  </AnimatePresence>
                )}
              </div>
            </section>
          )}

          {/* 3. 下次怎么练 + RM 速查 + AI 教练动态快捷提问 */}
          {history.length > 0 ? (
            <section className="smoked-glass mt-3.5 rounded-2xl p-3.5">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1 text-[11.5px] font-extrabold text-accent-text">
                  <Sparkles className="h-3.5 w-3.5" />
                  下次训练建议
                </span>
                <button
                  type="button"
                  onClick={() => {
                    try {
                      sessionStorage.setItem(
                        "coach_prefill",
                        `__INPUT__:关于「${name}」，`,
                      );
                    } catch {
                      /* ignore */
                    }
                    navigate("/coach");
                  }}
                  className="pressable inline-flex items-center gap-0.5 text-[11px] font-bold text-muted"
                >
                  自由提问
                  <ChevronRight className="h-3.5 w-3.5" />
                </button>
              </div>

              <p className="mt-1.5 text-[15px] font-extrabold text-ink">{coaching.target}</p>
              <p className="mt-1 text-[11.5px] leading-relaxed text-muted">{coaching.reason}</p>

              {coaching.rmTable.length > 0 && (
                <div className="mt-3 grid grid-cols-4 gap-1.5 rounded-xl bg-bg/75 p-2 text-center">
                  {coaching.rmTable.map((item) => (
                    <div key={item.rm}>
                      <p className="text-[10px] font-semibold text-muted">{item.rm}RM</p>
                      <p className="num mt-0.5 text-[12px] font-bold text-ink">
                        {formatDisplayWeight(item.weight, weightUnit)}
                        <small className="ml-0.5 text-[9.5px] font-medium text-muted">
                          {unitLabel}
                        </small>
                      </p>
                    </div>
                  ))}
                </div>
              )}

              <div className="mt-3 flex flex-wrap gap-1.5 border-t border-line/70 pt-3">
                {coaching.prompts.map((item) => (
                  <button
                    key={item.label}
                    type="button"
                    onClick={() => askCoach(item.prompt)}
                    className="pressable inline-flex items-center gap-1 rounded-full bg-tint px-2.5 py-1.5 text-[11px] font-bold text-accent-text"
                  >
                    <MessageSquare className="h-3 w-3 shrink-0" />
                    {item.label}
                  </button>
                ))}
              </div>
            </section>
          ) : (
            !isLoading && (
              <div className="smoked-glass mt-4 rounded-2xl p-6 text-center">
                <p className="text-sm text-muted">完成并勾选组次后，这里会出现走势与配重建议。</p>
              </div>
            )
          )}
        </>
      ) : (
        /* 历史记录 Tab：极简单列竖直对齐数据表 */
        <section className="mt-3.5">
          {isLoading ? (
            <p className="mt-6 text-center text-sm text-muted">加载中…</p>
          ) : history.length === 0 ? (
            <div className="smoked-glass rounded-2xl p-6 text-center">
              <p className="text-sm text-muted">完成并勾选组次后会出现在这里。</p>
            </div>
          ) : (
            <div className="space-y-3">
              {history.map((p, i) => {
                const prev = history[i + 1];
                const delta =
                  p.weight != null && prev?.weight != null
                    ? Math.round((p.weight - prev.weight) * 10) / 10
                    : null;
                let workingIndex = 0;
                return (
                  <article
                    key={`${p.date}-${p.sessionId}`}
                    className="smoked-glass rounded-2xl px-4 py-3.5"
                  >
                    {/* 场次头部 */}
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <p className="num text-[14.5px] font-extrabold text-ink">{p.date}</p>
                        <p className="mt-0.5 text-[11.5px] text-muted">
                          {p.split || "训练"} · <span className="num">{p.setsDone}</span> 组
                          {p.volume != null && p.volume > 0 ? (
                            <>
                              {" "}
                              ·{" "}
                              <span className="num">
                                {formatDisplayWeight(p.volume, weightUnit)}
                              </span>{" "}
                              {unitLabel}
                            </>
                          ) : null}
                        </p>
                      </div>
                      <div className="text-right">
                        <p className="num text-[14.5px] font-extrabold text-ink">
                          {p.weight != null && p.weight > 0
                            ? `${formatDisplayWeight(p.weight, weightUnit)} ${unitLabel}${
                                p.reps != null ? ` × ${p.reps}` : ""
                              }`
                            : p.reps != null
                              ? `${p.reps} 次`
                              : "已打卡"}
                        </p>
                        {delta != null && delta !== 0 && (
                          <p
                            className={`num mt-0.5 text-[11px] font-bold ${
                              delta > 0 ? "text-ok" : "text-danger"
                            }`}
                          >
                            {delta > 0
                              ? `+${formatDisplayWeight(delta, weightUnit)}`
                              : formatDisplayWeight(delta, weightUnit)}{" "}
                            {unitLabel}
                          </p>
                        )}
                        {delta === 0 && (
                          <p className="mt-0.5 text-[11px] text-muted">持平</p>
                        )}
                      </div>
                    </div>

                    {/* 极简单列组明细：左序号固定宽 / 中重量左对齐 / 右体感固定宽 */}
                    {p.sets.length > 0 && (
                      <div className="mt-2.5 divide-y divide-line/70 border-t border-line/70 pt-1">
                        {p.sets.map((s, idx) => {
                          if (!s.isWarmup) workingIndex += 1;
                          const isTop =
                            !s.isWarmup && p.weight != null && s.weight === p.weight;
                          const loadText =
                            s.weight != null && s.weight > 0
                              ? `${formatDisplayWeight(s.weight, weightUnit)} ${unitLabel}${
                                  s.reps != null ? ` × ${s.reps}` : ""
                                }`
                              : s.reps != null
                                ? `${s.reps} 次`
                                : "完成";
                          return (
                            <div
                              key={idx}
                              className="flex items-center py-1.5 text-[13px]"
                            >
                              <span className="num w-7 shrink-0 text-[11.5px] font-semibold text-muted">
                                {s.isWarmup ? "热" : workingIndex}
                              </span>
                              <span
                                className={`num min-w-0 flex-1 ${
                                  s.isWarmup
                                    ? "font-medium text-muted"
                                    : isTop
                                      ? "font-extrabold text-accent-text"
                                      : "font-bold text-ink"
                                }`}
                              >
                                {loadText}
                              </span>
                              <span className="w-12 shrink-0 text-right text-[11px] text-muted">
                                {s.feeling || ""}
                              </span>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </article>
                );
              })}
            </div>
          )}
        </section>
      )}
    </div>
  );
}

function StatTile({
  label,
  value,
  unit,
  sub,
  accent = false,
}: {
  label: string;
  value: string;
  unit: string;
  sub?: string | null;
  accent?: boolean;
}) {
  return (
    <div className="hero-glass rounded-xl px-3 py-2.5">
      <p className="text-[11px] font-semibold text-muted">{label}</p>
      <p
        className={`num font-num mt-1 truncate text-lg font-bold leading-none ${
          accent ? "text-accent-text" : "text-ink"
        }`}
      >
        {value}
        {unit && <small className="ml-0.5 text-[10.5px] font-medium text-muted">{unit}</small>}
      </p>
      {sub && <p className="num mt-1 truncate text-[10px] text-muted">{sub}</p>}
    </div>
  );
}

function decodeName(raw: string) {
  try {
    return decodeURIComponent(raw);
  } catch {
    return raw;
  }
}
