import { useEffect, useMemo, useState } from "react";
import { Drawer } from "vaul";
import { X } from "lucide-react";
import { hapticLight } from "../lib/native";

type Props = {
  isOpen: boolean;
  value: number | null | undefined;
  title?: string;
  subtitle?: string;
  showPropagateToggle?: boolean;
  defaultPropagate?: boolean;
  allowBodyweight?: boolean;
  step?: number;
  onClose: () => void;
  onConfirm: (val: number | null, options?: { propagateWeight?: boolean }) => void;
};

const DEFAULT_PRESETS_BW: Array<number | null> = [null, 20, 30, 40, 50, 60, 80, 100];
const DEFAULT_PRESETS_NO_BW: Array<number | null> = [20, 30, 40, 50, 60, 70, 80, 100];

function round1(n: number) {
  return Math.round(n * 10) / 10;
}

function clampWeight(n: number) {
  return Math.max(0, Math.min(500, round1(n)));
}

function parseDraft(
  raw: string,
  current: number | null,
  allowBodyweight: boolean,
  step: number,
): number | null {
  const trimmed = raw.trim();
  if (trimmed === "") {
    return allowBodyweight ? null : current;
  }
  const num = Number(trimmed);
  if (!Number.isFinite(num) || num < 0 || num > 500) {
    return current;
  }
  const next = clampWeight(num);
  return next === 0 ? (allowBodyweight ? null : step) : next;
}

export function buildWeightPresets(anchor: number | null, allowBodyweight: boolean): Array<number | null> {
  const base = allowBodyweight ? DEFAULT_PRESETS_BW : DEFAULT_PRESETS_NO_BW;
  if (anchor == null || anchor <= 0 || base.includes(anchor)) {
    return base.slice(0, 8);
  }
  const around = [anchor - 30, anchor - 20, anchor - 10, anchor, anchor + 10, anchor + 20, anchor + 30]
    .map(round1)
    .filter((n) => n > 0);
  const list: Array<number | null> = allowBodyweight ? [null, ...around] : around;
  const uniq: Array<number | null> = [];
  for (const item of list) {
    if (!uniq.some((x) => x === item)) uniq.push(item);
  }
  return uniq.slice(0, 8);
}

