import { useEffect, useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Drawer } from "vaul";
import NumberFlow from "@number-flow/react";
import {
  BookOpen,
  ClipboardList,
  Edit3,
  PenLine,
  Plus,
  Trash2,
  X,
} from "lucide-react";
import { BackButton, goBackOr } from "../components/BackButton";
import {
  MACRO_COLOR_CARBS,
  MACRO_COLOR_FAT,
  MACRO_COLOR_PROTEIN,
} from "../components/nutrition/MacroRing";
import { PortionInput } from "../components/nutrition/PortionInput";
import { feedbackError, toast } from "../feedback";
import { api } from "../lib/api";
import { resolveFoodServings } from "../lib/foodServings";
import { hapticLight } from "../lib/native";
import { useVisualViewportBottom } from "../lib/useVisualViewportBottom";
import {
  applyPreset,
  batchCreateMeals,
  createPreset,
  deletePreset,
  fetchNutritionDay,
  fetchPresets,
  formatDateKeyLabel,
  invalidateNutritionKeys,
  newClientBatchId,
  presetMealTypes,
  todayCnDateKey,
  updatePreset,
} from "../lib/nutritionApi";
import {
  deleteDayMealPlan,
  loadDayMealPlans,
  migrateLocalDayPlansToBackend,
  upsertDayMealPlan,
  useNutritionPlanDraftStore,
  type DayMealPlan,
  type MealPlanEntry,
} from "../store/nutritionPlansStore";
import { MEAL_TYPE_LABELS, type MealPresetOut, type MealType } from "../types";

const MEAL_ORDER: MealType[] = ["breakfast", "lunch", "dinner", "snack"];

function round1(n: number): string {
  const v = Math.round(n * 10) / 10;
  return Number.isInteger(v) ? String(v) : v.toFixed(1);
}

function pct(val: number, target?: number | null): number {
  if (target == null || target <= 0) return 0;
  return Math.min(100, Math.max(0, (val / target) * 100));
}

/**
 * 独立页：我的食谱（整日饮食模板 + 单餐常吃组合统一管理，支持新建/编辑/一键应用）
 */
