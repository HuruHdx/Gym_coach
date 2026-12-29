import { useId } from "react";
import { motion } from "framer-motion";
import NumberFlow from "@number-flow/react";

type Props = {
  consumed: number;
  target?: number | null;
  remaining?: number | null;
  targetsReady: boolean;
  size?: number;
};

/**
 * 训记 / 薄荷风格 270° 发光热量主圆环（四皮肤全自适应，纯 SVG pathLength 60fps 动效）。
 */
export function CalorieDonutGauge({
  consumed,
  target,
  remaining,
  targetsReady,
  size = 136,
}: Props) {
  const gradId = useId();
  const safeConsumed = Number.isFinite(consumed) ? Math.max(0, consumed) : 0;
  const hasTarget = targetsReady && target != null && target > 0;
  const over = hasTarget && remaining != null && remaining < 0;
  const ratio = hasTarget ? Math.min(1, Math.max(0, safeConsumed / target!)) : 0;

  const cx = 70;
  const cy = 70;
  const r = 56;
  const startDeg = 135;
  const endDeg = 405; // 270° 开放式主圆环
  const arcPath = describeArc(cx, cy, r, startDeg, endDeg);

  const mainValue = hasTarget && remaining != null ? Math.round(Math.abs(remaining)) : Math.round(safeConsumed);
  const topLabel = hasTarget ? (over ? "已超出" : "还可吃") : "已摄入";

  return (
    <div className="relative shrink-0" style={{ width: size, height: size }}>
      <svg viewBox="0 0 140 140" className="h-full w-full overflow-visible" aria-hidden>
        <defs>
          <linearGradient id={gradId} x1="0%" y1="100%" x2="100%" y2="0%">
            <stop
              offset="0%"
              stopColor={over ? "var(--danger)" : "var(--accent-primary)"}
              stopOpacity="0.45"
            />
            <stop
              offset="100%"
              stopColor={over ? "var(--danger)" : "var(--accent-primary)"}
              stopOpacity="1"
            />
          </linearGradient>
        </defs>

        {/* 底轨 */}
        <path
          d={arcPath}
          fill="none"
          stroke="var(--line)"
          strokeWidth="10"
          strokeLinecap="round"
        />

        {/* 外发光 + 渐变主弧 */}
        {ratio > 0 ? (
          <>
            <motion.path
              d={arcPath}
              fill="none"
              stroke={over ? "var(--danger)" : "var(--accent-primary)"}
              strokeOpacity="0.18"
              strokeWidth="16"
              strokeLinecap="round"
              initial={{ pathLength: 0 }}
              animate={{ pathLength: Math.max(0.03, ratio) }}
              transition={{ duration: 0.72, ease: "easeOut" }}
            />
            <motion.path
              d={arcPath}
              fill="none"
              stroke={`url(#${gradId})`}
              strokeWidth="10"
              strokeLinecap="round"
              initial={{ pathLength: 0 }}
              animate={{ pathLength: Math.max(0.03, ratio) }}
              transition={{ duration: 0.72, ease: "easeOut" }}
            />
          </>
        ) : null}
      </svg>

      <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center pt-1 text-center">
        <span
          className={`text-[10.5px] font-semibold ${over ? "text-danger" : "text-muted"}`}
        >
          {topLabel}
        </span>
        <span
          className={`num mt-0.5 font-display text-[26px] font-extrabold leading-none tracking-tight ${
            over ? "text-danger" : "text-[var(--text-primary)]"
          }`}
        >
          <NumberFlow value={mainValue} />
        </span>
        <span className="mt-1 text-[10px] font-semibold text-soft">kcal</span>
        {hasTarget ? (
          <span className="num mt-1.5 text-[9.5px] font-semibold text-muted">
            已摄 {Math.round(safeConsumed)}
          </span>
        ) : null}
      </div>
    </div>
  );
}

function polarPoint(cx: number, cy: number, r: number, deg: number) {
  const rad = (deg * Math.PI) / 180;
  return { x: cx + r * Math.cos(rad), y: cy + r * Math.sin(rad) };
}

function describeArc(cx: number, cy: number, r: number, startDeg: number, endDeg: number) {
  const start = polarPoint(cx, cy, r, startDeg);
  const end = polarPoint(cx, cy, r, endDeg);
  const largeArc = endDeg - startDeg > 180 ? 1 : 0;
  return `M ${start.x.toFixed(2)} ${start.y.toFixed(2)} A ${r} ${r} 0 ${largeArc} 1 ${end.x.toFixed(2)} ${end.y.toFixed(2)}`;
}
