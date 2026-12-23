import { useMemo, useState } from "react";
import { motion } from "framer-motion";
import type { MusclePulse } from "../../types";
import {
  BODY_MUSCLES,
  BodyAnatomySvg,
  type BodyFace,
  type BodyMuscle,
} from "../BodyAnatomySvg";

const PILL_SPRING = { type: "spring" as const, stiffness: 420, damping: 32 };

type Props = {
  pulse: MusclePulse[] | undefined | null;
};

/** 瘦身版部位热力卡：正面/背面切在标题行，右侧直接看频次条 + 距上次天数 */
export function MuscleHeatmapCard({ pulse }: Props) {
  const [face, setFace] = useState<BodyFace>("front");
  const [active, setActive] = useState<string | null>(null);

  const byMuscle = useMemo(() => {
    const map = new Map<string, MusclePulse>();
    for (const row of pulse || []) {
      if (row.muscle) map.set(row.muscle, row);
    }
    return map;
  }, [pulse]);

  const maxCount = useMemo(
    () => Math.max(0, ...BODY_MUSCLES.map((m) => byMuscle.get(m)?.count_30d ?? 0)),
    [byMuscle],
  );

  const levels = useMemo(() => {
    const out: Partial<Record<BodyMuscle, number>> = {};
    for (const m of BODY_MUSCLES) {
      const c = byMuscle.get(m)?.count_30d ?? 0;
      out[m] = maxCount > 0 ? c / maxCount : 0;
    }
    return out;
  }, [byMuscle, maxCount]);

  const rows = useMemo(() => {
    return BODY_MUSCLES.map((m) => {
      const r = byMuscle.get(m);
      const count = r?.count_30d ?? 0;
      return {
        muscle: m,
        count,
        daysSince: r?.days_since ?? null,
        pct: maxCount > 0 && count > 0 ? Math.max(10, Math.round((count / maxCount) * 100)) : 0,
      };
    }).sort((a, b) => b.count - a.count);
  }, [byMuscle, maxCount]);

  const hasHistory = maxCount > 0;

  return (
    <section className="smoked-glass mt-3.5 rounded-2xl p-3.5">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-baseline gap-1.5">
          <p className="text-[11px] font-bold text-muted">近期部位分布</p>
          <span className="text-[10px] text-muted/75">近 30 天</span>
        </div>
        {hasHistory && (
          <div className="relative flex rounded-lg bg-bg/70 p-0.5">
            {(
              [
                ["front", "正面"],
                ["back", "背面"],
              ] as const
            ).map(([id, label]) => (
              <button
                key={id}
                type="button"
                onClick={() => setFace(id)}
                className={`pressable relative rounded-md px-2.5 py-0.5 text-[10.5px] font-bold ${
                  face === id ? "text-ink" : "text-muted"
                }`}
              >
                {face === id ? (
                  <motion.span
                    layoutId="heatmap-face-pill"
                    className="smoked-glass absolute inset-0 rounded-md"
                    transition={PILL_SPRING}
                  />
                ) : null}
                <span className="relative z-10">{label}</span>
              </button>
            ))}
          </div>
        )}
      </div>

      {!hasHistory ? (
        <p className="mt-2.5 text-[12.5px] text-muted">
          练过几场后，这里会显示各部位的频次与休息天数。
        </p>
      ) : (
        <div className="mt-3 flex items-center gap-3.5">
          <div className="shrink-0">
            <BodyAnatomySvg
              mode="heatmap"
              face={face}
              levels={levels}
              active={active}
              onSelect={(m) => setActive((prev) => (prev === m ? null : m))}
            />
          </div>

          <div className="min-w-0 flex-1 space-y-1.5">
            {rows.map((r) => {
              const on = active === r.muscle;
              const restText =
                r.daysSince == null
                  ? "未练"
                  : r.daysSince === 0
                    ? "今天"
                    : `${r.daysSince}天前`;
              return (
                <button
                  key={r.muscle}
                  type="button"
                  onClick={() => setActive((prev) => (prev === r.muscle ? null : r.muscle))}
                  className={`pressable flex w-full items-center gap-2 rounded-lg px-1.5 py-1 text-left transition-colors ${
                    on ? "bg-tint" : ""
                  }`}
                >
                  <span
                    className={`w-6 shrink-0 text-[11.5px] font-bold ${
                      on ? "text-accent-text" : "text-ink"
                    }`}
                  >
                    {r.muscle}
                  </span>
                  <div className="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-bg/70">
                    {r.count > 0 && (
                      <div
                        className="h-full rounded-full bg-gradient-to-r from-[var(--accent)] to-[var(--accent-text)] transition-all"
                        style={{ width: `${r.pct}%` }}
                      />
                    )}
                  </div>
                  <span
                    className={`num w-7 shrink-0 text-right text-[11px] font-bold ${
                      r.count > 0 ? "text-ink" : "text-muted/50"
                    }`}
                  >
                    {r.count}次
                  </span>
                  <span className="num w-10 shrink-0 text-right text-[10px] text-muted">
                    {restText}
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
}
