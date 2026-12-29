import { useEffect, useRef, useState } from "react";
import { Minus, Plus } from "lucide-react";
import { hapticLight } from "../../lib/native";
import type { FoodServingUnit } from "../../types";

type Props = {
  /** 始终以克(g)为真相值的字符串，向上游同步 */
  value: string;
  onChange: (nextGramsStr: string) => void;
  /** 可选日常单位（如 鸡蛋 -> [{ unit: "个", grams: 50 }]） */
  servings?: FoodServingUnit[];
  /** 是否默认选中第一个日常单位 */
  preferUnit?: boolean;
  min?: number;
  max?: number;
  ariaLabel?: string;
};

function fmtNum(n: number): string {
  const v = Math.round(n * 10) / 10;
  return Number.isInteger(v) ? String(v) : v.toFixed(1);
}

/**
 * 极简份量输入件：
 * - 单行 [ − ]  大号直输数字 + 单位  [ + ]，零冗余快捷按钮阵；
 * - 若食物带日常单位（如 个 / 片 / 盒 / 勺 / 碗），仅在上方给一枚轻巧的「个 | 克」切换，
 *   底层自动按精确克数折算同步给父级。
 */
export function PortionInput({
  value,
  onChange,
  servings = [],
  preferUnit = false,
  min = 1,
  max = 5000,
  ariaLabel = "输入份量",
}: Props) {
  const primaryUnit = servings[0] ?? null;
  const lastEmittedRef = useRef<string | null>(null);
  const [mode, setMode] = useState<"unit" | "gram">(() =>
    primaryUnit && preferUnit ? "unit" : "gram",
  );
  const [unitStr, setUnitStr] = useState<string>(() => {
    if (!primaryUnit) return "1";
    const g = Number(value);
    if (Number.isFinite(g) && g > 0) {
      return fmtNum(Math.max(0.5, g / primaryUnit.grams));
    }
    return "1";
  });

  function emitGrams(nextGramsStr: string) {
    lastEmittedRef.current = nextGramsStr;
    onChange(nextGramsStr);
  }

  // 切换食物或父级初始化重置克数时，同步单位模式与显示数量
  const unitKey = primaryUnit ? `${primaryUnit.unit}:${primaryUnit.grams}` : "";
  useEffect(() => {
    if (!primaryUnit) {
      setMode("gram");
      return;
    }
    if (preferUnit) {
      setMode("unit");
      const g = Number(value);
      const count = Number.isFinite(g) && g > 0 ? Math.max(0.5, g / primaryUnit.grams) : 1;
      setUnitStr(fmtNum(count));
    } else {
      setMode("gram");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [unitKey, preferUnit]);

  useEffect(() => {
    if (!primaryUnit || mode !== "unit") return;
    if (value === lastEmittedRef.current) return;
    const g = Number(value);
    if (Number.isFinite(g) && g > 0) {
      setUnitStr(fmtNum(Math.max(0.5, g / primaryUnit.grams)));
    }
  }, [value, primaryUnit, mode]);

  const isUnitMode = Boolean(primaryUnit && mode === "unit");
  const displayUnit = isUnitMode && primaryUnit ? primaryUnit.unit : "g";
  const displayValue = isUnitMode ? unitStr : value;
  const step = isUnitMode ? 1 : 10;

  function switchMode(next: "unit" | "gram") {
    if (next === mode || !primaryUnit) return;
    void hapticLight();
    if (next === "unit") {
      const g = Number(value);
      const count = Number.isFinite(g) && g > 0 ? g / primaryUnit.grams : 1;
      const rounded = Math.max(0.5, Math.round(count * 2) / 2);
      setUnitStr(fmtNum(rounded));
      emitGrams(String(Math.max(min, Math.min(max, Math.round(rounded * primaryUnit.grams)))));
    } else {
      const c = Number(unitStr);
      const g = Number.isFinite(c) && c > 0 ? Math.round(c * primaryUnit.grams) : primaryUnit.grams;
      emitGrams(String(Math.max(min, Math.min(max, g))));
    }
    setMode(next);
  }

  function handleInputChange(raw: string) {
    if (isUnitMode && primaryUnit) {
      setUnitStr(raw);
      const c = Number(raw);
      if (raw.trim() === "" || !Number.isFinite(c) || c <= 0) {
        emitGrams("0");
      } else {
        const g = Math.max(min, Math.min(max, Math.round(c * primaryUnit.grams)));
        emitGrams(String(g));
      }
      return;
    }
    emitGrams(raw);
  }

  function nudge(delta: number) {
    void hapticLight();
    if (isUnitMode && primaryUnit) {
      const cur = Number(unitStr);
      const base = Number.isFinite(cur) && cur > 0 ? cur : 0;
      const maxUnits = Math.max(1, Math.floor(max / primaryUnit.grams));
      const next = Math.max(0.5, Math.min(maxUnits, Math.round((base + delta) * 10) / 10));
      setUnitStr(fmtNum(next));
      emitGrams(String(Math.max(min, Math.min(max, Math.round(next * primaryUnit.grams)))));
      return;
    }
    const cur = Number(value);
    const base = Number.isFinite(cur) && cur > 0 ? cur : 0;
    const next = Math.max(min, Math.min(max, Math.round((base + delta) * 10) / 10));
    emitGrams(String(next));
  }

  const resolvedGrams = Number.isFinite(Number(value)) ? Math.max(0, Math.round(Number(value))) : 0;

  return (
    <div className="space-y-2">
      {primaryUnit ? (
        <div className="flex items-center justify-between gap-2 px-0.5">
          <div className="inline-flex rounded-full border border-[var(--border-subtle)] bg-[var(--surface-subtle)] p-0.5">
            <button
              type="button"
              onClick={() => switchMode("unit")}
              className={`pressable rounded-full px-3 py-1 text-[11.5px] font-bold transition-colors ${
                isUnitMode
                  ? "bg-[var(--accent-primary)] text-[var(--accent-ink)]"
                  : "text-[var(--text-secondary)]"
              }`}
            >
              按{primaryUnit.unit}
            </button>
            <button
              type="button"
              onClick={() => switchMode("gram")}
              className={`pressable rounded-full px-3 py-1 text-[11.5px] font-bold transition-colors ${
                !isUnitMode
                  ? "bg-[var(--accent-primary)] text-[var(--accent-ink)]"
                  : "text-[var(--text-secondary)]"
              }`}
            >
              按克
            </button>
          </div>
          <span className="num text-[11px] text-muted">
            {isUnitMode
              ? `约 ${resolvedGrams}g（1${primaryUnit.unit}≈${primaryUnit.grams}g）`
              : primaryUnit.hint || `1${primaryUnit.unit} ≈ ${primaryUnit.grams}g`}
          </span>
        </div>
      ) : null}

      <div className="smoked-glass flex items-center justify-between gap-2 rounded-2xl px-2.5 py-2">
        <button
          type="button"
          aria-label={`减少 ${step}${displayUnit}`}
          onClick={() => nudge(-step)}
          className="pressable grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-[var(--surface-control)] text-[var(--text-secondary)]"
        >
          <Minus size={16} strokeWidth={2.2} />
        </button>

        <label className="flex min-w-0 flex-1 items-baseline justify-center gap-1 px-2">
          <input
            value={displayValue}
            onChange={(e) => handleInputChange(e.target.value)}
            inputMode="decimal"
            aria-label={ariaLabel}
            className="num w-full max-w-[116px] bg-transparent text-center font-display text-[26px] font-extrabold leading-none text-[var(--text-primary)] outline-none placeholder:text-muted"
            placeholder="0"
          />
          <span className="shrink-0 text-[13px] font-bold text-muted">{displayUnit}</span>
        </label>

        <button
          type="button"
          aria-label={`增加 ${step}${displayUnit}`}
          onClick={() => nudge(step)}
          className="pressable grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-[rgb(var(--accent-rgb)/0.14)] text-accent-text"
        >
          <Plus size={16} strokeWidth={2.2} />
        </button>
      </div>
    </div>
  );
}
