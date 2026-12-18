import { useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { BookOpen, ChevronLeft, ChevronRight, MessageSquare } from "lucide-react";
import { api } from "../lib/api";
import { WeightTrendChart } from "../components/dashboard/WeightTrendChart";
import {
  buildVerdict,
  exerciseHistory,
  type HistPoint,
} from "../components/training/exerciseHistory";
import {
  formatDisplayWeight,
  usePreferencesStore,
  weightUnitLabel,
} from "../store/preferences";
import type { ExerciseStat, TrainingSession } from "../types";

type ChartMetric = "weight" | "1rm" | "volume";

function calcEpley1Rm(weight: number | null, reps: number | null): number | null {
  if (weight == null || weight <= 0) return null;
  const r = reps && reps > 1 ? reps : 1;
  return r === 1 ? weight : Math.round(weight * (1 + r / 30) * 10) / 10;
}

export function ExerciseTrendPage() {
  const { name: raw = "" } = useParams();
  const name = decodeName(raw);
  const navigate = useNavigate();
  const { weightUnit } = usePreferencesStore();
  const unitLabel = weightUnitLabel(weightUnit);

  const { data: sessions = [], isLoading } = useQuery({
    queryKey: ["training-sessions"],
    queryFn: () => api<TrainingSession[]>("/api/training/sessions?limit=50"),
  });
  const { data: exercises = [] } = useQuery({
    queryKey: ["exercises"],
    queryFn: () => api<ExerciseStat[]>("/api/training/exercises"),
  });

  const stat = exercises.find((e) => e.name === name) ?? null;
  const history = useMemo(() => exerciseHistory(sessions, name), [sessions, name]);

  const hasVolume = history.some((p) => p.volume != null && p.volume > 0);
  const hasWeight = history.some((p) => p.weight != null);
  const [metric, setMetric] = useState<ChartMetric>("weight");

  const chartMetric: ChartMetric =
    metric === "volume" && hasVolume
      ? "volume"
      : metric === "1rm" && hasWeight
        ? "1rm"
        : !hasWeight && hasVolume
          ? "volume"
          : "weight";

  const chartPoints = useMemo(() => {
    const rows = [...history].reverse();
    if (chartMetric === "volume") {
      return rows
        .filter((p) => p.volume != null && p.volume > 0)
        .map((p) => ({
          date: p.date,
          weight: p.weight ?? 0,
          reps: p.reps,
          volume: p.volume,
          oneRm: calcEpley1Rm(p.weight, p.reps),
        }));
    }
    return rows
      .filter((p): p is HistPoint & { weight: number } => p.weight != null)
      .map((p) => ({
        date: p.date,
        weight: p.weight,
        reps: p.reps,
        volume: p.volume,
        oneRm: calcEpley1Rm(p.weight, p.reps),
      }));
  }, [history, chartMetric]);

  const records = useMemo(() => {
    let bestW: number | null = stat?.best_weight ?? null;
    let best1Rm: number | null = stat?.best_estimate_1rm ?? stat?.estimate_1rm ?? null;
    let bestVol: number | null = null;
    for (const p of history) {
      if (p.weight != null && (bestW == null || p.weight > bestW)) bestW = p.weight;
      const rm = calcEpley1Rm(p.weight, p.reps);
      if (rm != null && (best1Rm == null || rm > best1Rm)) best1Rm = rm;
      if (p.volume != null && (bestVol == null || p.volume > bestVol)) bestVol = p.volume;
    }
    return { bestW, best1Rm, bestVol };
  }, [history, stat]);

  const verdict = useMemo(() => buildVerdict(history, stat), [history, stat]);
  const isPr =
    stat?.last_weight != null &&
    stat?.best_weight != null &&
    Math.abs(stat.last_weight - stat.best_weight) < 0.01;

  return (
    <div className="flex min-h-full flex-col px-4 pb-8 pt-3 rise-in">
      {/* 顶栏 */}
      <div className="flex items-center justify-between gap-2">
        <button
          type="button"
          onClick={() => navigate(-1)}
          aria-label="返回"
          className="pressable grid h-9 w-9 shrink-0 place-items-center rounded-md border border-line bg-elevated text-ink"
        >
          <ChevronLeft className="h-4 w-4" />
        </button>
        <Link
          to={`/exercises?q=${encodeURIComponent(name)}`}
          className="pressable inline-flex items-center gap-1 rounded-lg border border-line bg-elevated px-2.5 py-1.5 text-[11.5px] font-bold text-ink"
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
          {stat?.muscle && (
            <span className="rounded-md bg-tint px-2 py-0.5 text-[11px] font-bold text-accent-text">
              {stat.muscle}
            </span>
          )}
          {isPr && (
            <span className="rounded bg-ink px-1.5 py-0.5 text-[9.5px] font-extrabold text-[color:var(--accent-ink,#ece7fb)]">
              PR
            </span>
          )}
        </div>
      </div>

      {/* 顶部 3 格战绩卡 */}
      <div className="mt-3.5 grid grid-cols-3 gap-2">
        <div className="rounded-xl border border-line bg-elevated px-3 py-2.5">
          <p className="text-[11px] font-semibold text-muted">历史最高</p>
          <p className="num mt-1 text-lg font-bold leading-none text-ink">
            {records.bestW != null ? formatDisplayWeight(records.bestW, weightUnit) : "—"}
            <small className="ml-0.5 text-[10.5px] font-medium text-muted">{unitLabel}</small>
          </p>
        </div>
        <div className="rounded-xl border border-line bg-elevated px-3 py-2.5">
          <p className="text-[11px] font-semibold text-muted">最高 1RM</p>
          <p className="num mt-1 text-lg font-bold leading-none text-accent-text">
            {records.best1Rm != null ? formatDisplayWeight(records.best1Rm, weightUnit) : "—"}
            <small className="ml-0.5 text-[10.5px] font-medium text-muted">{unitLabel}</small>
          </p>
        </div>
        <div className="rounded-xl border border-line bg-elevated px-3 py-2.5">
          <p className="text-[11px] font-semibold text-muted">最佳容量</p>
          <p className="num mt-1 truncate text-lg font-bold leading-none text-ink">
            {records.bestVol != null
              ? formatDisplayWeight(records.bestVol, weightUnit)
              : "—"}
            <small className="ml-0.5 text-[10.5px] font-medium text-muted">{unitLabel}</small>
          </p>
        </div>
      </div>

      {/* 趋势图表卡 */}
      {chartPoints.length > 0 && (
        <section className="mt-3.5 rounded-2xl border border-line bg-elevated p-3.5">
          <div className="flex items-center justify-between gap-2">
            <div className="min-w-0">
              <p className="text-[12px] font-bold text-ink">
                {chartMetric === "volume"
                  ? "单场容量走势"
                  : chartMetric === "1rm"
                    ? "估算 1RM 走势"
                    : "最大重量走势"}
              </p>
              {verdict && (
                <p className="mt-0.5 truncate text-[10.5px] text-muted">{verdict.title}</p>
              )}
            </div>
            <div className="flex shrink-0 rounded-lg bg-bg p-0.5">
              {hasWeight && (
                <>
                  <button
                    type="button"
                    onClick={() => setMetric("weight")}
                    className={`pressable rounded-md px-2 py-1 text-[10.5px] font-bold ${
                      chartMetric === "weight" ? "bg-elevated text-ink shadow-sm" : "text-muted"
                    }`}
                  >
                    重量
                  </button>
                  <button
                    type="button"
                    onClick={() => setMetric("1rm")}
                    className={`pressable rounded-md px-2 py-1 text-[10.5px] font-bold ${
                      chartMetric === "1rm" ? "bg-elevated text-ink shadow-sm" : "text-muted"
                    }`}
                  >
                    1RM
                  </button>
                </>
              )}
              {hasVolume && (
                <button
                  type="button"
                  onClick={() => setMetric("volume")}
                  className={`pressable rounded-md px-2 py-1 text-[10.5px] font-bold ${
                    chartMetric === "volume" ? "bg-elevated text-ink shadow-sm" : "text-muted"
                  }`}
                >
                  容量
                </button>
              )}
            </div>
          </div>

          <div className="mt-2">
            {isLoading ? (
              <p className="py-8 text-center text-sm text-muted">加载中…</p>
            ) : (
              <WeightTrendChart
                points={chartPoints}
                metric={chartMetric}
                unit={weightUnit}
              />
            )}
          </div>
        </section>
      )}

      {/* 问教练轻入口 */}
      <Link
        to="/coach"
        className="pressable mt-3.5 flex items-center justify-between gap-3 rounded-2xl border border-line bg-elevated px-3.5 py-3"
      >
        <div className="flex items-center gap-2.5 min-w-0">
          <span className="grid h-8 w-8 shrink-0 place-items-center rounded-xl bg-tint text-accent-text">
            <MessageSquare className="h-4 w-4" />
          </span>
          <div className="min-w-0">
            <p className="text-[13px] font-bold text-ink">问教练怎么突破「{name}」</p>
            <p className="mt-0.5 truncate text-[11px] text-muted">
              结合历史重量与体感，获取下阶段配重建议
            </p>
          </div>
        </div>
        <ChevronRight className="h-4 w-4 shrink-0 text-muted/60" />
      </Link>

      {/* 结构化历史做组卡片 */}
      <section className="mt-4">
        <div className="flex items-center justify-between px-0.5">
          <p className="text-[12px] font-bold text-muted">历史做组明细</p>
          <span className="num text-[11px] text-muted">共 {history.length} 场</span>
        </div>

        {history.length === 0 ? (
          <div className="mt-2 rounded-2xl border border-line bg-elevated p-5 text-center">
            <p className="text-sm text-muted">完成并勾选组次后会出现在这里。</p>
          </div>
        ) : (
          <div className="mt-2 space-y-2.5">
            {history.map((p, i) => {
              const prev = history[i + 1];
              const delta =
                p.weight != null && prev?.weight != null
                  ? Math.round((p.weight - prev.weight) * 10) / 10
                  : null;
              return (
                <article
                  key={`${p.date}-${p.sessionId}`}
                  className="rounded-2xl border border-line bg-elevated p-3.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div>
                      <p className="num text-[14px] font-bold text-ink">{p.date}</p>
                      <p className="mt-0.5 text-[11px] text-muted">
                        {p.split || "训练"} · <span className="num">{p.setsDone}</span> 组
                        {p.volume != null && p.volume > 0 ? (
                          <>
                            {" "}
                            · 容量{" "}
                            <span className="num">
                              {formatDisplayWeight(p.volume, weightUnit)}
                            </span>{" "}
                            {unitLabel}
                          </>
                        ) : null}
                      </p>
                    </div>
                    <div className="text-right">
                      <p className="num text-[14px] font-bold text-ink">
                        {p.weight != null
                          ? `${formatDisplayWeight(p.weight, weightUnit)} ${unitLabel}`
                          : "自重"}
                        {p.reps != null ? ` × ${p.reps}` : ""}
                      </p>
                      {delta != null && delta !== 0 && (
                        <p
                          className={`num mt-0.5 text-[11px] font-bold ${
                            delta > 0 ? "text-ok" : "text-danger"
                          }`}
                        >
                          {delta > 0
                            ? `较上场 +${formatDisplayWeight(delta, weightUnit)}`
                            : `较上场 ${formatDisplayWeight(delta, weightUnit)}`}{" "}
                          {unitLabel}
                        </p>
                      )}
                      {delta === 0 && (
                        <p className="mt-0.5 text-[11px] text-muted">较上场持平</p>
                      )}
                    </div>
                  </div>

                  {p.sets.length > 0 && (
                    <div className="mt-2.5 grid grid-cols-2 gap-1.5 border-t border-line pt-2.5">
                      {p.sets.map((s, idx) => {
                        const isTop = p.weight != null && s.weight === p.weight;
                        return (
                          <div
                            key={idx}
                            className={`flex items-center justify-between rounded-lg px-2.5 py-1.5 text-[11.5px] ${
                              isTop ? "bg-tint/70 text-ink" : "bg-bg text-ink"
                            }`}
                          >
                            <span className="num text-[10.5px] text-muted">第{idx + 1}组</span>
                            <span className="num font-bold">
                              {s.weight != null
                                ? `${formatDisplayWeight(s.weight, weightUnit)}${unitLabel}`
                                : "自重"}
                              {s.reps != null ? ` × ${s.reps}` : ""}
                            </span>
                            {s.feeling ? (
                              <span className="text-[10px] text-muted">{s.feeling}</span>
                            ) : (
                              <span />
                            )}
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
