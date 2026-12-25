import { useMemo, useState } from "react";
import { motion } from "framer-motion";
import { BackButton } from "../components/BackButton";
import { usePreferencesStore, weightUnitLabel } from "../store/preferences";

const REP_PRESETS = [1, 3, 5, 8, 10, 12] as const;

const INTENSITY_ROWS = [
  { pct: 100, reps: "1 次", zone: "极限测试" },
  { pct: 95, reps: "2 次", zone: "最大力量" },
  { pct: 90, reps: "3–4 次", zone: "力量发展" },
  { pct: 85, reps: "5–6 次", zone: "力量 / 肌肥大" },
  { pct: 80, reps: "7–8 次", zone: "肌肥大主力" },
  { pct: 75, reps: "9–10 次", zone: "肌肥大" },
  { pct: 70, reps: "11–12 次", zone: "肌肥大 / 容量" },
  { pct: 65, reps: "14–15 次", zone: "肌耐力 / 技术" },
  { pct: 60, reps: "18–20 次", zone: "热身 / 耐力" },
] as const;

const CASCADE = {
  hidden: {},
  show: { transition: { staggerChildren: 0.035 } },
};

const ITEM = {
  hidden: { opacity: 0, y: 8 },
  show: { opacity: 1, y: 0, transition: { duration: 0.22, ease: "easeOut" as const } },
};

/** 常见配重片最小梯度取整：kg 取 2.5 倍数，斤取 5 倍数 */
function roundPlate(value: number, unit: "kg" | "jin"): string {
  const step = unit === "jin" ? 1 : 0.5;
  const rounded = Math.round(value / step) * step;
  return Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(1);
}

export function RmCalculatorPage() {
  const { weightUnit } = usePreferencesStore();
  const unitLabel = weightUnitLabel(weightUnit);

  const [weightStr, setWeightStr] = useState(weightUnit === "jin" ? "120" : "60");
  const [repsStr, setRepsStr] = useState("8");
  const reps = useMemo(() => {
    const n = Number(repsStr);
    if (!Number.isFinite(n) || n < 1) return 1;
    return Math.min(30, Math.round(n));
  }, [repsStr]);

  const oneRm = useMemo(() => {
    const w = Number(weightStr);
    if (!Number.isFinite(w) || w <= 0) return null;
    if (reps <= 1) return Math.round(w * 10) / 10;
    // Epley 公式：w * (1 + reps / 30)
    const val = w * (1 + reps / 30);
    return Math.round(val * 10) / 10;
  }, [weightStr, reps]);

  return (
    <div className="flex min-h-full flex-col px-4 pb-[max(28px,env(safe-area-inset-bottom))]">
      <header className="sticky top-0 z-20 -mx-4 flex items-center gap-2 bg-[var(--bg-canvas)] px-4 pb-2.5 pt-3">
        <BackButton variant="glass" to="/me" />
        <h1 className="font-display text-lg font-bold tracking-tight">1RM / 配重计算器</h1>
      </header>

      <motion.div initial="hidden" animate="show" variants={CASCADE}>
        {/* 输入卡 */}
        <motion.section variants={ITEM} className="smoked-glass mt-4 rounded-2xl p-4">
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="text-[11px] font-bold text-muted">完成重量（{unitLabel}）</label>
              <input
                type="number"
                inputMode="decimal"
                value={weightStr}
                onChange={(e) => setWeightStr(e.target.value)}
                placeholder="0"
                className="num font-num mt-1.5 w-full rounded-lg border border-line bg-bg/75 px-3 py-2.5 text-[16px] font-bold text-ink outline-none"
                style={{ fontSize: 16 }}
              />
            </div>
            <div>
              <label className="text-[11px] font-bold text-muted">连续完成次数</label>
              <input
                type="number"
                inputMode="numeric"
                min={1}
                max={30}
                value={repsStr}
                onChange={(e) => setRepsStr(e.target.value)}
                onBlur={() => {
                  const n = Number(repsStr);
                  const clamped = Number.isFinite(n) && n >= 1 ? Math.min(30, Math.round(n)) : 1;
                  setRepsStr(String(clamped));
                }}
                className="num font-num mt-1.5 w-full rounded-lg border border-line bg-bg/75 px-3 py-2.5 text-[16px] font-bold text-ink outline-none"
                style={{ fontSize: 16 }}
              />
            </div>
          </div>

          <div className="mt-3 flex flex-wrap gap-1.5">
            {REP_PRESETS.map((r) => {
              const on = reps === r;
              return (
                <button
                  key={r}
                  type="button"
                  onClick={() => setRepsStr(String(r))}
                  style={on ? { boxShadow: "0 0 10px var(--accent-glow)" } : undefined}
                  className={`pressable num font-num rounded-full px-2.5 py-1 text-[11.5px] font-bold ${
                    on ? "bg-tint text-accent-text" : "smoked-glass text-muted"
                  }`}
                >
                  {r} 次
                </button>
              );
            })}
          </div>
        </motion.section>

        <motion.section variants={ITEM} className="hero-glass mt-3.5 rounded-2xl p-4">
          <p className="text-[11px] font-bold text-muted">预估极限 1RM</p>
          <p className="num font-num mt-1 text-3xl font-bold leading-none text-accent-text">
            {oneRm != null ? oneRm : "—"}
            <small className="ml-1.5 text-sm font-medium text-muted">{unitLabel}</small>
          </p>
          <p className="mt-1.5 text-[11px] text-muted">
            按 Epley 公式估算，适合用来规划正式组配重区间。
          </p>
        </motion.section>

        {/* 强度百分比对照表 */}
        <motion.section variants={ITEM} className="smoked-glass mt-3.5 rounded-2xl p-3.5">
          <p className="text-[11px] font-bold text-muted">各强度配重参考</p>
          <div className="mt-2 divide-y divide-line/70">
            {INTENSITY_ROWS.map((row) => {
              const target = oneRm != null ? roundPlate((oneRm * row.pct) / 100, weightUnit) : "—";
              return (
                <div key={row.pct} className="flex items-center justify-between py-2.5 text-[13px]">
                  <div className="flex items-center gap-2.5">
                    <span className="num font-num w-11 font-bold text-ink">{row.pct}%</span>
                    <span className="text-[12px] text-muted">{row.zone}</span>
                  </div>
                  <div className="flex items-center gap-3">
                    <span className="num font-num text-[12px] text-muted">{row.reps}</span>
                    <span className="num font-num w-16 text-right font-bold text-ink">
                      {target} {unitLabel}
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        </motion.section>
      </motion.div>
    </div>
  );
}
