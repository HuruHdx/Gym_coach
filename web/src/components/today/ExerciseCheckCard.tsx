import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { feedbackError, toast } from "../../feedback";
import { resolveMediaUrl } from "../../lib/api";
import { getExerciseWeightMode, isTimedTarget } from "../../lib/exerciseWeightRule";
import { hapticLight } from "../../lib/native";
import type { SetLog, TrainingSession } from "../../types";

export function parseDefaultReps(targetReps?: string | null): number {
  if (!targetReps) return 10;
  // 先匹配紧凑数字区间（如 8-12），避免把 "40秒（歇20秒）" 里的 40 和 20 拼成 4020
  const matchRange = targetReps.match(/(\d+)\s*[-~至到]\s*(\d+)/);
  if (matchRange) return Math.min(600, Math.max(1, parseInt(matchRange[2], 10)));
  const matchNum = targetReps.match(/(\d+)/);
  if (matchNum) return Math.min(600, Math.max(1, parseInt(matchNum[1], 10)));
  return 10;
}

function prevSetHint(
  sessions: TrainingSession[],
  exerciseName: string,
  setIndex: number,
  excludeSessionId?: number | null,
  isBodyweight?: boolean,
): string | null {
  for (const s of sessions) {
    if (s.status !== "done" || s.id === excludeSessionId) continue;
    const hit = s.sets.find(
      (row) =>
        row.exercise_name === exerciseName &&
        row.set_index === setIndex &&
        row.completed &&
        row.actual_reps != null,
    );
    if (hit && hit.actual_reps != null) {
      const w = hit.actual_weight ?? hit.target_weight;
      if (w != null && w > 0) return `${w}×${hit.actual_reps}`;
      return isBodyweight ? `自重×${hit.actual_reps}` : `—×${hit.actual_reps}`;
    }
  }
  return null;
}

