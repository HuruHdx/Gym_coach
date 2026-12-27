import { useId } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { motion } from "framer-motion";
import NumberFlow from "@number-flow/react";
import { api } from "../../lib/api";
import { isBodyMetricsMigrated, loadBodyMetrics } from "../../lib/bodyMetricsStore";
import { formatDisplayWeight, usePreferencesStore, weightUnitLabel } from "../../store/preferences";
import { useNutritionSheetStore } from "../../store/nutritionSheet";
import type { KeyLift, Profile, WeekDayCell } from "../../types";

const MACRO_CARBS = "var(--macro-carbs-ring)";
const MACRO_FAT = "var(--text-3)";
const BADGE =
  "rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-1.5 py-0.5 text-[9.5px] font-bold text-[var(--accent-neutral)]";
const CARD =
  "pressable smoked-glass flex min-h-[138px] flex-col justify-between rounded-[20px] p-3.5";

type Props = {
  profile?: Profile | null;
  weightPoints: number[];
  latestWeight: number | null;
  weightDelta: number | null;
  trainedDays: number;
  targetDays: number;
  weekDays?: WeekDayCell[];
  prLift?: KeyLift | null;
  sessionKcalMin?: number | null;
  sessionKcalMax?: number | null;
};

export function TodayBentoGrid({
  profile,
  weightPoints,
  latestWeight,
  weightDelta,
  trainedDays,
  targetDays,
  weekDays,
  prLift,
  sessionKcalMin,
  sessionKcalMax,
}: Props) {
  const openNutrition = useNutritionSheetStore((s) => s.openSheet);
  const { weightUnit } = usePreferencesStore();
  const unitLabel = weightUnitLabel(weightUnit);
  const { data: me } = useQuery({
    queryKey: ["me"],
    queryFn: () => api<{ id: number }>("/api/auth/me"),
  });
  const targetWeightKg =
    profile?.target_weight_kg ??
    (me?.id != null && !isBodyMetricsMigrated(me.id)
      ? loadBodyMetrics(me.id).targetWeightKg
      : null);
  const nutrition = profile?.nutrition ?? null;
  const hasSessionKcal =
    sessionKcalMin != null && sessionKcalMax != null && sessionKcalMin > 0;
  const displayWeight =
    latestWeight == null
      ? null
      : Number(formatDisplayWeight(latestWeight, weightUnit));
  const weightGauge = buildWeightGaugeState({
    latestWeightKg: latestWeight,
    startWeightKg: weightPoints.length >= 2 ? weightPoints[0] : null,
    targetWeightKg,
    goal: profile?.goal ?? null,
    heightCm: profile?.height_cm ?? null,
    weightUnit,
    unitLabel,
  });
  const hasValidDelta =
    weightDelta != null && Number.isFinite(weightDelta) && Math.abs(weightDelta) >= 0.05;

  return (
    <section aria-label="身体与训练数据">
      <div className="flex items-center justify-between">
        <p className="text-[12.5px] font-extrabold text-[color:var(--text-2)]">身体与数据</p>
        <Link to="/me/settings" className="text-[11.5px] font-bold text-accent-text">
          编辑 ›
        </Link>
      </div>

      <div className="mt-2.5 grid grid-cols-2 gap-2.5">
        <Link to="/me/body" className={CARD}>
          <div className="flex items-center justify-between gap-1">
            <span className="text-[11px] font-semibold text-muted">今日体重</span>
            {hasValidDelta ? (
              <span className={`num ${BADGE}`}>
                {weightDelta! > 0 ? "↑" : "↓"}
                {formatDisplayWeight(Math.abs(weightDelta!), weightUnit)}
              </span>
            ) : (
              <span className="text-[10px] font-semibold text-soft">
                {weightPoints.length >= 2 ? "持平" : "记录 ›"}
              </span>
            )}
          </div>

          <WeightGauge
            ratio={weightGauge.ratio}
            hasValue={displayWeight != null && Number.isFinite(displayWeight)}
            displayWeight={displayWeight}
            unitLabel={unitLabel}
          />

          <div className="mt-0.5 flex items-center justify-between gap-1 text-[10px] text-soft">
            <span className="truncate">{weightGauge.leftLabel}</span>
            <span
              className={`num shrink-0 font-semibold ${
                weightGauge.accentRight ? "text-accent-text" : "text-soft"
              }`}
            >
              {weightGauge.rightLabel}
            </span>
          </div>
        </Link>

        {nutrition ? (
          <button type="button" onClick={() => openNutrition()} className={`${CARD} text-left`}>
            <div className="flex items-center justify-between gap-1">
              <span className="text-[11px] font-semibold text-muted">每日热量参考</span>
              <span className={BADGE}>估算</span>
            </div>

            <div className="mt-1.5 flex items-center gap-2.5">
              <MacroRing
                carbs={nutrition.carbs_g}
                protein={nutrition.protein_g}
                fat={nutrition.fat_g}
                kcal={nutrition.target_kcal}
              />
              <div className="min-w-0 flex-1 space-y-1 text-[10.5px]">
                <MacroDotRow color={MACRO_CARBS} label="碳水" value={`${nutrition.carbs_g}g`} />
                <MacroDotRow
                  color="var(--accent-primary)"
                  label="蛋白"
                  value={`${nutrition.protein_g}g`}
                />
                <MacroDotRow color={MACRO_FAT} label="脂肪" value={`${nutrition.fat_g}g`} />
              </div>
            </div>

            <p className="mt-1 truncate text-[10px] text-soft">
              TDEE <span className="num">{nutrition.tdee}</span> · 点看口径 ›
            </p>
          </button>
        ) : (
          <Link
            to="/me/settings"
            className="pressable smoked-glass smoked-glass-dashed flex min-h-[138px] flex-col justify-between rounded-[20px] border-dashed p-3.5"
          >
            <span className="text-[11px] font-semibold text-muted">每日热量参考</span>
            <div>
              <p className="text-[13px] font-bold leading-snug text-ink">补全性别与生日</p>
              <p className="mt-1 text-[10.5px] leading-relaxed text-muted">
                解锁每日热量与碳蛋脂参考
              </p>
            </div>
            <span className="text-[11px] font-bold text-accent-text">去完善 ›</span>
          </Link>
        )}

        <Link to="/training" className={`${CARD} min-h-[126px]`}>
          <div className="flex items-center justify-between gap-1">
            <span className="text-[11px] font-semibold text-muted">
              {hasSessionKcal ? "本场消耗" : "本周训练"}
            </span>
            {hasSessionKcal ? (
              <span className={BADGE}>估算</span>
            ) : (
              <span className="num text-[10.5px] font-bold text-[var(--text-secondary)]">
                {trainedDays}/{targetDays}
              </span>
            )}
          </div>

          {hasSessionKcal ? (
            <div className="mt-1">
              <p className="num text-[20px] font-extrabold leading-tight tracking-tight text-[var(--text-primary)]">
                {sessionKcalMin}–{sessionKcalMax}
                <small className="ml-1 text-[11px] font-semibold text-muted">kcal</small>
              </p>
              <p className="mt-0.5 text-[10.5px] text-muted">
                本周已练 <span className="num font-bold text-ink">{trainedDays}/{targetDays}</span> 天
              </p>
            </div>
          ) : (
            <div className="mt-1 flex items-center gap-2.5">
              <WeekRing trained={trainedDays} target={targetDays} />
              <div className="min-w-0">
                <p className="num text-[19px] font-extrabold leading-none text-[var(--text-primary)]">
                  <NumberFlow value={trainedDays} />
                  <small className="ml-1 text-[11px] font-semibold text-muted">场</small>
                </p>
                <p className="mt-1 text-[10.5px] text-muted">目标 {targetDays} 练/周</p>
              </div>
            </div>
          )}

          <WeekDots days={weekDays} />
        </Link>

        <Link to="/training/lifts" className={`${CARD} min-h-[126px]`}>
          <div className="flex items-center justify-between gap-1">
            <span className="text-[11px] font-semibold text-muted">近期主项</span>
            {prLift?.is_pr ? (
              <span className={BADGE}>PR</span>
            ) : prLift ? (
              <span className="text-[11px] font-bold text-[var(--text-secondary)]">{prLift.trend}</span>
            ) : null}
          </div>

          {prLift ? (
            <>
              <div className="mt-1">
                <p className="truncate text-[12px] font-bold text-ink">{prLift.exercise_name}</p>
                <p className="num mt-0.5 text-[19px] font-extrabold leading-tight tracking-tight text-[var(--text-primary)]">
                  {prLift.load}
                </p>
              </div>
              <p className="mt-1 truncate text-[10.5px] text-muted">{prLift.delta_label}</p>
            </>
          ) : (
            <>
              <p className="mt-1 text-[13px] font-bold text-ink">暂无记录</p>
              <p className="mt-1 text-[10.5px] text-muted">完成训练后自动追踪 1RM</p>
            </>
          )}
        </Link>
      </div>
    </section>
  );
}