export function NutritionPlansPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const qc = useQueryClient();
  const todayKey = todayCnDateKey();
  const paramDate = searchParams.get("date");
  const targetDate =
    paramDate && /^\d{4}-\d{2}-\d{2}$/.test(paramDate) ? paramDate : todayKey;

  const { data: me } = useQuery({
    queryKey: ["me"],
    queryFn: () => api<{ id: number }>("/api/auth/me"),
  });
  const userId = me?.id ?? null;

  const [dayPlans, setDayPlans] = useState<DayMealPlan[]>(() => loadDayMealPlans(userId));
  const [migratingLocal, setMigratingLocal] = useState(false);
  useEffect(() => {
    const initial = loadDayMealPlans(userId);
    setDayPlans(initial);
    if (userId == null || initial.length === 0) return;
    let active = true;
    setMigratingLocal(true);
    void migrateLocalDayPlansToBackend(userId)
      .then((changed) => {
        if (!active) return;
        setDayPlans(loadDayMealPlans(userId));
        if (changed) {
          invalidateNutritionKeys(qc, targetDate);
        }
      })
      .finally(() => {
        if (active) setMigratingLocal(false);
      });
    return () => {
      active = false;
    };
  }, [userId, qc, targetDate]);

  const { data: presets = [], isLoading: presetsLoading } = useQuery({
    queryKey: ["nutrition-presets"],
    queryFn: () => fetchPresets(),
  });

  const startNew = useNutritionPlanDraftStore((s) => s.startNew);
  const startEditDayPlan = useNutritionPlanDraftStore((s) => s.startEditDayPlan);
  const startEditPreset = useNutritionPlanDraftStore((s) => s.startEditPreset);

  const applyDayPlanMut = useMutation({
    mutationFn: (plan: DayMealPlan) =>
      batchCreateMeals({
        log_date: targetDate,
        client_batch_id: newClientBatchId(`dayplan-${plan.id}`),
        items: plan.items.map((it) =>
          it.food_id != null
            ? { meal_type: it.meal_type, food_id: it.food_id, grams: it.grams, source: "preset" }
            : {
                meal_type: it.meal_type,
                food_name: it.food_name,
                grams: it.grams,
                kcal: it.kcal,
                protein_g: it.protein_g,
                carb_g: it.carb_g,
                fat_g: it.fat_g,
                source: "preset",
              },
        ),
      }),
    onSuccess: (_res, plan) => {
      void hapticLight();
      toast.ok(`已将「${plan.name}」铺入${formatDateKeyLabel(targetDate, todayKey)}`);
      invalidateNutritionKeys(qc, targetDate);
      goBackOr(navigate, "/nutrition");
    },
    onError: (e) => toast.err(feedbackError(e)),
  });

  const applyPresetMut = useMutation({
    mutationFn: (preset: MealPresetOut) => {
      const meals = presetMealTypes(preset);
      const multi = meals.length > 1;
      return applyPreset(preset.id, {
        log_date: targetDate,
        // 多餐食谱不覆写 meal_type，单餐统一取解析后的有效餐次
        meal_type: multi ? null : meals[0],
        client_batch_id: newClientBatchId(`preset-${preset.id}`),
      });
    },
    onSuccess: (_res, preset) => {
      void hapticLight();
      const meals = presetMealTypes(preset);
      const multi = meals.length > 1;
      toast.ok(
        multi
          ? `已将「${preset.name}」铺入${formatDateKeyLabel(targetDate, todayKey)}`
          : `已记入${formatDateKeyLabel(targetDate, todayKey)} · ${MEAL_TYPE_LABELS[meals[0]]}`,
      );
      invalidateNutritionKeys(qc, targetDate);
      goBackOr(navigate, "/nutrition");
    },
    onError: (e) => toast.err(feedbackError(e)),
  });

  const deletePresetMut = useMutation({
    mutationFn: (id: number) => deletePreset(id),
    onSuccess: () => {
      void hapticLight();
      toast.ok("已删除组合");
      invalidateNutritionKeys(qc, targetDate);
    },
    onError: (e) => toast.err(feedbackError(e)),
  });

  function handleCreate() {
    void hapticLight();
    startNew();
    navigate(`/nutrition/plans/edit?date=${encodeURIComponent(targetDate)}`);
  }

  function handleEditDayPlan(plan: DayMealPlan) {
    void hapticLight();
    startEditDayPlan(plan);
    navigate(`/nutrition/plans/edit?date=${encodeURIComponent(targetDate)}`);
  }

  function handleEditPreset(preset: MealPresetOut) {
    void hapticLight();
    startEditPreset(preset);
    navigate(
      `/nutrition/plans/edit?date=${encodeURIComponent(targetDate)}&presetId=${preset.id}`,
    );
  }

  const totalPlans = dayPlans.length + presets.length;
  const dateLabel = formatDateKeyLabel(targetDate, todayKey);

  return (
    <div className="flex min-h-full flex-col pb-[max(28px,env(safe-area-inset-bottom))] rise-in">
      <header className="sticky top-0 z-20 flex items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-4 pb-2.5 pt-3">
        <div className="flex items-center gap-2.5">
          <BackButton variant="glass" to="/nutrition" />
          <h1 className="font-display text-[19px] font-extrabold tracking-tight text-[var(--text-primary)]">
            我的食谱
          </h1>
        </div>
        <button
          type="button"
          onClick={handleCreate}
          className="cta-primary pressable inline-flex items-center gap-1 rounded-full px-3.5 py-2 text-[12px] font-extrabold text-[var(--accent-ink)]"
        >
          <Plus size={14} strokeWidth={2.5} />
          新建食谱
        </button>
      </header>

      <div className="flex-1 space-y-4 px-4 pt-3.5">
        {!presetsLoading && totalPlans === 0 ? (
          <div className="smoked-glass mt-4 flex flex-col items-center rounded-[24px] px-6 py-10 text-center">
            <span className="grid h-14 w-14 place-items-center rounded-2xl bg-[var(--surface-control)] text-accent-text">
              <ClipboardList size={26} strokeWidth={1.7} />
            </span>
            <p className="mt-4 text-[16px] font-extrabold text-[var(--text-primary)]">
              定制你的专属食谱
            </p>
            <p className="mt-1.5 text-[12.5px] leading-relaxed text-muted">
              像自建训练计划一样，从食物库挑食材或手写菜品，拼出「工作日减脂日」「高碳日」或单餐常吃套餐，一键铺进今日餐单
            </p>
            <button
              type="button"
              onClick={handleCreate}
              className="cta-primary pressable mt-5 inline-flex items-center gap-1.5 rounded-full px-5 py-3 text-[13px] font-extrabold text-[var(--accent-ink)]"
            >
              <Plus size={15} strokeWidth={2.5} />
              创建第一份食谱
            </button>
          </div>
        ) : null}

        {/* 整日食谱模板 */}
        {dayPlans.length > 0 ? (
          <section className="space-y-2.5">
            <p className="px-0.5 text-[12px] font-bold text-muted">整日食谱模板</p>
            {dayPlans.map((plan) => {
              const totals = plan.items.reduce(
                (acc, it) => ({
                  kcal: acc.kcal + it.kcal,
                  p: acc.p + it.protein_g,
                  c: acc.c + it.carb_g,
                  f: acc.f + it.fat_g,
                }),
                { kcal: 0, p: 0, c: 0, f: 0 },
              );
              const mealsPresent = MEAL_ORDER.filter((mt) =>
                plan.items.some((it) => it.meal_type === mt),
              );
              return (
                <div key={plan.id} className="smoked-glass rounded-[22px] p-3.5">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-[15px] font-extrabold text-[var(--text-primary)]">
                        {plan.name}
                      </p>
                      <div className="mt-1 flex flex-wrap items-center gap-1">
                        {mealsPresent.map((mt) => (
                          <span
                            key={mt}
                            className="rounded-md bg-[var(--surface-control)] px-1.5 py-0.5 text-[10px] font-bold text-[var(--text-secondary)]"
                          >
                            {MEAL_TYPE_LABELS[mt]}
                          </span>
                        ))}
                        <span className="num ml-0.5 text-[11px] text-muted">
                          {plan.items.length} 项
                        </span>
                      </div>
                    </div>
                    <div className="text-right">
                      <p className="num text-[17px] font-extrabold leading-none text-[var(--text-primary)]">
                        {Math.round(totals.kcal)}
                        <span className="ml-0.5 text-[10.5px] font-semibold text-muted">kcal</span>
                      </p>
                    </div>
                  </div>

                  <p className="num mt-2 text-[11px] text-muted">
                    蛋白 {round1(totals.p)}g · 碳水 {round1(totals.c)}g · 脂肪 {round1(totals.f)}g
                  </p>

                  <div className="mt-3 flex items-center gap-2 border-t border-[var(--border-subtle)] pt-2.5">
                    <button
                      type="button"
                      disabled={applyDayPlanMut.isPending || migratingLocal}
                      onClick={() => applyDayPlanMut.mutate(plan)}
                      className="cta-primary pressable flex-1 rounded-full py-2 text-[12px] font-extrabold text-[var(--accent-ink)] disabled:opacity-50"
                    >
                      {migratingLocal ? "同步上云中…" : `一键铺入${dateLabel}`}
                    </button>
                    <button
                      type="button"
                      aria-label="编辑食谱"
                      disabled={migratingLocal}
                      onClick={() => handleEditDayPlan(plan)}
                      className="smoked-glass pressable grid h-8 w-8 place-items-center rounded-full text-[var(--text-secondary)] disabled:opacity-40"
                    >
                      <Edit3 size={14} />
                    </button>
                    <button
                      type="button"
                      aria-label="删除食谱"
                      disabled={migratingLocal}
                      onClick={() => {
                        if (!window.confirm(`删除食谱「${plan.name}」？`)) return;
                        void hapticLight();
                        setDayPlans(deleteDayMealPlan(userId, plan.id));
                        toast.ok("已删除食谱");
                      }}
                      className="smoked-glass pressable grid h-8 w-8 place-items-center rounded-full text-muted disabled:opacity-40"
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                </div>
              );
            })}
          </section>
        ) : null}

        {/* 后端持久化食谱（整日多餐食谱 + 单餐常吃组合） */}
        {presets.length > 0 ? (
          <section className="space-y-2.5">
            <p className="px-0.5 text-[12px] font-bold text-muted">
              {dayPlans.length > 0 ? "云端食谱与组合" : "我的食谱与组合"}
            </p>
            {presets.map((p) => {
              const kcal = Math.round(
                (p.items || []).reduce((s, it) => s + Number(it.kcal || 0), 0),
              );
              const protein = (p.items || []).reduce((s, it) => s + Number(it.protein_g || 0), 0);
              const carb = (p.items || []).reduce((s, it) => s + Number(it.carb_g || 0), 0);
              const fat = (p.items || []).reduce((s, it) => s + Number(it.fat_g || 0), 0);
              const meals = presetMealTypes(p);
              const multi = meals.length > 1;
              const slotLabel = MEAL_TYPE_LABELS[meals[0]];
              const names = (p.items || [])
                .map((it) => it.food_name)
                .filter(Boolean)
                .slice(0, 4)
                .join("、");
              return (
                <div key={p.id} className="smoked-glass rounded-[22px] p-3.5">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-[14.5px] font-extrabold text-[var(--text-primary)]">
                        {p.name}
                      </p>
                      <div className="mt-1 flex flex-wrap items-center gap-1">
                        {meals.map((mt) => (
                          <span
                            key={mt}
                            className="rounded-md bg-[var(--surface-control)] px-1.5 py-0.5 text-[10px] font-bold text-[var(--text-secondary)]"
                          >
                            {MEAL_TYPE_LABELS[mt]}
                          </span>
                        ))}
                        <span className="num ml-0.5 text-[11px] text-muted">
                          {p.items?.length || 0} 项
                        </span>
                      </div>
                      {!multi && names ? (
                        <p className="mt-1 truncate text-[11.5px] text-muted">{names}</p>
                      ) : null}
                    </div>
                    <p className="num shrink-0 text-[16px] font-extrabold text-[var(--text-primary)]">
                      {kcal}
                      <span className="ml-0.5 text-[10.5px] font-semibold text-muted">kcal</span>
                    </p>
                  </div>
                  <p className="num mt-1.5 text-[11px] text-muted">
                    蛋白 {round1(protein)}g · 碳水 {round1(carb)}g · 脂肪 {round1(fat)}g
                  </p>
                  <div className="mt-3 flex items-center gap-2 border-t border-[var(--border-subtle)] pt-2.5">
                    <button
                      type="button"
                      disabled={applyPresetMut.isPending}
                      onClick={() => applyPresetMut.mutate(p)}
                      className="cta-primary pressable flex-1 rounded-full py-2 text-[12px] font-extrabold text-[var(--accent-ink)] disabled:opacity-50"
                    >
                      {multi ? `一键铺入${dateLabel}` : `记入${dateLabel} · ${slotLabel}`}
                    </button>
                    <button
                      type="button"
                      aria-label="编辑食谱"
                      onClick={() => handleEditPreset(p)}
                      className="smoked-glass pressable grid h-8 w-8 place-items-center rounded-full text-[var(--text-secondary)]"
                    >
                      <Edit3 size={14} />
                    </button>
                    <button
                      type="button"
                      aria-label="删除食谱"
                      disabled={deletePresetMut.isPending}
                      onClick={() => {
                        if (!window.confirm(`删除「${p.name}」？`)) return;
                        deletePresetMut.mutate(p.id);
                      }}
                      className="smoked-glass pressable grid h-8 w-8 place-items-center rounded-full text-muted"
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                </div>
              );
            })}
          </section>
        ) : null}
      </div>
    </div>
  );
}

