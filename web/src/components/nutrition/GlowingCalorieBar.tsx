import { motion } from "framer-motion";
import NumberFlow from "@number-flow/react";

type Props = {
  /** 已摄入热量 kcal */
  consumed: number;
  /** 目标热量 kcal；为空或 <=0 时仅展示柔和空轨 */
  target?: number | null;
  /** Hero 内紧凑高度 */
  compact?: boolean;
};

/**
 * 液态玻璃四皮肤丝滑热量进度条（纯 GPU scaleX 弹簧动画，暗黑三套与冰曜紫浅色全适配）。
 */
export function GlowingCalorieBar({ consumed, target, compact = false }: Props) {
  const safeConsumed = Number.isFinite(consumed) ? Math.max(0, consumed) : 0;
  const hasTarget = target != null && Number.isFinite(target) && target > 0;
  const rawPct = hasTarget ? (safeConsumed / target!) * 100 : 0;
  const pctInt = Math.round(rawPct);
  const clampedRatio = hasTarget ? Math.min(1, Math.max(0, safeConsumed / target!)) : 0;
  const over = hasTarget && safeConsumed > target!;
  const visualRatio = clampedRatio > 0 ? Math.max(0.06, clampedRatio) : 0;

  return (
    <div className="flex items-center gap-3">
      <div
        className={[
          "relative flex-1 overflow-hidden rounded-full border border-[var(--border-subtle)]",
          compact ? "h-[22px]" : "h-[26px]",
        ].join(" ")}
        style={{
          background: "var(--surface-control)",
          boxShadow: "inset 0 1px 2px rgb(var(--bg-rgb) / 0.25)",
        }}
      >
        {visualRatio > 0 ? (
          <motion.div
            initial={{ scaleX: 0 }}
            animate={{ scaleX: visualRatio }}
            transition={{ type: "spring", stiffness: 240, damping: 28, mass: 0.9 }}
            style={{
              transformOrigin: "left center",
              background: over
                ? "linear-gradient(90deg, rgb(var(--danger-rgb) / 0.52) 0%, var(--danger) 100%)"
                : "linear-gradient(90deg, rgb(var(--accent-rgb) / 0.48) 0%, var(--accent-primary) 100%)",
              boxShadow: over
                ? "inset 0 1px 0 rgba(255, 255, 255, 0.26), 0 0 14px rgb(var(--danger-rgb) / 0.34)"
                : "inset 0 1px 0 rgba(255, 255, 255, 0.28), 0 0 14px rgb(var(--accent-rgb) / 0.36)",
            }}
            className="h-full w-full rounded-full"
          />
        ) : (
          <div
            aria-hidden
            className="h-full w-9 rounded-full"
            style={{
              background:
                "linear-gradient(90deg, rgb(var(--accent-rgb) / 0.22) 0%, transparent 100%)",
            }}
          />
        )}
      </div>
      {hasTarget ? (
        <span
          className={[
            "num min-w-[40px] shrink-0 text-right font-extrabold tracking-tight",
            compact ? "text-[14px]" : "text-[15px]",
            over ? "text-danger" : "text-[var(--text-primary)]",
          ].join(" ")}
        >
          <NumberFlow value={pctInt} />%
        </span>
      ) : null}
    </div>
  );
}