function MacroDotRow({
  color,
  label,
  value,
}: {
  color: string;
  label: string;
  value: string;
}) {
  return (
    <div className="flex items-center justify-between gap-1">
      <span className="flex items-center gap-1 text-muted">
        <span
          className="h-1.5 w-1.5 shrink-0 rounded-full"
          style={{ backgroundColor: color }}
          aria-hidden
        />
        {label}
      </span>
      <span className="num font-bold text-ink">{value}</span>
    </div>
  );
}

function MacroRing({
  carbs,
  protein,
  fat,
  kcal,
}: {
  carbs: number;
  protein: number;
  fat: number;
  kcal: number;
}) {
  const safeC = Number.isFinite(carbs) ? Math.max(0, carbs) : 0;
  const safeP = Number.isFinite(protein) ? Math.max(0, protein) : 0;
  const safeF = Number.isFinite(fat) ? Math.max(0, fat) : 0;
  const safeKcal = Number.isFinite(kcal) ? Math.max(0, Math.round(kcal)) : 0;
  const cCal = safeC * 4;
  const pCal = safeP * 4;
  const fCal = safeF * 9;
  const sumCal = cCal + pCal + fCal;
  const total = Math.max(1, sumCal);
  const R = 21;
  const C = 2 * Math.PI * R;
  const cLen = sumCal > 0 ? (C * cCal) / total : 0;
  const pLen = sumCal > 0 ? (C * pCal) / total : 0;
  const fLen = sumCal > 0 ? Math.max(0, C - cLen - pLen) : 0;

  return (
    <div className="relative h-[54px] w-[54px] shrink-0">
      <svg width="54" height="54" viewBox="0 0 54 54" className="-rotate-90">
        <circle cx="27" cy="27" r={R} stroke="var(--line)" strokeWidth="5.5" fill="none" />
        <motion.g
          initial={{ rotate: -18, opacity: 0.35 }}
          animate={{ rotate: 0, opacity: 1 }}
          transition={{ duration: 0.55, ease: "easeOut" }}
          style={{ transformOrigin: "27px 27px" }}
        >
          {cLen > 2 && (
            <motion.circle
              cx="27"
              cy="27"
              r={R}
              stroke={MACRO_CARBS}
              strokeWidth="5.5"
              fill="none"
              strokeDasharray={`${Math.max(0, cLen - 2)} ${C}`}
              strokeLinecap="round"
              initial={{ strokeDashoffset: C }}
              animate={{ strokeDashoffset: 0 }}
              transition={{ duration: 0.7, ease: "easeOut" }}
            />
          )}
          {pLen > 2 && (
            <motion.circle
              cx="27"
              cy="27"
              r={R}
              stroke="var(--accent-primary)"
              strokeWidth="5.5"
              fill="none"
              strokeDasharray={`${Math.max(0, pLen - 2)} ${C}`}
              strokeLinecap="round"
              initial={{ strokeDashoffset: C }}
              animate={{ strokeDashoffset: -cLen }}
              transition={{ duration: 0.7, delay: 0.08, ease: "easeOut" }}
            />
          )}
          {fLen > 2 && (
            <motion.circle
              cx="27"
              cy="27"
              r={R}
              stroke={MACRO_FAT}
              strokeWidth="5.5"
              fill="none"
              strokeDasharray={`${Math.max(0, fLen - 2)} ${C}`}
              strokeLinecap="round"
              initial={{ strokeDashoffset: C }}
              animate={{ strokeDashoffset: -(cLen + pLen) }}
              transition={{ duration: 0.7, delay: 0.16, ease: "easeOut" }}
            />
          )}
        </motion.g>
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center leading-none">
        <span className="num text-[11.5px] font-extrabold text-[var(--text-primary)]">
          <NumberFlow value={safeKcal} />
        </span>
        <span className="mt-0.5 text-[8.5px] text-soft">kcal</span>
      </div>
    </div>
  );
}

