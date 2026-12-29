import { api, resolveMediaUrl } from "./api";
import type {
  FoodOut,
  FoodSearchOut,
  MealEntriesBatchIn,
  MealEntriesBatchOut,
  MealEntryOut,
  MealEntryPatchIn,
  MealPresetApplyIn,
  MealPresetCreateIn,
  MealPresetOut,
  MealPresetPatchIn,
  MealType,
  NutritionDayOut,
  NutritionDayTargets,
  NutritionPeriodSummaryOut,
  NutritionSummaryPeriod,
  NutritionTargetsPatchIn,
  RecentFoodOut,
  WaterOut,
} from "../types";

/** `/foods/` 静态 3D 图在前端包内，Capacitor 下勿拼 VITE_API_BASE；其余走 resolveMediaUrl */
export function resolveFoodImageUrl(url: string | null | undefined): string {
  if (!url) return "";
  const trimmed = url.trim();
  if (!trimmed) return "";
  if (
    trimmed.startsWith("http://") ||
    trimmed.startsWith("https://") ||
    trimmed.startsWith("data:") ||
    trimmed.startsWith("blob:") ||
    trimmed.startsWith("//")
  ) {
    return trimmed;
  }
  if (trimmed.startsWith("/foods/")) {
    return trimmed;
  }
  return resolveMediaUrl(trimmed);
}

/** 东八区当日 YYYY-MM-DD */
export function todayCnDateKey(now = new Date()): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(now);
  const y = parts.find((p) => p.type === "year")?.value ?? "1970";
  const m = parts.find((p) => p.type === "month")?.value ?? "01";
  const d = parts.find((p) => p.type === "day")?.value ?? "01";
  return `${y}-${m}-${d}`;
}

/** 东八区当前小时（0–23） */
export function hourCn(now = new Date()): number {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: "Asia/Shanghai",
    hour: "numeric",
    hour12: false,
  }).formatToParts(now);
  const h = Number(parts.find((p) => p.type === "hour")?.value ?? "0");
  // 部分环境 24 点返回 24
  return h === 24 ? 0 : h;
}

/** 按东八区小时预选默认餐次：<10 早餐 · 10–14 午餐 · 17–21 晚餐 · 其余加餐 */
export function defaultMealTypeByHour(now = new Date()): MealType {
  const h = hourCn(now);
  if (h < 10) return "breakfast";
  if (h < 15) return "lunch";
  if (h >= 17 && h < 21) return "dinner";
  return "snack";
}

export function shiftDateKey(dateKey: string, deltaDays: number): string {
  const [y, m, d] = dateKey.split("-").map(Number);
  const utc = Date.UTC(y, m - 1, d) + deltaDays * 86400000;
  const dt = new Date(utc);
  const yy = dt.getUTCFullYear();
  const mm = String(dt.getUTCMonth() + 1).padStart(2, "0");
  const dd = String(dt.getUTCDate()).padStart(2, "0");
  return `${yy}-${mm}-${dd}`;
}

export function formatDateKeyShort(dateKey: string): string {
  const [, m, d] = dateKey.split("-");
  return `${Number(m)}/${Number(d)}`;
}

export function formatDateKeyLabel(dateKey: string, todayKey = todayCnDateKey()): string {
  if (dateKey === todayKey) return "今天";
  if (dateKey === shiftDateKey(todayKey, -1)) return "昨天";
  const [y, m, d] = dateKey.split("-").map(Number);
  const weekday = ["日", "一", "二", "三", "四", "五", "六"][
    new Date(Date.UTC(y, m - 1, d)).getUTCDay()
  ];
  return `${m}月${d}日 周${weekday}`;
}

export function newClientBatchId(prefix = "meal"): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export function fetchNutritionDay(date?: string): Promise<NutritionDayOut> {
  const q = date ? `?date=${encodeURIComponent(date)}` : "";
  return api<NutritionDayOut>(`/api/nutrition/day${q}`);
}

export function fetchNutritionSummary(
  period: NutritionSummaryPeriod = "day",
  date?: string,
): Promise<NutritionPeriodSummaryOut> {
  const sp = new URLSearchParams({ period });
  if (date) sp.set("date", date);
  return api<NutritionPeriodSummaryOut>(`/api/nutrition/summary?${sp.toString()}`);
}