export function WeightPickerModal({
  isOpen,
  value,
  title = "选择重量",
  subtitle,
  showPropagateToggle = false,
  defaultPropagate = true,
  allowBodyweight = true,
  step = 2.5,
  onClose,
  onConfirm,
}: Props) {
  const [current, setCurrent] = useState<number | null>(value ?? (allowBodyweight ? null : 20));
  const [anchorValue, setAnchorValue] = useState<number | null>(value ?? (allowBodyweight ? null : 20));
  const [propagate, setPropagate] = useState(defaultPropagate);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");

  useEffect(() => {
    if (!isOpen) return;
    const next = value == null || value === 0 ? (allowBodyweight ? null : 20) : Number(value);
    setCurrent(next);
    setAnchorValue(next);
    setPropagate(defaultPropagate);
    setEditing(false);
    setDraft(next == null ? "" : String(next));
  }, [isOpen, value, allowBodyweight, defaultPropagate, step]);

  const presets = useMemo(() => buildWeightPresets(anchorValue, allowBodyweight), [anchorValue, allowBodyweight]);
  const confirmValue = editing ? parseDraft(draft, current, allowBodyweight, step) : current;

  function adjust(delta: number) {
    setEditing(false);
    if (current === null) {
      if (delta < 0) return;
      setCurrent(Math.max(step, delta));
      return;
    }
    const next = clampWeight(current + delta);
    if (next === 0) {
      setCurrent(allowBodyweight ? null : step);
      return;
    }
    setCurrent(next);
  }

  function commitDraft() {
    setCurrent(parseDraft(draft, current, allowBodyweight, step));
    setEditing(false);
  }

  return (
    <Drawer.Root
      open={isOpen}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      repositionInputs={false}
    >
      <Drawer.Portal>
        <Drawer.Overlay className="fixed inset-0 z-[190] bg-[var(--mask)] backdrop-blur-md" />
        <Drawer.Content className="smoked-glass-float fixed inset-x-0 bottom-0 z-[200] mx-auto flex max-w-md flex-col rounded-t-[28px] px-5 pb-[max(20px,env(safe-area-inset-bottom))] pt-3 outline-none">
          <Drawer.Handle className="mx-auto mb-3 h-1 w-10 rounded-full bg-[var(--handle-bg)]" />

          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              {subtitle ? (
                <p className="truncate text-[12px] text-[var(--text-secondary)]">{subtitle}</p>
              ) : null}
              <Drawer.Title className="text-[20px] font-extrabold tracking-tight text-[var(--text-primary)]">
                {title}
              </Drawer.Title>
              <Drawer.Description className="sr-only">选择或输入本组重量</Drawer.Description>
            </div>
            <button
              type="button"
              onClick={onClose}
              aria-label="关闭"
              className="pressable grid h-8 w-8 shrink-0 place-items-center rounded-full border border-[var(--border-subtle)] bg-[var(--surface-control)] text-[var(--text-secondary)]"
            >
              <X size={16} strokeWidth={1.75} />
            </button>
          </div>

          <div className="mt-4 flex items-center justify-between rounded-[20px] border border-[var(--border-subtle)] bg-[var(--surface-subtle)] px-4 py-5">
            <button
              type="button"
              onClick={() => adjust(-step)}
              aria-label={`减少 ${step} kg`}
              className="pressable grid h-12 w-12 place-items-center rounded-full border border-[var(--border-subtle)] bg-[var(--surface-control)] text-[22px] font-semibold text-[var(--text-primary)]"
            >
              −
            </button>
            <div className="min-w-0 flex-1 px-2 text-center">
              {editing ? (
                <input
                  type="number"
                  inputMode="decimal"
                  autoFocus
                  value={draft}
                  onChange={(e) => setDraft(e.target.value)}
                  onBlur={commitDraft}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") e.currentTarget.blur();
                  }}
                  className="num mx-auto w-[120px] bg-transparent text-center text-[16px] font-bold text-[var(--text-primary)] outline-none"
                />
              ) : (
                <button
                  type="button"
                  onClick={() => {
                    setDraft(current == null ? "" : String(current));
                    setEditing(true);
                  }}
                  className="w-full text-center"
                >
                  {current === null ? (
                    <span className="text-[32px] font-bold text-[var(--text-primary)]">自重</span>
                  ) : (
                    <span className="inline-flex items-baseline gap-1">
                      <span className="num text-[44px] font-bold leading-none text-[var(--text-primary)]">{current}</span>
                      <span className="text-[14px] font-semibold text-[var(--text-secondary)]">kg</span>
                    </span>
                  )}
                </button>
              )}
            </div>
            <button
              type="button"
              onClick={() => adjust(step)}
              aria-label={`增加 ${step} kg`}
              className="pressable grid h-12 w-12 place-items-center rounded-full border border-[var(--border-subtle)] bg-[var(--surface-control)] text-[22px] font-semibold text-[var(--text-primary)]"
            >
              +
            </button>
          </div>

          <div className="mt-4 grid grid-cols-4 gap-2">
            {presets.map((preset) => {
              const active = current === preset;
              return (
                <button
                  key={preset == null ? "bw" : String(preset)}
                  type="button"
                  onClick={() => {
                    setEditing(false);
                    setCurrent(preset);
                  }}
                  className={`pressable rounded-full border px-2 py-2 text-[13px] font-semibold ${
                    active
                      ? "border-[var(--accent-primary)] bg-[var(--accent-soft)] text-[var(--accent-primary)]"
                      : "border-[var(--border-subtle)] bg-[var(--surface-subtle)] text-[var(--text-primary)]"
                  }`}
                >
                  {preset == null ? "自重" : preset}
                </button>
              );
            })}
          </div>

          {showPropagateToggle ? (
            <div className="mt-4 flex items-center justify-between rounded-2xl border border-[var(--border-subtle)] bg-[var(--surface-subtle)] px-3.5 py-3">
              <span className="text-[13px] font-semibold text-[var(--text-primary)]">同步顺延至后续未完成组</span>
              <button
                type="button"
                role="switch"
                aria-checked={propagate}
                onClick={() => setPropagate((v) => !v)}
                className={`relative h-7 w-12 rounded-full transition-colors ${
                  propagate ? "bg-[var(--accent-primary)]" : "bg-[var(--dot-idle)]"
                }`}
              >
                <span
                  className={`absolute left-0 top-0.5 h-6 w-6 rounded-full bg-white transition-transform ${
                    propagate ? "translate-x-[22px]" : "translate-x-[2px]"
                  }`}
                />
              </button>
            </div>
          ) : null}

          <button
            type="button"
            onClick={() => {
              void hapticLight();
              const finalVal = editing ? parseDraft(draft, current, allowBodyweight, step) : current;
              onConfirm(finalVal, showPropagateToggle ? { propagateWeight: propagate } : undefined);
              onClose();
            }}
            className="cta-primary pressable mt-4 w-full rounded-full py-3.5 text-[15px] font-bold"
          >
            确认 {confirmValue === null ? "自重" : `${confirmValue} kg`}
          </button>
        </Drawer.Content>
      </Drawer.Portal>
    </Drawer.Root>
  );
}
