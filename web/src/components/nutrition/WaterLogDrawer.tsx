import { useId, useState } from "react";
import { Drawer } from "vaul";
import { motion } from "framer-motion";
import NumberFlow from "@number-flow/react";
import { Check, Coffee, CupSoda, Droplets, GlassWater, Milk, Minus } from "lucide-react";
import { useVisualViewportBottom } from "../../lib/useVisualViewportBottom";

type Props = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  dateLabel: string;
  currentMl: number;
  targetMl: number;
  busy: boolean;
  targetBusy: boolean;
  onDelta: (deltaMl: number) => void;
  onSetTotal: (setMl: number) => void;
  onChangeTarget: (targetMl: number) => void;
};

const QUICK_CUPS = [
  { ml: 100, label: "小杯", sub: "茶杯/几口", icon: Coffee },
  { ml: 250, label: "水杯", sub: "标准一杯", icon: GlassWater },
  { ml: 500, label: "矿泉水", sub: "常规一瓶", icon: Milk },
  { ml: 750, label: "运动壶", sub: "训练大壶", icon: CupSoda },
] as const;

const TARGET_PRESETS = [1500, 2000, 2500, 3000] as const;

function polarToCartesian(cx: number, cy: number, r: number, angleDeg: number) {
  const rad = (angleDeg * Math.PI) / 180;
  return { x: cx + r * Math.cos(rad), y: cy + r * Math.sin(rad) };
}

function describeArc(cx: number, cy: number, r: number, startDeg: number, endDeg: number) {
  const start = polarToCartesian(cx, cy, r, startDeg);
  const end = polarToCartesian(cx, cy, r, endDeg);
  const largeArc = endDeg - startDeg > 180 ? 1 : 0;
  return `M ${start.x.toFixed(2)} ${start.y.toFixed(2)} A ${r} ${r} 0 ${largeArc} 1 ${end.x.toFixed(2)} ${end.y.toFixed(2)}`;
}

/**
 * 饮水记录抽屉：220° 液态玻璃半圆弧仪表盘 + 4 种常见杯型一键加 + 自定义增量/直设总量 + 每日饮水目标快切。
 */
