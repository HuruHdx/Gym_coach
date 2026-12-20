import {
  formatDisplayWeight,
  weightUnitLabel,
  type WeightUnit,
} from "../../store/preferences";
import type {
  ExerciseHistorySession,
  ExerciseStat,
  SetLog,
  TrainingSession,
} from "../../types";

export type HistSet = {
  weight: number | null;
  reps: number | null;
  feeling?: string | null;
  isWarmup?: boolean;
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

export function formatDaysAgo(isoDate: string | null | undefined): string | null {
  if (!isoDate) return null;
  const parts = isoDate.slice(0, 10).split("-").map(Number);
  if (parts.length !== 3 || parts.some(Number.isNaN)) return null;
  const target = new Date(parts[0], parts[1] - 1, parts[2]);
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const days = Math.round((today.getTime() - target.getTime()) / 86_400_000);
  if (days <= 0) return "今天";
  if (days === 1) return "昨天";
  return `${days}天前`;
}

export function fromApiExerciseHistory(rows: ExerciseHistorySession[]): HistPoint[] {
  return rows.map((row) => ({
    sessionId: row.session_id,
    date: row.session_date,
    split: row.split_label ?? null,
    weight: row.weight ?? null,
    reps: row.reps ?? null,
    setsDone: row.sets_done,
    volume: row.volume ?? null,
    sets: (row.sets || []).map((s) => ({
      weight: s.weight ?? null,
      reps: s.reps ?? null,
      feeling: s.feeling ?? null,
      isWarmup: Boolean(s.is_warmup),
    })),
  }));
}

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
      date: s.session_date,
      split: s.split_label ?? null,
      weight,
      reps: bestSet.actual_reps ?? parseReps(bestSet.target_reps),
      setsDone: sets.length,
      volume: hasVolume ? Math.round(volume) : null,
      sets: sets.map((x) => ({
        weight: x.actual_weight ?? x.target_weight ?? null,
        reps: x.actual_reps ?? parseReps(x.target_reps),
        feeling: x.feeling ?? null,
        isWarmup: Boolean(x.is_warmup),
      })),
    });
  }
  return rows;
}

export type VerdictTone = "pr" | "up" | "plateau" | "down" | "flat";

export type ExerciseVerdict = {
  tone: VerdictTone;
  badge: string;
  title: string;
  sub: string | null;
  plateauStreak?: number;
};

export function buildVerdict(
  history: HistPoint[],
  stat: ExerciseStat | null,
  unit: WeightUnit = "kg",
): ExerciseVerdict | null {
  if (history.length === 0) return null;
  const uLabel = weightUnitLabel(unit);
  const fmt = (w: number) => `${formatDisplayWeight(w, unit)} ${uLabel}`;
  const latest = history[0];
  const prev = history[1];

  const weighted = history.filter((h) => h.weight != null && h.weight > 0);
  if (weighted.length >= 2) {
    const curr = weighted[0].weight!;
    const before = weighted.slice(1).map((h) => h.weight!);
    const prevW = before[0];
    const priorMax = Math.max(...before);
    const delta = Math.round((curr - prevW) * 10) / 10;

    if (curr > priorMax) {
      return {
        tone: "pr",
        badge: "新 PR",
        title: `创下个人新高 ${fmt(curr)}`,
        sub: `比之前最高高出 +${formatDisplayWeight(curr - priorMax, unit)} ${uLabel}`,
      };
    }

    // 检查是否连续 ≥ 3 场同重量
    let streak = 1;
    for (let i = 1; i < weighted.length; i += 1) {
      if (Math.abs(weighted[i].weight! - curr) < 0.01) streak += 1;
      else break;
    }
    if (streak >= 3) {
      return {
        tone: "plateau",
        badge: "平台期",
        title: `连续 ${streak} 场停在 ${fmt(curr)}`,
        sub: "重量连续没涨，可以试试冲次数或微调组次突破",
        plateauStreak: streak,
      };
    }

    if (delta > 0.01) {
      return {
        tone: "up",
        badge: "上升中",
        title: `较上场 +${formatDisplayWeight(delta, unit)} ${uLabel}`,
        sub: `${fmt(prevW)} → ${fmt(curr)}${stat?.best_weight ? ` · 历史最高 ${fmt(stat.best_weight)}` : ""}`,
      };
    }
    if (delta < -0.01) {
      return {
        tone: "down",
        badge: "略有回落",
        title: `较上场 ${formatDisplayWeight(delta, unit)} ${uLabel}`,
        sub: `${fmt(prevW)} → ${fmt(curr)} · 注意恢复与动作顺序`,
      };
    }
    return {
      tone: "flat",
      badge: "巩固中",
      title: `维持 ${fmt(curr)}`,
      sub:
        latest.reps != null && prev?.reps != null && latest.reps > prev.reps
          ? `同重量多做了 ${latest.reps - prev.reps} 次，正在攒加重空间`
          : "重量持平，先把动作质量做扎实",
    };
  }

  // 徒手动作按次数判断
  if (latest.weight == null && prev && prev.weight == null && latest.reps != null && prev.reps != null) {
    const diff = latest.reps - prev.reps;
    if (diff > 0) {
      return {
        tone: "up",
        badge: "上升中",
        title: `单组最高较上场 +${diff} 次`,
        sub: `${prev.reps} 次 → ${latest.reps} 次`,
      };
    }
    if (diff < 0) {
      return {
        tone: "down",
        badge: "略有回落",
        title: `单组最高较上场 ${diff} 次`,
        sub: `${prev.reps} 次 → ${latest.reps} 次`,
      };
    }
    return {
      tone: "flat",
      badge: "稳定",
      title: `维持在 ${latest.reps} 次`,
      sub: "可尝试增加 1–2 次或放慢离心控制",
    };
  }

  return {
    tone: "flat",
    badge: "起步中",
    title:
      latest.weight != null
        ? `首场记录 ${fmt(latest.weight)}${latest.reps != null ? ` × ${latest.reps}` : ""}`
        : `首场记录${latest.reps != null ? ` ${latest.reps} 次` : ""}`,
    sub: "再练 1–2 场，这里会自动帮你对比涨跌与平台期",
  };
}