/**
 * 独立页：自定义食谱配餐画布（对标训记自定义计划：顶部实时对标目标 + 四餐分区 + 食物库挑选/手写混搭）
 */
export function NutritionPlanEditorPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const qc = useQueryClient();
  const todayKey = todayCnDateKey();
  const targetDate = searchParams.get("date") || todayKey;
  const presetIdParam = Number(searchParams.get("presetId"));
  const urlPresetId =
    Number.isInteger(presetIdParam) && presetIdParam > 0 ? presetIdParam : null;

  const { data: me } = useQuery({
    queryKey: ["me"],
    queryFn: () => api<{ id: number }>("/api/auth/me"),
  });
  const userId = me?.id ?? null;

  const { data: todayData } = useQuery({
    queryKey: ["nutrition-day", todayKey],
    queryFn: () => fetchNutritionDay(todayKey),
    staleTime: 60_000,
  });

  const source = useNutritionPlanDraftStore((s) => s.source);
  const name = useNutritionPlanDraftStore((s) => s.name);
  const items = useNutritionPlanDraftStore((s) => s.items);
  const startEditPreset = useNutritionPlanDraftStore((s) => s.startEditPreset);
  const setName = useNutritionPlanDraftStore((s) => s.setName);
  const appendItems = useNutritionPlanDraftStore((s) => s.appendItems);
  const updateItemGrams = useNutritionPlanDraftStore((s) => s.updateItemGrams);
  const removeItem = useNutritionPlanDraftStore((s) => s.removeItem);
  const resetDraft = useNutritionPlanDraftStore((s) => s.resetDraft);

  // iOS 后台回收刷新时若带 ?presetId= 且草稿丢失，自动从后端回填，防静默变成新建重复食谱
  const needHydratePreset = Boolean(
    urlPresetId && (source.kind !== "preset" || source.id !== urlPresetId),
  );
  const { data: allPresetsForHydrate } = useQuery({
    queryKey: ["nutrition-presets"],
    queryFn: () => fetchPresets(),
    enabled: needHydratePreset,
  });
  useEffect(() => {
    if (!needHydratePreset || !allPresetsForHydrate) return;
    const found = allPresetsForHydrate.find((p) => p.id === urlPresetId);
    if (found) startEditPreset(found);
  }, [needHydratePreset, allPresetsForHydrate, urlPresetId, startEditPreset]);

  // 库外手写单项抽屉
  const [manualSlot, setManualSlot] = useState<MealType | null>(null);
  const [mName, setMName] = useState("");
  const [mGrams, setMGrams] = useState("100");
  const [mKcal, setMKcal] = useState("");
  const [mP, setMP] = useState("");
  const [mC, setMC] = useState("");
  const [mF, setMF] = useState("");

  // 点击克数胶囊直接精确编辑克重
  const [editGramTarget, setEditGramTarget] = useState<MealPlanEntry | null>(null);
  const [editGramStr, setEditGramStr] = useState("100");

  const gramKbOffset = useVisualViewportBottom(Boolean(editGramTarget));
  const manualKbOffset = useVisualViewportBottom(Boolean(manualSlot));

  const totals = useMemo(() => {
    return items.reduce(
      (acc, it) => ({
        kcal: acc.kcal + it.kcal,
        protein: acc.protein + it.protein_g,
        carbs: acc.carbs + it.carb_g,
        fat: acc.fat + it.fat_g,
      }),
      { kcal: 0, protein: 0, carbs: 0, fat: 0 },
    );
  }, [items]);

  const targets = todayData?.targets;
  const targetKcal = targets?.calorie_target ?? null;
  const kcalDiff = targetKcal != null ? Math.round(targetKcal - totals.kcal) : null;

  const saveMut = useMutation({
    mutationFn: async () => {
      const trimmed = name.trim();
      if (!trimmed) throw new Error("先给食谱起个名字吧");
      if (items.length === 0) throw new Error("请至少添加一项食物");

      const distinctMeals = Array.from(new Set(items.map((it) => it.meal_type)));
      const payload = {
        name: trimmed,
        default_meal_type: distinctMeals[0],
        items: items.map((it) => ({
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
      };

      if (source.kind === "preset") {
        try {
          const updated = await updatePreset(source.id, payload);
          const keptMeals = (updated.items || []).some((it) => Boolean(it.meal_type));
          if (distinctMeals.length > 1 && !keptMeals) {
            if (userId == null) throw new Error("用户信息加载中，请稍后重试");
            // 老后端尚未支持 item.meal_type 时退回本地保底并清理旧单餐行，防双份
            upsertDayMealPlan(userId, { name: trimmed, items });
            await deletePreset(source.id).catch(() => undefined);
            return "day_plan";
          }
          return "preset";
        } catch (err) {
          // 兼容尚未重启到 B-1 新后端（无 PATCH 路由 返回 404/405）
          const msg = err instanceof Error ? err.message : String(err);
          if (!/^(404|405)\b/.test(msg)) throw err;
          if (distinctMeals.length === 1) {
            await createPreset(payload);
            await deletePreset(source.id).catch(() => undefined);
            return "preset";
          }
          if (userId == null) throw new Error("用户信息加载中，请稍后重试");
          upsertDayMealPlan(userId, { name: trimmed, items });
          await deletePreset(source.id).catch(() => undefined);
          return "day_plan";
        }
      }

      const created = await createPreset(payload);
      const keptMeals = (created.items || []).some((it) => Boolean(it.meal_type));
      if (distinctMeals.length > 1 && !keptMeals) {
        if (userId == null) throw new Error("用户信息加载中，请稍后重试");
        // 老后端兜底：清掉缺餐次的行，暂存本地
        await deletePreset(created.id).catch(() => undefined);
        upsertDayMealPlan(userId, {
          id: source.kind === "day_plan" ? source.id : undefined,
          name: trimmed,
          items,
        });
        return "day_plan";
      }
      if (source.kind === "day_plan") {
        deleteDayMealPlan(userId, source.id);
      }
      return "preset";
    },
    onSuccess: () => {
      void hapticLight();
      toast.ok(`已保存「${name.trim()}」`);
      invalidateNutritionKeys(qc, targetDate);
      resetDraft();
      goBackOr(navigate, "/nutrition/plans");
    },
    onError: (e) => toast.err(feedbackError(e)),
  });

  function submitManualItem() {
    if (!manualSlot) return;
    const foodName = mName.trim();
    const grams = Number(mGrams);
    const kcal = Number(mKcal);
    const p = mP.trim() === "" ? 0 : Number(mP);
    const c = mC.trim() === "" ? 0 : Number(mC);
    const f = mF.trim() === "" ? 0 : Number(mF);
    if (!foodName) {
      toast.err("请填写食物名称");
      return;
    }
    if (!Number.isFinite(grams) || !(grams > 0 && grams <= 5000)) {
      toast.err("克数需在 1～5000");
      return;
    }
    if (mKcal.trim() === "" || !Number.isFinite(kcal) || !(kcal >= 0 && kcal <= 10000)) {
      toast.err("请填写有效热量");
      return;
    }
    if (!Number.isFinite(p) || !Number.isFinite(c) || !Number.isFinite(f) || p < 0 || c < 0 || f < 0) {
      toast.err("碳蛋脂需为非负数字");
      return;
    }
    const factor = 100 / grams;
    void hapticLight();
    appendItems(manualSlot, [
      {
        food_id: null,
        food_name: foodName,
        grams,
        kcal_per_100: kcal * factor,
        protein_per_100: p * factor,
        carb_per_100: c * factor,
        fat_per_100: f * factor,
      },
    ]);
    setMName("");
    setMGrams("100");
    setMKcal("");
    setMP("");
    setMC("");
    setMF("");
    setManualSlot(null);
  }

  return (
    <div className="flex min-h-full flex-col pb-[max(32px,env(safe-area-inset-bottom))] rise-in">
      <header className="sticky top-0 z-20 flex items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-4 pb-2.5 pt-3">
        <div className="flex items-center gap-2.5">
          <BackButton variant="glass" to="/nutrition/plans" />
          <h1 className="font-display text-[18px] font-extrabold tracking-tight text-[var(--text-primary)]">
            {source.kind === "new" ? "新建自定义食谱" : "编辑食谱"}
          </h1>
        </div>
        <button
          type="button"
          disabled={saveMut.isPending}
          onClick={() => saveMut.mutate()}
          className="cta-primary pressable rounded-full px-4 py-1.5 text-[12.5px] font-extrabold text-[var(--accent-ink)] disabled:opacity-50"
        >
          {saveMut.isPending ? "保存中…" : "保存"}
        </button>
      </header>

      <div className="flex-1 space-y-3.5 px-4 pt-3">
        {/* 食谱名称 */}
        <label className="smoked-glass flex items-center gap-2 rounded-2xl px-3.5 py-2.5">
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="食谱名称（如：工作日减脂 1800 卡、快手早餐）"
            className="w-full bg-transparent text-[16px] font-bold text-[var(--text-primary)] outline-none placeholder:font-normal placeholder:text-muted"
          />
        </label>

        {/* 吸顶实时「配餐天平」：动态对照每日热量与碳蛋脂目标 */}
        <section className="hero-glass sticky top-[58px] z-10 rounded-[22px] p-3.5">
          <div className="flex items-baseline justify-between gap-2">
            <div className="flex items-baseline gap-1.5">
              <span className="num font-display text-[28px] font-extrabold leading-none text-[var(--text-primary)]">
                <NumberFlow value={Math.round(totals.kcal)} />
              </span>
              <span className="text-[11.5px] font-semibold text-muted">kcal</span>
            </div>
            {kcalDiff != null ? (
              <span
                className={`num rounded-full px-2 py-0.5 text-[11px] font-bold ${
                  kcalDiff < 0
                    ? "bg-[rgb(var(--danger-rgb)/0.14)] text-danger"
                    : "bg-[var(--surface-control)] text-[var(--text-secondary)]"
                }`}
              >
                {kcalDiff >= 0
                  ? `距目标还余 ${kcalDiff} kcal`
                  : `超出目标 ${Math.abs(kcalDiff)} kcal`}
              </span>
            ) : (
              <span className="text-[11px] text-muted">实时汇总</span>
            )}
          </div>

          <div className="mt-2.5 grid grid-cols-3 gap-2.5">
            <BalanceBar
              label="蛋白"
              val={totals.protein}
              target={targets?.protein_target_g}
              color={MACRO_COLOR_PROTEIN}
            />
            <BalanceBar
              label="碳水"
              val={totals.carbs}
              target={targets?.carbs_target_g}
              color={MACRO_COLOR_CARBS}
            />
            <BalanceBar
              label="脂肪"
              val={totals.fat}
              target={targets?.fat_target_g}
              color={MACRO_COLOR_FAT}
            />
          </div>
        </section>

        {/* 四餐分区（只填 1 餐即单餐套餐，填多餐即整日饮食方案） */}
        <div className="space-y-3">
          {MEAL_ORDER.map((mt) => {
            const slotItems = items.filter((it) => it.meal_type === mt);
            const slotKcal = Math.round(slotItems.reduce((s, it) => s + it.kcal, 0));
            return (
              <section key={mt} className="smoked-glass overflow-hidden rounded-[22px]">
                <div className="flex items-center justify-between gap-2 px-3.5 py-2.5">
                  <div className="flex items-baseline gap-2">
                    <h2 className="text-[14.5px] font-extrabold text-[var(--text-primary)]">
                      {MEAL_TYPE_LABELS[mt]}
                    </h2>
                    {slotKcal > 0 ? (
                      <span className="num text-[11.5px] font-semibold text-muted">
                        {slotKcal} kcal
                      </span>
                    ) : null}
                  </div>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => {
                        void hapticLight();
                        setManualSlot(mt);
                      }}
                      className="pressable inline-flex items-center gap-1 rounded-full bg-[var(--surface-control)] px-2.5 py-1 text-[11px] font-bold text-[var(--text-secondary)]"
                    >
                      <PenLine size={11} />
                      手写
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        void hapticLight();
                        navigate(`/nutrition/foods?pickFor=plan&meal=${mt}`);
                      }}
                      className="pressable inline-flex items-center gap-1 rounded-full bg-[rgb(var(--accent-rgb)/0.14)] px-2.5 py-1 text-[11px] font-bold text-accent-text"
                    >
                      <BookOpen size={11} />
                      食物库
                    </button>
                  </div>
                </div>

                {slotItems.length > 0 ? (
                  <div className="divide-y divide-[var(--border-subtle)] border-t border-[var(--border-subtle)] px-3.5">
                    {slotItems.map((it) => (
                      <PlanEntryRow
                        key={it.uid}
                        entry={it}
                        onEditGrams={() => {
                          void hapticLight();
                          setEditGramTarget(it);
                          setEditGramStr(String(Math.round(it.grams * 10) / 10));
                        }}
                        onRemove={() => removeItem(it.uid)}
                      />
                    ))}
                  </div>
                ) : (
                  <p className="border-t border-[var(--border-subtle)] px-3.5 py-2.5 text-[11.5px] text-muted">
                    留空则不包含该餐 · 可从食物库挑选或手写
                  </p>
                )}
              </section>
            );
          })}
        </div>
      </div>

      {/* 精确编辑单条克数抽屉（支持任意键盘直输 + 快捷预设 + 微调） */}
      <Drawer.Root
        open={Boolean(editGramTarget)}
        onOpenChange={(open) => {
          if (!open) setEditGramTarget(null);
        }}
        shouldScaleBackground
        repositionInputs={false}
      >
        <Drawer.Portal>
          <Drawer.Overlay className="fixed inset-0 z-40 bg-[var(--mask)] backdrop-blur-md" />
          <Drawer.Content
            style={
              gramKbOffset > 0
                ? { bottom: gramKbOffset, maxHeight: `calc(100dvh - ${gramKbOffset + 24}px)` }
                : undefined
            }
            className="smoked-glass-float fixed inset-x-0 bottom-0 z-50 mx-auto flex max-h-[84dvh] max-w-md flex-col overflow-y-auto rounded-t-[28px] outline-none"
          >
            <Drawer.Handle className="mx-auto mt-3 h-1 w-10 shrink-0 rounded-full bg-[var(--handle-bg)]" />
            {editGramTarget ? (() => {
              const gVal = Number(editGramStr);
              const safeG = Number.isFinite(gVal) && gVal > 0 ? Math.min(5000, gVal) : 0;
              return (
                <div className="px-5 pb-[max(1.2rem,env(safe-area-inset-bottom))] pt-3" data-vaul-no-drag>
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0 flex-1">
                      <Drawer.Title className="truncate text-[16px] font-extrabold text-[var(--text-primary)]">
                        {editGramTarget.food_name}
                      </Drawer.Title>
                      <Drawer.Description className="num mt-0.5 text-[11.5px] text-muted">
                        {Math.round(editGramTarget.kcal_per_100)} kcal / 100g
                      </Drawer.Description>
                    </div>
                    <div className="text-right">
                      <p className="num text-[18px] font-extrabold leading-none text-ink">
                        <NumberFlow value={Math.round((editGramTarget.kcal_per_100 * safeG) / 100)} />
                        <span className="ml-0.5 text-[11px] font-semibold text-muted">kcal</span>
                      </p>
                      <p className="num mt-1 text-[10.5px] text-muted">
                        蛋 {round1((editGramTarget.protein_per_100 * safeG) / 100)} · 碳{" "}
                        {round1((editGramTarget.carb_per_100 * safeG) / 100)} · 脂{" "}
                        {round1((editGramTarget.fat_per_100 * safeG) / 100)}
                      </p>
                    </div>
                  </div>

                  <div className="mt-4">
                    {(() => {
                      const sv = resolveFoodServings({ food_name: editGramTarget.food_name });
                      return (
                        <PortionInput
                          key={editGramTarget.uid}
                          value={editGramStr}
                          onChange={setEditGramStr}
                          servings={sv.units}
                          preferUnit={sv.preferUnit}
                          ariaLabel="输入份量"
                        />
                      );
                    })()}
                  </div>

                  <button
                    type="button"
                    disabled={safeG <= 0}
                    onClick={() => {
                      void hapticLight();
                      updateItemGrams(editGramTarget.uid, safeG);
                      setEditGramTarget(null);
                    }}
                    className="cta-primary pressable mt-4 w-full rounded-full py-3 text-[13.5px] font-extrabold text-[var(--accent-ink)] disabled:opacity-50"
                  >
                    确认 {Math.round(safeG)}g
                  </button>
                </div>
              );
            })() : null}
          </Drawer.Content>
        </Drawer.Portal>
      </Drawer.Root>

      {/* 手写库外菜品抽屉 */}
      <Drawer.Root
        open={Boolean(manualSlot)}
        onOpenChange={(open) => {
          if (!open) setManualSlot(null);
        }}
        shouldScaleBackground
        repositionInputs={false}
      >
        <Drawer.Portal>
          <Drawer.Overlay className="fixed inset-0 z-40 bg-[var(--mask)] backdrop-blur-md" />
          <Drawer.Content
            style={
              manualKbOffset > 0
                ? { bottom: manualKbOffset, maxHeight: `calc(100dvh - ${manualKbOffset + 24}px)` }
                : undefined
            }
            className="smoked-glass-float fixed inset-x-0 bottom-0 z-50 mx-auto flex max-h-[84dvh] max-w-md flex-col rounded-t-[28px] outline-none"
          >
            <Drawer.Handle className="mx-auto mt-3 h-1 w-10 shrink-0 rounded-full bg-[var(--handle-bg)]" />
            <div className="px-5 pb-2 pt-3">
              <Drawer.Title className="text-[17px] font-semibold text-[var(--text-primary)]">
                手写一项（{manualSlot ? MEAL_TYPE_LABELS[manualSlot] : ""}）
              </Drawer.Title>
              <Drawer.Description className="mt-0.5 text-[12px] text-muted">
                库里没有的自制菜、蛋白棒或食堂固定餐可直接手填加入食谱
              </Drawer.Description>
            </div>
            <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-5 pb-3" data-vaul-no-drag>
              <EditorField
                label="食物名称"
                value={mName}
                onChange={setMName}
                placeholder="如：山姆蛋白棒、公司卤鸡腿"
              />
              <div className="grid grid-cols-2 gap-2.5">
                <EditorField label="份量 g" value={mGrams} onChange={setMGrams} inputMode="decimal" />
                <EditorField
                  label="热量 kcal"
                  value={mKcal}
                  onChange={setMKcal}
                  inputMode="decimal"
                  placeholder="如 260"
                />
              </div>
              <div className="grid grid-cols-3 gap-2">
                <EditorField label="蛋白 g" value={mP} onChange={setMP} inputMode="decimal" placeholder="0" />
                <EditorField label="碳水 g" value={mC} onChange={setMC} inputMode="decimal" placeholder="0" />
                <EditorField label="脂肪 g" value={mF} onChange={setMF} inputMode="decimal" placeholder="0" />
              </div>
            </div>
            <div className="px-5 pb-[max(1rem,env(safe-area-inset-bottom))] pt-2">
              <button
                type="button"
                onClick={submitManualItem}
                className="cta-primary pressable w-full rounded-full py-3 text-[13.5px] font-extrabold text-[var(--accent-ink)]"
              >
                加入{manualSlot ? MEAL_TYPE_LABELS[manualSlot] : "食谱"}
              </button>
            </div>
          </Drawer.Content>
        </Drawer.Portal>
      </Drawer.Root>
    </div>
  );
}

