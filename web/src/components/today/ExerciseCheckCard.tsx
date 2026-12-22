import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { feedbackError, toast } from "../../feedback";
import { resolveMediaUrl } from "../../lib/api";
import { getExerciseWeightMode, isTimedTarget } from "../../lib/exerciseWeightRule";
import { hapticLight } from "../../lib/native";
import type { SetLog, TrainingSession } from "../../types";
import { WeightPickerModal } from "../WeightPickerModal";
import { RepsPickerDrawer } from "../RepsPickerDrawer";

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
  thumb,
  exerciseId,
  gear,
  modality,
  open,
  locked,
  workout = false,
  preview = false,
  recap = false,
  cue,
  historySessions,
  excludeSessionId,
  onToggle,
  onPatch,
  onExerciseFeedback,
}: {
  group: { name: string; muscle?: string | null; sets: SetLog[] };
  active: boolean;
  thumb?: string | null;
  exerciseId?: string | null;
  gear?: string | null;
  modality?: string | null;
  open: boolean;
  locked: boolean;
  workout?: boolean;
  preview?: boolean;
  recap?: boolean;
  cue?: string | null;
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
  const gridColsCls = workout
    ? hideWeight
      ? "grid-cols-[26px_minmax(0,1fr)_64px_44px]"
      : "grid-cols-[26px_minmax(48px,1fr)_74px_64px_44px]"
    : hideWeight
      ? "grid-cols-[26px_minmax(0,1fr)_64px_44px]"
      : "grid-cols-[26px_minmax(48px,1fr)_74px_64px_44px]";
  const feelingSource = workingSets.length ? workingSets : group.sets;
  const activeFeeling = feelingSource.find((s) => s.feeling)?.feeling ?? null;
  const existingNote = feelingSource.find((s) => s.note && s.note.trim())?.note?.trim() ?? "";
  const [noteOpen, setNoteOpen] = useState(Boolean(existingNote));
  const [noteDraft, setNoteDraft] = useState(existingNote);
  const sample = workingSets[0] ?? first;
  const sampleMode = getExerciseWeightMode({
    gear,
    modality,
    targetReps: sample?.target_reps,
    isWarmup: sample?.is_warmup,
  });
  const sampleWeight = sample?.actual_weight ?? sample?.target_weight ?? null;
  const collapsedMeta = workout
    ? hideWeight || sampleMode.isBodyweight
      ? sampleMode.isBodyweight
        ? "自重"
        : `${doneCount}/${group.sets.length}`
      : sampleWeight != null && sampleWeight > 0
        ? `${sampleWeight} kg`
        : `${doneCount}/${group.sets.length}`
    : null;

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
  const cueLine = (cue && cue.trim()) || group.muscle || "动作";
  const previewWeight = previewPlanWeight(sample, sampleMode.isBodyweight);
  const targetSetCount = workingSets.length || group.sets.length;

  if (recap) {
    const volume = exerciseVolumeKg(group.sets);
    const priorBest = priorBestWeight(historySessions, group.name, excludeSessionId);
    const priorBest1rm = priorBestOneRm(historySessions, group.name, excludeSessionId);
    let recapSeq = 0;
    return (
      <div className="smoked-glass rounded-[20px] p-3">
        <div className="flex items-center gap-3">
          <button
            type="button"
            className="shrink-0"
            onClick={(e) => {
              e.stopPropagation();
              if (exerciseId) navigate(`/exercises/${encodeURIComponent(exerciseId)}`);
            }}
            aria-label={`${group.name} 详情`}
          >
            <ThumbTile src={thumb} workout />
          </button>
          <div className="min-w-0 flex-1">
            <p className="truncate text-[15px] font-bold text-[var(--text-primary)]">{group.name}</p>
            {activeFeeling ? (
              <span className="mt-1 inline-flex rounded-full border border-[var(--border-subtle)] px-2 py-0.5 text-[10.5px] font-semibold text-[var(--text-secondary)]">
                {activeFeeling}
              </span>
            ) : (
              <p className="mt-0.5 truncate text-[12px] text-[var(--text-secondary)]">
                {group.muscle || "动作"}
              </p>
            )}
          </div>
          <span className="num shrink-0 text-right text-[13px] font-bold text-[var(--text-primary)]">
            {volume > 0 ? `${formatVolumeKg(volume)} kg` : "—"}
          </span>
        </div>
        <div className="mt-2.5 flex flex-wrap gap-1.5">
          {group.sets.filter((set) => set.completed).length === 0 ? (
            <span className="rounded-full border border-[var(--border-subtle)] px-2 py-0.5 text-[11px] font-semibold text-[var(--text-secondary)]">
              未完成
            </span>
          ) : (
            group.sets.map((set) => {
              if (!set.is_warmup) recapSeq += 1;
              if (!set.completed) return null;
              const { isBodyweight } = getExerciseWeightMode({
                gear,
                modality,
                targetReps: set.target_reps,
                isWarmup: set.is_warmup,
              });
              const pr = isPrSet(set, priorBest, priorBest1rm);
              return (
                <span
                  key={set.id}
                  className="num inline-flex items-center gap-1 rounded-full border border-[var(--border-subtle)] bg-[var(--surface-subtle)] px-2 py-0.5 text-[11px] font-semibold text-[var(--text-primary)]"
                >
                  {formatRecapSet(set, {
                    isBodyweight,
                    isTimed,
                    isMinutes,
                    seq: recapSeq,
                  })}
                  {pr ? (
                    <span className="rounded-sm border border-[var(--border-subtle)] px-1 text-[9px] font-bold tracking-wide text-[var(--text-secondary)]">
                      PR
                    </span>
                  ) : null}
                </span>
              );
            })
          )}
        </div>
      </div>
    );
  }

  if (preview) {
    return (
      <div className="smoked-glass rounded-[20px] p-3">
        <div className="flex items-center gap-3">
          <button
            type="button"
            className="shrink-0"
            onClick={(e) => {
              e.stopPropagation();
              if (exerciseId) navigate(`/exercises/${encodeURIComponent(exerciseId)}`);
            }}
            aria-label={`${group.name} 详情`}
          >
            <ThumbTile src={thumb} workout />
          </button>
          <button type="button" onClick={onToggle} className="flex min-w-0 flex-1 items-center gap-2 text-left">
            <div className="min-w-0 flex-1">
              <p className="truncate text-[15px] font-bold text-[var(--text-primary)]">{group.name}</p>
              <p className="mt-0.5 truncate text-[12px] text-[var(--text-secondary)]">
                {group.muscle || "动作"} · {targetSetCount} 组
              </p>
            </div>
            <span className="num shrink-0 text-[12px] font-bold text-[var(--text-secondary)]">
              {previewWeight}
            </span>
          </button>
        </div>

        {open && (
          <div className="mt-3">
            <p className="line-clamp-1 text-[12px] text-[var(--text-secondary)]">{cueLine}</p>
            <ul className="mt-2 space-y-1">
              {group.sets.map((set) => {
                const label = set.is_warmup ? "热" : String(++workingSeq);
                const { isBodyweight } = getExerciseWeightMode({
                  gear,
                  modality,
                  targetReps: set.target_reps,
                  isWarmup: set.is_warmup,
                });
                return (
                  <li
                    key={set.id}
                    className="flex items-center justify-between gap-3 rounded-xl px-1 py-1.5"
                  >
                    <span className="num w-6 text-[12px] font-bold text-[var(--text-secondary)]">{label}</span>
                    <span className="num min-w-0 flex-1 text-[12px] text-[var(--text-secondary)]">
                      {set.target_reps || "—"}
                    </span>
                    {!hideWeight ? (
                      <span className="num text-[13px] font-bold text-[var(--text-primary)]">
                        {previewPlanWeight(set, isBodyweight)}
                      </span>
                    ) : null}
                  </li>
                );
              })}
            </ul>
            {exerciseId ? (
              <div className="mt-2 flex justify-end">
                <button
                  type="button"
                  onClick={() => navigate(`/exercises/${encodeURIComponent(exerciseId)}`)}
                  className="text-[11px] font-bold text-accent-text"
                >
                  要点/历史 ›
                </button>
              </div>
            ) : null}
          </div>
        )}
      </div>
    );
  }

  if (!workout) {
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
            <ThumbTile src={thumb} />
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
                    workout={false}
                    groupName={group.name}
                    isMinutes={isMinutes}
                    isTimed={isTimed}
                    onPatch={onPatch}
                  />
                );
              })}
            </ul>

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

  return (
    <div className="smoked-glass rounded-[20px] p-3">
      <div className="flex items-center gap-3">
        <button
          type="button"
          className="shrink-0"
          onClick={(e) => {
            e.stopPropagation();
            if (exerciseId) navigate(`/exercises/${encodeURIComponent(exerciseId)}`);
          }}
          aria-label={`${group.name} 详情`}
        >
          <ThumbTile src={thumb} workout />
        </button>
        <button type="button" onClick={onToggle} className="flex min-w-0 flex-1 items-center gap-2 text-left">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-1.5">
              <p className="truncate text-[15px] font-bold text-[var(--text-primary)]">{group.name}</p>
              {allDone ? (
                <span className="grid h-4 w-4 shrink-0 place-items-center rounded-full bg-[var(--accent-soft)] text-[var(--accent-primary)]">
                  <CheckIcon />
                </span>
              ) : null}
            </div>
            {open ? (
              <p className="mt-0.5 line-clamp-1 text-[12px] text-[var(--text-secondary)]">{cueLine}</p>
            ) : (
              <p className="mt-0.5 truncate text-[12px] text-[var(--text-secondary)]">
                {group.muscle || "动作"} · {doneCount}/{group.sets.length} 组
              </p>
            )}
          </div>
          {open ? (
            <span className="num shrink-0 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2.5 py-0.5 text-[11px] text-[var(--text-secondary)]">
              {doneCount}/{group.sets.length} 组
            </span>
          ) : (
            <span className="num shrink-0 text-[12px] font-bold text-[var(--text-secondary)]">{collapsedMeta}</span>
          )}
        </button>
      </div>

      {open && (
        <div className="mt-3">
          <div className={`grid ${gridColsCls} items-center gap-1.5 px-1 pb-1.5 text-[10.5px] font-semibold text-soft`}>
            <span>组数</span>
            <span>上次记录</span>
            {!hideWeight && <span className="text-center">重量</span>}
            <span className="text-center">{isMinutes ? "分钟" : isTimed ? "秒数" : "次数"}</span>
            <span className="text-center">完成</span>
          </div>

          <ul className="space-y-1.5">
            {group.sets.map((set) => {
              const label = set.is_warmup ? "热" : String(++workingSeq);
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
                  workout
                  groupName={group.name}
                  isMinutes={isMinutes}
                  isTimed={isTimed}
                  onPatch={onPatch}
                />
              );
            })}
          </ul>

          <div className="mt-2.5 border-t border-[var(--border-subtle)] pt-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                {(["轻松", "合适", "力竭"] as const).map((tag) => {
                  const on = activeFeeling === tag;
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
                      className={`pressable rounded-full border px-2.5 py-1 text-[11px] font-bold ${
                        on
                          ? "border-[var(--accent-primary)] bg-[var(--accent-soft)] text-[var(--accent-primary)]"
                          : "border-[var(--border-subtle)] bg-transparent text-[var(--text-secondary)]"
                      } disabled:opacity-50`}
                    >
                      {tag}
                    </button>
                  );
                })}
              </div>

              <div className="flex items-center gap-2.5">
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
                {exerciseId ? (
                  <button
                    type="button"
                    onClick={() => navigate(`/exercises/${encodeURIComponent(exerciseId)}`)}
                    className="text-[11px] font-bold text-accent-text"
                  >
                    要点/历史 ›
                  </button>
                ) : null}
              </div>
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
  workout,
  groupName,
  isMinutes,
  isTimed,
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
  workout: boolean;
  groupName: string;
  isMinutes: boolean;
  isTimed: boolean;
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
  const [weightOpen, setWeightOpen] = useState(false);
  const [repsOpen, setRepsOpen] = useState(false);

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
        toast.info("请先选好重量再打卡");
        setWeightOpen(true);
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

  const dim = workout && set.completed ? "opacity-60" : "";

  return (
    <li
      className={`grid ${gridColsCls} items-center gap-1.5 rounded-xl px-1 py-1 ${
        workout ? "bg-transparent" : set.completed ? "bg-done-bg/60" : "bg-bg/70"
      }`}
    >
      <span
        className={`num grid h-6 w-6 place-items-center rounded-md text-[11px] font-bold ${dim} ${
          set.is_warmup
            ? "bg-tint text-accent-text"
            : set.completed
              ? workout
                ? "text-[var(--text-secondary)]"
                : "text-ok"
              : "text-muted"
        }`}
      >
        {rowLabel}
      </span>

      <span className={`num truncate text-[11px] text-soft ${dim}`}>
        {prevHint || (set.target_weight != null ? `${set.target_weight}×${set.target_reps || defaultReps}` : set.target_reps || "—")}
      </span>

      {!hideWeight && (
        <button
          type="button"
          disabled={disabled}
          onClick={() => {
            if (disabled) return;
            setWeightOpen(true);
          }}
          aria-label={`${set.exercise_name} 第${rowLabel}组重量`}
          className={`num h-9 w-full rounded-lg px-1.5 text-center text-[16px] font-bold text-ink disabled:opacity-60 ${dim} ${
            weightWarn ? "ring-2 ring-danger/25" : ""
          }`}
        >
          {weightInput.trim() !== "" ? weightInput : isBodyweight ? "自重" : "—"}
        </button>
      )}

      <button
        type="button"
        disabled={disabled}
        onClick={() => {
          if (disabled) return;
          setRepsOpen(true);
        }}
        aria-label={`${set.exercise_name} 第${rowLabel}组次数`}
        className={`num h-9 w-full rounded-lg px-1.5 text-center text-[16px] font-bold text-ink disabled:opacity-60 ${dim}`}
      >
        {repsInput}
      </button>

      <WeightPickerModal
        isOpen={weightOpen}
        value={weightVal}
        title="选择重量"
        subtitle={`${groupName} · 第 ${rowLabel} 组`}
        showPropagateToggle={!set.is_warmup}
        defaultPropagate
        allowBodyweight={isBodyweight || !weightRequired}
        onClose={() => setWeightOpen(false)}
        onConfirm={(val, options) => {
          const next = val == null || val <= 0 ? null : Math.round(val * 10) / 10;
          setWeightInput(next == null ? "" : String(next));
          setWeightWarn(false);
          void safePatch(
            set.id,
            { actual_weight: next },
            { propagateWeight: Boolean(options?.propagateWeight) },
          );
        }}
      />
      <RepsPickerDrawer
        isOpen={repsOpen}
        value={repsVal}
        mode={isMinutes ? "minutes" : isTimed ? "seconds" : "reps"}
        subtitle={`${groupName} · 第 ${rowLabel} 组`}
        onClose={() => setRepsOpen(false)}
        onConfirm={(val) => {
          setRepsInput(String(val));
          void safePatch(set.id, { actual_reps: val });
        }}
      />

      {workout ? (
        <button
          type="button"
          disabled={disabled}
          onClick={() => void toggleDone()}
          aria-label={set.completed ? "取消完成本组" : "完成本组"}
          className="grid h-11 w-11 place-items-center disabled:opacity-50"
        >
          <span
            className={`grid h-7 w-7 place-items-center rounded-full ${
              set.completed
                ? set.is_warmup
                  ? "bg-[var(--text-3)] text-[var(--accent-ink)]"
                  : "bg-[var(--accent-primary)] text-[var(--accent-ink)]"
                : "border-[1.5px] border-[#3F3F46] bg-transparent"
            }`}
          >
            {set.completed ? <CheckIcon /> : null}
          </span>
        </button>
      ) : (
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
      )}
    </li>
  );
}