function WeekRing({ trained, target }: { trained: number; target: number }) {
  const safeTrained = Number.isFinite(trained) ? Math.max(0, trained) : 0;
  const safeTarget = Number.isFinite(target) ? Math.max(0, target) : 0;
  const pct = safeTarget > 0 ? Math.min(safeTrained / safeTarget, 1) : 0;
  const R = 16;
  return (
    <div className="relative h-[40px] w-[40px] shrink-0">
      <svg width="40" height="40" viewBox="0 0 42 42" className="-rotate-90">
        <circle cx="21" cy="21" r={R} stroke="var(--line)" strokeWidth="4.5" fill="none" />
        {pct > 0 && (
          <motion.circle
            cx="21"
            cy="21"
            r={R}
            stroke="var(--accent-primary)"
            strokeWidth="4.5"
            fill="none"
            strokeLinecap="round"
            initial={{ pathLength: 0 }}
            animate={{ pathLength: pct }}
            transition={{ duration: 0.7, ease: "easeOut" }}
          />
        )}
      </svg>
      <div className="absolute inset-0 grid place-items-center num text-[10px] font-extrabold text-ink">
        {Math.round(pct * 100)}%
      </div>
    </div>
  );
}

function WeekDots({ days }: { days?: WeekDayCell[] }) {
  const labels = days && days.length === 7 ? days : ["一", "二", "三", "四", "五", "六", "日"].map((l) => ({ label: l, trained: false, is_today: false }));
  return (
    <div className="mt-1 flex items-center justify-between gap-1">
      {labels.map((d, idx) => (
        <span
          key={idx}
          className={`grid h-[18px] w-[18px] place-items-center rounded-full text-[9px] font-bold ${
            d.trained
              ? "bg-[var(--accent-primary)] text-[var(--accent-ink)]"
              : d.is_today
                ? "border border-[var(--accent-primary)] text-accent-text"
                : "bg-[var(--bg-elevated)] text-soft"
          }`}
        >
          {d.label}
        </span>
      ))}
    </div>
  );
}

