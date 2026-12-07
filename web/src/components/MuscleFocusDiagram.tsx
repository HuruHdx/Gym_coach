import { useMemo } from "react";
import { Flame } from "lucide-react";
import {
  BodyAnatomySvg,
  normalizeBodyMuscle,
  preferredFaceForMuscle,
  slugsForFocus,
  type BodyMuscle,
} from "./BodyAnatomySvg";
import type { AnatomySlug } from "./bodyAnatomyData";

type Props = {
  primary: string | null | undefined;
  secondary: string[];
  subRegion?: string | null;
};

export function MuscleFocusDiagram({ primary, secondary, subRegion }: Props) {
  const mainRaw = (primary || "").trim() || null;
  const main = normalizeBodyMuscle(mainRaw);
  const extrasRaw = secondary.filter((m) => m && m !== mainRaw);

  const levels = useMemo(() => {
    const out: Partial<Record<BodyMuscle, number>> = {};
    if (main) out[main] = 1;
    for (const raw of extrasRaw) {
      const m = normalizeBodyMuscle(raw);
      if (m && m !== main) out[m] = Math.max(out[m] ?? 0, 0.42);
    }
    return out;
  }, [main, extrasRaw]);

  const slugLevels = useMemo(() => {
    const out: Partial<Record<AnatomySlug, number>> = {};
    for (const raw of extrasRaw) {
      for (const slug of slugsForFocus(raw, raw)) {
        out[slug] = Math.max(out[slug] ?? 0, 0.42);
      }
    }
    for (const slug of slugsForFocus(mainRaw, subRegion)) {
      out[slug] = 1;
    }
    return out;
  }, [mainRaw, subRegion, extrasRaw]);

  const preferBack = preferredFaceForMuscle(main) === "back";

  return (
    <section className="rounded-2xl border border-line bg-elevated p-4">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="grid h-6 w-6 place-items-center rounded-md bg-tint text-accent-text">
            <Flame size={14} strokeWidth={2.2} />
          </span>
          <h2 className="text-[14px] font-extrabold text-ink">训练肌群图</h2>
        </div>
        {(mainRaw || extrasRaw.length > 0) && (
          <div className="flex items-center gap-3 text-[11px] font-bold text-muted">
            <span className="inline-flex items-center gap-1">
              <span className="h-2 w-2 rounded-full bg-[var(--accent)]" />
              主练
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-2 w-2 rounded-full bg-[var(--macro-carbs,#d97e14)]" />
              协同
            </span>
          </div>
        )}
      </div>

      {!mainRaw && extrasRaw.length === 0 ? (
        <p className="mt-3 text-[12.5px] text-muted">暂无肌群标注。</p>
      ) : (
        <>
          <div className="mt-3 grid grid-cols-2 gap-2.5 rounded-xl bg-bg px-3 py-3">
            <div
              className={`flex flex-col items-center rounded-lg py-1 ${
                !preferBack ? "ring-1 ring-[color-mix(in_srgb,var(--accent)_28%,transparent)] bg-elevated/55" : ""
              }`}
            >
              <BodyAnatomySvg
                mode="focus"
                face="front"
                levels={levels}
                slugLevels={slugLevels}
                active={main}
                compact
              />
              <p className="mt-1 text-[10.5px] font-bold text-muted">正面</p>
            </div>
            <div
              className={`flex flex-col items-center rounded-lg py-1 ${
                preferBack ? "ring-1 ring-[color-mix(in_srgb,var(--accent)_28%,transparent)] bg-elevated/55" : ""
              }`}
            >
              <BodyAnatomySvg
                mode="focus"
                face="back"
                levels={levels}
                slugLevels={slugLevels}
                active={main}
                compact
              />
              <p className="mt-1 text-[10.5px] font-bold text-muted">背面</p>
            </div>
          </div>

          <div className="mt-3 flex flex-wrap items-center gap-1.5">
            {mainRaw ? (
              <span className="rounded-md bg-tint px-2.5 py-1 text-[11px] font-bold text-accent-text">
                主练 · {subRegion ? `${mainRaw} (${subRegion})` : mainRaw}
              </span>
            ) : null}
            {extrasRaw.slice(0, 5).map((m) => (
              <span
                key={m}
                className="rounded-md border border-[color-mix(in_srgb,var(--macro-carbs,#d97e14)_35%,transparent)] bg-[color-mix(in_srgb,var(--macro-carbs,#d97e14)_10%,transparent)] px-2 py-1 text-[11px] font-bold text-[var(--macro-carbs,#d97e14)]"
              >
                协同 · {m}
              </span>
            ))}
          </div>
        </>
      )}
    </section>
  );
}
