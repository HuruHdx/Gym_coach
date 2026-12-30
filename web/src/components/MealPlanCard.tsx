import { useMemo, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { BookmarkPlus, Check } from "lucide-react";
import { api } from "../lib/api";
import { formatFoodPortionLabel } from "../lib/foodDisplayUnit";
import {
  batchCreateMeals,
  createPreset,
  invalidateNutritionKeys,
  newClientBatchId,
  todayCnDateKey,
} from "../lib/nutritionApi";
import { toast } from "../feedback";
import { MEAL_TYPE_LABELS, type CardBlock, type CardItem, type MealPresetItem, type MealType } from "../types";

const MEAL_ORDER: MealType[] = ["breakfast", "lunch", "dinner", "snack"];

type Props = {
  card: CardBlock;
  turnId?: number | null;
  onUpdated: (next: CardBlock) => void;
};

function num(v: unknown, fallback = 0): number {
  const n = Number(v);
  return Number.isFinite(n) ? n : fallback;
}

function round1(n: number): number {
  return Math.round(n * 10) / 10;
}

function normalizeMealType(raw: unknown): MealType {
  if (raw === "breakfast" || raw === "lunch" || raw === "dinner" || raw === "snack") {
    return raw;
  }
  return "lunch";
}

function readItem(it: CardItem) {
  const meta = it.meta || {};
  const rawServings = Array.isArray(meta.servings)
    ? (meta.servings as Array<{ unit?: unknown; grams?: unknown; hint?: unknown }>)
        .filter((s) => s && typeof s.unit === "string" && Number(s.grams) > 0)
        .map((s) => ({
          unit: String(s.unit),
          grams: Number(s.grams),
          hint: typeof s.hint === "string" ? s.hint : undefined,
        }))
    : undefined;
  return {
    meal_type: normalizeMealType(meta.meal_type),
    food_id: typeof meta.food_id === "number" && meta.food_id > 0 ? meta.food_id : null,
    food_name: String(meta.food_name || it.title || "").trim(),
    grams: Math.max(0, num(meta.grams, 100)),
    kcal: Math.max(0, num(meta.kcal, 0)),
    protein_g: Math.max(0, num(meta.protein_g, 0)),
    carb_g: Math.max(0, num(meta.carb_g, 0)),
    fat_g: Math.max(0, num(meta.fat_g, 0)),
    fiber_g: meta.fiber_g != null ? Math.max(0, num(meta.fiber_g, 0)) : null,
    is_estimated: Boolean(meta.is_estimated),
    display_unit: typeof meta.display_unit === "string" ? meta.display_unit : undefined,
    category: typeof meta.category === "string" ? meta.category : undefined,
    servings: rawServings,
  };
}

export function MealPlanCard({ card, turnId, onUpdated }: Props) {
  const qc = useQueryClient();
  const [logging, setLogging] = useState(false);
  const [savingPreset, setSavingPreset] = useState(false);
  const batchIdRef = useRef<string | null>(null);

  const isLogged = card.status === "confirmed" || Boolean(card.meta?.logged);
  const isSavedPreset = Boolean(card.meta?.saved_preset);
  const summary = typeof card.meta?.summary === "string" ? card.meta.summary.trim() : "";
  const logDate =
    typeof card.meta?.log_date === "string" && card.meta.log_date.trim()
      ? card.meta.log_date.trim()
      : todayCnDateKey();

  const { groups, totals } = useMemo(() => {
    const byMeal = new Map<MealType, Array<ReturnType<typeof readItem> & { id: string; title: string }>>();
    let kcal = 0;
    let protein_g = 0;
    let carb_g = 0;
    let fat_g = 0;
    let hasEstimated = false;
    for (const raw of card.items || []) {
      const parsed = readItem(raw);
      kcal += parsed.kcal;
      protein_g += parsed.protein_g;
      carb_g += parsed.carb_g;
      fat_g += parsed.fat_g;
      if (parsed.is_estimated) hasEstimated = true;
      const list = byMeal.get(parsed.meal_type) ?? [];
      list.push({ ...parsed, id: raw.id, title: raw.title });
      byMeal.set(parsed.meal_type, list);
    }
    const ordered = MEAL_ORDER.filter((mt) => (byMeal.get(mt)?.length ?? 0) > 0).map((mt) => {
      const rows = byMeal.get(mt) ?? [];
      const subKcal = rows.reduce((s, r) => s + r.kcal, 0);
      return { mealType: mt, rows, subKcal: Math.round(subKcal) };
    });
    return {
      groups: ordered,
      totals: {
        kcal: round1(kcal),
        protein_g: round1(protein_g),
        carb_g: round1(carb_g),
        fat_g: round1(fat_g),
        hasEstimated,
      },
    };
  }, [card.items]);

  async function handleLogAll() {
    if (logging || isLogged || card.items.length === 0) return;
    setLogging(true);
    try {
      if (!batchIdRef.current) {
        batchIdRef.current = newClientBatchId("ai-plan");
      }
      const batchId = batchIdRef.current;
      const parsedItems = card.items.map(readItem).filter((it) => it.grams > 0 && it.food_name);
      const res = await batchCreateMeals({
        log_date: logDate,
        client_batch_id: batchId,
        items: parsedItems.map((it) => ({
          meal_type: it.meal_type,
          food_id: it.food_id,
          food_name: it.food_name,
          grams: it.grams,
          kcal: it.kcal,
          protein_g: it.protein_g,
          carb_g: it.carb_g,
          fat_g: it.fat_g,
          fiber_g: it.fiber_g,
          source: "ai",
          chat_turn_id: turnId ?? null,
        })),
      });
      if (turnId) {
        await api(`/api/chat/turns/${turnId}/meal-confirmed`, {
          method: "POST",
          body: JSON.stringify({
            action: "logged",
            batch_id: res.batch_id || batchId,
            log_date: res.log_date || logDate,
            entry_count: res.entries?.length ?? parsedItems.length,
          }),
        }).catch(() => undefined);
      }
      invalidateNutritionKeys(qc, res.log_date || logDate);
      onUpdated({
        ...card,
        status: "confirmed",
        actions: [],
        meta: {
          ...(card.meta || {}),
          logged: true,
          logged_batch_id: res.batch_id || batchId,
          logged_date: res.log_date || logDate,
          logged_count: res.entries?.length ?? parsedItems.length,
        },
      });
      toast.ok("已一键记入今日");
    } catch (e) {
      toast.err(e instanceof Error ? e.message : "记入失败，请重试");
    } finally {
      setLogging(false);
    }
  }

  async function handleSavePreset() {
    if (savingPreset || isSavedPreset || card.items.length === 0) return;
    setSavingPreset(true);
    try {
      const items: MealPresetItem[] = card.items
        .map(readItem)
        .filter((it) => it.grams > 0 && it.food_name)
        .map((it) => ({
          meal_type: it.meal_type,
          food_id: it.food_id,
          food_name: it.food_name,
          grams: it.grams,
          kcal: it.kcal,
          protein_g: it.protein_g,
          carb_g: it.carb_g,
          fat_g: it.fat_g,
          ...(it.fiber_g != null ? { fiber_g: it.fiber_g } : {}),
        }));
      const firstMeal = groups[0]?.mealType ?? "lunch";
      const created = await createPreset({
        name: (card.title || "AI 搭配食谱").slice(0, 32),
        default_meal_type: firstMeal,
        items,
      });
      if (turnId) {
        await api(`/api/chat/turns/${turnId}/meal-confirmed`, {
          method: "POST",
          body: JSON.stringify({
            action: "saved_preset",
            preset_id: created.id,
          }),
        }).catch(() => undefined);
      }
      invalidateNutritionKeys(qc);
      onUpdated({
        ...card,
        meta: {
          ...(card.meta || {}),
          saved_preset: true,
          saved_preset_id: created.id,
        },
      });
      toast.ok("已存进「我的食谱」");
    } catch (e) {
      toast.err(e instanceof Error ? e.message : "保存食谱失败");
    } finally {
      setSavingPreset(false);
    }
  }

  return (
    <div className="smoked-glass overflow-hidden rounded-2xl p-3.5">
      <div className="flex flex-wrap items-center gap-1.5">
        <h4 className="text-[14px] font-bold text-[var(--text-primary)]">
          {card.title || "今日餐食搭配"}
        </h4>
        {totals.hasEstimated && (
          <span className="rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-secondary)]">
            含约估
          </span>
        )}
      </div>

      {summary && (
        <p className="mt-1 text-micro leading-relaxed text-[var(--text-secondary)]">{summary}</p>
      )}

      <div className="font-num mt-1.5 flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5 text-micro text-[var(--text-secondary)]">
        <span className="text-[17px] font-extrabold text-accent-text">
          {Math.round(totals.kcal)}
          <span className="ml-0.5 text-[11px] font-bold">大卡</span>
        </span>
        <span>蛋白 {round1(totals.protein_g)}g</span>
        <span>碳水 {round1(totals.carb_g)}g</span>
        <span>脂肪 {round1(totals.fat_g)}g</span>
      </div>

      {/* 按餐次分组展示 */}
      <div className="mt-3 space-y-2.5">
        {groups.map((g) => (
          <div
            key={g.mealType}
            className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-2"
          >
            <div className="flex items-center justify-between text-[12px]">
              <span className="font-bold text-[var(--text-primary)]">
                {MEAL_TYPE_LABELS[g.mealType]}
              </span>
              <span className="font-num text-micro font-bold text-accent-text">
                {g.subKcal} 大卡
              </span>
            </div>
            <ul className="mt-1.5 space-y-1">
              {g.rows.map((r) => {
                const portionText = formatFoodPortionLabel(r.grams, {
                  displayUnit: r.display_unit,
                  category: r.category,
                  servings: r.servings,
                  foodName: r.food_name || r.title,
                });
                return (
                  <li key={r.id} className="flex items-baseline justify-between gap-2 text-[12.5px]">
                    <span className="min-w-0 truncate text-[var(--text-primary)]">
                      {r.food_name || r.title}
                      <span className="ml-1.5 text-[11px] text-[var(--text-secondary)]">
                        {portionText}
                      </span>
                    </span>
                    <span className="font-num shrink-0 text-[11.5px] text-[var(--text-secondary)]">
                      <strong className="font-bold text-accent-text">{Math.round(r.kcal)} 大卡</strong>
                      {" · "}蛋白 {Math.round(r.protein_g)}g
                    </span>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </div>

      {/* 双按钮动作 */}
      <div className="mt-3 grid grid-cols-2 gap-2">
        <button
          type="button"
          disabled={logging || isLogged}
          onClick={() => void handleLogAll()}
          className={`pressable flex items-center justify-center gap-1 rounded-full py-2.5 text-[12.5px] font-bold disabled:opacity-60 ${
            isLogged
              ? "border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)]"
              : "cta-primary"
          }`}
        >
          <Check className="h-3.5 w-3.5" strokeWidth={2.5} />
          {isLogged ? "已记入今日" : logging ? "记入中…" : "一键记入今日"}
        </button>

        <button
          type="button"
          disabled={savingPreset || isSavedPreset}
          onClick={() => void handleSavePreset()}
          className="pressable flex items-center justify-center gap-1 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] py-2.5 text-[12.5px] font-semibold text-[var(--text-primary)] disabled:opacity-60"
        >
          <BookmarkPlus className="h-3.5 w-3.5" />
          {isSavedPreset ? "已存食谱" : savingPreset ? "保存中…" : "存进我的食谱"}
        </button>
      </div>
    </div>
  );
}