function ThumbTile({ src, workout = false }: { src?: string | null; tone?: number; workout?: boolean }) {
  const [imgError, setImgError] = useState(false);
  useEffect(() => {
    setImgError(false);
  }, [src]);
  const dim = workout ? "h-11 w-11 rounded-[12px]" : "h-9 w-9 rounded-[11px]";
  const showImg = Boolean(src) && !imgError;
  return (
    <div className="shrink-0 overflow-hidden">
      {showImg ? (
        <img
          src={resolveMediaUrl(src)}
          alt=""
          className={`${dim} object-cover`}
          onError={() => setImgError(true)}
        />
      ) : (
        <div className={`grid ${dim} place-items-center border border-[var(--border-subtle)] bg-[var(--bg-elevated)]`}>
          <svg
            width={workout ? 20 : 18}
            height={workout ? 20 : 18}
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

function CheckIcon() {
  return (
    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      <path d="M5 12.5 9.5 17 19 7.5" />
    </svg>
  );
}

function previewPlanWeight(
  set: SetLog | undefined,
  isBodyweight: boolean,
): string {
  const weight = set?.target_weight ?? set?.actual_weight ?? null;
  if (weight != null && weight > 0) return `${weight} kg`;
  if (isBodyweight) return "自重";
  return "—";
}

function exerciseVolumeKg(sets: SetLog[]): number {
  return Math.round(
    sets.reduce((sum, set) => {
      if (!set.completed) return sum;
      const weight = set.actual_weight ?? 0;
      const reps = set.actual_reps ?? 0;
      if (weight > 0 && reps > 0) return sum + weight * reps;
      return sum;
    }, 0),
  );
}

function formatVolumeKg(n: number): string {
  return n.toLocaleString("zh-CN");
}

function epley1rm(weight?: number | null, reps?: number | null): number | null {
  if (weight == null || reps == null || weight <= 0 || reps <= 0) return null;
  return weight * (1 + reps / 30);
}

function priorWorkingSets(
  sessions: TrainingSession[],
  exerciseName: string,
  excludeSessionId?: number | null,
): SetLog[] {
  const rows: SetLog[] = [];
  for (const session of sessions) {
    if (session.status !== "done" || session.id === excludeSessionId) continue;
    for (const set of session.sets) {
      if (set.exercise_name !== exerciseName || !set.completed || set.is_warmup) continue;
      rows.push(set);
    }
  }
  return rows;
}

function priorBestWeight(
  sessions: TrainingSession[],
  exerciseName: string,
  excludeSessionId?: number | null,
): number | null {
  let best: number | null = null;
  for (const set of priorWorkingSets(sessions, exerciseName, excludeSessionId)) {
    const weight = set.actual_weight;
    if (weight != null && weight > 0 && (best == null || weight > best)) best = weight;
  }
  return best;
}

function priorBestOneRm(
  sessions: TrainingSession[],
  exerciseName: string,
  excludeSessionId?: number | null,
): number | null {
  let best: number | null = null;
  for (const set of priorWorkingSets(sessions, exerciseName, excludeSessionId)) {
    const estimate = epley1rm(set.actual_weight, set.actual_reps);
    if (estimate != null && (best == null || estimate > best)) best = estimate;
  }
  return best;
}

function isPrSet(set: SetLog, priorBest: number | null, priorBest1rm: number | null): boolean {
  if (!set.completed || set.is_warmup) return false;
  const weight = set.actual_weight;
  if (priorBest != null && weight != null && weight > priorBest) return true;
  const estimate = epley1rm(set.actual_weight, set.actual_reps);
  return priorBest1rm != null && estimate != null && estimate >= priorBest1rm + 1;
}

function formatRecapSet(
  set: SetLog,
  opts: { isBodyweight: boolean; isTimed: boolean; isMinutes: boolean; seq: number },
): string {
  const reps = set.actual_reps ?? parseDefaultReps(set.target_reps);
  const prefix = set.is_warmup ? "热 " : "";
  if (opts.isTimed) return `${prefix}${reps}${opts.isMinutes ? "分钟" : "秒"}`;
  const weight = set.actual_weight ?? set.target_weight;
  if (opts.isBodyweight || weight == null || weight <= 0) {
    return `${prefix}${opts.isBodyweight ? "自重" : "—"}×${reps}`;
  }
  return `${prefix}${weight}×${reps}`;
}
