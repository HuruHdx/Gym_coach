import type { ExerciseStat, SetLog, TrainingSession } from "../../types";

export type HistSet = {
  weight: number | null;
  reps: number | null;
  feeling?: string | null;
};

export type HistPoint = {
  sessionId: number;
  date: string;
  split: string | null;
  weight: number | null;
  reps: number | null;
  setsDone: number;
  sets: HistSet[];
  /** 已完成且有重量、次数的正式组容量；徒手为 null */
  volume: number | null;
};

export function fmtWeight(w: number | null | undefined) {
  if (w == null) return "自重";
  return `${w} kg`;
}

function parseReps(raw: string | null | undefined): number | null {
  if (raw == null || raw === "") return null;
  const m = String(raw).match(/(\d+)/);
  return m ? Number(m[1]) : null;
}

function bestWeight(sets: SetLog[]) {
  let best: number | null = null;
  for (const set of sets) {
    const w = set.actual_weight ?? set.target_weight;
    if (w == null) continue;
    if (best == null || w > best) best = w;
  }
  return best;
}

export function exerciseHistory(sessions: TrainingSession[], name: string): HistPoint[] {
  if (!name) return [];
  const rows: HistPoint[] = [];
  for (const s of sessions) {
    if (s.status !== "done" && s.status !== "active") continue;
    const sets = s.sets.filter((x) => x.exercise_name === name && x.completed);
    if (!sets.length) continue;
    const weight = bestWeight(sets);
    const bestSet =
      weight == null ? sets[0] : sets.find((x) => x.actual_weight === weight) || sets[0];
    let volume = 0;
    let hasVolume = false;
    for (const set of sets) {
      if (set.is_warmup) continue;
      const w = set.actual_weight;
      const r = set.actual_reps;
      if (w != null && w > 0 && r != null && r > 0) {
        volume += w * r;
        hasVolume = true;
      }
    }
    rows.push({
      sessionId: s.id,
      date: s.session_date.slice(5),
      split: s.split_label ?? null,
      weight,
      reps: bestSet.actual_reps ?? parseReps(bestSet.target_reps),
      setsDone: sets.length,
      volume: hasVolume ? Math.round(volume) : null,
      sets: sets.map((x) => ({
        weight: x.actual_weight ?? x.target_weight ?? null,
        reps: x.actual_reps ?? parseReps(x.target_reps),
        feeling: x.feeling ?? null,
      })),
    });
  }
  return rows;
}

export function buildVerdict(history: HistPoint[], stat: ExerciseStat | null) {
  if (history.length === 0) return null;
  const latest = history[0];
  const prev = history[1];
  const best = stat?.best_weight;
  if (prev?.weight != null && latest.weight != null) {
    const delta = Math.round((latest.weight - prev.weight) * 10) / 10;
    if (delta > 0) {
      return {
        title: "稳步加重，状态在上升",
        sub: `${prev.weight} → ${latest.weight} kg · 较上场 +${delta} kg${
          best != null ? ` · 个人最好 ${best} kg` : ""
        }`,
      };
    }
    if (delta < 0) {
      return {
        title: "本场略有回落，先稳住再加",
        sub: `${prev.weight} → ${latest.weight} kg · 较上场 ${delta} kg`,
      };
    }
    return {
      title: "重量持平，巩固动作质量",
      sub: `维持 ${latest.weight} kg${best != null ? ` · 个人最好 ${best} kg` : ""}`,
    };
  }
  return {
    title: "已有记录，继续积累对比",
    sub:
      latest.weight != null
        ? `最近 ${latest.weight} kg${latest.reps != null ? ` × ${latest.reps}` : ""}`
        : null,
  };
}

export function buildAdvice(history: HistPoint[]) {
  if (history.length < 2) {
    return {
      target: "先再练 1–2 场",
      reason: "记录还不够，暂不硬凑加重建议；下次把组次勾齐，方便对比。",
    };
  }
  const latest = history[0];
  if (latest.weight == null || latest.reps == null) {
    return {
      target: "维持当前安排",
      reason: "最近一场没有完整重量/次数，先按原计划完成。",
    };
  }
  const feeling = latest.sets.map((s) => s.feeling).find(Boolean);
  const hard = feeling === "力竭" || feeling === "勉强";
  const easy = feeling === "轻松";
  const repsOk = latest.reps >= 8;

  if (!hard && easy && repsOk) {
    const next = Math.round((latest.weight + 2.5) * 10) / 10;
    return {
      target: `${next} kg × ${latest.reps} · 建议 ${latest.setsDone || 3} 组`,
      reason: `上次 ${latest.reps} 次完成且体感轻松，可尝试 +2.5kg；若动作变形或次数掉到 6 以下，退回 ${latest.weight} kg。`,
    };
  }
  return {
    target: `${latest.weight} kg × ${latest.reps} · 建议维持`,
    reason: hard
      ? "上次体感偏累，先维持重量把次数做稳。"
      : "次数或体感未到加重点，维持当前负荷即可。",
  };
}
