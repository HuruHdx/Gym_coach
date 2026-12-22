import { useEffect, useMemo, useRef, useState } from "react";
import { Drawer } from "vaul";
import { X } from "lucide-react";
import { hapticLight } from "../lib/native";
import { buildWeightPresets } from "./WeightPickerModal";

export type DraftTuneValue = {
  sets: number;
  reps: string;
  weight: number | null;
};

type Props = {
  isOpen: boolean;
  title: string;
  muscle: string;
  value: DraftTuneValue;
  showWeight: boolean;
  onClose: () => void;
  onCommit: (next: DraftTuneValue) => void;
};

const SET_PRESETS = [2, 3, 4, 5, 6];
const REP_PRESETS = ["6-8", "8-10", "10-12", "12-15", "力竭"];

function round1(n: number) {
  return Math.round(n * 10) / 10;
}

function clampWeight(n: number) {
  return Math.max(0, Math.min(500, round1(n)));
}

function parseWeightDraft(raw: string, current: number | null, allowBodyweight: boolean): number | null {
  const trimmed = raw.trim();
  if (trimmed === "") return allowBodyweight ? null : current;
  const num = Number(trimmed);
  if (!Number.isFinite(num) || num < 0 || num > 500) return current;
  const next = clampWeight(num);
  return next === 0 ? (allowBodyweight ? null : 2.5) : next;
}

function parseSetsDraft(raw: string, current: number) {
  const num = Number(raw.trim());
  if (!Number.isFinite(num)) return current;
  return Math.max(1, Math.min(20, Math.round(num)));
}

const chipIdle =
  "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-primary)]";
const chipActive =
  "border-[var(--accent-primary)] bg-[var(--accent-soft)] text-[var(--accent-primary)]";