export function WaterLogDrawer({
  open,
  onOpenChange,
  dateLabel,
  currentMl,
  targetMl,
  busy,
  targetBusy,
  onDelta,
  onSetTotal,
  onChangeTarget,
}: Props) {
  const gradId = useId();
  const kbOffset = useVisualViewportBottom(open);
  const [inputMode, setInputMode] = useState<"add" | "set">("add");
  const [customVal, setCustomVal] = useState("");

  const safeCurrent = Math.max(0, Math.round(currentMl || 0));
  const safeTarget = Math.max(500, Math.round(targetMl || 2000));
  const pct = Math.round((safeCurrent / safeTarget) * 100);
  const ratio = Math.min(1, Math.max(0, safeCurrent / safeTarget));
  const remain = Math.max(0, safeTarget - safeCurrent);
  const reached = safeCurrent >= safeTarget;

  // 220° 开放仪表盘弧（160° -> 380°）
  const arcPath = describeArc(110, 108, 82, 160, 380);
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((t) => {
    const deg = 160 + t * 220;
    return polarToCartesian(110, 108, 96, deg);
  });

  function submitCustom() {
    const n = Math.round(Number(customVal));
    if (!Number.isFinite(n)) return;
    if (inputMode === "add") {
      if (n <= 0 || n > 5000) return;
      onDelta(n);
    } else {
      if (n < 0 || n > 12000) return;
      onSetTotal(n);
    }
    setCustomVal("");
  }

  return (
    <Drawer.Root open={open} onOpenChange={onOpenChange} shouldScaleBackground repositionInputs={false}>
      <Drawer.Portal>
        <Drawer.Overlay className="fixed inset-0 z-40 bg-[var(--mask)] backdrop-blur-md" />
        <Drawer.Content
          style={
            kbOffset > 0
              ? { bottom: kbOffset, maxHeight: `calc(100dvh - ${kbOffset + 24}px)` }
              : undefined
          }
          className="smoked-glass-float fixed inset-x-0 bottom-0 z-50 mx-auto flex max-h-[90dvh] max-w-md flex-col overflow-y-auto rounded-t-[28px] outline-none"
        >
          <Drawer.Handle className="mx-auto mt-3 h-1 w-10 shrink-0 rounded-full bg-[var(--handle-bg)]" />
          <div className="px-5 pb-[max(1.25rem,env(safe-area-inset-bottom))] pt-2.5" data-vaul-no-drag>
            <div className="flex items-center justify-between gap-2">
              <div>
                <Drawer.Title className="text-[16px] font-extrabold text-[var(--text-primary)]">
                  {dateLabel}饮水
                </Drawer.Title>
                <Drawer.Description className="mt-0.5 text-[11.5px] text-muted">
                  点常用杯型快捷记水，或自定义毫升数
                </Drawer.Description>
              </div>
              <span className="inline-flex items-center gap-1 rounded-full bg-[rgb(var(--done-rgb)/0.14)] px-2.5 py-1 text-[11px] font-extrabold text-[var(--done-text)]">
                <Droplets size={12} />
                {pct}%
              </span>
            </div>

            {/* 220° 液态玻璃饮水仪表盘 */}
            <div className="relative mx-auto mt-3 flex h-[156px] w-[220px] items-center justify-center">
              <svg viewBox="0 0 220 156" className="h-full w-full overflow-visible" aria-hidden>
                <defs>
                  <linearGradient id={gradId} x1="0%" y1="100%" x2="100%" y2="0%">
                    <stop offset="0%" stopColor="var(--done)" stopOpacity="0.48" />
                    <stop offset="100%" stopColor="var(--done)" stopOpacity="1" />
                  </linearGradient>
                </defs>

                {/* 外圈 5 刻度点 */}
                {ticks.map((pt, i) => (
                  <circle
                    key={i}
                    cx={pt.x}
                    cy={pt.y}
                    r={i === 0 || i === 4 ? 2.2 : 1.7}
                    fill={ratio >= i * 0.25 && ratio > 0 ? "var(--done)" : "var(--line-strong)"}
                    opacity={ratio >= i * 0.25 && ratio > 0 ? 0.9 : 0.45}
                  />
                ))}

                {/* 仪表底轨 */}
                <path
                  d={arcPath}
                  fill="none"
                  stroke="var(--line)"
                  strokeWidth="12"
                  strokeLinecap="round"
                />

                {/* 柔和发光 + 水润进度弧 */}
                {ratio > 0 ? (
                  <>
                    <motion.path
                      d={arcPath}
                      fill="none"
                      stroke="var(--done)"
                      strokeOpacity="0.18"
                      strokeWidth="20"
                      strokeLinecap="round"
                      initial={false}
                      animate={{ pathLength: Math.max(0.03, ratio) }}
                      transition={{ duration: 0.55, ease: "easeOut" }}
                    />
                    <motion.path
                      d={arcPath}
                      fill="none"
                      stroke={`url(#${gradId})`}
                      strokeWidth="12"
                      strokeLinecap="round"
                      initial={false}
                      animate={{ pathLength: Math.max(0.03, ratio) }}
                      transition={{ duration: 0.55, ease: "easeOut" }}
                    />
                  </>
                ) : null}
              </svg>

              {/* 仪表盘中心读数 */}
              <div className="pointer-events-none absolute inset-x-0 bottom-3 flex flex-col items-center text-center">
                <p className="num font-display text-[32px] font-extrabold leading-none tracking-tight text-ink">
                  <NumberFlow value={safeCurrent} />
                  <span className="ml-1 text-[12px] font-bold text-muted">ml</span>
                </p>
                <p className="mt-1.5 text-[11.5px] font-semibold text-muted">
                  {reached ? (
                    <span className="inline-flex items-center gap-1 font-bold text-[var(--done-text)]">
                      <Check size={12} strokeWidth={2.5} />
                      已达每日目标 {safeTarget} ml
                    </span>
                  ) : (
                    <>
                      目标 {safeTarget} ml · 还差{" "}
                      <strong className="num text-ink">{remain}</strong> ml
                    </>
                  )}
                </p>
              </div>
            </div>

            {/* 4 种常见杯型一键加 */}
            <div className="mt-2 grid grid-cols-4 gap-2">
              {QUICK_CUPS.map((cup) => {
                const Icon = cup.icon;
                return (
                  <button
                    key={cup.ml}
                    type="button"
                    disabled={busy}
                    onClick={() => onDelta(cup.ml)}
                    className="pressable smoked-glass flex flex-col items-center rounded-2xl px-1.5 py-2.5 text-center disabled:opacity-45"
                  >
                    <span className="grid h-8 w-8 place-items-center rounded-full bg-[rgb(var(--done-rgb)/0.14)] text-[var(--done-text)]">
                      <Icon size={16} strokeWidth={1.9} />
                    </span>
                    <span className="num mt-1.5 text-[13px] font-extrabold text-ink">+{cup.ml}</span>
                    <span className="mt-0.5 text-[10px] font-semibold text-muted">{cup.label}</span>
                  </button>
                );
              })}
            </div>

            {/* 快捷撤销 + 自定义输入（加一笔 / 设总量） */}
            <div className="mt-3 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-2.5">
              <div className="flex items-center justify-between gap-2">
                <div className="inline-flex rounded-full bg-[var(--surface-control)] p-0.5">
                  {(
                    [
                      ["add", "加一笔"],
                      ["set", "直接设总量"],
                    ] as const
                  ).map(([mode, label]) => (
                    <button
                      key={mode}
                      type="button"
                      onClick={() => setInputMode(mode)}
                      className={`rounded-full px-2.5 py-1 text-[11px] font-bold transition-colors ${
                        inputMode === mode
                          ? "bg-[var(--bg-card)] text-ink shadow-sm"
                          : "text-muted"
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </div>

                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    disabled={busy || safeCurrent <= 0}
                    onClick={() => onDelta(-100)}
                    className="pressable inline-flex items-center gap-0.5 rounded-full border border-[var(--border-subtle)] bg-[var(--surface-control)] px-2 py-1 text-[10.5px] font-bold text-muted disabled:opacity-35"
                  >
                    <Minus size={10} />
                    100
                  </button>
                  <button
                    type="button"
                    disabled={busy || safeCurrent <= 0}
                    onClick={() => onDelta(-250)}
                    className="pressable inline-flex items-center gap-0.5 rounded-full border border-[var(--border-subtle)] bg-[var(--surface-control)] px-2 py-1 text-[10.5px] font-bold text-muted disabled:opacity-35"
                  >
                    <Minus size={10} />
                    250
                  </button>
                </div>
              </div>

              <div className="mt-2 flex items-center gap-2">
                <input
                  type="number"
                  inputMode="numeric"
                  min={0}
                  max={inputMode === "add" ? 5000 : 12000}
                  value={customVal}
                  onChange={(e) => setCustomVal(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      submitCustom();
                    }
                  }}
                  placeholder={
                    inputMode === "add" ? "自定义毫升，如 330" : `输入今日总量，如 ${safeCurrent}`
                  }
                  className="h-9 min-w-0 flex-1 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-3 text-[13px] font-semibold text-ink outline-none focus:border-[var(--done)]"
                />
                <button
                  type="button"
                  disabled={busy || !customVal.trim()}
                  onClick={submitCustom}
                  className="cta-primary pressable h-9 shrink-0 rounded-xl px-4 text-[12.5px] font-extrabold text-[var(--accent-ink)] disabled:opacity-45"
                >
                  {inputMode === "add" ? "记入" : "设为"}
                </button>
              </div>
            </div>

            {/* 每日饮水目标快切 */}
            <div className="mt-3 flex items-center justify-between gap-2">
              <span className="text-[11.5px] font-bold text-muted">每日目标</span>
              <div className="flex items-center gap-1.5">
                {TARGET_PRESETS.map((t) => {
                  const active = safeTarget === t;
                  return (
                    <button
                      key={t}
                      type="button"
                      disabled={targetBusy}
                      onClick={() => onChangeTarget(t)}
                      className={`pressable num rounded-full px-2.5 py-1 text-[11px] font-bold ${
                        active
                          ? "bg-[rgb(var(--done-rgb)/0.18)] text-[var(--done-text)]"
                          : "border border-[var(--border-subtle)] bg-[var(--surface-control)] text-muted"
                      }`}
                    >
                      {t}
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
        </Drawer.Content>
      </Drawer.Portal>
    </Drawer.Root>
  );
}