export function searchFoods(params: {
  q?: string;
  category?: string;
  core_only?: boolean;
  limit?: number;
  offset?: number;
}): Promise<FoodSearchOut> {
  const sp = new URLSearchParams();
  if (params.q) sp.set("q", params.q);
  if (params.category) sp.set("category", params.category);
  if (params.core_only) sp.set("core_only", "true");
  if (params.limit != null) sp.set("limit", String(params.limit));
  if (params.offset != null) sp.set("offset", String(params.offset));
  const q = sp.toString();
  return api<FoodSearchOut>(`/api/nutrition/foods${q ? `?${q}` : ""}`);
}

export function fetchFoodDetail(id: number): Promise<FoodOut> {
  return api<FoodOut>(`/api/nutrition/foods/${id}`);
}

export function fetchRecentFoods(limit = 10): Promise<RecentFoodOut[]> {
  return api<RecentFoodOut[]>(`/api/nutrition/recent-foods?limit=${limit}`);
}

export function batchCreateMeals(body: MealEntriesBatchIn): Promise<MealEntriesBatchOut> {
  return api<MealEntriesBatchOut>("/api/nutrition/entries/batch", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function patchMealEntry(id: number, body: MealEntryPatchIn): Promise<MealEntryOut> {
  return api<MealEntryOut>(`/api/nutrition/entries/${id}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function deleteMealEntry(id: number): Promise<{ ok: boolean; id: number }> {
  return api<{ ok: boolean; id: number }>(`/api/nutrition/entries/${id}`, {
    method: "DELETE",
  });
}

export function updateWater(body: {
  log_date?: string;
  delta_ml?: number;
  set_ml?: number;
}): Promise<WaterOut> {
  return api<WaterOut>("/api/nutrition/water", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function patchNutritionTargets(
  body: NutritionTargetsPatchIn,
): Promise<NutritionDayTargets & Record<string, unknown>> {
  return api("/api/nutrition/targets", {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function fetchPresets(): Promise<MealPresetOut[]> {
  return api<MealPresetOut[]>("/api/nutrition/presets");
}

export function createPreset(body: MealPresetCreateIn): Promise<MealPresetOut> {
  return api<MealPresetOut>("/api/nutrition/presets", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function updatePreset(id: number, body: MealPresetPatchIn): Promise<MealPresetOut> {
  return api<MealPresetOut>(`/api/nutrition/presets/${id}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function deletePreset(id: number): Promise<{ ok: boolean; id: number }> {
  return api<{ ok: boolean; id: number }>(`/api/nutrition/presets/${id}`, {
    method: "DELETE",
  });
}

export function applyPreset(
  id: number,
  body: MealPresetApplyIn = {},
): Promise<MealEntriesBatchOut> {
  return api<MealEntriesBatchOut>(`/api/nutrition/presets/${id}/apply`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

const MEAL_ORDER: MealType[] = ["breakfast", "lunch", "dinner", "snack"];

function normalizeMealType(raw: string | null | undefined): MealType | null {
  if (raw === "breakfast" || raw === "lunch" || raw === "dinner" || raw === "snack") {
    return raw;
  }
  return null;
}

/** 提取食谱/组合包含的所有餐次（保序去重），向下兼容旧单餐 preset */
export function presetMealTypes(preset: MealPresetOut): MealType[] {
  const fallback = normalizeMealType(preset.default_meal_type) ?? "lunch";
  const set = new Set<MealType>();
  for (const it of preset.items || []) {
    set.add(normalizeMealType(it.meal_type) ?? fallback);
  }
  if (set.size === 0) set.add(fallback);
  return MEAL_ORDER.filter((mt) => set.has(mt));
}

export function isMultiMealPreset(preset: MealPresetOut): boolean {
  return presetMealTypes(preset).length > 1;
}

export function invalidateNutritionKeys(
  qc: { invalidateQueries: (opts: { queryKey: string[] }) => unknown },
  dateKey?: string,
) {
  void qc.invalidateQueries({ queryKey: ["nutrition-day"] });
  void qc.invalidateQueries({ queryKey: ["nutrition-summary"] });
  if (dateKey) {
    void qc.invalidateQueries({ queryKey: ["nutrition-day", dateKey] });
  }
  void qc.invalidateQueries({ queryKey: ["nutrition-recent"] });
  void qc.invalidateQueries({ queryKey: ["nutrition-presets"] });
}