export type ExerciseCoachingBlock = {
  target: string;
  reason: string;
  rmTable: { rm: number; weight: number }[];
  prompts: { label: string; prompt: string }[];
};

export function buildExerciseCoaching(
  history: HistPoint[],
  name: string,
  stat: ExerciseStat | null,
  verdict: ExerciseVerdict | null,
  unit: WeightUnit = "kg",
): ExerciseCoachingBlock {
  const uLabel = weightUnitLabel(unit);
  const fmt = (w: number) => `${formatDisplayWeight(w, unit)} ${uLabel}`;
  const latest = history[0];

  // 常用 RM 速查（基于当前有效 1RM）
  let est1Rm: number | null = stat?.estimate_1rm ?? stat?.best_estimate_1rm ?? null;
  if (est1Rm == null && latest?.weight != null && latest.weight > 0) {
    const r = latest.reps && latest.reps > 1 ? latest.reps : 1;
    est1Rm = r === 1 ? latest.weight : latest.weight * (1 + r / 30);
  }
  const rmTable =
    est1Rm != null && est1Rm > 0
      ? [5, 8, 10, 12].map((rm) => {
          const rawKg = est1Rm! / (1 + rm / 30);
          const snappedKg = Math.max(1, Math.round(rawKg * 2) / 2);
          return { rm, weight: snappedKg };
        })
      : [];

  // 下次参考建议
  let target = "先再练 1 场建立基线";
  let reason = "把每组实际重量与次数勾齐，下次系统就能直接给出渐进目标。";

  if (latest) {
    const feeling = latest.sets.find((s) => !s.isWarmup && s.feeling)?.feeling ?? null;
    const hard = feeling === "力竭" || feeling === "勉强";
    const easy = feeling === "轻松";

    if (latest.weight != null && latest.weight > 0) {
      const reps = latest.reps ?? 8;
      if (verdict?.tone === "plateau") {
        const nextW = Math.round((latest.weight + 2.5) * 10) / 10;
        target = `试探 ${fmt(nextW)} × ${Math.max(5, reps - 2)} 或冲 ${fmt(latest.weight)} × ${reps + 2}`;
        reason = `已在 ${fmt(latest.weight)} 停了 ${verdict.plateauStreak} 场，下场选「小幅加片降次数」或「原重量冲高次数」打破适应。`;
      } else if (hard) {
        target = `维持 ${fmt(latest.weight)} × ${reps}`;
        reason = `上次体感偏累（${feeling}），先稳住当前负荷并把组间休息拉足。`;
      } else if (easy && reps >= 8) {
        const nextW = Math.round((latest.weight + 2.5) * 10) / 10;
        target = `尝试 ${fmt(nextW)} × ${Math.max(6, reps - 1)}`;
        reason = `上次 ${reps} 次完成且体感轻松，具备小幅加重空间；若动作变形则退回 ${fmt(latest.weight)}。`;
      } else {
        target = `${fmt(latest.weight)} × ${reps + 1}（多做 1 次）`;
        reason = "先在原重量把有效次数往上推 1–2 次，攒够余量再加片更稳。";
      }
    } else if (latest.reps != null) {
      target = hard ? `维持 ${latest.reps} 次 × ${latest.setsDone} 组` : `尝试 ${latest.reps + 1}–${latest.reps + 2} 次`;
      reason = hard ? "上次已接近力竭，先巩固标准行程。" : "自重动作优先通过增加每组次数或放慢离心来进阶。";
    }
  }

  // 根据数据状态动态出 AI 教练提问胶囊
  const prompts: { label: string; prompt: string }[] = [];
  if (verdict?.tone === "plateau" && latest?.weight != null) {
    prompts.push({
      label: `卡 ${fmt(latest.weight)} 怎么破`,
      prompt: `我的「${name}」连续 ${verdict.plateauStreak} 场停在 ${fmt(latest.weight)} 了，结合我最近的组数和体感，怎么调整突破平台期？`,
    });
  } else if (verdict?.tone === "down") {
    prompts.push({
      label: "为何掉重了？",
      prompt: `我最近一次练「${name}」重量比之前略有回落，帮我看看最近记录是不是疲劳或排课顺序影响，下场怎么安排？`,
    });
  } else {
    prompts.push({
      label: "下次怎么配重",
      prompt: `结合我最近「${name}」的历史重量和次数，帮我看看下一次训练怎么配重和安排组次更合适？`,
    });
  }

  prompts.push({
    label: "发力感与易错",
    prompt: `「${name}」这个动作最容易借力或代偿的地方在哪？怎么更好找目标肌群发力感？`,
  });

  prompts.push({
    label: "替代动作",
    prompt: `如果健身房器械被占或者关节有点紧，「${name}」有哪些好的替代动作？`,
  });

  return { target, reason, rmTable, prompts };
}

/** 兼容动作详情页旧调用：返回 { target, reason }。 */
export function buildAdvice(history: HistPoint[]) {
  const verdict = buildVerdict(history, null);
  const block = buildExerciseCoaching(history, "", null, verdict);
  return { target: block.target, reason: block.reason };
}
