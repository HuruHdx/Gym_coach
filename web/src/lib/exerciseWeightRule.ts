export const WEIGHT_REQUIRED_GEARS = new Set([
  "杠铃",
  "哑铃",
  "壶铃",
  "史密斯",
  "固定器械",
  "绳索",
]);

export const BODYWEIGHT_OR_LIGHT_GEARS = new Set([
  "自重",
  "弹力带与小器械",
  "有氧器械",
]);

export const NO_WEIGHT_MODALITIES = new Set(["有氧", "HIIT", "灵活性"]);

export function isTimedTarget(targetReps?: string | null): boolean {
  return Boolean(targetReps && /(秒|分钟|分|sec|\bs\b)/i.test(targetReps));
}

export function getExerciseWeightMode(opts: {
  gear?: string | null;
  modality?: string | null;
  targetReps?: string | null;
  isWarmup?: boolean;
}) {
  const timed = isTimedTarget(opts.targetReps);
  const noWeightModality = Boolean(opts.modality && NO_WEIGHT_MODALITIES.has(opts.modality));
  const isBodyweight = Boolean(opts.gear && BODYWEIGHT_OR_LIGHT_GEARS.has(opts.gear));
  const isLoadedGear = Boolean(opts.gear && WEIGHT_REQUIRED_GEARS.has(opts.gear));
  const weightRequired = Boolean(!opts.isWarmup && !timed && !noWeightModality && isLoadedGear);
  return {
    timed,
    isBodyweight,
    weightRequired,
  };
}
