/**
 * 身体目标与围度前端存储层（按 userId 隔离）。
 * 当前后端仅提供体重记录接口，目标体重、体脂率及 8 组对称围度暂存本地；
 * 后续后端建表后只需替换此文件的读写函数即可，页面层无需改动。
 */

export type CircumferenceKey =
  | "neck"
  | "arm_left"
  | "arm_right"
  | "hip"
  | "calf_left"
  | "calf_right"
  | "shoulder"
  | "chest"
  | "waist"
  | "thigh_left"
  | "thigh_right";

export type CircumferenceGroupId =
  | "neck"
  | "arm"
  | "hip"
  | "calf"
  | "shoulder"
  | "chest"
  | "waist"
  | "thigh";

export type CircumferenceGroup = {
  id: CircumferenceGroupId;
  label: string;
  side: "left" | "right";
  keys: CircumferenceKey[];
  /** 人体图上的锚点坐标（viewBox 0 0 220 380） */
  anchor: { x: number; y: number };
  /** 标注标签在 SVG 垂直百分比位置 */
  topPct: number;
};

export const CIRCUMFERENCE_GROUPS: CircumferenceGroup[] = [
  {
    id: "neck",
    label: "脖围",
    side: "left",
    keys: ["neck"],
    anchor: { x: 104, y: 63 },
    topPct: 14,
  },
  {
    id: "arm",
    label: "臂围",
    side: "left",
    keys: ["arm_left", "arm_right"],
    anchor: { x: 64, y: 126 },
    topPct: 33,
  },
  {
    id: "hip",
    label: "臀围",
    side: "left",
    keys: ["hip"],
    anchor: { x: 78, y: 196 },
    topPct: 53,
  },
  {
    id: "calf",
    label: "小腿",
    side: "left",
    keys: ["calf_left", "calf_right"],
    anchor: { x: 85, y: 312 },
    topPct: 80,
  },
  {
    id: "shoulder",
    label: "肩宽",
    side: "right",
    keys: ["shoulder"],
    anchor: { x: 146, y: 82 },
    topPct: 18,
  },
  {
    id: "chest",
    label: "胸围",
    side: "right",
    keys: ["chest"],
    anchor: { x: 124, y: 112 },
    topPct: 30,
  },
  {
    id: "waist",
    label: "腰围",
    side: "right",
    keys: ["waist"],
    anchor: { x: 136, y: 158 },
    topPct: 45,
  },
  {
    id: "thigh",
    label: "腿围",
    side: "right",
    keys: ["thigh_left", "thigh_right"],
    anchor: { x: 135, y: 242 },
    topPct: 67,
  },
];

export const KEY_LABELS: Record<CircumferenceKey, string> = {
  neck: "脖围",
  arm_left: "左臂围",
  arm_right: "右臂围",
  hip: "臀围",
  calf_left: "左小腿",
  calf_right: "右小腿",
  shoulder: "肩宽",
  chest: "胸围",
  waist: "腰围",
  thigh_left: "左大腿",
  thigh_right: "右大腿",
};

export type BodyMeasureEntry = {
  id: string;
  measurementId?: number;
  recorded_at: string;
  key: CircumferenceKey | "body_fat";
  value: number;
};

export type UserBodyMetrics = {
  targetWeightKg: number | null;
  bodyFatPct: number | null;
  bodyFatEstimated: boolean;
  latest: Partial<Record<CircumferenceKey, number>>;
  entries: BodyMeasureEntry[];
  migrated_v1?: boolean;
};

export type BodyMeasurementApiItem = {
  id: number;
  measured_at: string;
  body_fat_pct: number | null;
  body_fat_source: string | null;
  measurements: Partial<Record<CircumferenceKey, number>>;
  created_at: string;
};

export type BodyMetricsApiResponse = {
  target_weight_kg: number | null;
  latest_body_fat_pct: number | null;
  latest_body_fat_source: string | null;
  latest_measurements: Partial<Record<CircumferenceKey, number>>;
  items: BodyMeasurementApiItem[];
};

