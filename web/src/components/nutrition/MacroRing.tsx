import { motion } from "framer-motion";
import NumberFlow from "@number-flow/react";

/** 三大营养素高辨识柔和语义色（独立于 4 套主题主色，四皮肤下永不撞色） */
export const MACRO_COLOR_CARBS = "var(--macro-carbs)";
export const MACRO_COLOR_PROTEIN = "var(--macro-protein)";
export const MACRO_COLOR_FAT = "var(--macro-fat)";

type Props = {
  carbs: number;
  protein: number;
  fat: number;
  /** 环心展示数字；默认按碳蛋脂热量之和 */
  centerValue?: number;
  centerUnit?: string;
  /** 底部可选极小辅助标（如 "目标 2440"） */
  centerSubLabel?: string;
  size?: number;
};

export function MacroRing({
  carbs,
  protein,
  fat,
  centerValue,
  centerUnit = "kcal",
  centerSubLabel,
  size = 54,
}: Props) {
  const safeC = Number.isFinite(carbs) ? Math.max(0, carbs) : 0;
  const safeP = Number.isFinite(protein) ? Math.max(0, protein) : 0;
  const safeF = Number.isFinite(fat) ? Math.max(0, fat) : 0;
  const cCal = safeC * 4;
  const pCal = safeP * 4;
  const fCal = safeF * 9;
  const sumCal = cCal + pCal + fCal;
  const display =
    centerValue != null && Number.isFinite(centerValue)
      ? Math.max(0, Math.round(centerValue))
      : Math.max(0, Math.round(sumCal));
  const total = Math.max(1, sumCal);
  const R = size * 0.4;
  const C = 2 * Math.PI * R;
  const gap = size >= 70 ? 4.5 : 3;
  const cLen = sumCal > 0 ? (C * cCal) / total : 0;
  const pLen = sumCal > 0 ? (C * pCal) / total : 0;
  const fLen = sumCal > 0 ? Math.max(0, C - cLen - pLen) : 0;
  const mid = size / 2;
  const stroke = size >= 80 ? 7.5 : size >= 64 ? 6.5 : 5.5;

  return (
    <div className="relative shrink-0" style={{ width: size, height: size }}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} className="-rotate-90 overflow-visible">
        <circle
          cx={mid}
          cy={mid}
          r={R}
          stroke="var(--line)"
          strokeWidth={stroke}
          fill="none"
          opacity={0.75}
        />
        <motion.g
          initial={{ rotate: -22, opacity: 0.35 }}
          animate={{ rotate: 0, opacity: 1 }}
          transition={{ duration: 0.55, ease: "easeOut" }}
          style={{ transformOrigin: `${mid}px ${mid}px` }}
        >
          {cLen > 2 && (
            <motion.circle
              cx={mid}
              cy={mid}
              r={R}
              stroke={MACRO_COLOR_CARBS}
              strokeWidth={stroke}
              fill="none"
              strokeDasharray={`${Math.max(1.5, cLen - gap)} ${C}`}
              strokeLinecap="round"
              initial={{ strokeDashoffset: C }}
              animate={{ strokeDashoffset: 0 }}
              transition={{ duration: 0.68, ease: "easeOut" }}
            />
          )}
          {pLen > 2 && (
            <motion.circle
              cx={mid}
              cy={mid}
              r={R}
              stroke={MACRO_COLOR_PROTEIN}
              strokeWidth={stroke}
              fill="none"
              strokeDasharray={`${Math.max(1.5, pLen - gap)} ${C}`}
              strokeLinecap="round"
              initial={{ strokeDashoffset: C }}
              animate={{ strokeDashoffset: -cLen }}
              transition={{ duration: 0.68, delay: 0.07, ease: "easeOut" }}
            />
          )}
          {fLen > 2 && (
            <motion.circle
              cx={mid}
              cy={mid}
              r={R}
              stroke={MACRO_COLOR_FAT}
              strokeWidth={stroke}
              fill="none"
              strokeDasharray={`${Math.max(1.5, fLen - gap)} ${C}`}
              strokeLinecap="round"
              initial={{ strokeDashoffset: C }}
              animate={{ strokeDashoffset: -(cLen + pLen) }}
              transition={{ duration: 0.68, delay: 0.14, ease: "easeOut" }}
            />
          )}
        </motion.g>
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center leading-none">
        <span
          className={`num font-extrabold tracking-tight text-[var(--text-primary)] ${
            size >= 80 ? "text-[17px]" : size >= 64 ? "text-[14.5px]" : "text-[11.5px]"
          }`}
        >
          <NumberFlow value={display} />
        </span>
        <span
          className={`mt-0.5 text-soft ${
            size >= 80 ? "text-[10px]" : size >= 64 ? "text-[9px]" : "text-[8.5px]"
          }`}
        >
          {centerUnit}
        </span>
        {centerSubLabel ? (
          <span className="num mt-0.5 text-[8.5px] font-semibold text-muted">{centerSubLabel}</span>
        ) : null}
      </div>
    </div>
  );
}
