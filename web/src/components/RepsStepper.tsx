import { useEffect, useState } from "react";
import { RepsPickerDrawer } from "./RepsPickerDrawer";

type Props = {
  value: number | null | undefined;
  onChange: (val: number) => void;
  disabled?: boolean;
  defaultValue?: number;
  label?: string;
  className?: string;
};

function clampReps(n: number) {
  return Math.max(1, Math.min(100, Math.round(n)));
}

export function RepsStepper({
  value,
  onChange,
  disabled = false,
  defaultValue = 10,
  label = "选择次数",
  className = "",
}: Props) {
  const shown = value != null && Number.isFinite(Number(value)) ? clampReps(Number(value)) : defaultValue;
  const [local, setLocal] = useState(shown);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    setLocal(shown);
  }, [shown]);

  function commit(next: number) {
    if (disabled) return;
    const n = clampReps(next);
    setLocal(n);
    onChange(n);
  }

  return (
    <>
      <div
        className={`inline-flex items-center rounded-lg border border-line bg-elevated p-0.5 shadow-sm ${className}`}
        onClick={(e) => e.stopPropagation()}
        onPointerDown={(e) => e.stopPropagation()}
      >
        <button
          type="button"
          disabled={disabled || local <= 1}
          onClick={() => commit(local - 1)}
          className="pressable grid h-9 w-8 place-items-center rounded-md text-base font-black text-ink disabled:opacity-30"
          aria-label="减少1次"
        >
          −
        </button>
        <button
          type="button"
          disabled={disabled}
          onClick={() => setOpen(true)}
          className="pressable min-w-[52px] px-1 py-1 text-center text-sm font-semibold text-ink"
          title="点击选择次数"
        >
          <span className="font-num">{local}</span>
          <span className="ml-0.5 text-[10px] text-muted">次</span>
        </button>
        <button
          type="button"
          disabled={disabled || local >= 100}
          onClick={() => commit(local + 1)}
          className="pressable grid h-9 w-8 place-items-center rounded-md text-base font-black text-ink disabled:opacity-30"
          aria-label="增加1次"
        >
          +
        </button>
      </div>
      <RepsPickerDrawer
        isOpen={open}
        value={local}
        mode="reps"
        title={label}
        onClose={() => setOpen(false)}
        onConfirm={commit}
      />
    </>
  );
}