type WeightGaugeState = {
  ratio: number;
  leftLabel: string;
  rightLabel: string;
  accentRight?: boolean;
};

function clamp01(v: number): number {
  return Math.max(0, Math.min(1, v));
}

function buildWeightGaugeState({
  latestWeightKg,
  startWeightKg,
  targetWeightKg,
  goal,
  heightCm,
  weightUnit,
  unitLabel,
}: {
  latestWeightKg: number | null;
  startWeightKg: number | null;
  targetWeightKg: number | null;
  goal: string | null;
  heightCm: number | null;
  weightUnit: "kg" | "jin";
  unitLabel: string;
}): WeightGaugeState {
  if (latestWeightKg == null || !Number.isFinite(latestWeightKg) || latestWeightKg <= 0) {
    return { ratio: 0, leftLabel: "暂无记录", rightLabel: "去记录 ›" };
  }

  // 优先展示「目标体重进度」（有向判定：越过目标线视为已达标，反向远离归 0 进度不画虚弧）
  if (targetWeightKg != null && Number.isFinite(targetWeightKg) && targetWeightKg > 0) {
    const diffKg = Math.abs(latestWeightKg - targetWeightKg);
    const targetDisplay = `${formatDisplayWeight(targetWeightKg, weightUnit)}${unitLabel}`;
    const hasStart = startWeightKg != null && Number.isFinite(startWeightKg) && startWeightKg > 0;
    const startDelta = hasStart ? startWeightKg - targetWeightKg : 0;
    const crossedByStart =
      hasStart &&
      Math.abs(startDelta) >= 0.25 &&
      startDelta * (latestWeightKg - targetWeightKg) <= 0;
    const crossedByGoal =
      !hasStart &&
      ((goal === "减脂" && latestWeightKg <= targetWeightKg) ||
        (goal === "增肌" && latestWeightKg >= targetWeightKg));

    if (diffKg < 0.25 || crossedByStart || crossedByGoal) {
      return {
        ratio: 1,
        leftLabel: `目标 ${targetDisplay}`,
        rightLabel: "已达标",
        accentRight: true,
      };
    }

    let progress: number;
    if (hasStart && Math.abs(startDelta) >= 0.25) {
      const startSpan = Math.abs(startDelta);
      // 相对起点反向远离目标时进度为 0，不再用默认跨度算出虚假进度弧
      progress = diffKg >= startSpan ? 0 : clamp01(1 - diffKg / startSpan);
    } else {
      const baseSpan = Math.max(10, diffKg * 1.5);
      progress = clamp01(1 - diffKg / baseSpan);
    }
    return {
      ratio: 0.14 + progress * 0.82,
      leftLabel: `目标 ${targetDisplay}`,
      rightLabel: `差 ${formatDisplayWeight(diffKg, weightUnit)}${unitLabel}`,
    };
  }

  // 其次展示「BMI 区间刻度」
  if (heightCm != null && heightCm > 100) {
    const hM = heightCm / 100;
    const bmi = latestWeightKg / (hM * hM);
    const ratio = clamp01((bmi - 15.5) / (32.5 - 15.5));
    const status =
      bmi < 18.5 ? "偏轻" : bmi < 24 ? "标准" : bmi < 28 ? "偏高" : "较高";
    return {
      ratio: 0.08 + ratio * 0.86,
      leftLabel: `BMI ${bmi.toFixed(1)}`,
      rightLabel: status,
      accentRight: bmi >= 18.5 && bmi < 24,
    };
  }

  return { ratio: 0.5, leftLabel: "已记录", rightLabel: "设目标 ›" };
}