export function apiToUserBodyMetrics(res: BodyMetricsApiResponse): UserBodyMetrics {
  const entries: BodyMeasureEntry[] = [];
  for (const item of res.items || []) {
    if (item.body_fat_pct != null) {
      entries.push({
        id: `${item.id}-body_fat`,
        measurementId: item.id,
        recorded_at: item.measured_at,
        key: "body_fat",
        value: item.body_fat_pct,
      });
    }
    const m = item.measurements || {};
    for (const [k, v] of Object.entries(m)) {
      if (typeof v === "number" && Number.isFinite(v)) {
        entries.push({
          id: `${item.id}-${k}`,
          measurementId: item.id,
          recorded_at: item.measured_at,
          key: k as CircumferenceKey,
          value: v,
        });
      }
    }
  }
  return {
    targetWeightKg: res.target_weight_kg ?? null,
    bodyFatPct: res.latest_body_fat_pct ?? null,
    bodyFatEstimated: res.latest_body_fat_source === "navy",
    latest: res.latest_measurements || {},
    entries,
    migrated_v1: true,
  };
}

export function isBodyMetricsMigrated(userId: number | string | undefined): boolean {
  try {
    const raw = localStorage.getItem(storageKey(userId));
    if (!raw) return false;
    const parsed = JSON.parse(raw) as Partial<UserBodyMetrics>;
    return Boolean(parsed.migrated_v1);
  } catch {
    return false;
  }
}

export function markBodyMetricsMigrated(userId: number | string | undefined): void {
  const current = loadBodyMetrics(userId);
  saveBodyMetrics(userId, { ...current, migrated_v1: true });
}

const EMPTY_METRICS: UserBodyMetrics = {
  targetWeightKg: null,
  bodyFatPct: null,
  bodyFatEstimated: false,
  latest: {},
  entries: [],
};

function storageKey(userId: number | string | undefined): string {
  return `gym-body-metrics:${userId ?? "guest"}`;
}

export function loadBodyMetrics(userId: number | string | undefined): UserBodyMetrics {
  try {
    const raw = localStorage.getItem(storageKey(userId));
    if (!raw) return { ...EMPTY_METRICS, latest: {}, entries: [] };
    const parsed = JSON.parse(raw) as Partial<UserBodyMetrics>;
    return {
      targetWeightKg: typeof parsed.targetWeightKg === "number" ? parsed.targetWeightKg : null,
      bodyFatPct: typeof parsed.bodyFatPct === "number" ? parsed.bodyFatPct : null,
      bodyFatEstimated: Boolean(parsed.bodyFatEstimated),
      latest: parsed.latest && typeof parsed.latest === "object" ? parsed.latest : {},
      entries: Array.isArray(parsed.entries) ? parsed.entries : [],
      migrated_v1: Boolean(parsed.migrated_v1),
    };
  } catch {
    return { ...EMPTY_METRICS, latest: {}, entries: [] };
  }
}

export function saveBodyMetrics(
  userId: number | string | undefined,
  next: UserBodyMetrics,
): UserBodyMetrics {
  try {
    localStorage.setItem(storageKey(userId), JSON.stringify(next));
  } catch {
    /* ignore quota errors */
  }
  return next;
}

export function recordMeasurements(
  userId: number | string | undefined,
  values: Partial<Record<CircumferenceKey, number>>,
): UserBodyMetrics {
  const current = loadBodyMetrics(userId);
  const now = new Date().toISOString();
  const nextLatest = { ...current.latest };
  const added: BodyMeasureEntry[] = [];

  for (const [k, v] of Object.entries(values)) {
    const key = k as CircumferenceKey;
    if (typeof v === "number" && Number.isFinite(v) && v > 0) {
      const rounded = Math.round(v * 10) / 10;
      nextLatest[key] = rounded;
      added.push({
        id: `${Date.now()}-${key}-${Math.random().toString(36).slice(2, 6)}`,
        recorded_at: now,
        key,
        value: rounded,
      });
    }
  }

  return saveBodyMetrics(userId, {
    ...current,
    latest: nextLatest,
    entries: [...added, ...current.entries].slice(0, 300),
  });
}

