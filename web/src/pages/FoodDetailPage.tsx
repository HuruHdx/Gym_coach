import { useEffect, useMemo, useState } from "react";
import { useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { motion } from "framer-motion";
import NumberFlow from "@number-flow/react";
import { BackButton, goBackOr } from "../components/BackButton";
import { MacroRing } from "../components/nutrition/MacroRing";
import { PortionInput } from "../components/nutrition/PortionInput";
import { feedbackError, PageState, toast } from "../feedback";
import { resolveFoodServings } from "../lib/foodServings";
import { hapticLight } from "../lib/native";
import {
  batchCreateMeals,
  defaultMealTypeByHour,
  fetchFoodDetail,
  formatDateKeyLabel,
  invalidateNutritionKeys,
  newClientBatchId,
  resolveFoodImageUrl,
  todayCnDateKey,
} from "../lib/nutritionApi";
import { appendFoodToPlanPickerCart } from "../store/foodsLibraryState";
import {
  COOK_STATE_LABELS,
  MEAL_TYPE_LABELS,
  type MealType,
} from "../types";

const MEAL_ORDER: MealType[] = ["breakfast", "lunch", "dinner", "snack"];
const SPRING = { type: "spring" as const, stiffness: 420, damping: 32 };

type LocState = { date?: string; mealType?: MealType; pickForPlan?: boolean };

function asMealType(raw: unknown): MealType | null {
  if (raw === "breakfast" || raw === "lunch" || raw === "dinner" || raw === "snack") {
    return raw;
  }
  return null;
}

function round1(n: number): string {
  const v = Math.round(n * 10) / 10;
  return Number.isInteger(v) ? String(v) : v.toFixed(1);
}

export function FoodDetailPage() {
  const { id: rawId = "" } = useParams();
  const foodId = Number(rawId);
  const validId = Number.isFinite(foodId) && foodId > 0;
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams] = useSearchParams();
  const qc = useQueryClient();
  const locState = (location.state ?? {}) as LocState;
  const todayKey = todayCnDateKey();

  const rawDate = locState.date || searchParams.get("date") || todayKey;
  const logDate = /^\d{4}-\d{2}-\d{2}$/.test(rawDate) ? rawDate : todayKey;
  const pickForPlan = Boolean(locState.pickForPlan || searchParams.get("pickFor") === "plan");
  const [mealType, setMealType] = useState<MealType>(
    () => asMealType(locState.mealType || searchParams.get("meal")) || defaultMealTypeByHour(),
  );
  const [gramsStr, setGramsStr] = useState("100");

  const grams = useMemo(() => {
    const n = Number(gramsStr);
    if (!Number.isFinite(n) || n <= 0) return 0;
    return Math.min(5000, n);
  }, [gramsStr]);

  const {
    data: food,
    isLoading,
    isError,
    refetch,
  } = useQuery({
    queryKey: ["nutrition-food", foodId],
    queryFn: () => fetchFoodDetail(foodId),
    enabled: validId,
  });

  const servingsInfo = useMemo(() => resolveFoodServings(food), [food]);

  useEffect(() => {
    if (!food) return;
    if (servingsInfo.preferUnit && servingsInfo.units[0]) {
      setGramsStr(String(servingsInfo.units[0].grams));
    } else {
      setGramsStr("100");
    }
  }, [food?.id, servingsInfo.preferUnit, servingsInfo.units]);

  const logMut = useMutation({
    mutationFn: () => {
      if (!food) throw new Error("食物未加载");
      if (!(grams > 0 && grams <= 5000)) throw new Error("克数需在 1～5000");
      return batchCreateMeals({
        log_date: logDate,
        client_batch_id: newClientBatchId("food"),
        items: [{ meal_type: mealType, food_id: food.id, grams }],
      });
    },
    onSuccess: () => {
      void hapticLight();
      toast.ok("已记入");
      invalidateNutritionKeys(qc, logDate);
      goBackOr(navigate, "/nutrition");
    },
    onError: (e) => toast.err(feedbackError(e)),
  });

  const factor = grams > 0 ? grams / 100 : 0;
  const scaledKcal = food ? Math.round(food.kcal * factor) : 0;
  const scaledP = food ? round1(food.protein_g * factor) : "0";
  const scaledC = food ? round1(food.carb_g * factor) : "0";
  const scaledF = food ? round1(food.fat_g * factor) : "0";
  const dateCtaLabel = formatDateKeyLabel(logDate, todayKey);
  const src = resolveFoodImageUrl(food?.icon_url);
  const cookLabel = food?.cook_state
    ? COOK_STATE_LABELS[food.cook_state] || food.cook_state
    : null;
  const aliases = (food?.aliases || []).filter(Boolean).join("、");

  if (!validId) {
    return (
      <div className="flex min-h-full flex-col px-4 pt-3">
        <BackButton variant="glass" to="/nutrition" />
        <PageState kind="error" title="食物不存在" />
      </div>
    );
  }

  if (isLoading) {
    return (
      <div className="flex min-h-full flex-col px-4 pt-3">
        <BackButton variant="glass" to="/nutrition" />
        <PageState kind="loading" title="加载食物…" />
      </div>
    );
  }

  if (isError || !food) {
    return (
      <div className="flex min-h-full flex-col px-4 pt-3">
        <BackButton variant="glass" to="/nutrition" />
        <PageState
          kind="error"
          title="加载失败"
          action={
            <button
              type="button"
              className="pressable text-[13px] font-bold text-accent-text"
              onClick={() => void refetch()}
            >
              重试
            </button>
          }
        />
      </div>
    );
  }

  const extraRows = [
    {
      label: "膳食纤维",
      value: `${round1(food.fiber_g ?? 0)}g`,
      hide: food.fiber_g == null,
    },
    { label: "GI", value: String(food.gi), hide: food.gi == null },
    {
      label: "钠",
      value: `${Math.round(food.sodium_mg ?? 0)}mg`,
      hide: food.sodium_mg == null,
    },
  ].filter((r) => !r.hide);

  return (
    <div className="flex min-h-full flex-col pb-[max(20px,env(safe-area-inset-bottom))]">
      <header className="sticky top-0 z-20 flex items-center gap-2.5 bg-[var(--bg-canvas)] px-4 pb-2.5 pt-3">
        <BackButton variant="glass" to="/nutrition" />
        <h1 className="truncate font-display text-[17px] font-bold tracking-tight">
          {food.name_zh}
        </h1>
      </header>

      <div className="flex flex-1 flex-col gap-3 px-4 pt-1">
        <section className="hero-glass relative overflow-hidden rounded-2xl p-4">
          <div
            className="pointer-events-none absolute -right-8 -top-10 h-36 w-36 rounded-full"
            style={{
              background: "radial-gradient(circle, var(--accent-glow) 0%, transparent 72%)",
            }}
            aria-hidden
          />
          <div className="relative flex items-center gap-3">
            <span className="grid h-[80px] w-[80px] shrink-0 place-items-center overflow-hidden rounded-2xl bg-[var(--surface-control)]">
              {src ? (
                <img
                  src={src}
                  alt=""
                  className={
                    food.custom_image_url
                      ? "h-full w-full object-cover"
                      : "h-[68px] w-[68px] object-contain"
                  }
                />
              ) : (
                <span className="text-[13px] font-bold text-muted">食</span>
              )}
            </span>
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-1.5">
                <h2 className="truncate font-display text-[18px] font-extrabold text-ink">
                  {food.name_zh}
                </h2>
                {cookLabel ? (
                  <span className="shrink-0 rounded-md border border-[var(--border-subtle)] px-1.5 py-0.5 text-[10px] font-bold text-muted">
                    {cookLabel}
                  </span>
                ) : null}
              </div>
              {aliases ? (
                <p className="mt-0.5 truncate text-[11px] text-muted">{aliases}</p>
              ) : null}
              <p className="mt-0.5 text-[11px] text-muted">{food.category}</p>
            </div>
            <MacroRing
              carbs={food.carb_g}
              protein={food.protein_g}
              fat={food.fat_g}
              centerValue={food.kcal}
              size={88}
            />
          </div>
        </section>

        {/* 紧凑每 100g 营养一览（不与下方份量记入卡重叠） */}
        <section className="smoked-glass overflow-hidden rounded-2xl px-3.5 py-3">
          <p className="text-[11px] font-bold text-muted">每 100g 营养参考</p>
          <div className="mt-2 grid grid-cols-4 gap-2 text-center">
            <div>
              <p className="text-[10.5px] text-muted">热量</p>
              <p className="num mt-0.5 text-[14px] font-extrabold text-ink">
                {Math.round(food.kcal)}
                <span className="ml-0.5 text-[9.5px] font-normal text-muted">kcal</span>
              </p>
            </div>
            <div>
              <p className="text-[10.5px] text-muted">蛋白质</p>
              <p className="num mt-0.5 text-[14px] font-extrabold text-ink">
                {round1(food.protein_g)}
                <span className="ml-0.5 text-[10px] font-normal text-muted">g</span>
              </p>
            </div>
            <div>
              <p className="text-[10.5px] text-muted">碳水</p>
              <p className="num mt-0.5 text-[14px] font-extrabold text-ink">
                {round1(food.carb_g)}
                <span className="ml-0.5 text-[10px] font-normal text-muted">g</span>
              </p>
            </div>
            <div>
              <p className="text-[10.5px] text-muted">脂肪</p>
              <p className="num mt-0.5 text-[14px] font-extrabold text-ink">
                {round1(food.fat_g)}
                <span className="ml-0.5 text-[10px] font-normal text-muted">g</span>
              </p>
            </div>
          </div>
          {extraRows.length > 0 ? (
            <div className="mt-2.5 flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-[var(--border-subtle)] pt-2 text-[11px]">
              {extraRows.map((r) => (
                <span key={r.label} className="text-muted">
                  {r.label}{" "}
                  <strong className="num font-bold text-[var(--text-primary)]">{r.value}</strong>
                </span>
              ))}
            </div>
          ) : null}
        </section>

        {/* 正常流式布局的极简份量与记入卡 */}
        <section className="smoked-glass rounded-[22px] p-4">
          <div className="flex items-baseline justify-between gap-3">
            <p className="text-[12px] font-bold text-muted">输入份量</p>
            <div className="text-right">
              <p className="num text-[17px] font-extrabold leading-none text-ink">
                <NumberFlow value={scaledKcal} />
                <span className="ml-0.5 text-[11px] font-semibold text-muted">kcal</span>
              </p>
              <p className="num mt-1 text-[11px] font-semibold text-muted">
                蛋 {scaledP}g · 碳 {scaledC}g · 脂 {scaledF}g
              </p>
            </div>
          </div>

          <div className="mt-3">
            <PortionInput
              key={food.id}
              value={gramsStr}
              onChange={setGramsStr}
              servings={servingsInfo.units}
              preferUnit={servingsInfo.preferUnit}
              ariaLabel="输入份量"
            />
          </div>

          {!pickForPlan ? (
            <>
              <p className="mt-4 text-[11px] font-bold text-muted">添加到餐次</p>
              <div className="mt-1.5 grid grid-cols-4 gap-1 rounded-full border border-[var(--border-subtle)] bg-[var(--surface-subtle)] p-0.5">
                {MEAL_ORDER.map((mt) => (
                  <button
                    key={mt}
                    type="button"
                    onClick={() => {
                      void hapticLight();
                      setMealType(mt);
                    }}
                    className="relative rounded-full py-1.5 text-[12px] font-bold"
                  >
                    {mealType === mt ? (
                      <motion.span
                        layoutId="food-detail-meal-type"
                        className="smoked-glass absolute inset-0 rounded-full"
                        transition={SPRING}
                      />
                    ) : null}
                    <span
                      className={`relative z-10 ${
                        mealType === mt ? "text-accent-text" : "text-[var(--text-secondary)]"
                      }`}
                    >
                      {MEAL_TYPE_LABELS[mt]}
                    </span>
                  </button>
                ))}
              </div>
            </>
          ) : null}
          <button
            type="button"
            disabled={(!pickForPlan && logMut.isPending) || grams <= 0}
            onClick={() => {
              if (pickForPlan) {
                void hapticLight();
                appendFoodToPlanPickerCart(
                  {
                    key: `f-${food.id}`,
                    food_id: food.id,
                    food_name: food.name_zh,
                    grams,
                    kcal_per_100: food.kcal,
                    protein_per_100: food.protein_g,
                    carb_per_100: food.carb_g,
                    fat_per_100: food.fat_g,
                    icon_url: food.icon_url,
                  },
                  mealType,
                  logDate,
                );
                toast.ok(`已加入${MEAL_TYPE_LABELS[mealType]}待选`);
                goBackOr(
                  navigate,
                  `/nutrition/foods?pickFor=plan&meal=${encodeURIComponent(mealType)}`,
                );
                return;
              }
              logMut.mutate();
            }}
            className="cta-primary pressable mt-4 w-full rounded-full py-3.5 text-[14px] font-extrabold text-[var(--accent-ink)] disabled:opacity-50"
          >
            {pickForPlan
              ? `加入食谱 · ${MEAL_TYPE_LABELS[mealType]}待选`
              : logMut.isPending
                ? "记入中…"
                : `记入${dateCtaLabel} · ${MEAL_TYPE_LABELS[mealType]}`}
          </button>
        </section>
      </div>
    </div>
  );
}
