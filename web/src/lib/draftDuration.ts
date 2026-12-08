import type { CardItem } from "../types";

export type DraftDurationSummary = {
  exerciseCount: number;
  workingSets: number;
  minMinutes: number;
  maxMinutes: number;
  label: string;
};

const COMPOUND_MUSCLES = new Set(["胸", "背", "腿", "臀"]);

function maxRepsNumber(reps: string): number | null {
  const matches = reps.match(/\d+/g);
  if (!matches || matches.length === 0) return null;
  const nums = matches.map((m) => Number(m)).filter((n) => Number.isFinite(n));
  return nums.length ? Math.max(...nums) : null;
}

function estimateItemMinutes(item: CardItem): number {
  const meta = item.meta || {};
  const sets = Math.max(1, Number(meta.sets ?? 3) || 3);
  const warmupSets = Math.max(0, Number(meta.warmup_sets ?? 0) || 0);
  const reps = String(meta.reps ?? "10").trim();
  const modality = String(meta.modality ?? "").trim();
  const muscle = String(meta.muscle ?? "").trim();

  const minMatch = reps.match(/(\d+)\s*分钟/);
  if (minMatch) {
    const mins = Math.max(1, Number(minMatch[1]) || 10);
    return mins * (sets > 1 && sets <= 4 ? sets : 1);
  }

  const secMatch = reps.match(/(\d+)\s*秒/);
  if (secMatch) {
    const sec = Math.max(10, Number(secMatch[1]) || 30);
    return sets * (sec / 60 + 0.75) + 1.0;
  }

  if (modality === "灵活性") {
    return sets * 1.2 + 0.5;
  }
  if (modality === "HIIT") {
    return sets * 1.5 + 1.0;
  }
  if (muscle === "核心" || muscle === "腹") {
    return sets * 1.5 + 1.0;
  }

  const maxRep = maxRepsNumber(reps);
  if (maxRep != null && maxRep <= 6) {
    return sets * 4.0 + warmupSets * 2.0 + 2.0;
  }

  if (sets >= 4 || COMPOUND_MUSCLES.has(muscle)) {
    return sets * 2.8 + warmupSets * 1.5 + 1.5;
  }

  return sets * 2.1 + warmupSets * 1.0 + 1.2;
}

export function estimateDraftSummary(items: CardItem[]): DraftDurationSummary | null {
  const selected = items.filter((it) => it.selected);
  if (selected.length === 0) return null;

  let workingSets = 0;
  let totalMinutes = 0;
  for (const item of selected) {
    const reps = String(item.meta?.reps ?? "");
    const sets = Math.max(1, Number(item.meta?.sets ?? 3) || 3);
    if (!/分钟/.test(reps)) {
      workingSets += sets;
    }
    totalMinutes += estimateItemMinutes(item);
  }

  let minMinutes: number;
  let maxMinutes: number;
  if (totalMinutes <= 12) {
    minMinutes = Math.max(5, Math.round(totalMinutes * 0.9));
    maxMinutes = Math.max(minMinutes + 3, Math.round(totalMinutes * 1.15));
  } else {
    minMinutes = Math.max(10, Math.round((totalMinutes * 0.9) / 5) * 5);
    maxMinutes = Math.max(minMinutes + 5, Math.round((totalMinutes * 1.1) / 5) * 5);
  }

  const setsPart = workingSets > 0 ? ` · ${workingSets} 组` : "";
  const label = `${selected.length} 个动作${setsPart} · 预计 ${minMinutes}–${maxMinutes} 分钟`;

  return {
    exerciseCount: selected.length,
    workingSets,
    minMinutes,
    maxMinutes,
    label,
  };
}