export function ExerciseCheckCard({
  group,
  active,
  tone,
  thumb,
  exerciseId,
  gear,
  modality,
  open,
  locked,
  historySessions,
  excludeSessionId,
  onToggle,
  onPatch,
  onExerciseFeedback,
}: {
  group: { name: string; muscle?: string | null; sets: SetLog[] };
  active: boolean;
  tone: number;
  thumb?: string | null;
  exerciseId?: string | null;
  gear?: string | null;
  modality?: string | null;
  open: boolean;
  locked: boolean;
  historySessions: TrainingSession[];
  excludeSessionId?: number | null;
  onToggle: () => void;
  onPatch: (id: number, body: Record<string, unknown>, options?: { propagateWeight?: boolean }) => Promise<void>;
  onExerciseFeedback: (
    exerciseName: string,
    payload: { feeling?: string | null; note?: string | null },
  ) => Promise<void>;
}) {
  const navigate = useNavigate();
  const doneCount = group.sets.filter((set) => set.completed).length;
  const allDone = doneCount === group.sets.length && group.sets.length > 0;
  const first = group.sets[0];
  const planHint = [
    group.muscle,
    first?.target_weight != null ? `${first.target_weight}kg` : null,
    first?.target_reps ? `${first.target_reps}` : null,
  ]
    .filter(Boolean)
    .join(" · ");

  const workingSets = group.sets.filter((s) => !s.is_warmup);
  const isMinutes = useMemo(
    () => group.sets.some((s) => /分钟|\bmin\b/i.test(s.target_reps || "")),
    [group.sets],
  );
  const isTimed = useMemo(
    () => group.sets.some((s) => isTimedTarget(s.target_reps)),
    [group.sets],
  );
  const hideWeight = useMemo(
    () => isTimed && group.sets.every((s) => s.target_weight == null && s.actual_weight == null),
    [isTimed, group.sets],
  );
  const gridColsCls = hideWeight
    ? "grid-cols-[26px_minmax(0,1fr)_64px_44px]"
    : "grid-cols-[26px_minmax(48px,1fr)_74px_64px_44px]";
  const feelingSource = workingSets.length ? workingSets : group.sets;
  const activeFeeling = feelingSource.find((s) => s.feeling)?.feeling ?? null;
  const existingNote = feelingSource.find((s) => s.note && s.note.trim())?.note?.trim() ?? "";
  const [noteOpen, setNoteOpen] = useState(Boolean(existingNote));
  const [noteDraft, setNoteDraft] = useState(existingNote);

  useEffect(() => {
    setNoteDraft(existingNote);
    if (existingNote) setNoteOpen(true);
  }, [existingNote]);

  async function safeFeedback(payload: { feeling?: string | null; note?: string | null }) {
    try {
      await onExerciseFeedback(group.name, payload);
    } catch (e) {
      toast.err(feedbackError(e));
    }
  }

  let workingSeq = 0;

  return (
    <div className="py-1">
      <div className="flex items-center gap-3 py-2">
        <button
          type="button"
          className="shrink-0"
          onClick={(e) => {
            e.stopPropagation();
            if (exerciseId) navigate(`/exercises/${encodeURIComponent(exerciseId)}`);
          }}
          aria-label={`${group.name} 详情`}
        >
          <ThumbTile src={thumb} tone={tone} />
        </button>
        <button type="button" onClick={onToggle} className="flex min-w-0 flex-1 items-center gap-2 text-left">
          <div className="min-w-0 flex-1">
            <p className={`truncate text-[14.5px] font-bold ${active ? "text-accent-text" : "text-ink"}`}>
              {group.name}
            </p>
            {planHint ? <p className="mt-0.5 truncate text-[11px] text-muted">{planHint}</p> : null}
          </div>
          <span
            className={`grid h-5 w-5 shrink-0 place-items-center rounded-full text-[10px] font-extrabold ${
              allDone
                ? "bg-done-bg text-ok"
                : active
                  ? "bg-tint text-accent-text"
                  : "border border-line-strong text-soft"
            }`}
          >
            {allDone ? "✓" : active ? String(doneCount || "·") : ""}
          </span>
          <span className="num w-8 shrink-0 text-right text-[12px] font-bold text-muted">
            {doneCount}/{group.sets.length}
          </span>
        </button>
      </div>

      {open && (
        <div className="mb-2.5 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-2.5">
          {/* 表头 */}
          <div className={`grid ${gridColsCls} items-center gap-1.5 px-1 pb-1.5 text-[10.5px] font-semibold text-soft`}>
            <span>组</span>
            <span>上次</span>
            {!hideWeight && <span className="text-center">重量kg</span>}
            <span className="text-center">{isMinutes ? "分钟" : isTimed ? "秒数" : "次数"}</span>
            <span className="text-center">完成</span>
          </div>

          <ul className="space-y-1.5">
            {group.sets.map((set) => {
              const label = set.is_warmup ? "W" : String(++workingSeq);
              const { isBodyweight } = getExerciseWeightMode({
                gear,
                modality,
                targetReps: set.target_reps,
                isWarmup: set.is_warmup,
              });
              const prev = prevSetHint(
                historySessions,
                group.name,
                set.set_index,
                excludeSessionId,
                isBodyweight,
              );
              return (
                <FlatSetRow
                  key={set.id}
                  set={set}
                  rowLabel={label}
                  prevHint={prev}
                  disabled={locked}
                  hideWeight={hideWeight}
                  gear={gear}
                  modality={modality}
                  gridColsCls={gridColsCls}
                  onPatch={onPatch}
                />
              );
            })}
          </ul>

          {/* 动作底栏：体感 + 备注 */}
          <div className="mt-2.5 border-t border-line pt-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <span className="text-[11px] font-semibold text-muted">体感</span>
                {(["轻松", "合适", "力竭"] as const).map((tag) => {
                  const on = activeFeeling === tag;
                  const activeCls =
                    tag === "力竭"
                      ? "border-danger bg-danger text-white"
                      : tag === "轻松"
                        ? "border-ok bg-done-bg text-ok"
                        : "border-accent bg-accent text-accent-ink";
                  return (
                    <button
                      key={tag}
                      type="button"
                      disabled={locked}
                      onClick={() =>
                        void safeFeedback({
                          feeling: on ? null : tag,
                        })
                      }
                      className={`pressable rounded-full border px-2.5 py-1 text-[11px] font-bold transition-colors ${
                        on ? activeCls : "border-line bg-bg text-muted"
                      } disabled:opacity-50`}
                    >
                      {tag}
                    </button>
                  );
                })}
              </div>

              {!locked && (
                <button
                  type="button"
                  onClick={() => {
                    if (noteOpen) {
                      const trimmed = noteDraft.trim();
                      if (trimmed !== existingNote) {
                        void safeFeedback({ note: trimmed || null });
                      }
                    }
                    setNoteOpen((v) => !v);
                  }}
                  className="text-[11px] font-bold text-accent-text"
                >
                  {noteOpen ? "收起备注" : existingNote ? "改备注" : "+ 备注"}
                </button>
              )}
            </div>

            {noteOpen && (
              <input
                type="text"
                disabled={locked}
                value={noteDraft}
                placeholder="记录本动作感受，如：左肩略紧 / 下次可加 2.5kg"
                onChange={(e) => setNoteDraft(e.target.value)}
                onBlur={() => {
                  const trimmed = noteDraft.trim();
                  if (trimmed === existingNote) return;
                  void safeFeedback({ note: trimmed || null });
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.currentTarget.blur();
                  }
                }}
                className="mt-2 w-full rounded-lg border border-line bg-bg px-3 py-2 text-[16px] text-ink outline-none placeholder:text-[12px] placeholder:text-soft"
              />
            )}
          </div>
        </div>
      )}
    </div>
  );
}