export function DraftTuneDrawer({
  isOpen,
  title,
  muscle,
  value,
  showWeight,
  onClose,
  onCommit,
}: Props) {
  const [sets, setSets] = useState(value.sets);
  const [reps, setReps] = useState(value.reps);
  const [weight, setWeight] = useState<number | null>(value.weight);
  const [anchorWeight, setAnchorWeight] = useState<number | null>(value.weight);
  const [setsCustomOpen, setSetsCustomOpen] = useState(false);
  const [repsCustomOpen, setRepsCustomOpen] = useState(false);
  const [weightEditing, setWeightEditing] = useState(false);
  const [setsDraft, setSetsDraft] = useState("");
  const [repsDraft, setRepsDraft] = useState("");
  const [weightDraft, setWeightDraft] = useState("");
  const closedRef = useRef(false);

  useEffect(() => {
    if (!isOpen) return;
    closedRef.current = false;
    setSets(value.sets);
    setReps(value.reps);
    setWeight(value.weight);
    setAnchorWeight(value.weight);
    setSetsCustomOpen(false);
    setRepsCustomOpen(false);
    setWeightEditing(false);
    setSetsDraft(String(value.sets));
    setRepsDraft(value.reps);
    setWeightDraft(value.weight == null ? "" : String(value.weight));
  }, [isOpen, value.sets, value.reps, value.weight]);

  const weightPresets = useMemo(
    () => buildWeightPresets(anchorWeight, true),
    [anchorWeight],
  );
  const setsOutOfPreset = !SET_PRESETS.includes(sets);
  const repsOutOfPreset = !REP_PRESETS.includes(reps);

  function commitSetsDraft() {
    const next = parseSetsDraft(setsDraft, sets);
    setSets(next);
    setSetsDraft(String(next));
    setSetsCustomOpen(false);
  }

  function commitRepsDraft() {
    const next = repsDraft.trim() || reps;
    setReps(next);
    setRepsDraft(next);
    setRepsCustomOpen(false);
  }

  function commitWeightDraft() {
    const next = parseWeightDraft(weightDraft, weight, true);
    setWeight(next);
    setWeightDraft(next == null ? "" : String(next));
    setWeightEditing(false);
  }

  function adjustWeight(delta: number) {
    setWeightEditing(false);
    if (weight == null) {
      if (delta < 0) return;
      setWeight(Math.max(2.5, delta));
      return;
    }
    const next = clampWeight(weight + delta);
    setWeight(next === 0 ? null : next);
  }

  function snapshot(): DraftTuneValue {
    const nextSets = setsCustomOpen ? parseSetsDraft(setsDraft, sets) : sets;
    const nextReps = repsCustomOpen ? repsDraft.trim() || reps : reps;
    const nextWeight = showWeight
      ? weightEditing
        ? parseWeightDraft(weightDraft, weight, true)
        : weight
      : value.weight;
    return { sets: nextSets, reps: nextReps, weight: nextWeight };
  }

  function finish() {
    if (closedRef.current) return;
    closedRef.current = true;
    void hapticLight();
    onCommit(snapshot());
    onClose();
  }

  return (
    <Drawer.Root
      open={isOpen}
      onOpenChange={(open) => {
        if (!open) finish();
      }}
      shouldScaleBackground
      repositionInputs={false}
    >
      <Drawer.Portal>
        <Drawer.Overlay className="fixed inset-0 z-[190] bg-[var(--mask)] backdrop-blur-md" />
        <Drawer.Content className="smoked-glass-float fixed inset-x-0 bottom-0 z-[200] mx-auto flex max-h-[88dvh] w-full max-w-md flex-col rounded-t-[28px] px-5 pb-[max(20px,env(safe-area-inset-bottom))] pt-3 outline-none">
          <Drawer.Handle className="mx-auto mb-3 h-1 w-10 rounded-full bg-[var(--border-subtle)]" />

          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <div className="flex items-center gap-1.5">
                <Drawer.Title className="truncate text-[20px] font-extrabold tracking-tight text-[var(--text-primary)]">
                  {title}
                </Drawer.Title>
                <span className="shrink-0 rounded-full bg-[var(--bg-elevated)] px-1.5 py-0.5 text-[10px] text-[var(--text-secondary)]">
                  {muscle}
                </span>
              </div>
              <Drawer.Description className="sr-only">调整该动作的组数、次数与目标重量</Drawer.Description>
            </div>
            <button
              type="button"
              onClick={finish}
              aria-label="关闭"
              className="pressable grid h-8 w-8 shrink-0 place-items-center rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)]"
            >
              <X size={16} strokeWidth={1.75} />
            </button>
          </div>

          <div className="mt-4 min-h-0 flex-1 space-y-4 overflow-y-auto" data-vaul-no-drag>
            <section>
              <p className="mb-2 text-[12px] font-semibold text-[var(--text-secondary)]">计划组数</p>
              <div className="flex flex-wrap gap-1.5">
                {SET_PRESETS.map((preset) => (
                  <button
                    key={preset}
                    type="button"
                    onClick={() => {
                      setSetsCustomOpen(false);
                      setSets(preset);
                    }}
                    className={`pressable rounded-full border px-3 py-1.5 text-[13px] font-semibold ${
                      sets === preset ? chipActive : chipIdle
                    }`}
                  >
                    {preset}组
                  </button>
                ))}
                <button
                  type="button"
                  onClick={() => {
                    setSetsDraft(String(sets));
                    setSetsCustomOpen(true);
                  }}
                  className={`pressable rounded-full border px-3 py-1.5 text-[13px] font-semibold ${
                    setsOutOfPreset || setsCustomOpen ? chipActive : chipIdle
                  }`}
                >
                  {setsOutOfPreset ? `${sets}组` : "自定义"}
                </button>
              </div>
              {setsCustomOpen ? (
                <input
                  type="number"
                  inputMode="numeric"
                  autoFocus
                  min={1}
                  max={20}
                  value={setsDraft}
                  onChange={(e) => setSetsDraft(e.target.value)}
                  onBlur={commitSetsDraft}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") e.currentTarget.blur();
                  }}
                  className="num mt-2 w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-2 text-[16px] text-[var(--text-primary)] outline-none"
                  placeholder="输入 1–20 的组数"
                />
              ) : null}
            </section>

            <section>
              <p className="mb-2 text-[12px] font-semibold text-[var(--text-secondary)]">每组次数</p>
              <div className="chipbar no-scrollbar flex gap-1.5 overflow-x-auto pb-0.5">
                {REP_PRESETS.map((preset) => (
                  <button
                    key={preset}
                    type="button"
                    onClick={() => {
                      setRepsCustomOpen(false);
                      setReps(preset);
                    }}
                    className={`pressable shrink-0 rounded-full border px-3 py-1.5 text-[13px] font-semibold ${
                      reps === preset ? chipActive : chipIdle
                    }`}
                  >
                    {preset}
                  </button>
                ))}
                <button
                  type="button"
                  onClick={() => {
                    setRepsDraft(reps);
                    setRepsCustomOpen(true);
                  }}
                  className={`pressable shrink-0 rounded-full border px-3 py-1.5 text-[13px] font-semibold ${
                    repsOutOfPreset || repsCustomOpen ? chipActive : chipIdle
                  }`}
                >
                  {repsOutOfPreset ? reps : "自定义"}
                </button>
              </div>
              {repsCustomOpen ? (
                <input
                  type="text"
                  autoFocus
                  value={repsDraft}
                  onChange={(e) => setRepsDraft(e.target.value)}
                  onBlur={commitRepsDraft}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") e.currentTarget.blur();
                  }}
                  className="mt-2 w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-2 text-[16px] text-[var(--text-primary)] outline-none"
                  placeholder="例如 8-12、15 或 45秒"
                />
              ) : null}
            </section>

            {showWeight ? (
              <section>
                <p className="mb-2 text-[12px] font-semibold text-[var(--text-secondary)]">目标重量</p>
                <div className="flex items-center justify-between rounded-[20px] border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-4 py-4">
                  <button
                    type="button"
                    onClick={() => adjustWeight(-2.5)}
                    aria-label="减少 2.5 kg"
                    className="pressable grid h-12 w-12 place-items-center rounded-full border border-[var(--border-subtle)] bg-[var(--bg-card)] text-[22px] font-semibold text-[var(--text-primary)]"
                  >
                    −
                  </button>
                  <div className="min-w-0 flex-1 px-2 text-center">
                    {weightEditing ? (
                      <input
                        type="number"
                        inputMode="decimal"
                        autoFocus
                        value={weightDraft}
                        onChange={(e) => setWeightDraft(e.target.value)}
                        onBlur={commitWeightDraft}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") e.currentTarget.blur();
                        }}
                        className="num mx-auto w-[120px] bg-transparent text-center text-[16px] font-bold text-[var(--text-primary)] outline-none"
                      />
                    ) : (
                      <button
                        type="button"
                        onClick={() => {
                          setWeightDraft(weight == null ? "" : String(weight));
                          setWeightEditing(true);
                        }}
                        className="w-full text-center"
                      >
                        {weight == null ? (
                          <span className="text-[32px] font-bold text-[var(--text-primary)]">自重</span>
                        ) : (
                          <span className="inline-flex items-baseline gap-1">
                            <span className="num text-[40px] font-bold leading-none text-[var(--text-primary)]">
                              {weight}
                            </span>
                            <span className="text-[14px] font-semibold text-[var(--text-secondary)]">kg</span>
                          </span>
                        )}
                      </button>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={() => adjustWeight(2.5)}
                    aria-label="增加 2.5 kg"
                    className="pressable grid h-12 w-12 place-items-center rounded-full border border-[var(--border-subtle)] bg-[var(--bg-card)] text-[22px] font-semibold text-[var(--text-primary)]"
                  >
                    +
                  </button>
                </div>
                <div className="chipbar no-scrollbar mt-3 flex gap-1.5 overflow-x-auto pb-0.5">
                  {weightPresets.map((preset) => {
                    const active = weight === preset;
                    return (
                      <button
                        key={preset == null ? "bw" : String(preset)}
                        type="button"
                        onClick={() => {
                          setWeightEditing(false);
                          setWeight(preset);
                        }}
                        className={`pressable shrink-0 rounded-full border px-3 py-1.5 text-[13px] font-semibold ${
                          active ? chipActive : chipIdle
                        }`}
                      >
                        {preset == null ? "自重" : `${preset}`}
                      </button>
                    );
                  })}
                </div>
              </section>
            ) : null}
          </div>

          <button
            type="button"
            onClick={finish}
            className="pressable mt-4 w-full rounded-full bg-[var(--accent-primary)] py-3.5 text-[15px] font-bold text-[var(--accent-ink)]"
          >
            完成
          </button>
        </Drawer.Content>
      </Drawer.Portal>
    </Drawer.Root>
  );
}
