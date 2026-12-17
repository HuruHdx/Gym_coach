import { useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, ChevronRight } from "lucide-react";
import { api } from "../lib/api";
import { WeightTrendChart } from "../components/dashboard/WeightTrendChart";
import {
  buildAdvice,
  buildVerdict,
  exerciseHistory,
  fmtWeight,
  type HistPoint,
} from "../components/training/exerciseHistory";
import type { ExerciseStat, TrainingSession } from "../types";

export function ExerciseTrendPage() {
  const { name: raw = "" } = useParams();
  const name = decodeName(raw);
  const navigate = useNavigate();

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
  const [metric, setMetric] = useState<"weight" | "volume">("weight");
  const hasWeight = history.some((p) => p.weight != null);
  const chartMetric =
    metric === "volume" && hasVolume ? "volume" : !hasWeight && hasVolume ? "volume" : "weight";
  const chartPoints = useMemo(() => {
    const rows = [...history].reverse();
    if (chartMetric === "volume") {
      return rows
        .filter((p) => p.volume != null && p.volume > 0)
        .map((p) => ({ date: p.date, weight: p.weight ?? 0, reps: p.reps, volume: p.volume }));
    }
    return rows
      .filter((p): p is HistPoint & { weight: number } => p.weight != null)
      .map((p) => ({ date: p.date, weight: p.weight, reps: p.reps, volume: p.volume }));
  }, [history, chartMetric]);

  const verdict = useMemo(() => buildVerdict(history, stat), [history, stat]);
  const advice = useMemo(() => buildAdvice(history), [history]);
  const isPr =
    stat?.last_weight != null &&
    stat?.best_weight != null &&
    Math.abs(stat.last_weight - stat.best_weight) < 0.01;

  return (
    <div className="flex min-h-full flex-col px-4 pb-8 pt-3 rise-in">
      <button
        type="button"
        onClick={() => navigate(-1)}
        className="pressable -ml-1 mb-1 inline-flex h-9 w-fit items-center gap-1 rounded-lg px-1 text-[13px] font-bold text-ink"
        aria-label="返回"
      >
        <ArrowLeft size={18} strokeWidth={2.25} />
        返回
      </button>

      <p className="text-[11px] font-bold text-muted">{stat?.muscle || "动作"}</p>
      <div className="mt-1 flex items-center gap-2">
        <h1 className="font-display text-[26px] font-extrabold tracking-tight">{name}</h1>
        {isPr && (
          <span className="rounded bg-ink px-1.5 py-0.5 text-[9px] font-extrabold text-[color:var(--accent-ink,#ece7fb)]">
            PR
          </span>
        )}
      </div>

      {verdict && (
        <div className="mt-3 rounded-2xl bg-tint px-4 py-3.5">
          <p className="text-[14px] font-extrabold leading-snug">{verdict.title}</p>
          {verdict.sub && (
            <p className="font-num mt-1 text-[11.5px] font-bold text-accent-text">{verdict.sub}</p>
          )}
        </div>
      )}

      {chartPoints.length > 0 && (
        <section className="mt-4">
          <div className="flex items-center justify-between gap-2">
            <p className="text-[12.5px] font-extrabold text-[color:var(--text-2,#54506b)]">
              {chartMetric === "volume" ? "单场容量" : "重量走势"}
            </p>
            {hasVolume && (
              <div className="flex items-center gap-1 text-[11px] font-bold">
                <button
                  type="button"
                  onClick={() => setMetric("weight")}
                  className={chartMetric === "weight" ? "text-accent-text" : "text-muted"}
                >
                  最大重量
                </button>
                <span className="text-muted">｜</span>
                <button
                  type="button"
                  onClick={() => setMetric("volume")}
                  className={chartMetric === "volume" ? "text-accent-text" : "text-muted"}
                >
                  单场容量
                </button>
              </div>
            )}
          </div>
          <div className="mt-2 rounded-2xl border border-line bg-elevated px-1 pb-2 pt-2">
            {isLoading ? (
              <p className="px-3 py-8 text-sm text-muted">加载中…</p>
            ) : (
              <WeightTrendChart points={chartPoints} metric={chartMetric} />
            )}
          </div>
        </section>
      )}

      {advice && (
        <section className="mt-4 rounded-2xl border border-line bg-elevated px-4 py-3.5">
          <div className="flex items-center justify-between gap-2">
            <p className="text-[12.5px] font-extrabold">本场之后怎么练</p>
            <span className="rounded border border-dashed border-line px-1.5 py-0.5 text-[9px] font-bold text-muted">
              规则建议
            </span>
          </div>
          <p className="font-num mt-2 text-[15px] font-extrabold">{advice.target}</p>
          <p className="mt-1.5 text-[12px] leading-relaxed text-muted">{advice.reason}</p>
        </section>
      )}

      <section className="mt-5">
        <p className="text-[12.5px] font-extrabold text-[color:var(--text-2,#54506b)]">每次做组</p>
        {history.length === 0 ? (
          <p className="mt-3 text-sm text-muted">完成并勾选组次后会出现在这里。</p>
        ) : (
          <ul className="mt-2 divide-y divide-line border-t border-line">
            {history.map((p, i) => {
              const prev = history[i + 1];
              const delta =
                p.weight != null && prev?.weight != null
                  ? Math.round((p.weight - prev.weight) * 10) / 10
                  : null;
              return (
                <li key={`${p.date}-${p.sessionId}`} className="py-3">
                  <div className="flex items-start justify-between gap-3">
                    <div>
                      <p className="font-num text-sm font-bold">{p.date}</p>
                      <p className="mt-0.5 text-[11px] text-muted">
                        {p.split || "训练"} · <span className="num">{p.setsDone}</span> 组
                        {p.volume != null && p.volume > 0 ? (
                          <>
                            {" "}
                            · 容量 <span className="num">{p.volume.toLocaleString("zh-CN")}</span> kg
                          </>
                        ) : null}
                      </p>
                    </div>
                    <div className="text-right">
                      <p className="font-num text-sm font-extrabold">
                        {fmtWeight(p.weight)}
                        {p.reps != null ? ` × ${p.reps}` : ""}
                      </p>
                      {delta != null && delta !== 0 && (
                        <p className={`text-[11px] font-bold ${delta > 0 ? "text-ok" : "text-danger"}`}>
                          {delta > 0 ? `较上场 +${delta} kg` : `较上场 ${delta} kg`}
                        </p>
                      )}
                      {delta === 0 && <p className="text-[11px] text-muted">较上场持平</p>}
                    </div>
                  </div>
                  {p.sets.length > 0 && (
                    <p className="mt-2 font-num text-[12px] leading-relaxed text-ink/80">
                      {p.sets
                        .map((s) => {
                          const w = s.weight != null ? `${s.weight}kg` : "自重";
                          const r = s.reps != null ? `×${s.reps}` : "";
                          const f = s.feeling ? ` · ${s.feeling}` : "";
                          return `${w}${r}${f}`;
                        })
                        .join("  ·  ")}
                    </p>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <Link
        to={`/exercises`}
        className="pressable mt-5 flex items-center justify-between border-t border-line py-3"
      >
        <div>
          <p className="text-[13.5px] font-bold">查看动作要领</p>
          <p className="mt-0.5 text-[10.5px] text-muted">发力提示、常见错误、示范图</p>
        </div>
        <ChevronRight size={16} className="text-muted/50" />
      </Link>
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
