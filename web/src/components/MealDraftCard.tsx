import { useMemo, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Check, ChevronDown, ChevronUp, X } from "lucide-react";
import { api } from "../lib/api";
import { formatFoodPortionLabel } from "../lib/foodDisplayUnit";
import {
  batchCreateMeals,
  invalidateNutritionKeys,
  newClientBatchId,
  resolveFoodImageUrl,
  shiftDateKey,
  todayCnDateKey,
} from "../lib/nutritionApi";
import { toast } from "../feedback";
import { MEAL_TYPE_LABELS, type CardBlock, type CardItem, type FoodServingUnit, type MealType } from "../types";
import { PortionInput } from "./nutrition/PortionInput";

const MEAL_ORDER: MealType[] = ["breakfast", "lunch", "dinner", "snack"];

type Props = {
  card: CardBlock;
  turnId?: number | null;
  onChange: (next: CardBlock) => void;
  onConfirmed: (next: CardBlock) => void;
};

type ItemMacros = {
  grams: number;
  kcal: number;
  protein_g: number;
  carb_g: number;
  fat_g: number;
  fiber_g: number | null;
  per100: { kcal: number; protein_g: number; carb_g: number; fat_g: number; fiber_g: number | null };
};

function num(v: unknown, fallback = 0): number {
  const n = Number(v);
  return Number.isFinite(n) ? n : fallback;
}

function normalizeMealType(raw: unknown): MealType {
  if (raw === "breakfast" || raw === "lunch" || raw === "dinner" || raw === "snack") {
    return raw;
  }
  return "lunch";
}

function readItemMacros(item: CardItem): ItemMacros {
  const meta = item.meta || {};
  const grams = Math.max(0, num(meta.grams, 100));
  const kcal = Math.max(0, num(meta.kcal, 0));
  const protein_g = Math.max(0, num(meta.protein_g, 0));
  const carb_g = Math.max(0, num(meta.carb_g, 0));
  const fat_g = Math.max(0, num(meta.fat_g, 0));
  const fiber_g = meta.fiber_g != null ? Math.max(0, num(meta.fiber_g, 0)) : null;

  const p100Raw = (meta.per_100g && typeof meta.per_100g === "object"
    ? meta.per_100g
    : null) as Record<string, unknown> | null;
  const safeG = grams > 0 ? grams : 100;
  const per100 = {
    kcal: p100Raw ? num(p100Raw.kcal, kcal / safeG * 100) : kcal / safeG * 100,
    protein_g: p100Raw ? num(p100Raw.protein_g, protein_g / safeG * 100) : protein_g / safeG * 100,
    carb_g: p100Raw ? num(p100Raw.carb_g, carb_g / safeG * 100) : carb_g / safeG * 100,
    fat_g: p100Raw ? num(p100Raw.fat_g, fat_g / safeG * 100) : fat_g / safeG * 100,
    fiber_g:
      p100Raw && p100Raw.fiber_g != null
        ? num(p100Raw.fiber_g, 0)
        : fiber_g != null
          ? fiber_g / safeG * 100
          : null,
  };
  return { grams, kcal, protein_g, carb_g, fat_g, fiber_g, per100 };
}

function readServings(item: CardItem): FoodServingUnit[] {
  const raw = item.meta?.servings;
  if (!Array.isArray(raw)) return [];
  return raw
    .filter(
      (s): s is FoodServingUnit =>
        Boolean(s) &&
        typeof s === "object" &&
        typeof (s as FoodServingUnit).unit === "string" &&
        Number.isFinite(Number((s as FoodServingUnit).grams)) &&
        Number((s as FoodServingUnit).grams) > 0,
    )
    .map((s) => ({
      unit: s.unit,
      grams: Number(s.grams),
      ...(s.hint ? { hint: s.hint } : {}),
    }));
}

function round1(n: number): number {
  return Math.round(n * 10) / 10;
}

function summarize(items: CardItem[]) {
  let kcal = 0;
  let protein_g = 0;
  let carb_g = 0;
  let fat_g = 0;
  let hasEstimated = false;
  for (const it of items) {
    const m = readItemMacros(it);
    kcal += m.kcal;
    protein_g += m.protein_g;
    carb_g += m.carb_g;
    fat_g += m.fat_g;
    if (Boolean(it.meta?.is_estimated)) hasEstimated = true;
  }
  return {
    total_kcal: round1(kcal),
    total_protein_g: round1(protein_g),
    total_carb_g: round1(carb_g),
    total_fat_g: round1(fat_g),
    hasEstimated,
  };
}

