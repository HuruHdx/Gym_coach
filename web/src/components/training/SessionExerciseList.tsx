import { useMemo } from "react";
import { ChevronRight } from "lucide-react";
import {
  formatDisplayWeight,
  usePreferencesStore,
  weightUnitLabel,
} from "../../store/preferences";
import type { SetLog, TrainingSession } from "../../types";

export function groupSessionSets(sets: SetLog[]) {
  const map = new Map<string, { name: string; muscle?: string | null; sets: SetLog[] }>();
  for (const set of sets) {
    const current = map.get(set.exercise_name);
    if (current) current.sets.push(set);
    else map.set(set.exercise_name, { name: set.exercise_name, muscle: set.muscle, sets: [set] });
  }
  return [...map.values()];
}

function bestWeightInSets(sets: SetLog[]): number | null {
  let best: number | null = null;
  for (const set of sets) {
    if (!set.completed || set.is_warmup) continue;
    const w = set.actual_weight ?? set.target_weight;
    if (w != null && w > 0 && (best == null || w > best)) best = w;
  }
  return best;
}

function priorSessionBest(
  sessions: TrainingSession[],
  current: TrainingSession,
  exerciseName: string,
): number | null {
  const older = sessions
    .filter(
      (item) =>
        item.id !== current.id &&
        item.status === "done" &&
        (item.session_date < current.session_date ||
          (item.session_date === current.session_date && item.id < current.id)),
    )
    .sort((a, b) => {
      if (a.session_date !== b.session_date) return a.session_date < b.session_date ? 1 : -1;
      return b.id - a.id;
    });
  for (const item of older) {
    const weight = bestWeightInSets(item.sets.filter((set) => set.exercise_name === exerciseName));
    if (weight != null) return weight;
  }
  return null;
}

/** 极简单列动作与逐组明细（用于整场弹窗 & 训练日历展开） */
export function SessionExerciseList({
  session,
  sessions,
  onOpenExercise,
  variant = "cards",
}: {
  session: TrainingSession;
  sessions: TrainingSession[];
  onOpenExercise: (name: string) => void;
  variant?: "cards" | "flat";
}) {
  const { weightUnit } = usePreferencesStore();
  const unitLabel = weightUnitLabel(weightUnit);
  const groups = useMemo(() => groupSessionSets(session.sets), [session.sets]);

  return (
    <div
      className={
        variant === "flat"
          ? "divide-y divide-line border-t border-line"
          : "space-y-2.5"
      }
    >
      {groups.map((group) => {
        const thisBest = bestWeightInSets(group.sets);
        const prior = priorSessionBest(sessions, session, group.name);
        const delta =
          thisBest != null && prior != null ? Math.round((thisBest - prior) * 10) / 10 : null;
        let workingIndex = 0;

        return (
          <div
            key={group.name}
            className={
              variant === "flat"
                ? "py-2.5 first:pt-2.5 last:pb-1"
                : "rounded-xl border border-line bg-elevated px-3.5 py-2.5"
            }
          >
            <button
              type="button"
              onClick={() => onOpenExercise(group.name)}
              className="pressable flex w-full items-center justify-between gap-2 text-left"
            >
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1.5">
                  <span className="truncate text-[14px] font-bold text-ink">
                    {group.name}
                  </span>
                  {group.muscle && (
                    <span className="shrink-0 rounded bg-bg px-1.5 py-0.5 text-[10px] font-semibold text-muted">
                      {group.muscle}
                    </span>
                  )}
                </div>
              </div>
              <div className="flex shrink-0 items-center gap-1.5">
                {delta != null && delta !== 0 && (
                  <span
                    className={`num text-[11px] font-extrabold ${
                      delta > 0 ? "text-ok" : "text-danger"
                    }`}
                  >
                    {delta > 0
                      ? `+${formatDisplayWeight(delta, weightUnit)}`
                      : formatDisplayWeight(delta, weightUnit)}{" "}
                    {unitLabel}
                  </span>
                )}
                <ChevronRight className="h-3.5 w-3.5 text-muted/45" />
              </div>
            </button>

            <div
              className={`divide-y divide-line/60 pt-1 ${
                variant === "flat" ? "mt-1.5" : "mt-2 border-t border-line"
              }`}
            >
              {group.sets.map((set) => {
                if (!set.is_warmup) workingIndex += 1;
                const weight = set.actual_weight ?? set.target_weight;
                const reps = set.actual_reps ?? set.target_reps;
                const hasW = weight != null && weight > 0;
                const isTop =
                  set.completed && !set.is_warmup && thisBest != null && weight === thisBest;
                const loadText = hasW
                  ? `${formatDisplayWeight(weight!, weightUnit)} ${unitLabel}${
                      reps != null ? ` × ${reps}` : ""
                    }`
                  : reps != null
                    ? /[秒分次组sS]|min/i.test(String(reps))
                      ? String(reps)
                      : `${reps} 次`
                    : "完成";
                return (
                  <div
                    key={set.id}
                    className={`flex items-center py-1 text-[12.5px] ${
                      set.completed ? "" : "opacity-55"
                    }`}
                  >
                    <span className="num w-7 shrink-0 text-[11px] font-semibold text-muted">
                      {set.is_warmup ? "热" : workingIndex}
                    </span>
                    <span
                      className={`num min-w-0 flex-1 ${
                        set.is_warmup
                          ? "font-medium text-muted"
                          : isTop
                            ? "font-extrabold text-accent-text"
                            : "font-bold text-ink"
                      }`}
                    >
                      {loadText}
                    </span>
                    <span className="w-14 shrink-0 text-right text-[10.5px] text-muted">
                      {!set.completed ? "未完成" : set.feeling || ""}
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        );
      })}
    </div>
  );
}
