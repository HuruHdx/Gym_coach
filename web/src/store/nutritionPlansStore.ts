import { create } from "zustand";
import { createPreset, deletePreset } from "../lib/nutritionApi";
import type { MealPresetOut, MealType } from "../types";

export type MealPlanEntry = {
  uid: string;
  meal_type: MealType;
  food_id?: number | null;
  food_name: string;
  grams: number;
  kcal: number;
  protein_g: number;
  carb_g: number;
  fat_g: number;
  fiber_g?: number | null;
  kcal_per_100: number;
  protein_per_100: number;
  carb_per_100: number;
  fat_per_100: number;
  icon_url?: string;
};

export type DayMealPlan = {
  id: string;
  name: string;
  items: MealPlanEntry[];
  updated_at: string;
};

export type EditingPlanSource =
  | { kind: "new" }
  | { kind: "day_plan"; id: string }
  | { kind: "preset"; id: number };

const STORAGE_PREFIX = "gym_day_meal_plans_v1:";

function makeUid(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  return `mp-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

function asMealType(raw: string | null | undefined): MealType {
  if (raw === "breakfast" || raw === "lunch" || raw === "dinner" || raw === "snack") {
    return raw;
  }
  return "lunch";
}

function storageKey(userId: number | string | null | undefined): string {
  return `${STORAGE_PREFIX}${userId ?? "guest"}`;
}

export function loadDayMealPlans(userId: number | string | null | undefined): DayMealPlan[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(storageKey(userId));
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (p): p is DayMealPlan =>
        Boolean(p && typeof p.id === "string" && typeof p.name === "string" && Array.isArray(p.items)),
    );
  } catch {
    return [];
  }
}

export function saveDayMealPlans(
  userId: number | string | null | undefined,
  plans: DayMealPlan[],
): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(storageKey(userId), JSON.stringify(plans));
  } catch {
    /* ignore quota errors */
  }
}

export function upsertDayMealPlan(
  userId: number | string | null | undefined,
  plan: Omit<DayMealPlan, "id" | "updated_at"> & { id?: string },
): DayMealPlan {
  const list = loadDayMealPlans(userId);
  const now = new Date().toISOString();
  const id = plan.id || makeUid();
  const nextItem: DayMealPlan = {
    id,
    name: plan.name,
    items: plan.items,
    updated_at: now,
  };
  const exists = list.some((x) => x.id === id);
  const updated = exists
    ? list.map((x) => (x.id === id ? nextItem : x))
    : [nextItem, ...list];
  saveDayMealPlans(userId, updated);
  return nextItem;
}

export function deleteDayMealPlan(
  userId: number | string | null | undefined,
  id: string,
): DayMealPlan[] {
  const next = loadDayMealPlans(userId).filter((x) => x.id !== id);
  saveDayMealPlans(userId, next);
  return next;
}

const migratedUsers = new Set<string>();
const inFlightMigrations = new Map<string, Promise<boolean>>();

/** 仅在登出 / 401 / 换号时清理迁移缓存，严禁在普通保存 resetDraft 时清空 */
export function clearNutritionMigrationCache() {
  migratedUsers.clear();
  inFlightMigrations.clear();
}

/**
 * 一次性单飞静默迁移：把旧版暂存 localStorage 的整日食谱迁入后端 meal_presets。
 * 同 userId 并发调用复用同一 Promise，防弱网下重复 createPreset 双份；
 * 若后端尚未支持 item.meal_type 则回滚并保留本地，绝不丢数据。
 */
export function migrateLocalDayPlansToBackend(
  userId: number | null | undefined,
): Promise<boolean> {
  if (userId == null) return Promise.resolve(false);
  const key = String(userId);
  const inflight = inFlightMigrations.get(key);
  if (inflight) return inflight;
  if (migratedUsers.has(key)) return Promise.resolve(false);

  const localPlans = loadDayMealPlans(userId);
  if (localPlans.length === 0) {
    migratedUsers.add(key);
    return Promise.resolve(false);
  }

  const task = (async () => {
    let migratedAny = false;
    let allSucceeded = true;
    for (const plan of localPlans) {
      if (!plan.items || plan.items.length === 0) {
        deleteDayMealPlan(userId, plan.id);
        continue;
      }
      try {
        const created = await createPreset({
          name: plan.name.trim().slice(0, 40) || "我的食谱",
          default_meal_type: plan.items[0].meal_type,
          items: plan.items.map((it) => ({
            meal_type: it.meal_type,
            food_id: it.food_id ?? null,
            food_name: it.food_name,
            grams: it.grams,
            kcal: it.kcal,
            protein_g: it.protein_g,
            carb_g: it.carb_g,
            fat_g: it.fat_g,
            fiber_g: it.fiber_g ?? null,
          })),
        });
        const keptMealTypes = (created.items || []).some((it) => Boolean(it.meal_type));
        if (!keptMealTypes && new Set(plan.items.map((i) => i.meal_type)).size > 1) {
          await deletePreset(created.id).catch(() => undefined);
          allSucceeded = false;
          break;
        }
        deleteDayMealPlan(userId, plan.id);
        migratedAny = true;
      } catch {
        allSucceeded = false;
        break;
      }
    }
    if (allSucceeded) {
      migratedUsers.add(key);
    }
    return migratedAny;
  })().finally(() => {
    inFlightMigrations.delete(key);
  });

  inFlightMigrations.set(key, task);
  return task;
}

export type NewPlanEntryInput = {
  food_id?: number | null;
  food_name: string;
  grams: number;
  kcal_per_100: number;
  protein_per_100: number;
  carb_per_100: number;
  fat_per_100: number;
  icon_url?: string;
};

type PlanDraftState = {
  source: EditingPlanSource;
  name: string;
  items: MealPlanEntry[];
  startNew: () => void;
  startEditDayPlan: (plan: DayMealPlan) => void;
  startEditPreset: (preset: MealPresetOut) => void;
  setName: (name: string) => void;
  appendItems: (mealType: MealType, incoming: NewPlanEntryInput[]) => void;
  updateItemGrams: (uid: string, grams: number) => void;
  removeItem: (uid: string) => void;
  resetDraft: () => void;
};

function computeFromPer100(per100: number, grams: number, roundInt = false): number {
  const raw = (per100 * grams) / 100;
  return roundInt ? Math.round(raw) : Math.round(raw * 10) / 10;
}

export const useNutritionPlanDraftStore = create<PlanDraftState>()((set) => ({
  source: { kind: "new" },
  name: "",
  items: [],

  startNew: () =>
    set({
      source: { kind: "new" },
      name: "",
      items: [],
    }),

  startEditDayPlan: (plan) =>
    set({
      source: { kind: "day_plan", id: plan.id },
      name: plan.name,
      items: plan.items.map((it) => ({ ...it, uid: it.uid || makeUid() })),
    }),

  startEditPreset: (preset) => {
    const fallbackSlot = asMealType(preset.default_meal_type);
    const entries: MealPlanEntry[] = (preset.items || []).map((it) => {
      const grams = Math.max(1, Number(it.grams) || 100);
      const factor = 100 / grams;
      const itemSlot =
        it.meal_type === "breakfast" ||
        it.meal_type === "lunch" ||
        it.meal_type === "dinner" ||
        it.meal_type === "snack"
          ? it.meal_type
          : fallbackSlot;
      return {
        uid: makeUid(),
        meal_type: itemSlot,
        food_id: it.food_id ?? null,
        food_name: it.food_name || "未命名食物",
        grams,
        kcal: Number(it.kcal) || 0,
        protein_g: Number(it.protein_g) || 0,
        carb_g: Number(it.carb_g) || 0,
        fat_g: Number(it.fat_g) || 0,
        fiber_g: it.fiber_g ?? null,
        kcal_per_100: (Number(it.kcal) || 0) * factor,
        protein_per_100: (Number(it.protein_g) || 0) * factor,
        carb_per_100: (Number(it.carb_g) || 0) * factor,
        fat_per_100: (Number(it.fat_g) || 0) * factor,
      };
    });
    set({
      source: { kind: "preset", id: preset.id },
      name: preset.name,
      items: entries,
    });
  },

  setName: (name) => set({ name }),

  appendItems: (mealType, incoming) =>
    set((state) => {
      const added: MealPlanEntry[] = incoming.map((it) => {
        const g = Math.max(1, Math.min(5000, Math.round(it.grams * 10) / 10));
        return {
          uid: makeUid(),
          meal_type: mealType,
          food_id: it.food_id ?? null,
          food_name: it.food_name,
          grams: g,
          kcal: computeFromPer100(it.kcal_per_100, g, true),
          protein_g: computeFromPer100(it.protein_per_100, g),
          carb_g: computeFromPer100(it.carb_per_100, g),
          fat_g: computeFromPer100(it.fat_per_100, g),
          kcal_per_100: it.kcal_per_100,
          protein_per_100: it.protein_per_100,
          carb_per_100: it.carb_per_100,
          fat_per_100: it.fat_per_100,
          icon_url: it.icon_url,
        };
      });
      return { items: [...state.items, ...added] };
    }),

  updateItemGrams: (uid, nextGrams) =>
    set((state) => {
      const g = Math.max(1, Math.min(5000, Math.round(nextGrams * 10) / 10));
      return {
        items: state.items.map((it) =>
          it.uid !== uid
            ? it
            : {
                ...it,
                grams: g,
                kcal: computeFromPer100(it.kcal_per_100, g, true),
                protein_g: computeFromPer100(it.protein_per_100, g),
                carb_g: computeFromPer100(it.carb_per_100, g),
                fat_g: computeFromPer100(it.fat_per_100, g),
              },
        ),
      };
    }),

  removeItem: (uid) =>
    set((state) => ({
      items: state.items.filter((it) => it.uid !== uid),
    })),

  resetDraft: () =>
    set({
      source: { kind: "new" },
      name: "",
      items: [],
    }),
}));
