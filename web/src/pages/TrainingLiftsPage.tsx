import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { motion } from "framer-motion";
import { ChevronRight, Search, X } from "lucide-react";
import { BackButton } from "../components/BackButton";
import { api } from "../lib/api";
import { formatDaysAgo } from "../components/training/exerciseHistory";
import {
  formatDisplayWeight,
  usePreferencesStore,
  weightUnitLabel,
} from "../store/preferences";
import { MUSCLE_OPTIONS } from "../types";
import type { ExerciseStat } from "../types";

type SortKey = "frequent" | "recent";

const PILL_SPRING = { type: "spring" as const, stiffness: 420, damping: 34 };

export function TrainingLiftsPage() {
  const navigate = useNavigate();
  const { weightUnit } = usePreferencesStore();
  const unitLabel = weightUnitLabel(weightUnit);

  const [query, setQuery] = useState("");
  const [muscle, setMuscle] = useState("全部");
  const [sort, setSort] = useState<SortKey>("frequent");

  const { data: exercises = [], isLoading } = useQuery({
    queryKey: ["exercises"],
    queryFn: () => api<ExerciseStat[]>("/api/training/exercises"),
  });

  // 只展示用户实际练过的部位，避免点进去空列表
  const muscleTabs = useMemo(() => {
    const counts = new Map<string, number>();
    for (const ex of exercises) {
      const m = (ex.muscle || "").trim();
      if (m) counts.set(m, (counts.get(m) || 0) + 1);
    }
    const list: { key: string; label: string; count: number }[] = [
      { key: "全部", label: "全部", count: exercises.length },
    ];
    for (const m of MUSCLE_OPTIONS) {
      if (m === "全身") continue;
      const c = counts.get(m);
      if (c) list.push({ key: m, label: m, count: c });
    }
    for (const [m, c] of counts.entries()) {
      if (!MUSCLE_OPTIONS.includes(m as (typeof MUSCLE_OPTIONS)[number])) {
        list.push({ key: m, label: m, count: c });
      }
    }
    return list;
  }, [exercises]);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    let list = exercises;
    if (q) list = list.filter((item) => item.name.toLowerCase().includes(q));
    if (muscle !== "全部") list = list.filter((item) => (item.muscle || "") === muscle);

    const sorted = [...list];
    if (sort === "recent") {
      sorted.sort(
        (a, b) =>
          (b.last_date || "").localeCompare(a.last_date || "") ||
          (b.session_count || 0) - (a.session_count || 0),
      );
    } else {
      sorted.sort(
        (a, b) =>
          (b.session_count || 0) - (a.session_count || 0) ||
          (b.last_date || "").localeCompare(a.last_date || ""),
      );
    }
    return sorted;
  }, [exercises, query, muscle, sort]);

  return (
    <div className="flex min-h-full flex-col px-4 pb-[max(28px,env(safe-area-inset-bottom))]">
      {/* 吸顶顶栏 + 搜索/部位筛选 */}
      <div className="sticky top-0 z-20 -mx-4 border-b border-line/40 bg-[var(--bg-canvas)] px-4 pb-3 pt-3">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <BackButton
              variant="glass"
              onClick={() => (window.history.length > 1 ? navigate(-1) : navigate("/training"))}
            />
            <h1 className="font-display text-lg font-bold tracking-tight">全部动作走势</h1>
          </div>

          {/* 2 档极简排序：常用 / 最近 */}
          <div className="smoked-glass flex rounded-full p-[3px]">
            {(
              [
                ["frequent", "常用"],
                ["recent", "最近"],
              ] as const
            ).map(([key, label]) => {
              const on = sort === key;
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => setSort(key)}
                  className={`pressable relative rounded-full px-2.5 py-1 text-[11px] font-bold ${
                    on ? "text-ink" : "text-muted"
                  }`}
                >
                  {on ? (
                    <motion.span
                      layoutId="lifts-sort-pill"
                      className="smoked-glass absolute inset-0 rounded-full"
                      transition={PILL_SPRING}
                    />
                  ) : null}
                  <span className="relative z-10">{label}</span>
                </button>
              );
            })}
          </div>
        </div>

        {/* 搜索 + 练过的部位筛选 */}
        <section className="smoked-glass mt-3 rounded-2xl p-2.5">
          <div className="flex items-center gap-2 rounded-xl bg-bg/75 px-3 py-1.5">
            <Search className="h-4 w-4 shrink-0 text-muted" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜索做过的动作"
              className="min-w-0 flex-1 bg-transparent text-[16px] font-medium text-ink outline-none placeholder:text-muted/70"
              style={{ fontSize: 16 }}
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

          {muscleTabs.length > 1 && (
            <div className="no-scrollbar mt-2 flex gap-1.5 overflow-x-auto pb-0.5">
              {muscleTabs.map((item) => (
                <button
                  key={item.key}
                  type="button"
                  onClick={() => setMuscle(item.key)}
                  className={`pressable shrink-0 rounded-lg px-2.5 py-1 text-[11.5px] font-bold ${
                    muscle === item.key
                      ? "bg-tint text-accent-text"
                      : "smoked-glass text-muted"
                  }`}
                  style={
                    muscle === item.key ? { boxShadow: "0 0 10px var(--accent-glow)" } : undefined
                  }
                >
                  {item.label}
                  <span className="num ml-1 text-[10px] opacity-70">{item.count}</span>
                </button>
              ))}
            </div>
          )}
        </section>
      </div>

      {isLoading && <p className="mt-6 text-center text-sm text-muted">加载中…</p>}
      {!isLoading && shown.length === 0 && (
        <div className="smoked-glass mt-6 rounded-2xl p-6 text-center">
          <p className="text-sm text-muted">
            {exercises.length === 0
              ? "完成一次训练后，这里会出现你的动作走势。"
              : "没有符合当前筛选的动作。"}
          </p>
        </div>
      )}

      {!isLoading && shown.length > 0 && (
        <ul className="smoked-glass mt-3.5 divide-y divide-line/70 overflow-hidden rounded-2xl">
          {shown.map((exercise) => {
            const ago = formatDaysAgo(exercise.last_date);
            const count = exercise.session_count ?? 0;
            const delta = exercise.delta_kg;
            const hasWeight = exercise.last_weight != null && exercise.last_weight > 0;

            let primaryText = "已打卡";
            if (hasWeight) {
              primaryText = `${formatDisplayWeight(exercise.last_weight!, weightUnit)} ${unitLabel}${
                exercise.last_reps != null ? ` × ${exercise.last_reps}` : ""
              }`;
            } else if (exercise.last_reps != null) {
              primaryText = `${exercise.last_reps} 次`;
            } else if (exercise.best_reps != null) {
              primaryText = `最多 ${exercise.best_reps} 次`;
            }

            let deltaText: string | null = null;
            let deltaTone = "text-muted";
            if (hasWeight) {
              if (count <= 1 || delta == null) {
                deltaText = "首次记录";
              } else if (delta > 0.01) {
                deltaText = `+${formatDisplayWeight(delta, weightUnit)} ${unitLabel}`;
                deltaTone = "text-ok";
              } else if (delta < -0.01) {
                deltaText = `${formatDisplayWeight(delta, weightUnit)} ${unitLabel}`;
                deltaTone = "text-danger";
              } else {
                deltaText = "持平";
              }
            } else if (exercise.best_reps != null && exercise.last_reps == null) {
              deltaText = "未记重";
            }

            const subParts = [
              exercise.muscle || null,
              count > 0 ? `共${count}场` : null,
              ago,
            ].filter(Boolean);

            return (
              <li key={exercise.name}>
                <button
                  type="button"
                  onClick={() =>
                    navigate(`/training/exercise/${encodeURIComponent(exercise.name)}`)
                  }
                  className="pressable flex w-full items-center justify-between gap-3 px-4 py-3.5 text-left"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <p className="truncate text-[14.5px] font-bold text-ink">
                        {exercise.name}
                      </p>
                      {exercise.is_new_pr && (
                        <span className="shrink-0 rounded bg-accent px-1.5 py-0.5 text-[9px] font-extrabold text-accent-ink">
                          PR
                        </span>
                      )}
                    </div>
                    {subParts.length > 0 && (
                      <p className="mt-1 truncate text-[11.5px] text-muted">
                        {subParts.join(" · ")}
                      </p>
                    )}
                  </div>

                  <div className="flex shrink-0 items-center gap-2">
                    <div className="text-right">
                      <p className="num font-num text-[14.5px] font-extrabold text-ink">
                        {primaryText}
                      </p>
                      {deltaText && (
                        <p className={`num font-num mt-0.5 text-[11px] font-bold ${deltaTone}`}>
                          {deltaText}
                        </p>
                      )}
                    </div>
                    <ChevronRight className="h-4 w-4 shrink-0 text-muted/45" />
                  </div>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
