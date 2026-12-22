import { useEffect, useState } from "react";
import { Drawer } from "vaul";
import { X } from "lucide-react";
import { hapticLight } from "../lib/native";

export type RepsPickerMode = "reps" | "seconds" | "minutes";

type Props = {
  isOpen: boolean;
  value: number | null | undefined;
  mode?: RepsPickerMode;
  title?: string;
  subtitle?: string;
  onClose: () => void;
  onConfirm: (val: number) => void;
};

const MODE_META: Record<
  RepsPickerMode,
  { min: number; max: number; step: number; presets: number[]; unit: string; title: string }
> = {
  reps: { min: 1, max: 100, step: 1, presets: [5, 6, 8, 10, 12, 15, 20, 25], unit: "次", title: "选择次数" },
  seconds: { min: 5, max: 600, step: 5, presets: [15, 20, 30, 45, 60, 90, 120, 180], unit: "秒", title: "选择秒数" },
  minutes: { min: 1, max: 180, step: 1, presets: [5, 10, 15, 20, 30, 40, 45, 60], unit: "分钟", title: "选择分钟" },
};

function clamp(n: number, mode: RepsPickerMode) {
  const meta = MODE_META[mode];
  return Math.max(meta.min, Math.min(meta.max, Math.round(n)));
}

function parseDraft(raw: string, current: number, mode: RepsPickerMode) {
  const num = Number(raw.trim());
  if (!Number.isFinite(num)) return current;
  return clamp(num, mode);
}

export function RepsPickerDrawer({
  isOpen,
  value,
  mode = "reps",
  title,
  subtitle,
  onClose,
  onConfirm,
}: Props) {
  const meta = MODE_META[mode];
  const [current, setCurrent] = useState(() => clamp(value ?? meta.presets[2], mode));
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");

  useEffect(() => {
    if (!isOpen) return;
    const next = clamp(value ?? meta.presets[2], mode);
    setCurrent(next);
    setEditing(false);
    setDraft(String(next));
  }, [isOpen, value, mode, meta.presets]);

  const confirmValue = editing ? parseDraft(draft, current, mode) : current;

  function adjust(delta: number) {
    setEditing(false);
    setCurrent((prev) => clamp(prev + delta, mode));
  }

  function commitDraft() {
    setCurrent(parseDraft(draft, current, mode));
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
                {title || meta.title}
              </Drawer.Title>
              <Drawer.Description className="sr-only">选择或输入本组{meta.unit}</Drawer.Description>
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
              onClick={() => adjust(-meta.step)}
              aria-label={`减少 ${meta.step} ${meta.unit}`}
              className="pressable grid h-12 w-12 place-items-center rounded-full border border-[var(--border-subtle)] bg-[var(--surface-control)] text-[22px] font-semibold text-[var(--text-primary)]"
            >
              −
            </button>
            <div className="min-w-0 flex-1 px-2 text-center">
              {editing ? (
                <input
                  type="number"
                  inputMode="numeric"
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
                    setDraft(String(current));
                    setEditing(true);
                  }}
                  className="w-full text-center"
                >
                  <span className="inline-flex items-baseline gap-1">
                    <span className="num text-[44px] font-bold leading-none text-[var(--text-primary)]">{current}</span>
                    <span className="text-[14px] font-semibold text-[var(--text-secondary)]">{meta.unit}</span>
                  </span>
                </button>
              )}
            </div>
            <button
              type="button"
              onClick={() => adjust(meta.step)}
              aria-label={`增加 ${meta.step} ${meta.unit}`}
              className="pressable grid h-12 w-12 place-items-center rounded-full border border-[var(--border-subtle)] bg-[var(--surface-control)] text-[22px] font-semibold text-[var(--text-primary)]"
            >
              +
            </button>
          </div>

          <div className="mt-4 grid grid-cols-4 gap-2">
            {meta.presets.map((preset) => {
              const active = current === preset;
              return (
                <button
                  key={preset}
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
                  {preset}
                </button>
              );
            })}
          </div>

          <button
            type="button"
            onClick={() => {
              void hapticLight();
              const finalVal = editing ? parseDraft(draft, current, mode) : current;
              onConfirm(finalVal);
              onClose();
            }}
            className="cta-primary pressable mt-4 w-full rounded-full py-3.5 text-[15px] font-bold"
          >
            确认 {confirmValue} {meta.unit}
          </button>
        </Drawer.Content>
      </Drawer.Portal>
    </Drawer.Root>
  );
}