export function MealDraftCard({ card, turnId, onChange, onConfirmed }: Props) {
  const qc = useQueryClient();
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editingGramsStr, setEditingGramsStr] = useState<string>("");
  const [submitting, setSubmitting] = useState(false);
  const batchIdRef = useRef<string | null>(null);

  const offset = num(card.meta?.target_date_offset, 0) < 0 ? -1 : 0;
  const logDate =
    typeof card.meta?.log_date === "string" && card.meta.log_date.trim()
      ? card.meta.log_date.trim()
      : offset === -1
        ? shiftDateKey(todayCnDateKey(), -1)
        : todayCnDateKey();
  const mealType = normalizeMealType(card.meta?.meal_type);
  const photoUrl =
    typeof card.meta?.photo_url === "string" && card.meta.photo_url.trim()
      ? resolveFoodImageUrl(card.meta.photo_url)
      : "";
  const isConfirmed = card.status === "confirmed";
  const isExpired = card.status === "expired";
  const locked = isConfirmed || isExpired;

  const totals = useMemo(() => summarize(card.items), [card.items]);

  if (isConfirmed) {
    const dayText = offset === -1 ? "昨日" : "今日";
    const confirmedKcal = num(card.meta?.total_kcal, totals.total_kcal);
    const confirmedProtein = num(card.meta?.total_protein_g, totals.total_protein_g);
    return (
      <div className="smoked-glass flex items-center justify-between gap-2 rounded-2xl px-3.5 py-2.5 opacity-90">
        <div className="flex min-w-0 items-center gap-2">
          <span className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-[var(--accent-primary)] text-[var(--accent-ink)]">
            <Check className="h-3 w-3" strokeWidth={3} />
          </span>
          <span className="truncate text-meta font-semibold text-[var(--text-primary)]">
            已记入{dayText}{MEAL_TYPE_LABELS[mealType]} ·{" "}
            <strong className="font-num text-accent-text">{Math.round(confirmedKcal)} 大卡</strong>
          </span>
        </div>
        <span className="shrink-0 text-micro font-medium text-[var(--text-secondary)]">
          蛋白 {Math.round(confirmedProtein)}g
        </span>
      </div>
    );
  }

  if (isExpired) {
    return (
      <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3.5 py-2.5 opacity-60">
        <p className="text-micro font-medium text-[var(--text-secondary)]">
          {card.title || "旧记餐草稿"} · 已由新草稿替代
        </p>
      </div>
    );
  }

  function updateCard(nextItems: CardItem[], nextMealType: MealType = mealType) {
    const nextTotals = summarize(nextItems);
    onChange({
      ...card,
      items: nextItems,
      meta: {
        ...(card.meta || {}),
        meal_type: nextMealType,
        total_kcal: nextTotals.total_kcal,
        total_protein_g: nextTotals.total_protein_g,
        total_carb_g: nextTotals.total_carb_g,
        total_fat_g: nextTotals.total_fat_g,
        has_estimated: nextTotals.hasEstimated,
      },
    });
  }

  function handleGramsChange(item: CardItem, nextGramsStr: string) {
    setEditingGramsStr(nextGramsStr);
    const cur = readItemMacros(item);
    const savedPer100 = {
      kcal: round1(cur.per100.kcal),
      protein_g: round1(cur.per100.protein_g),
      carb_g: round1(cur.per100.carb_g),
      fat_g: round1(cur.per100.fat_g),
      ...(cur.per100.fiber_g != null ? { fiber_g: round1(cur.per100.fiber_g) } : {}),
    };
    const g = Number(nextGramsStr);
    if (nextGramsStr.trim() === "" || !Number.isFinite(g) || g <= 0) {
      updateCard(
        card.items.map((it) =>
          it.id === item.id
            ? {
                ...it,
                meta: {
                  ...it.meta,
                  grams: 0,
                  kcal: 0,
                  protein_g: 0,
                  carb_g: 0,
                  fat_g: 0,
                  ...(cur.per100.fiber_g != null ? { fiber_g: 0 } : {}),
                  per_100g: savedPer100,
                },
              }
            : it,
        ),
      );
      return;
    }
    const safeG = Math.min(5000, g);
    const ratio = safeG / 100;
    const nextKcal = round1(cur.per100.kcal * ratio);
    const nextP = round1(cur.per100.protein_g * ratio);
    const nextC = round1(cur.per100.carb_g * ratio);
    const nextF = round1(cur.per100.fat_g * ratio);
    const nextFiber = cur.per100.fiber_g != null ? round1(cur.per100.fiber_g * ratio) : undefined;
    updateCard(
      card.items.map((it) =>
        it.id === item.id
          ? {
              ...it,
              subtitle: `${Math.round(safeG)}g · ${Math.round(nextKcal)} kcal`,
              meta: {
                ...it.meta,
                grams: round1(safeG),
                kcal: nextKcal,
                protein_g: nextP,
                carb_g: nextC,
                fat_g: nextF,
                ...(nextFiber !== undefined ? { fiber_g: nextFiber } : {}),
                per_100g: savedPer100,
              },
            }
          : it,
      ),
    );
  }

  function handleRemoveItem(id: string) {
    if (card.items.length <= 1) return;
    if (editingId === id) setEditingId(null);
    updateCard(card.items.filter((it) => it.id !== id));
  }

  async function handleConfirm() {
    if (submitting || locked) return;
    const validItems = card.items.filter((it) => readItemMacros(it).grams > 0);
    if (validItems.length === 0) {
      toast.err("请至少保留 1 项且克重须大于 0");
      return;
    }
    setSubmitting(true);
    try {
      if (!batchIdRef.current) {
        batchIdRef.current = newClientBatchId("ai-meal");
      }
      const batchId = batchIdRef.current;
      const rawPhoto =
        typeof card.meta?.photo_url === "string" && card.meta.photo_url.trim()
          ? card.meta.photo_url.trim()
          : null;
      const res = await batchCreateMeals({
        log_date: logDate,
        meal_type: mealType,
        client_batch_id: batchId,
        items: validItems.map((it) => {
          const m = readItemMacros(it);
          const fid = it.meta?.food_id;
          const foodId = typeof fid === "number" && fid > 0 ? fid : null;
          return {
            meal_type: mealType,
            food_id: foodId,
            food_name: String(it.meta?.food_name || it.title || "").trim(),
            grams: m.grams,
            kcal: m.kcal,
            protein_g: m.protein_g,
            carb_g: m.carb_g,
            fat_g: m.fat_g,
            fiber_g: m.fiber_g,
            source: "ai",
            photo_url: rawPhoto,
            chat_turn_id: turnId ?? null,
          };
        }),
      });
      const nextTotals = summarize(validItems);
      if (turnId) {
        await api(`/api/chat/turns/${turnId}/meal-confirmed`, {
          method: "POST",
          body: JSON.stringify({
            action: "logged",
            batch_id: res.batch_id || batchId,
            log_date: res.log_date || logDate,
            entry_count: res.entries?.length ?? validItems.length,
            meal_type: mealType,
            total_kcal: nextTotals.total_kcal,
            total_protein_g: nextTotals.total_protein_g,
          }),
        }).catch(() => undefined);
      }
      invalidateNutritionKeys(qc, res.log_date || logDate);
      onConfirmed({
        ...card,
        items: validItems,
        status: "confirmed",
        actions: [],
        meta: {
          ...(card.meta || {}),
          meal_type: mealType,
          logged: true,
          logged_batch_id: res.batch_id || batchId,
          logged_date: res.log_date || logDate,
          logged_count: res.entries?.length ?? validItems.length,
          total_kcal: nextTotals.total_kcal,
          total_protein_g: nextTotals.total_protein_g,
          total_carb_g: nextTotals.total_carb_g,
          total_fat_g: nextTotals.total_fat_g,
        },
      });
      toast.ok(`已记入${offset === -1 ? "昨日" : "今日"}${MEAL_TYPE_LABELS[mealType]}`);
    } catch (e) {
      toast.err(e instanceof Error ? e.message : "记账失败，请重试");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="smoked-glass overflow-hidden rounded-2xl p-3.5">
      {/* 顶部标题与实拍图 */}
      <div className="flex items-start justify-between gap-2.5">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <h4 className="truncate text-[14px] font-bold text-[var(--text-primary)]">
              {card.title || `${offset === -1 ? "昨日" : "今日"}${MEAL_TYPE_LABELS[mealType]}记餐`}
            </h4>
            {totals.hasEstimated && (
              <span className="rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-secondary)]">
                含约估
              </span>
            )}
          </div>
          <div className="font-num mt-1 flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5 text-micro text-[var(--text-secondary)]">
            <span className="text-[17px] font-extrabold text-accent-text">
              {Math.round(totals.total_kcal)}
              <span className="ml-0.5 text-[11px] font-bold">大卡</span>
            </span>
            <span>蛋白 {round1(totals.total_protein_g)}g</span>
            <span>碳水 {round1(totals.total_carb_g)}g</span>
            <span>脂肪 {round1(totals.total_fat_g)}g</span>
          </div>
        </div>
        {photoUrl && (
          <img
            src={photoUrl}
            alt="餐食实拍"
            className="h-12 w-12 shrink-0 rounded-xl border border-[var(--border-subtle)] object-cover"
          />
        )}
      </div>

      {/* 餐次切换 */}
      <div className="mt-2.5 flex gap-1.5">
        {MEAL_ORDER.map((mt) => {
          const active = mt === mealType;
          return (
            <button
              key={mt}
              type="button"
              disabled={submitting}
              onClick={() =>
                updateCard(
                  card.items.map((it) => ({ ...it, meta: { ...it.meta, meal_type: mt } })),
                  mt,
                )
              }
              className={`pressable rounded-full px-2.5 py-1 text-[11.5px] font-semibold transition-colors ${
                active
                  ? "bg-[var(--accent-primary)] text-[var(--accent-ink)]"
                  : "border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)]"
              }`}
            >
              {MEAL_TYPE_LABELS[mt]}
            </button>
          );
        })}
      </div>

      {/* 食物列表 */}
      <ul className="mt-2.5 divide-y divide-[var(--border-subtle)]">
        {card.items.map((item) => {
          const m = readItemMacros(item);
          const isEditing = editingId === item.id;
          const servings = readServings(item);
          const isEst = Boolean(item.meta?.is_estimated);
          const isGrounded = Boolean(item.meta?.grounded) && !isEst;
          const displayUnit =
            typeof item.meta?.display_unit === "string" ? item.meta.display_unit : undefined;
          const category =
            typeof item.meta?.category === "string" ? item.meta.category : undefined;
          const portionLabel = formatFoodPortionLabel(m.grams, {
            displayUnit,
            category,
            servings,
            foodName: String(item.meta?.food_name || item.title || ""),
          });
          const iconRaw = typeof item.meta?.icon_url === "string" ? item.meta.icon_url : "";
          const iconSrc = iconRaw ? resolveFoodImageUrl(iconRaw) : "";

          return (
            <li key={item.id} className="py-2 first:pt-1 last:pb-1">
              <div className="flex items-center gap-2">
                {iconSrc ? (
                  <img
                    src={iconSrc}
                    alt=""
                    className="h-8 w-8 shrink-0 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] object-cover"
                  />
                ) : (
                  <div className="grid h-8 w-8 shrink-0 place-items-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[11px] font-bold text-[var(--text-secondary)]">
                    食
                  </div>
                )}

                <button
                  type="button"
                  onClick={() => {
                    if (isEditing) {
                      setEditingId(null);
                    } else {
                      setEditingId(item.id);
                      setEditingGramsStr(m.grams > 0 ? String(m.grams) : "");
                    }
                  }}
                  className="pressable min-w-0 flex-1 text-left"
                >
                  <div className="flex items-center gap-1">
                    <span className="truncate text-[13px] font-semibold text-[var(--text-primary)]">
                      {item.title}
                    </span>
                    {isEst ? (
                      <span className="shrink-0 rounded bg-[var(--bg-elevated)] px-1 py-0.5 text-[9.5px] font-semibold text-[var(--text-secondary)]">
                        AI约估
                      </span>
                    ) : isGrounded ? (
                      <span className="shrink-0 rounded bg-[rgb(var(--done-rgb)/0.14)] px-1 py-0.5 text-[9.5px] font-semibold text-[var(--done-text)]">
                        国标库
                      </span>
                    ) : null}
                    {isEditing ? (
                      <ChevronUp className="h-3.5 w-3.5 shrink-0 text-[var(--text-secondary)]" />
                    ) : (
                      <ChevronDown className="h-3.5 w-3.5 shrink-0 text-[var(--text-secondary)]" />
                    )}
                  </div>
                  <p className="font-num mt-0.5 text-[11.5px] text-[var(--text-secondary)]">
                    {portionLabel} · 蛋白 {round1(m.protein_g)} · 碳水 {round1(m.carb_g)} · 脂肪 {round1(m.fat_g)}
                  </p>
                </button>

                <span className="font-num shrink-0 text-[13.5px] font-extrabold text-accent-text">
                  {Math.round(m.kcal)}
                  <span className="ml-0.5 text-[10px] font-bold">大卡</span>
                </span>

                {card.items.length > 1 && (
                  <button
                    type="button"
                    aria-label={`移除${item.title}`}
                    disabled={submitting}
                    onClick={() => handleRemoveItem(item.id)}
                    className="pressable grid h-7 w-7 shrink-0 place-items-center rounded-full text-[var(--text-secondary)] hover:bg-[var(--bg-elevated)]"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>

              {isEditing && (
                <div className="mt-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-2.5">
                  <PortionInput
                    value={editingGramsStr}
                    onChange={(v) => handleGramsChange(item, v)}
                    servings={servings}
                    preferUnit={servings.length > 0}
                    ariaLabel={`${item.title}份量`}
                  />
                </div>
              )}
            </li>
          );
        })}
      </ul>

      {/* 主操作按钮 */}
      <button
        type="button"
        disabled={submitting}
        onClick={() => void handleConfirm()}
        className="cta-primary pressable mt-3 flex w-full items-center justify-center gap-1.5 rounded-full py-2.5 text-[13.5px] font-bold disabled:opacity-50"
      >
        <Check className="h-4 w-4" strokeWidth={2.5} />
        {submitting ? "正在入账…" : offset === -1 ? "记入昨日" : "记入今日"}
      </button>
    </div>
  );
}
