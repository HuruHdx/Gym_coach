import { useState } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router-dom";
import { formatDisplayWeight, usePreferencesStore, weightUnitLabel } from "../../store/preferences";
import type { KeyLift, Profile, WeekDayCell } from "../../types";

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
  const [kcalSheetOpen, setKcalSheetOpen] = useState(false);
  const { weightUnit } = usePreferencesStore();
  const unitLabel = weightUnitLabel(weightUnit);
  const nutrition = profile?.nutrition ?? null;
  const hasSessionKcal =
    sessionKcalMin != null && sessionKcalMax != null && sessionKcalMin > 0;

  return (
    <section aria-label="身体与训练数据">
      <div className="flex items-center justify-between">
        <p className="text-[12.5px] font-extrabold text-[color:var(--text-2)]">身体与数据</p>
        <Link to="/me/settings" className="text-[11.5px] font-bold text-accent-text">
          编辑 ›
        </Link>
      </div>

      <div className="mt-2.5 grid grid-cols-2 gap-2.5">
        {/* 1. 今日体重 + 面积趋势线 */}
        <Link
          to="/me/body"
          className="pressable flex min-h-[138px] flex-col justify-between rounded-[20px] border border-line bg-elevated p-3.5"
        >
          <div className="flex items-center justify-between gap-1">
            <span className="text-[11px] font-semibold text-muted">今日体重</span>
            {weightDelta != null && weightDelta !== 0 ? (
              <span
                className={`num rounded-full px-1.5 py-0.5 text-[10px] font-bold ${
                  weightDelta < 0
                    ? "bg-done-bg text-ok"
                    : "bg-tint text-accent-text"
                }`}
              >
                {weightDelta > 0 ? "↑" : "↓"}
                {formatDisplayWeight(Math.abs(weightDelta), weightUnit)}
              </span>
            ) : (
              <span className="text-[10px] font-semibold text-soft">
                {weightPoints.length >= 2 ? "持平" : "记录 ›"}
              </span>
            )}
          </div>

          <div className="mt-1">
            <p className="num text-[24px] font-extrabold leading-none tracking-tight text-ink">
              {latestWeight != null ? formatDisplayWeight(latestWeight, weightUnit) : "—"}
              <small className="ml-1 text-[11px] font-semibold text-muted">{unitLabel}</small>
            </p>
          </div>

          <div className="mt-2">
            <MiniAreaLine values={weightPoints} />
            <div className="mt-1 flex justify-between text-[10px] text-soft">
              <span>{weightPoints.length > 1 ? `近 ${weightPoints.length} 次` : "去设置记体重"}</span>
              {weightPoints.length > 1 && <span>最新</span>}
            </div>
          </div>
        </Link>

        {/* 2. 每日热量参考环 + 三大营养素 */}
        {nutrition ? (
          <button
            type="button"
            onClick={() => setKcalSheetOpen(true)}
            className="pressable flex min-h-[138px] flex-col justify-between rounded-[20px] border border-line bg-elevated p-3.5 text-left"
          >
            <div className="flex items-center justify-between gap-1">
              <span className="text-[11px] font-semibold text-muted">每日热量参考</span>
              <span className="rounded-full bg-tint px-1.5 py-0.5 text-[9.5px] font-bold text-accent-text">
                估算
              </span>
            </div>

            <div className="mt-1.5 flex items-center gap-2.5">
              <MacroRing
                carbs={nutrition.carbs_g}
                protein={nutrition.protein_g}
                fat={nutrition.fat_g}
                kcal={nutrition.target_kcal}
              />
              <div className="min-w-0 flex-1 space-y-1 text-[10.5px]">
                <MacroDotRow
                  color="var(--macro-carbs)"
                  label="碳水"
                  value={`${nutrition.carbs_g}g`}
                />
                <MacroDotRow
                  color="var(--macro-protein)"
                  label="蛋白"
                  value={`${nutrition.protein_g}g`}
                />
                <MacroDotRow
                  color="var(--macro-fat)"
                  label="脂肪"
                  value={`${nutrition.fat_g}g`}
                />
              </div>
            </div>

            <p className="mt-1 truncate text-[10px] text-soft">
              TDEE <span className="num">{nutrition.tdee}</span> · 点看口径 ›
            </p>
          </button>
        ) : (
          <Link
            to="/me/settings"
            className="pressable flex min-h-[138px] flex-col justify-between rounded-[20px] border border-dashed border-line-strong bg-elevated/70 p-3.5"
          >
            <span className="text-[11px] font-semibold text-muted">每日热量参考</span>
            <div>
              <p className="text-[13px] font-bold leading-snug text-ink">
                补全性别与生日
              </p>
              <p className="mt-1 text-[10.5px] leading-relaxed text-muted">
                解锁每日热量与碳蛋脂参考
              </p>
            </div>
            <span className="text-[11px] font-bold text-accent-text">去完善 ›</span>
          </Link>
        )}

        {/* 3. 本周节奏 / 本场估算消耗 */}
        <Link
          to="/training"
          className="pressable flex min-h-[126px] flex-col justify-between rounded-[20px] border border-line bg-elevated p-3.5"
        >
          <div className="flex items-center justify-between gap-1">
            <span className="text-[11px] font-semibold text-muted">
              {hasSessionKcal ? "本场消耗" : "本周训练"}
            </span>
            {hasSessionKcal ? (
              <span className="rounded-full bg-tint px-1.5 py-0.5 text-[9.5px] font-bold text-accent-text">
                估算
              </span>
            ) : (
              <span className="num text-[10.5px] font-bold text-accent-text">
                {trainedDays}/{targetDays}
              </span>
            )}
          </div>

          {hasSessionKcal ? (
            <div className="mt-1">
              <p className="num text-[20px] font-extrabold leading-tight tracking-tight text-ink">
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
                <p className="num text-[19px] font-extrabold leading-none text-ink">
                  {trainedDays}
                  <small className="ml-1 text-[11px] font-semibold text-muted">场</small>
                </p>
                <p className="mt-1 text-[10.5px] text-muted">目标 {targetDays} 练/周</p>
              </div>
            </div>
          )}

          <WeekDots days={weekDays} />
        </Link>

        {/* 4. 近期最佳 1RM / 主项 */}
        <Link
          to="/training/lifts"
          className="pressable flex min-h-[126px] flex-col justify-between rounded-[20px] border border-line bg-elevated p-3.5"
        >
          <div className="flex items-center justify-between gap-1">
            <span className="text-[11px] font-semibold text-muted">近期主项</span>
            {prLift?.is_pr ? (
              <span className="rounded-full bg-done-bg px-1.5 py-0.5 text-[9.5px] font-extrabold text-ok">
                PR
              </span>
            ) : prLift ? (
              <span className="text-[11px] font-bold text-accent-text">{prLift.trend}</span>
            ) : null}
          </div>

          {prLift ? (
            <>
              <div className="mt-1">
                <p className="truncate text-[12px] font-bold text-ink">{prLift.exercise_name}</p>
                <p className="num mt-0.5 text-[19px] font-extrabold leading-tight tracking-tight text-accent-text">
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

      {kcalSheetOpen && nutrition && (
        <NutritionDetailSheet nutrition={nutrition} onClose={() => setKcalSheetOpen(false)} />
      )}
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
  const cCal = carbs * 4;
  const pCal = protein * 4;
  const fCal = fat * 9;
  const total = Math.max(1, cCal + pCal + fCal);
  const R = 21;
  const C = 2 * Math.PI * R;
  const cLen = (C * cCal) / total;
  const pLen = (C * pCal) / total;
  const fLen = Math.max(0, C - cLen - pLen);

  return (
    <div className="relative h-[54px] w-[54px] shrink-0">
      <svg width="54" height="54" viewBox="0 0 54 54" className="-rotate-90">
        <circle cx="27" cy="27" r={R} stroke="var(--line)" strokeWidth="5.5" fill="none" />
        <circle
          cx="27"
          cy="27"
          r={R}
          stroke="var(--macro-carbs)"
          strokeWidth="5.5"
          fill="none"
          strokeDasharray={`${Math.max(0, cLen - 2)} ${C}`}
          strokeDashoffset={0}
          strokeLinecap="round"
        />
        <circle
          cx="27"
          cy="27"
          r={R}
          stroke="var(--macro-protein)"
          strokeWidth="5.5"
          fill="none"
          strokeDasharray={`${Math.max(0, pLen - 2)} ${C}`}
          strokeDashoffset={-cLen}
          strokeLinecap="round"
        />
        <circle
          cx="27"
          cy="27"
          r={R}
          stroke="var(--macro-fat)"
          strokeWidth="5.5"
          fill="none"
          strokeDasharray={`${Math.max(0, fLen - 2)} ${C}`}
          strokeDashoffset={-(cLen + pLen)}
          strokeLinecap="round"
        />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center leading-none">
        <span className="num text-[11.5px] font-extrabold text-ink">{kcal}</span>
        <span className="mt-0.5 text-[8.5px] text-soft">kcal</span>
      </div>
    </div>
  );
}

function WeekRing({ trained, target }: { trained: number; target: number }) {
  const pct = target > 0 ? Math.min(trained / target, 1) : 0;
  const R = 16;
  const C = 2 * Math.PI * R;
  const filled = C * pct;
  return (
    <div className="relative h-[40px] w-[40px] shrink-0">
      <svg width="40" height="40" viewBox="0 0 42 42" className="-rotate-90">
        <circle cx="21" cy="21" r={R} stroke="var(--line)" strokeWidth="4.5" fill="none" />
        <circle
          cx="21"
          cy="21"
          r={R}
          stroke="var(--accent)"
          strokeWidth="4.5"
          fill="none"
          strokeLinecap="round"
          strokeDasharray={`${filled} ${C - filled}`}
        />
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
              ? "bg-accent text-accent-ink"
              : d.is_today
                ? "border border-accent text-accent-text"
                : "bg-bg text-soft"
          }`}
        >
          {d.label}
        </span>
      ))}
    </div>
  );
}

function MiniAreaLine({ values }: { values: number[] }) {
  if (values.length < 2) {
    return (
      <div className="flex h-7 items-center">
        <div className="h-[2px] w-full rounded-full bg-line" />
      </div>
    );
  }
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const w = 120;
  const h = 28;
  const pts = values.map((v, i) => {
    const x = (i / (values.length - 1)) * w;
    const y = h - 4 - ((v - min) / span) * (h - 8);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  const area = `0,${h} ${pts.join(" ")} ${w},${h}`;
  const lastPt = pts[pts.length - 1].split(",");
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="h-7 w-full overflow-visible" aria-hidden>
      <defs>
        <linearGradient id="wt-grad" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="var(--accent)" stopOpacity="0.22" />
          <stop offset="100%" stopColor="var(--accent)" stopOpacity="0" />
        </linearGradient>
      </defs>
      <polygon points={area} fill="url(#wt-grad)" />
      <polyline
        fill="none"
        stroke="var(--accent)"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
        points={pts.join(" ")}
      />
      <circle cx={lastPt[0]} cy={lastPt[1]} r="3" fill="var(--accent)" />
    </svg>
  );
}

function NutritionDetailSheet({
  nutrition,
  onClose,
}: {
  nutrition: NonNullable<Profile["nutrition"]>;
  onClose: () => void;
}) {
  return createPortal(
    <div className="fixed inset-0 z-[80] flex flex-col justify-end">
      <button type="button" aria-label="关闭" className="absolute inset-0 bg-scrim" onClick={onClose} />
      <div className="relative z-[1] rounded-t-2xl border border-line bg-elevated px-5 pb-[max(1.25rem,env(safe-area-inset-bottom))] pt-4">
        <div className="mx-auto mb-3 h-1 w-10 rounded-full bg-line" />
        <div className="flex items-center justify-between">
          <div>
            <h2 className="font-display text-[17px] font-bold text-ink">每日热量与营养参考</h2>
            <p className="mt-0.5 text-[11px] text-muted">
              {nutrition.age} 岁 · {nutrition.activity_label}（×{nutrition.pal_factor}）
            </p>
          </div>
          <button type="button" onClick={onClose} className="text-xs font-bold text-accent-text">
            关闭
          </button>
        </div>

        <div className="mt-4 grid grid-cols-3 gap-2">
          <StatTile label="基础代谢 BMR" value={`${nutrition.bmr}`} unit="kcal" />
          <StatTile label="总消耗 TDEE" value={`${nutrition.tdee}`} unit="kcal" />
          <StatTile
            label="建议摄入"
            value={`${nutrition.target_kcal}`}
            unit="kcal"
            highlight
          />
        </div>

        <div className="mt-3 grid grid-cols-3 gap-2 rounded-xl border border-line bg-bg p-3 text-center">
          <div>
            <p className="text-[10.5px] text-muted">碳水化合物</p>
            <p className="num mt-0.5 text-[15px] font-extrabold text-[color:var(--macro-carbs)]">
              {nutrition.carbs_g}g
            </p>
          </div>
          <div>
            <p className="text-[10.5px] text-muted">蛋白质</p>
            <p className="num mt-0.5 text-[15px] font-extrabold text-[color:var(--macro-protein)]">
              {nutrition.protein_g}g
            </p>
          </div>
          <div>
            <p className="text-[10.5px] text-muted">脂肪</p>
            <p className="num mt-0.5 text-[15px] font-extrabold text-[color:var(--macro-fat)]">
              {nutrition.fat_g}g
            </p>
          </div>
        </div>

        <p className="mt-3 text-[11px] leading-relaxed text-muted">{nutrition.formula_note}。</p>
        <Link
          to="/me/settings"
          onClick={onClose}
          className="pressable mt-3 block w-full rounded-xl border border-line bg-bg py-2.5 text-center text-xs font-bold text-accent-text"
        >
          修改体重 / 活动档位 ›
        </Link>
      </div>
    </div>,
    document.body,
  );
}

function StatTile({
  label,
  value,
  unit,
  highlight,
}: {
  label: string;
  value: string;
  unit: string;
  highlight?: boolean;
}) {
  return (
    <div
      className={`rounded-xl border px-2.5 py-2.5 text-center ${
        highlight ? "border-accent bg-tint" : "border-line bg-bg"
      }`}
    >
      <p className="text-[10px] text-muted">{label}</p>
      <p
        className={`num mt-1 text-[16px] font-extrabold ${
          highlight ? "text-accent-text" : "text-ink"
        }`}
      >
        {value}
        <small className="ml-0.5 text-[10px] font-normal text-muted">{unit}</small>
      </p>
    </div>
  );
}