function FlatSetRow({
  set,
  rowLabel,
  prevHint,
  disabled,
  hideWeight,
  gear,
  modality,
  gridColsCls,
  onPatch,
}: {
  set: SetLog;
  rowLabel: string;
  prevHint: string | null;
  disabled: boolean;
  hideWeight: boolean;
  gear?: string | null;
  modality?: string | null;
  gridColsCls: string;
  onPatch: (id: number, body: Record<string, unknown>, options?: { propagateWeight?: boolean }) => Promise<void>;
}) {
  const defaultReps = useMemo(() => parseDefaultReps(set.target_reps), [set.target_reps]);
  const weightVal = set.actual_weight ?? set.target_weight ?? null;
  const repsVal = set.actual_reps ?? defaultReps;
  const { isBodyweight, weightRequired } = useMemo(
    () =>
      getExerciseWeightMode({
        gear,
        modality,
        targetReps: set.target_reps,
        isWarmup: set.is_warmup,
      }),
    [gear, modality, set.target_reps, set.is_warmup],
  );

  const [weightInput, setWeightInput] = useState(weightVal != null ? String(weightVal) : "");
  const [repsInput, setRepsInput] = useState(String(repsVal));
  const [weightWarn, setWeightWarn] = useState(false);
  const weightInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setWeightInput(weightVal != null ? String(weightVal) : "");
  }, [weightVal]);

  useEffect(() => {
    setRepsInput(String(repsVal));
  }, [repsVal]);

  async function safePatch(
    id: number,
    body: Record<string, unknown>,
    options?: { propagateWeight?: boolean },
  ) {
    try {
      await onPatch(id, body, options);
    } catch (e) {
      toast.err(feedbackError(e));
    }
  }

  function parseRepsInput(): number | null {
    const raw = repsInput.trim();
    if (raw === "") return null;
    const num = Number(raw);
    if (!Number.isFinite(num) || num < 0 || num > 600) return null;
    return Math.round(num);
  }

  async function commitWeight() {
    if (disabled) return;
    const raw = weightInput.trim();
    if (raw === "") {
      if (weightVal != null) {
        await safePatch(set.id, { actual_weight: null }, { propagateWeight: !set.is_warmup && !set.completed });
      }
      return;
    }
    const num = Number(raw);
    if (!Number.isFinite(num) || num < 0 || num > 500) {
      setWeightInput(weightVal != null ? String(weightVal) : "");
      return;
    }
    const rounded = Math.round(num * 10) / 10;
    if (rounded !== weightVal) {
      await safePatch(set.id, { actual_weight: rounded }, { propagateWeight: !set.is_warmup && !set.completed });
    }
  }

  async function commitReps() {
    if (disabled) return;
    const rounded = parseRepsInput();
    if (rounded == null) {
      setRepsInput(String(repsVal));
      return;
    }
    if (rounded !== set.actual_reps) {
      await safePatch(set.id, { actual_reps: rounded });
    }
  }

  async function toggleDone() {
    if (disabled) return;
    const nextCompleted = !set.completed;
    const body: Record<string, unknown> = { completed: nextCompleted };
    let shouldPropagate = false;
    if (nextCompleted) {
      const rawWeight = weightInput.trim();
      let typedWeight: number | null = null;
      if (rawWeight !== "") {
        const parsed = Number(rawWeight);
        if (Number.isFinite(parsed) && parsed > 0 && parsed <= 500) {
          typedWeight = Math.round(parsed * 10) / 10;
        }
      }
      const clearedWeight = rawWeight === "" && !weightRequired;
      const effectiveWeight =
        typedWeight ?? (!clearedWeight && weightVal != null && weightVal > 0 ? weightVal : null);
      if (weightRequired && effectiveWeight == null) {
        setWeightWarn(true);
        window.setTimeout(() => setWeightWarn(false), 1600);
        weightInputRef.current?.focus();
        toast.info("请先填上重量再打卡");
        return;
      }
      const parsedReps = parseRepsInput();
      if (parsedReps != null && parsedReps !== set.actual_reps) {
        body.actual_reps = parsedReps;
      } else if (set.actual_reps == null) {
        body.actual_reps = repsVal;
      }
      if (clearedWeight && weightVal != null) {
        body.actual_weight = null;
        shouldPropagate = !set.is_warmup;
      } else if (typedWeight != null && typedWeight !== weightVal) {
        body.actual_weight = typedWeight;
        shouldPropagate = !set.is_warmup;
      } else if (!clearedWeight && set.actual_weight == null && weightVal != null) {
        body.actual_weight = weightVal;
      }
    }
    try {
      await onPatch(set.id, body, shouldPropagate ? { propagateWeight: true } : undefined);
      if (nextCompleted) void hapticLight();
    } catch (e) {
      toast.err(feedbackError(e));
    }
  }

  return (
    <li
      className={`grid ${gridColsCls} items-center gap-1.5 rounded-xl px-1 py-1 transition-colors ${
        set.completed ? "bg-done-bg/60" : "bg-bg/70"
      }`}
    >
      <span
        className={`num grid h-6 w-6 place-items-center rounded-md text-[11px] font-bold ${
          set.is_warmup
            ? "bg-tint text-accent-text"
            : set.completed
              ? "text-ok"
              : "text-muted"
        }`}
      >
        {rowLabel}
      </span>

      <span className="num truncate text-[11px] text-soft">
        {prevHint || (set.target_weight != null ? `${set.target_weight}×${set.target_reps || defaultReps}` : set.target_reps || "—")}
      </span>

      {!hideWeight && (
        <input
          ref={weightInputRef}
          type="number"
          step="0.5"
          min={0}
          max={500}
          inputMode="decimal"
          disabled={disabled}
          value={weightInput}
          placeholder={isBodyweight ? "自重" : "kg"}
          aria-label={`${set.exercise_name} 第${rowLabel}组重量`}
          onChange={(e) => {
            setWeightInput(e.target.value);
            if (weightWarn) setWeightWarn(false);
          }}
          onBlur={() => void commitWeight()}
          onKeyDown={(e) => {
            if (e.key === "Enter") e.currentTarget.blur();
          }}
          className={`num h-9 w-full rounded-lg border bg-elevated px-1.5 text-center text-[16px] font-bold text-ink outline-none focus:border-accent disabled:opacity-60 ${
            weightWarn ? "border-danger ring-2 ring-danger/25" : "border-line"
          }`}
        />
      )}

      <input
        type="number"
        min={0}
        max={600}
        inputMode="numeric"
        disabled={disabled}
        value={repsInput}
        aria-label={`${set.exercise_name} 第${rowLabel}组次数`}
        onChange={(e) => setRepsInput(e.target.value)}
        onBlur={() => void commitReps()}
        onKeyDown={(e) => {
          if (e.key === "Enter") e.currentTarget.blur();
        }}
        className="num h-9 w-full rounded-lg border border-line bg-elevated px-1.5 text-center text-[16px] font-bold text-ink outline-none focus:border-accent disabled:opacity-60"
      />

      <button
        type="button"
        disabled={disabled}
        onClick={() => void toggleDone()}
        aria-label={set.completed ? "取消完成本组" : "完成本组"}
        className={`pressable grid h-9 w-full place-items-center rounded-lg border text-[13px] font-extrabold transition-colors ${
          set.completed
            ? "border-ok bg-ok text-white"
            : "border-line-strong bg-elevated text-muted"
        } disabled:opacity-50`}
      >
        {set.completed ? "✓" : "○"}
      </button>
    </li>
  );
}

function ThumbTile({ src }: { src?: string | null; tone?: number }) {
  return (
    <div className="shrink-0 overflow-hidden">
      {src ? (
        <img src={resolveMediaUrl(src)} alt="" className="h-9 w-9 rounded-[11px] object-cover" />
      ) : (
        <div className="grid h-9 w-9 place-items-center rounded-[11px] border border-[var(--border-subtle)] bg-[var(--bg-elevated)]">
          <svg
            width="18"
            height="18"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            className="text-[var(--text-secondary)]"
            strokeWidth="2"
            strokeLinecap="round"
            aria-hidden
          >
            <path d="M6.5 6.5v11M17.5 6.5v11M4 9.5v5M20 9.5v5M6.5 12h11" />
          </svg>
        </div>
      )}
    </div>
  );
}