function BalanceBar({
  label,
  val,
  target,
  color,
}: {
  label: string;
  val: number;
  target?: number | null;
  color: string;
}) {
  return (
    <div>
      <div className="flex items-baseline justify-between text-[10.5px]">
        <span className="font-semibold text-muted">{label}</span>
        <span className="num font-bold text-[var(--text-primary)]">
          {Math.round(val)}
          <span className="font-normal text-muted">
            {target != null ? `/${target}` : ""}g
          </span>
        </span>
      </div>
      <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-[var(--line)]">
        <div
          className="h-full rounded-full transition-[width] duration-200"
          style={{ width: `${pct(val, target)}%`, backgroundColor: color }}
        />
      </div>
    </div>
  );
}

function PlanEntryRow({
  entry,
  onEditGrams,
  onRemove,
}: {
  entry: MealPlanEntry;
  onEditGrams: () => void;
  onRemove: () => void;
}) {
  return (
    <div className="flex items-center gap-2.5 py-2.5">
      <div className="min-w-0 flex-1">
        <p className="truncate text-[13.5px] font-bold text-[var(--text-primary)]">
          {entry.food_name}
        </p>
        <p className="num mt-0.5 text-[10.5px] text-muted">
          {Math.round(entry.kcal)} kcal · 蛋 {round1(entry.protein_g)} · 碳 {round1(entry.carb_g)} · 脂{" "}
          {round1(entry.fat_g)}
        </p>
      </div>
      <div className="flex shrink-0 items-center gap-1.5">
        <button
          type="button"
          onClick={onEditGrams}
          aria-label="修改克数"
          className="num pressable min-w-[54px] rounded-full bg-[rgb(var(--accent-rgb)/0.14)] px-2.5 py-1 text-center text-[12px] font-bold text-accent-text"
        >
          {Math.round(entry.grams)}g
        </button>
        <button
          type="button"
          aria-label="删除"
          onClick={() => {
            void hapticLight();
            onRemove();
          }}
          className="pressable grid h-7 w-7 place-items-center rounded-full text-muted"
        >
          <X size={14} />
        </button>
      </div>
    </div>
  );
}

function EditorField({
  label,
  value,
  onChange,
  placeholder,
  inputMode,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  inputMode?: React.HTMLAttributes<HTMLInputElement>["inputMode"];
}) {
  return (
    <label className="block">
      <span className="text-[11px] font-bold text-muted">{label}</span>
      <input
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        inputMode={inputMode}
        className="smoked-glass num mt-1 w-full rounded-xl px-3 py-2.5 text-[16px] text-[var(--text-primary)] outline-none placeholder:text-muted"
      />
    </label>
  );
}