function polarPoint(cx: number, cy: number, r: number, deg: number) {
  const rad = (deg * Math.PI) / 180;
  return {
    x: cx + r * Math.cos(rad),
    y: cy + r * Math.sin(rad),
  };
}

function describeArc(cx: number, cy: number, r: number, startDeg: number, endDeg: number) {
  const start = polarPoint(cx, cy, r, startDeg);
  const end = polarPoint(cx, cy, r, endDeg);
  const largeArc = endDeg - startDeg > 180 ? 1 : 0;
  return `M ${start.x.toFixed(2)} ${start.y.toFixed(2)} A ${r} ${r} 0 ${largeArc} 1 ${end.x.toFixed(2)} ${end.y.toFixed(2)}`;
}

function WeightGauge({
  ratio,
  hasValue,
  displayWeight,
  unitLabel,
}: {
  ratio: number;
  hasValue: boolean;
  displayWeight: number | null;
  unitLabel: string;
}) {
  const gradId = useId();
  const cx = 72;
  const cy = 65;
  const r = 52;
  const startDeg = 172;
  const endDeg = 368;
  const sweep = endDeg - startDeg;
  const clamped = clamp01(ratio);
  const trackPath = describeArc(cx, cy, r, startDeg, endDeg);
  const knobDeg = startDeg + sweep * clamped;
  const knob = polarPoint(cx, cy, r, knobDeg);
  const ticks = Array.from({ length: 13 }, (_, i) => {
    const deg = startDeg + (sweep * i) / 12;
    const major = i === 0 || i === 6 || i === 12;
    const p1 = polarPoint(cx, cy, major ? 40.5 : 42, deg);
    const p2 = polarPoint(cx, cy, 44.5, deg);
    return { p1, p2, major };
  });

  return (
    <div className="relative mx-auto mt-0.5 h-[72px] w-full max-w-[144px]">
      <svg
        viewBox="0 0 144 80"
        className="h-full w-full overflow-visible"
        aria-hidden
      >
        <defs>
          <linearGradient id={gradId} x1="0%" y1="100%" x2="100%" y2="0%">
            <stop offset="0%" stopColor="var(--accent-primary)" stopOpacity="0.42" />
            <stop offset="100%" stopColor="var(--accent-primary)" stopOpacity="1" />
          </linearGradient>
        </defs>

        {/* 内圈精刻度 */}
        {ticks.map((t, idx) => (
          <line
            key={idx}
            x1={t.p1.x.toFixed(2)}
            y1={t.p1.y.toFixed(2)}
            x2={t.p2.x.toFixed(2)}
            y2={t.p2.y.toFixed(2)}
            stroke="var(--line-strong)"
            strokeWidth={t.major ? "1.4" : "1"}
            strokeLinecap="round"
            opacity={t.major ? 0.72 : 0.4}
          />
        ))}

        {/* 底轨 */}
        <path
          d={trackPath}
          fill="none"
          stroke="var(--line)"
          strokeWidth="6.5"
          strokeLinecap="round"
        />

        {/* 柔和外发光 + 主进弧 */}
        {hasValue && clamped > 0 && (
          <>
            <motion.path
              d={trackPath}
              fill="none"
              stroke="var(--accent-primary)"
              strokeOpacity="0.18"
              strokeWidth="12"
              strokeLinecap="round"
              initial={{ pathLength: 0 }}
              animate={{ pathLength: clamped }}
              transition={{ duration: 0.75, ease: "easeOut" }}
            />
            <motion.path
              d={trackPath}
              fill="none"
              stroke={`url(#${gradId})`}
              strokeWidth="6.5"
              strokeLinecap="round"
              initial={{ pathLength: 0 }}
              animate={{ pathLength: clamped }}
              transition={{ duration: 0.75, ease: "easeOut" }}
            />
            <motion.g
              initial={{ opacity: 0, scale: 0.5 }}
              animate={{ opacity: 1, scale: 1 }}
              transition={{ duration: 0.35, delay: 0.42, ease: "easeOut" }}
              style={{ transformOrigin: `${knob.x.toFixed(2)}px ${knob.y.toFixed(2)}px` }}
            >
              <circle
                cx={knob.x.toFixed(2)}
                cy={knob.y.toFixed(2)}
                r="6.2"
                fill="var(--accent-primary)"
                fillOpacity="0.22"
              />
              <circle
                cx={knob.x.toFixed(2)}
                cy={knob.y.toFixed(2)}
                r="3.5"
                fill="var(--accent-primary)"
                stroke="var(--bg-card)"
                strokeWidth="1.6"
              />
            </motion.g>
          </>
        )}
      </svg>

      {/* 居中数值 */}
      <div className="pointer-events-none absolute inset-x-0 bottom-[6px] flex items-baseline justify-center">
        <p className="num text-[18.5px] font-extrabold leading-none tracking-tight text-[var(--text-primary)]">
          {hasValue && displayWeight != null ? <NumberFlow value={displayWeight} /> : "—"}
          <small className="ml-0.5 text-[10px] font-semibold text-muted">{unitLabel}</small>
        </p>
      </div>
    </div>
  );
}