export function updateTargetWeight(
  userId: number | string | undefined,
  targetWeightKg: number | null,
): UserBodyMetrics {
  const current = loadBodyMetrics(userId);
  return saveBodyMetrics(userId, {
    ...current,
    targetWeightKg:
      targetWeightKg != null && Number.isFinite(targetWeightKg) && targetWeightKg > 0
        ? Math.round(targetWeightKg * 10) / 10
        : null,
  });
}

export function updateBodyFat(
  userId: number | string | undefined,
  bodyFatPct: number | null,
  estimated = false,
): UserBodyMetrics {
  const current = loadBodyMetrics(userId);
  if (bodyFatPct == null) {
    return saveBodyMetrics(userId, {
      ...current,
      bodyFatPct: null,
      bodyFatEstimated: false,
      entries: current.entries.filter((e) => e.key !== "body_fat"),
    });
  }
  const valid = Number.isFinite(bodyFatPct) && bodyFatPct > 2 && bodyFatPct < 70;
  const rounded = valid ? Math.round(bodyFatPct * 10) / 10 : null;
  const added: BodyMeasureEntry[] =
    rounded != null
      ? [
          {
            id: `${Date.now()}-bf`,
            recorded_at: new Date().toISOString(),
            key: "body_fat",
            value: rounded,
          },
        ]
      : [];
  return saveBodyMetrics(userId, {
    ...current,
    bodyFatPct: rounded,
    bodyFatEstimated: valid ? estimated : false,
    entries: [...added, ...current.entries].slice(0, 300),
  });
}

export function deleteBodyEntry(
  userId: number | string | undefined,
  entryId: string,
): UserBodyMetrics {
  const current = loadBodyMetrics(userId);
  const remaining = current.entries.filter((e) => e.id !== entryId);
  const nextLatest: Partial<Record<CircumferenceKey, number>> = {};
  for (const entry of remaining) {
    if (entry.key !== "body_fat" && nextLatest[entry.key] == null) {
      nextLatest[entry.key] = entry.value;
    }
  }
  const latestFat = remaining.find((e) => e.key === "body_fat")?.value ?? null;
  return saveBodyMetrics(userId, {
    ...current,
    latest: nextLatest,
    bodyFatPct: latestFat,
    bodyFatEstimated: latestFat != null ? current.bodyFatEstimated : false,
    entries: remaining,
  });
}

/**
 * 美国海军体脂公式（公制 cm）：
 * 男性需身高、腰围、脖围；女性需身高、腰围、臀围、脖围。
 */
export function estimateNavyBodyFat(params: {
  gender?: string | null;
  heightCm?: number | null;
  neckCm?: number | null;
  waistCm?: number | null;
  hipCm?: number | null;
}): { ok: true; value: number } | { ok: false; missing: string } {
  const { gender, heightCm, neckCm, waistCm, hipCm } = params;
  if (gender !== "female" && gender !== "女" && gender !== "male" && gender !== "男") {
    return { ok: false, missing: "性别（在训练画像填写）" };
  }
  const isFemale = gender === "female" || gender === "女";
  if (!heightCm || heightCm <= 0) return { ok: false, missing: "身高（在训练画像填写）" };
  if (!neckCm || neckCm <= 0) return { ok: false, missing: "脖围" };
  if (!waistCm || waistCm <= 0) return { ok: false, missing: "腰围" };
  if (isFemale && (!hipCm || hipCm <= 0)) return { ok: false, missing: "臀围" };

  let raw: number;
  if (isFemale) {
    const diff = waistCm + (hipCm || 0) - neckCm;
    if (diff <= 0) return { ok: false, missing: "有效围度差值" };
    raw = 495 / (1.29579 - 0.35004 * Math.log10(diff) + 0.221 * Math.log10(heightCm)) - 450;
  } else {
    const diff = waistCm - neckCm;
    if (diff <= 0) return { ok: false, missing: "腰围需大于脖围" };
    raw = 495 / (1.0324 - 0.19077 * Math.log10(diff) + 0.15456 * Math.log10(heightCm)) - 450;
  }

  const clamped = Math.max(3, Math.min(60, Math.round(raw * 10) / 10));
  return { ok: true, value: clamped };
}
