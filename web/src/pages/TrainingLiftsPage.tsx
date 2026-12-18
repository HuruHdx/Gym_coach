import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, Search, X } from "lucide-react";
import { api } from "../lib/api";
import { Sparkline } from "../components/dashboard/TrainingDashboard";
import {
  formatDisplayWeight,
  usePreferencesStore,
  weightUnitLabel,
} from "../store/preferences";
import { MUSCLE_OPTIONS } from "../types";
import type { ExerciseStat } from "../types";

type SortKey = "recent" | "1rm";

export function TrainingLiftsPage() {
  const navigate = useNavigate();
  const { weightUnit } = usePreferencesStore();
  const unitLabel = weightUnitLabel(weightUnit);

  const [query, setQuery] = useState("");
  const [muscle, setMuscle] = useState("全部");
  const [sort, setSort] = useState<SortKey>("recent");

  const { data: exercises = [], isLoading } = useQuery({
    queryKey: ["exercises"],
    queryFn: () => api<ExerciseStat[]>("/api/training/exercises"),
  });

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    let list = exercises;
    if (q) list = list.filter((item) => item.name.toLowerCase().includes(q));
    if (muscle !== "全部") list = list.filter((item) => (item.muscle || "") === muscle);
    const sorted = [...list];
    if (sort === "1rm") {
      sorted.sort((a, b) => (b.estimate_1rm || 0) - (a.estimate_1rm || 0));
    }
    return sorted;
  }, [exercises, query, muscle, sort]);

  return (
    <div className="flex min-h-full flex-col px-4 pb-8 pt-3 rise-in">
      {/* 顶栏 */}
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => (window.history.length > 1 ? navigate(-1) : navigate("/training"))}
            aria-label="返回"
            className="pressable grid h-9 w-9 place-items-center rounded-md border border-line bg-elevated text-ink"
          >
            <ChevronLeft className="h-4 w-4" />
          </button>
          <h1 className="font-display text-lg font-bold tracking-tight">核心动作走势</h1>
        </div>

        {/* 紧凑排序切换 */}
        <div className="flex rounded-[10px] bg-[color-mix(in_srgb,var(--line)_80%,transparent)] p-[3px]">
          {(
            [
              ["recent", "最近"],
              ["1rm", "1RM"],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              onClick={() => setSort(key)}
              className={`pressable rounded-lg px-2.5 py-1 text-[11px] font-bold ${
                sort === key ? "bg-elevated text-ink shadow-sm" : "text-muted"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {/* 极简搜索 + 一排部位筛选 */}
      <section className="mt-3.5 rounded-2xl border border-line bg-elevated p-3">
        <div className="flex items-center gap-2 rounded-xl border border-line bg-bg px-3 py-2">
          <Search className="h-4 w-4 shrink-0 text-muted" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索动作名称"
            className="min-w-0 flex-1 bg-transparent text-[16px] font-medium text-ink outline-none placeholder:text-muted/70"
          />
          {query && (
            <button
              type="button"
              aria-label="清除搜索"
              onClick={() => setQuery("")}
              className="rounded-full p-0.5 text-muted"
            >
              <X className="h-4 w-4" />
            </button>
          )}
        </div>

        <div className="no-scrollbar mt-2.5 flex gap-1.5 overflow-x-auto pb-0.5">
          {["全部", ...MUSCLE_OPTIONS.filter((m) => m !== "全身")].map((item) => (
            <button
              key={item}
              type="button"
              onClick={() => setMuscle(item)}
              className={`pressable shrink-0 rounded-lg px-2.5 py-1 text-[11.5px] font-bold ${
                muscle === item
                  ? "bg-tint text-accent-text"
                  : "border border-line bg-bg text-muted"
              }`}
            >
              {item}
            </button>
          ))}
        </div>
      </section>

      {isLoading && <p className="mt-6 text-center text-sm text-muted">加载中…</p>}
      {!isLoading && shown.length === 0 && (
        <div className="mt-6 rounded-2xl border border-line bg-elevated p-6 text-center">
          <p className="text-sm text-muted">
            {exercises.length === 0
              ? "完成一次训练后，这里会出现你的动作走势。"
              : "没有符合当前筛选的动作。"}
          </p>
        </div>
      )}

      {!isLoading && shown.length > 0 && (
        <ul className="mt-3.5 divide-y divide-line overflow-hidden rounded-2xl border border-line bg-elevated">
          {shown.map((exercise) => {
            const isPr =
              exercise.last_weight != null &&
              exercise.best_weight != null &&
              Math.abs(exercise.last_weight - exercise.best_weight) < 0.01;
            return (
              <li key={exercise.name}>
                <button
                  type="button"
                  onClick={() =>
                    navigate(`/training/exercise/${encodeURIComponent(exercise.name)}`)
                  }
                  className="pressable flex w-full items-center gap-3 px-3.5 py-3 text-left"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <p className="truncate text-[14px] font-bold text-ink">
                        {exercise.name}
                      </p>
                      {isPr && (
                        <span className="rounded bg-ink px-1 py-0.5 text-[9px] font-extrabold text-[color:var(--accent-ink,#ece7fb)]">
                          PR
                        </span>
                      )}
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-muted">
                      {exercise.muscle && (
                        <span className="rounded bg-bg px-1.5 py-0.5 text-[10px] font-semibold text-muted">
                          {exercise.muscle}
                        </span>
                      )}
                      <span className="num font-semibold text-ink">
                        {exercise.last_weight != null
                          ? `${formatDisplayWeight(exercise.last_weight, weightUnit)} ${unitLabel}`
                          : "自重"}
                        {exercise.last_reps != null ? ` × ${exercise.last_reps}` : ""}
                      </span>
                      {exercise.estimate_1rm != null && (
                        <span className="num text-[10.5px] text-muted">
                          · 1RM {formatDisplayWeight(exercise.estimate_1rm, weightUnit)} {unitLabel}
                        </span>
                      )}
                    </div>
                  </div>
                  <Sparkline values={exercise.history} />
                  <ChevronRight className="h-4 w-4 shrink-0 text-muted/50" />
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
