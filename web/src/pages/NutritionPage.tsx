import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion } from "framer-motion";
import { Drawer } from "vaul";
import NumberFlow from "@number-flow/react";
import {
  Apple,
  BarChart3,
  BookmarkPlus,
  ChevronLeft,
  ChevronRight,
  ClipboardList,
  Coffee,
  Droplets,
  Edit3,
  Moon,
  PenLine,
  Plus,
  Search,
  SlidersHorizontal,
  Sparkles,
  Sun,
  Trash2,
  Utensils,
} from "lucide-react";
import { CalorieDonutGauge } from "../components/nutrition/CalorieDonutGauge";
import { CustomMealDrawer } from "../components/nutrition/CustomMealDrawer";
import {
  MACRO_COLOR_CARBS,
  MACRO_COLOR_FAT,
  MACRO_COLOR_PROTEIN,
} from "../components/nutrition/MacroRing";
import { PortionInput } from "../components/nutrition/PortionInput";
import { WaterLogDrawer } from "../components/nutrition/WaterLogDrawer";
import { feedbackError, PageState, toast } from "../feedback";
import { api } from "../lib/api";
import { resolveFoodServings } from "../lib/foodServings";
import { hapticLight } from "../lib/native";
import { useVisualViewportBottom } from "../lib/useVisualViewportBottom";
import {
  applyPreset,
  batchCreateMeals,
  createPreset,
  defaultMealTypeByHour,
  deleteMealEntry,
  deletePreset,
  fetchNutritionDay,
  fetchNutritionSummary,
  fetchPresets,
  formatDateKeyLabel,
  invalidateNutritionKeys,
  patchMealEntry,
  patchNutritionTargets,
  presetMealTypes,
  resolveFoodImageUrl,
  shiftDateKey,
  todayCnDateKey,
  updateWater,
  newClientBatchId,
} from "../lib/nutritionApi";
import {
  deleteDayMealPlan,
  loadDayMealPlans,
  migrateLocalDayPlansToBackend,
  useNutritionPlanDraftStore,
  type DayMealPlan,
} from "../store/nutritionPlansStore";
import {
  MEAL_TYPE_LABELS,
  type MealEntryOut,
  type MealGroupOut,
  type MealPresetOut,
  type MealType,
  type NutritionDayOut,
} from "../types";

const MEAL_ORDER: MealType[] = ["breakfast", "lunch", "dinner", "snack"];
const LOOKBACK_DAYS = 30;
const SPRING = { type: "spring" as const, stiffness: 420, damping: 32 };

const MEAL_ICONS: Record<MealType, ReactNode> = {
  breakfast: <Coffee size={18} strokeWidth={1.8} />,
  lunch: <Sun size={18} strokeWidth={1.8} />,
  dinner: <Moon size={18} strokeWidth={1.8} />,
  snack: <Apple size={18} strokeWidth={1.8} />,
};

function asMealType(raw: string | undefined | null): MealType {
  if (raw === "breakfast" || raw === "lunch" || raw === "dinner" || raw === "snack") {
    return raw;
  }
  return "snack";
}

function emptyGroup(mt: MealType): MealGroupOut {
  return {
    meal_type: mt,
    subtotal_kcal: 0,
    subtotal_protein_g: 0,
    subtotal_carb_g: 0,
    subtotal_fat_g: 0,
    entries: [],
  };
}

function groupOf(day: NutritionDayOut | undefined, mt: MealType): MealGroupOut {
  return day?.meals.find((g) => g.meal_type === mt) ?? emptyGroup(mt);
}

function barPct(consumed: number, target?: number | null): number {
  if (target == null || target <= 0) return 0;
  return Math.min(100, Math.max(0, (consumed / target) * 100));
}

function round1(n: number): string {
  const v = Math.round(n * 10) / 10;
  return Number.isInteger(v) ? String(v) : v.toFixed(1);
}

function weekdayZh(dateKey: string): string {
  const [y, m, d] = dateKey.split("-").map(Number);
  return ["日", "一", "二", "三", "四", "五", "六"][new Date(Date.UTC(y, m - 1, d)).getUTCDay()];
}

function dayNumber(dateKey: string): string {
  return String(Number(dateKey.split("-")[2] || "0"));
}

function monthLabel(dateKey: string): string {
  const [, m] = dateKey.split("-").map(Number);
  return `${m}月`;
}

export function NutritionPage() {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const today = todayCnDateKey();
  const minDate = shiftDateKey(today, -LOOKBACK_DAYS);
  const minWindowEnd = shiftDateKey(minDate, 6);

  const [selectedDate, setSelectedDate] = useState(today);
  const [windowEndDate, setWindowEndDate] = useState(today);
  const [sectionTab, setSectionTab] = useState<"meals" | "plans">("meals");
  const [targetsOpen, setTargetsOpen] = useState(false);
  const [customOpen, setCustomOpen] = useState(false);
  const [editEntry, setEditEntry] = useState<MealEntryOut | null>(null);
  const [savePresetGroup, setSavePresetGroup] = useState<MealGroupOut | null>(null);
  const [presetName, setPresetName] = useState("");

  const [calDraft, setCalDraft] = useState("");
  const [pDraft, setPDraft] = useState("");
  const [cDraft, setCDraft] = useState("");
  const [fDraft, setFDraft] = useState("");
  const [wDraft, setWDraft] = useState("");

  const [editGrams, setEditGrams] = useState("");
  const [editMeal, setEditMeal] = useState<MealType>("lunch");

  const startNewPlan = useNutritionPlanDraftStore((s) => s.startNew);
  const startEditDayPlan = useNutritionPlanDraftStore((s) => s.startEditDayPlan);
  const startEditPreset = useNutritionPlanDraftStore((s) => s.startEditPreset);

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
    if (userId == null || sectionTab !== "plans" || initial.length === 0) return;
    let active = true;
    setMigratingLocal(true);
    void migrateLocalDayPlansToBackend(userId)
      .then((changed) => {
        if (!active) return;
        setDayPlans(loadDayMealPlans(userId));
        if (changed) {
          invalidateNutritionKeys(qc, selectedDate);
        }
      })
      .finally(() => {
        if (active) setMigratingLocal(false);
      });
    return () => {
      active = false;
    };
  }, [userId, sectionTab, qc, selectedDate]);

  const {
    data: day,
    isLoading,
    isError,
    refetch,
  } = useQuery({
    queryKey: ["nutrition-day", selectedDate],
    queryFn: () => fetchNutritionDay(selectedDate),
    placeholderData: (prev) => prev,
  });

  // 复用近 30 天汇总给顶部 7 日条标记真实记录圆点
  const { data: monthSummary } = useQuery({
    queryKey: ["nutrition-summary", "month", today],
    queryFn: () => fetchNutritionSummary("month", today),
    staleTime: 60_000,
  });

  const { data: presets = [] } = useQuery({
    queryKey: ["nutrition-presets"],
    queryFn: () => fetchPresets(),
    enabled: sectionTab === "plans",
  });

  const loggedDates = useMemo(() => {
    const set = new Set<string>();
    for (const pt of monthSummary?.daily ?? []) {
      if (pt.entry_count > 0) set.add(pt.date);
    }
    if (day && day.meals.some((g) => g.entries.length > 0)) {
      set.add(day.date);
    }
    return set;
  }, [monthSummary?.daily, day]);

  const stripDays = useMemo(() => {
    const list: string[] = [];
    for (let i = 6; i >= 0; i--) {
      list.push(shiftDateKey(windowEndDate, -i));
    }
    return list;
  }, [windowEndDate]);

  useEffect(() => {
    if (!targetsOpen || !day) return;
    const t = day.targets;
    setCalDraft(t.calorie_target != null ? String(t.calorie_target) : "");
    setPDraft(t.protein_target_g != null ? String(t.protein_target_g) : "");
    setCDraft(t.carbs_target_g != null ? String(t.carbs_target_g) : "");
    setFDraft(t.fat_target_g != null ? String(t.fat_target_g) : "");
    setWDraft(String(t.water_target_ml || 2000));
  }, [targetsOpen, day]);

  const targetsKbOffset = useVisualViewportBottom(targetsOpen);
  const editEntryKbOffset = useVisualViewportBottom(Boolean(editEntry));
  const savePresetKbOffset = useVisualViewportBottom(Boolean(savePresetGroup));

  useEffect(() => {
    if (!editEntry) return;
    setEditGrams(String(Math.round(editEntry.grams * 10) / 10));
    setEditMeal(asMealType(editEntry.meal_type));
  }, [editEntry]);

  const [waterDrawerOpen, setWaterDrawerOpen] = useState(false);
  const waterMut = useMutation({
    mutationFn: (payload: { delta_ml?: number; set_ml?: number }) =>
      updateWater({ log_date: selectedDate, ...payload }),
    onSuccess: () => {
      void hapticLight();
      invalidateNutritionKeys(qc, selectedDate);
    },
    onError: (e) => toast.err(feedbackError(e)),
  });

  const targetsMut = useMutation({
    mutationFn: patchNutritionTargets,
    onSuccess: () => {
      void hapticLight();
      toast.ok("目标已更新");
      invalidateNutritionKeys(qc, selectedDate);
      void qc.invalidateQueries({ queryKey: ["profile"] });
      setTargetsOpen(false);
    },
    onError: (e) => toast.err(feedbackError(e)),
  });

  const patchEntryMut = useMutation({
    mutationFn: ({ id, grams, meal_type }: { id: number; grams: number; meal_type: MealType }) =>
      patchMealEntry(id, { grams, meal_type }),
    onSuccess: () => {
      void hapticLight();
      toast.ok("已更新");
      invalidateNutritionKeys(qc, selectedDate);
      setEditEntry(null);
    },
    onError: (e) => toast.err(feedbackError(e)),
  });

  const deleteEntryMut = useMutation({
    mutationFn: (id: number) => deleteMealEntry(id),
    onSuccess: () => {
      void hapticLight();
      toast.ok("已删除");
      invalidateNutritionKeys(qc, selectedDate);
      setEditEntry(null);
    },
    onError: (e) => toast.err(feedbackError(e)),
  });

  const createPresetMut = useMutation({
    mutationFn: () => {
      const group = savePresetGroup;
      if (!group || group.entries.length === 0) throw new Error("这一餐还没有记录");
      const name = presetName.trim();
      if (!name) throw new Error("请填写组合名称");
      return createPreset({
        name,
        default_meal_type: asMealType(group.meal_type),
        items: group.entries.map((e) => ({
          food_id: e.food_id ?? null,
          food_name: e.food_name,
          grams: e.grams,
          kcal: e.kcal,
          protein_g: e.protein_g,
          carb_g: e.carb_g,
          fat_g: e.fat_g,
          fiber_g: e.fiber_g ?? null,
        })),
      });
    },
    onSuccess: () => {
      void hapticLight();
      toast.ok("已存进我的食谱");
      invalidateNutritionKeys(qc, selectedDate);
      setSavePresetGroup(null);
      setPresetName("");
    },
    onError: (e) => toast.err(feedbackError(e)),
  });

  const applyDayPlanMut = useMutation({
    mutationFn: (plan: DayMealPlan) =>
      batchCreateMeals({
        log_date: selectedDate,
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
      toast.ok(`已将「${plan.name}」铺入${formatDateKeyLabel(selectedDate, today)}`);
      invalidateNutritionKeys(qc, selectedDate);
      setSectionTab("meals");
    },
    onError: (e) => toast.err(feedbackError(e)),
  });

  const applyPresetMut = useMutation({
    mutationFn: (preset: MealPresetOut) => {
      const meals = presetMealTypes(preset);
      const multi = meals.length > 1;
      return applyPreset(preset.id, {
        log_date: selectedDate,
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
          ? `已将「${preset.name}」铺入${formatDateKeyLabel(selectedDate, today)}`
          : `已记入${formatDateKeyLabel(selectedDate, today)} · ${MEAL_TYPE_LABELS[meals[0]]}`,
      );
      invalidateNutritionKeys(qc, selectedDate);
      setSectionTab("meals");
    },
    onError: (e) => toast.err(feedbackError(e)),
  });

  const deletePresetMut = useMutation({
    mutationFn: (id: number) => deletePreset(id),
    onSuccess: () => {
      void hapticLight();
      toast.ok("已删除组合");
      invalidateNutritionKeys(qc, selectedDate);
    },
    onError: (e) => toast.err(feedbackError(e)),
  });

  const canShiftPrev = windowEndDate > minWindowEnd;
  const canShiftNext = windowEndDate < today;
  const isToday = selectedDate === today;
  const consumed = day?.consumed;
  const remaining = day?.remaining;
  const targets = day?.targets;
  const targetsReady = Boolean(targets?.targets_ready);
  const hint = day?.training_hint;
  const defaultMeal = defaultMealTypeByHour();
  const dateLabel = formatDateKeyLabel(selectedDate, today);

  const populatedGroups = useMemo(
    () => MEAL_ORDER.map((mt) => groupOf(day, mt)).filter((g) => g.entries.length > 0),
    [day],
  );

  function shiftStrip(deltaDays: number) {
    void hapticLight();
    const candidate = shiftDateKey(windowEndDate, deltaDays);
    const clamped =
      candidate < minWindowEnd ? minWindowEnd : candidate > today ? today : candidate;
    setWindowEndDate(clamped);
    const winStart = shiftDateKey(clamped, -6);
    if (selectedDate < winStart || selectedDate > clamped) {
      setSelectedDate(clamped);
    }
  }

  function jumpToToday() {
    void hapticLight();
    setSelectedDate(today);
    setWindowEndDate(today);
  }

  function openFoods(mt: MealType) {
    void hapticLight();
    const sp = new URLSearchParams({ date: selectedDate, meal: mt });
    navigate(`/nutrition/foods?${sp.toString()}`);
  }

  function openNewPlanEditor() {
    void hapticLight();
    startNewPlan();
    navigate(`/nutrition/plans/edit?date=${encodeURIComponent(selectedDate)}`);
  }

  function submitTargets(reset = false) {
    if (reset) {
      targetsMut.mutate({ reset: true });
      return;
    }
    const body: Parameters<typeof patchNutritionTargets>[0] = {};
    const cal = Number(calDraft);
    const p = Number(pDraft);
    const c = Number(cDraft);
    const f = Number(fDraft);
    const w = Number(wDraft);
    if (calDraft.trim() && Number.isFinite(cal)) body.calorie_target = Math.round(cal);
    if (pDraft.trim() && Number.isFinite(p)) body.protein_target_g = Math.round(p);
    if (cDraft.trim() && Number.isFinite(c)) body.carbs_target_g = Math.round(c);
    if (fDraft.trim() && Number.isFinite(f)) body.fat_target_g = Math.round(f);
    if (wDraft.trim() && Number.isFinite(w)) body.water_target_ml = Math.round(w);
    if (Object.keys(body).length === 0) {
      toast.err("请至少填写一项");
      return;
    }
    targetsMut.mutate(body);
  }

  function submitEdit() {
    if (!editEntry) return;
    const grams = Number(editGrams);
    if (!(grams > 0 && grams <= 5000)) {
      toast.err("克数需在 1～5000");
      return;
    }
    patchEntryMut.mutate({ id: editEntry.id, grams, meal_type: editMeal });
  }

  return (
    <div className="flex min-h-full flex-col px-4 pb-8 pt-3 rise-in">
      {/* 极简顶栏 */}
      <header className="flex items-center justify-between gap-2">
        <div className="flex items-baseline gap-2">
          <h1 className="font-display text-[26px] font-extrabold tracking-tight text-[var(--text-primary)]">
            饮食
          </h1>
          <span className="num text-[12px] font-semibold text-muted">
            {monthLabel(selectedDate)}
          </span>
          {!isToday ? (
            <button
              type="button"
              onClick={jumpToToday}
              className="smoked-glass pressable rounded-full px-2.5 py-0.5 text-[11px] font-bold text-accent-text"
            >
              回今天
            </button>
          ) : null}
        </div>

        <div className="flex items-center gap-1.5">
          <button
            type="button"
            aria-label="饮食分析"
            onClick={() => {
              void hapticLight();
              navigate("/nutrition/analytics");
            }}
            className="smoked-glass pressable grid h-9 w-9 place-items-center rounded-full text-[var(--text-secondary)]"
          >
            <BarChart3 size={16} strokeWidth={2} />
          </button>
          <button
            type="button"
            aria-label="调整营养目标"
            onClick={() => {
              void hapticLight();
              setTargetsOpen(true);
            }}
            className="smoked-glass pressable grid h-9 w-9 place-items-center rounded-full text-[var(--text-secondary)]"
          >
            <SlidersHorizontal size={15} strokeWidth={2} />
          </button>
        </div>
      </header>

      {/* 顶部 7 日横排切换条 */}
      <div className="mt-2.5 flex items-center gap-0.5">
        <button
          type="button"
          aria-label="前一周"
          disabled={!canShiftPrev}
          onClick={() => shiftStrip(-7)}
          className="pressable grid h-11 w-6 shrink-0 place-items-center rounded-full text-muted disabled:opacity-25"
        >
          <ChevronLeft size={15} />
        </button>

        <div className="grid flex-1 grid-cols-7 gap-0.5">
          {stripDays.map((dateKey) => {
            const active = dateKey === selectedDate;
            const hasLog = loggedDates.has(dateKey);
            const isDayToday = dateKey === today;
            return (
              <button
                key={dateKey}
                type="button"
                onClick={() => {
                  void hapticLight();
                  setSelectedDate(dateKey);
                }}
                className="pressable relative flex flex-col items-center py-1.5"
              >
                {active ? (
                  <motion.span
                    layoutId="nutrition-strip-day"
                    transition={SPRING}
                    className="smoked-glass absolute inset-x-0.5 inset-y-0 rounded-2xl"
                  />
                ) : null}
                <span
                  className={`relative z-10 text-[10px] font-semibold ${
                    active
                      ? "text-accent-text"
                      : isDayToday
                        ? "text-[var(--text-primary)]"
                        : "text-muted"
                  }`}
                >
                  {isDayToday ? "今" : weekdayZh(dateKey)}
                </span>
                <span
                  className={`num relative z-10 mt-0.5 text-[13.5px] font-extrabold leading-tight ${
                    active ? "text-ink" : "text-[var(--text-secondary)]"
                  }`}
                >
                  {dayNumber(dateKey)}
                </span>
                <span
                  aria-hidden
                  className={`relative z-10 mt-1 h-1 w-1 rounded-full ${
                    active
                      ? "bg-[var(--accent-primary)]"
                      : hasLog
                        ? "bg-[var(--text-secondary)] opacity-60"
                        : "bg-transparent"
                  }`}
                />
              </button>
            );
          })}
        </div>

        <button
          type="button"
          aria-label="后一周"
          disabled={!canShiftNext}
          onClick={() => shiftStrip(7)}
          className="pressable grid h-11 w-6 shrink-0 place-items-center rounded-full text-muted disabled:opacity-25"
        >
          <ChevronRight size={15} />
        </button>
      </div>

      {isLoading && !day ? (
        <PageState kind="loading" title="加载饮食…" />
      ) : isError && !day ? (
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
      ) : (
        <>
          {/* 第一视觉 Hero 热量大圆环 + 碳蛋脂 + 教练联动 */}
          <section className="hero-glass mt-3 overflow-hidden rounded-[24px] p-4">
            <div className="flex items-center gap-4">
              <CalorieDonutGauge
                consumed={consumed?.kcal ?? 0}
                target={targets?.calorie_target}
                remaining={remaining?.kcal}
                targetsReady={targetsReady}
                size={134}
              />

              <div className="min-w-0 flex-1 space-y-2.5">
                <MacroBar
                  label="蛋白质"
                  consumed={consumed?.protein_g ?? 0}
                  target={targets?.protein_target_g}
                  color={MACRO_COLOR_PROTEIN}
                />
                <MacroBar
                  label="碳水"
                  consumed={consumed?.carb_g ?? 0}
                  target={targets?.carbs_target_g}
                  color={MACRO_COLOR_CARBS}
                />
                <MacroBar
                  label="脂肪"
                  consumed={consumed?.fat_g ?? 0}
                  target={targets?.fat_target_g}
                  color={MACRO_COLOR_FAT}
                />
              </div>
            </div>

            <div className="mt-3.5 flex items-center justify-between gap-2 border-t border-[var(--border-subtle)] pt-2.5 text-[11px]">
              {!targetsReady ? (
                <Link to="/me/settings" className="truncate font-bold text-accent-text">
                  完善资料解锁每日目标 ›
                </Link>
              ) : (
                <span className="num truncate text-muted">
                  目标 {targets?.calorie_target} kcal
                  {hint?.has_session && hint.sessions?.[0]?.split_label
                    ? ` · 练${hint.sessions[0].split_label}`
                    : ""}
                </span>
              )}
              <button
                type="button"
                onClick={() => {
                  void hapticLight();
                  navigate("/coach");
                }}
                className="pressable inline-flex shrink-0 items-center gap-1 rounded-full bg-[rgb(var(--accent-rgb)/0.14)] px-2.5 py-1 text-[11px] font-bold text-accent-text"
              >
                <Sparkles size={11.5} strokeWidth={2.2} />
                拍照 / 问教练
              </button>
            </div>
          </section>

          {/* 醒目一等入口：伪搜索栏直达食物库 + 右侧手填快记 */}
          <div className="mt-3 flex items-center gap-2">
            <button
              type="button"
              onClick={() => openFoods(defaultMeal)}
              className="smoked-glass pressable flex h-11 min-w-0 flex-1 items-center gap-2.5 rounded-full px-4 text-left"
            >
              <Search size={16} className="shrink-0 text-accent-text" />
              <span className="truncate text-[13px] font-semibold text-[var(--text-secondary)]">
                搜食物库 · 查热量 / 记一餐…
              </span>
            </button>
            <button
              type="button"
              onClick={() => {
                void hapticLight();
                setCustomOpen(true);
              }}
              className="smoked-glass pressable inline-flex h-11 shrink-0 items-center gap-1.5 rounded-full px-3.5 text-[12px] font-bold text-[var(--text-primary)]"
            >
              <PenLine size={14} className="text-muted" />
              快记
            </button>
          </div>

          {/* 极薄饮水胶囊条：点左侧进饮水仪表盘抽屉（杯型/自定义/目标），右侧留 1 秒快捷 ±250 */}
          <section className="smoked-glass mt-2.5 flex items-center gap-2.5 rounded-2xl px-3.5 py-2.5">
            <button
              type="button"
              onClick={() => {
                void hapticLight();
                setWaterDrawerOpen(true);
              }}
              className="pressable flex min-w-0 flex-1 items-center gap-2.5 text-left"
            >
              <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-[var(--surface-control)] text-[var(--done-text)]">
                <Droplets size={15} strokeWidth={2} />
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex items-baseline justify-between gap-2">
                  <span className="inline-flex items-center gap-0.5 text-[12px] font-bold text-ink">
                    饮水
                    <ChevronRight size={12} className="text-muted" />
                  </span>
                  <span className="num text-[12px] font-extrabold text-ink">
                    <NumberFlow value={Math.round(day?.water.ml ?? 0)} />
                    <span className="font-semibold text-muted">
                      {" "}
                      / {day?.water.target_ml ?? 2000} ml
                    </span>
                  </span>
                </div>
                <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-[var(--line)]">
                  <div
                    className="h-full rounded-full bg-[var(--done)] transition-[width] duration-300"
                    style={{ width: `${barPct(day?.water.ml ?? 0, day?.water.target_ml)}%` }}
                  />
                </div>
              </div>
            </button>
            <div className="flex shrink-0 items-center gap-1">
              <button
                type="button"
                aria-label="减少250毫升"
                disabled={waterMut.isPending || (day?.water.ml ?? 0) <= 0}
                onClick={() => waterMut.mutate({ delta_ml: -250 })}
                className="pressable rounded-full border border-[var(--border-subtle)] bg-[var(--surface-control)] px-2 py-1 text-[11px] font-bold text-[var(--text-secondary)] disabled:opacity-35"
              >
                −250
              </button>
              <button
                type="button"
                aria-label="增加250毫升"
                disabled={waterMut.isPending}
                onClick={() => waterMut.mutate({ delta_ml: 250 })}
                className="pressable rounded-full bg-[rgb(var(--done-rgb)/0.16)] px-2.5 py-1 text-[11px] font-bold text-[var(--done-text)] disabled:opacity-35"
              >
                +250
              </button>
            </div>
          </section>

          {/* 训记风无框大字号切换：今日餐单 | 我的食谱 */}
          <div className="mt-5 flex items-end justify-between gap-2 px-0.5">
            <div className="flex items-baseline gap-5">
              {(
                [
                  {
                    key: "meals" as const,
                    label: isToday ? "今日餐单" : `${dateLabel}餐单`,
                  },
                  { key: "plans" as const, label: "我的食谱" },
                ] as const
              ).map((item) => {
                const active = sectionTab === item.key;
                return (
                  <button
                    key={item.key}
                    type="button"
                    onClick={() => {
                      void hapticLight();
                      setSectionTab(item.key);
                    }}
                    className="pressable relative pb-1.5 text-left"
                  >
                    <span
                      className={`transition-all ${
                        active
                          ? "text-[18px] font-extrabold text-[var(--text-primary)]"
                          : "text-[14.5px] font-semibold text-muted"
                      }`}
                    >
                      {item.label}
                    </span>
                    {active ? (
                      <motion.span
                        layoutId="nutrition-section-underline"
                        transition={SPRING}
                        className="absolute bottom-0 left-1/2 h-[3px] w-5 -translate-x-1/2 rounded-full bg-[var(--accent-primary)]"
                      />
                    ) : null}
                  </button>
                );
              })}
            </div>

            {sectionTab === "plans" ? (
              <button
                type="button"
                onClick={openNewPlanEditor}
                className="pressable inline-flex items-center gap-1 pb-1.5 text-[12px] font-bold text-accent-text"
              >
                <Plus size={13} strokeWidth={2.5} />
                新建食谱
              </button>
            ) : (
              <Link
                to={`/nutrition/plans?date=${encodeURIComponent(selectedDate)}`}
                className="pressable pb-1.5 text-[11.5px] font-semibold text-muted"
              >
                全部食谱 ›
              </Link>
            )}
          </div>

          <AnimatePresence mode="wait">
            {sectionTab === "meals" ? (
              <motion.div
                key={`meals-${selectedDate}`}
                initial={{ opacity: 0, y: 6 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -4 }}
                transition={{ duration: 0.16 }}
                className="mt-2.5 space-y-2.5"
              >
                {/* 训记风极轻 4 餐线性快捷条：点哪餐直接带餐次进食物库 */}
                <div className="smoked-glass grid grid-cols-4 rounded-2xl py-2.5">
                  {MEAL_ORDER.map((mt) => {
                    const g = groupOf(day, mt);
                    const hasItems = g.entries.length > 0;
                    return (
                      <button
                        key={mt}
                        type="button"
                        onClick={() => openFoods(mt)}
                        className="pressable flex flex-col items-center justify-center gap-1 px-1"
                      >
                        <span
                          className={
                            hasItems
                              ? "text-accent-text"
                              : "text-[var(--text-primary)] opacity-80"
                          }
                        >
                          {MEAL_ICONS[mt]}
                        </span>
                        <span className="text-[11.5px] font-bold text-[var(--text-primary)]">
                          {MEAL_TYPE_LABELS[mt]}
                        </span>
                        <span className="num text-[10px] font-semibold text-muted">
                          {hasItems ? `${Math.round(g.subtotal_kcal)} kcal` : "+ 记录"}
                        </span>
                      </button>
                    );
                  })}
                </div>

                {/* 只展开已有记录的餐次卡，空餐次不堆重框 */}
                {populatedGroups.length > 0 ? (
                  populatedGroups.map((group) => {
                    const mt = asMealType(group.meal_type);
                    return (
                      <section key={mt} className="smoked-glass overflow-hidden rounded-[22px]">
                        <div className="flex items-center justify-between gap-2 px-3.5 py-2.5">
                          <div className="flex items-baseline gap-2">
                            <h2 className="text-[15px] font-extrabold text-ink">
                              {MEAL_TYPE_LABELS[mt]}
                            </h2>
                            <span className="num text-[11.5px] font-semibold text-muted">
                              {Math.round(group.subtotal_kcal)} kcal
                            </span>
                          </div>
                          <div className="flex items-center gap-1.5">
                            <button
                              type="button"
                              aria-label={`把${MEAL_TYPE_LABELS[mt]}存为常吃`}
                              onClick={() => {
                                void hapticLight();
                                setPresetName("");
                                setSavePresetGroup(group);
                              }}
                              className="pressable grid h-7 w-7 place-items-center rounded-full bg-[var(--surface-control)] text-muted"
                            >
                              <BookmarkPlus size={14} />
                            </button>
                            <button
                              type="button"
                              aria-label={`添加${MEAL_TYPE_LABELS[mt]}`}
                              onClick={() => openFoods(mt)}
                              className="pressable grid h-7 w-7 place-items-center rounded-full bg-[rgb(var(--accent-rgb)/0.15)] text-accent-text"
                            >
                              <Plus size={15} strokeWidth={2.4} />
                            </button>
                          </div>
                        </div>

                        <div className="divide-y divide-[var(--border-subtle)] border-t border-[var(--border-subtle)] px-2">
                          {group.entries.map((entry) => (
                            <EntryRow
                              key={entry.id}
                              entry={entry}
                              onClick={() => {
                                void hapticLight();
                                setEditEntry(entry);
                              }}
                            />
                          ))}
                        </div>
                      </section>
                    );
                  })
                ) : (
                  <div className="smoked-glass rounded-[22px] px-4 py-5 text-center">
                    <p className="text-[13.5px] font-bold text-[var(--text-primary)]">
                      {isToday ? "今天还没有饮食记录" : `${dateLabel}没有饮食记录`}
                    </p>
                    <p className="mt-1 text-[11.5px] text-muted">
                      点上方早/中/晚快捷记一餐，或套用你的专属食谱
                    </p>
                    <div className="mt-3.5 flex items-center justify-center gap-2">
                      <button
                        type="button"
                        onClick={() => openFoods(defaultMeal)}
                        className="cta-primary pressable rounded-full px-4 py-2 text-[12px] font-extrabold text-[var(--accent-ink)]"
                      >
                        去食物库记餐
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          void hapticLight();
                          setSectionTab("plans");
                        }}
                        className="smoked-glass pressable rounded-full px-4 py-2 text-[12px] font-bold text-[var(--text-primary)]"
                      >
                        套用我的食谱
                      </button>
                    </div>
                  </div>
                )}
              </motion.div>
            ) : (
              <motion.div
                key="section-plans"
                initial={{ opacity: 0, y: 6 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -4 }}
                transition={{ duration: 0.16 }}
                className="mt-2.5 space-y-2.5"
              >
                {dayPlans.length === 0 && presets.length === 0 ? (
                  <div className="smoked-glass flex flex-col items-center rounded-[22px] px-5 py-7 text-center">
                    <span className="grid h-11 w-11 place-items-center rounded-2xl bg-[var(--surface-control)] text-accent-text">
                      <ClipboardList size={21} strokeWidth={1.8} />
                    </span>
                    <p className="mt-3 text-[14px] font-extrabold text-[var(--text-primary)]">
                      像自建训练计划一样配好你的食谱
                    </p>
                    <p className="mt-1 text-[12px] leading-relaxed text-muted">
                      从食物库挑食材或手写菜品，拼成「工作日减脂日」或单餐常吃组合，一键铺入今天
                    </p>
                    <button
                      type="button"
                      onClick={openNewPlanEditor}
                      className="cta-primary pressable mt-4 inline-flex items-center gap-1 rounded-full px-4 py-2.5 text-[12.5px] font-extrabold text-[var(--accent-ink)]"
                    >
                      <Plus size={14} strokeWidth={2.5} />
                      新建自定义食谱
                    </button>
                  </div>
                ) : (
                  <>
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
                              <p className="truncate text-[14.5px] font-extrabold text-[var(--text-primary)]">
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
                                <span className="num text-[10.5px] text-muted">
                                  · {plan.items.length} 项
                                </span>
                              </div>
                            </div>
                            <p className="num shrink-0 text-[16px] font-extrabold text-[var(--text-primary)]">
                              {Math.round(totals.kcal)}
                              <span className="ml-0.5 text-[10px] font-semibold text-muted">
                                kcal
                              </span>
                            </p>
                          </div>
                          <p className="num mt-1.5 text-[11px] text-muted">
                            蛋 {round1(totals.p)}g · 碳 {round1(totals.c)}g · 脂 {round1(totals.f)}g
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
                              onClick={() => {
                                void hapticLight();
                                startEditDayPlan(plan);
                                navigate(`/nutrition/plans/edit?date=${encodeURIComponent(selectedDate)}`);
                              }}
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

                    {presets.map((p) => {
                      const kcal = Math.round(
                        (p.items || []).reduce((s, it) => s + Number(it.kcal || 0), 0),
                      );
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
                                <span className="num text-[10.5px] text-muted">
                                  · {p.items?.length || 0} 项
                                </span>
                              </div>
                              {!multi && names ? (
                                <p className="mt-1 truncate text-[11px] text-muted">{names}</p>
                              ) : null}
                            </div>
                            <p className="num shrink-0 text-[15.5px] font-extrabold text-[var(--text-primary)]">
                              {kcal}
                              <span className="ml-0.5 text-[10px] font-semibold text-muted">
                                kcal
                              </span>
                            </p>
                          </div>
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
                              aria-label="编辑组合"
                              onClick={() => {
                                void hapticLight();
                                startEditPreset(p);
                                navigate(
                                  `/nutrition/plans/edit?date=${encodeURIComponent(selectedDate)}&presetId=${p.id}`,
                                );
                              }}
                              className="smoked-glass pressable grid h-8 w-8 place-items-center rounded-full text-[var(--text-secondary)]"
                            >
                              <Edit3 size={14} />
                            </button>
                            <button
                              type="button"
                              aria-label="删除组合"
                              disabled={deletePresetMut.isPending}
                              onClick={() => {
                                if (!window.confirm(`删除常吃组合「${p.name}」？`)) return;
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
                  </>
                )}
              </motion.div>
            )}
          </AnimatePresence>
        </>
      )}

      {/* 独立手填快记抽屉 */}
      <CustomMealDrawer
        open={customOpen}
        onOpenChange={setCustomOpen}
        logDate={selectedDate}
        defaultMealType={defaultMeal}
      />

      {/* 调整目标抽屉 */}
      <Drawer.Root
        open={targetsOpen}
        onOpenChange={setTargetsOpen}
        shouldScaleBackground
        repositionInputs={false}
      >
        <Drawer.Portal>
          <Drawer.Overlay className="fixed inset-0 z-40 bg-[var(--mask)] backdrop-blur-md" />
          <Drawer.Content
            style={
              targetsKbOffset > 0
                ? { bottom: targetsKbOffset, maxHeight: `calc(100dvh - ${targetsKbOffset + 24}px)` }
                : undefined
            }
            className="smoked-glass-float fixed inset-x-0 bottom-0 z-50 mx-auto flex max-h-[86dvh] max-w-md flex-col rounded-t-[28px] outline-none"
          >
            <Drawer.Handle className="mx-auto mt-3 h-1 w-10 shrink-0 rounded-full bg-[var(--handle-bg)]" />
            <div className="px-5 pb-2 pt-3">
              <Drawer.Title className="text-[17px] font-semibold text-[var(--text-primary)]">
                调整目标
              </Drawer.Title>
              <Drawer.Description className="mt-0.5 text-[12px] text-[var(--text-secondary)]">
                留空不改该项 · 可一键恢复公式
              </Drawer.Description>
            </div>
            <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-5 pb-4" data-vaul-no-drag>
              {targets?.formula_reference ? (
                <div className="smoked-glass rounded-2xl p-3">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] font-extrabold text-muted">公式参考口径</span>
                    {targets.is_custom ? (
                      <span className="rounded-full bg-[rgb(var(--accent-rgb)/0.14)] px-2 py-0.5 text-[10px] font-bold text-accent-text">
                        已自定义
                      </span>
                    ) : null}
                  </div>
                  <div className="mt-2 grid grid-cols-3 gap-2 text-center">
                    <div>
                      <p className="text-[10px] text-muted">BMR</p>
                      <p className="num mt-0.5 text-[13px] font-extrabold text-ink">
                        {Math.round(targets.formula_reference.bmr)}
                      </p>
                    </div>
                    <div>
                      <p className="text-[10px] text-muted">TDEE</p>
                      <p className="num mt-0.5 text-[13px] font-extrabold text-ink">
                        {Math.round(targets.formula_reference.tdee)}
                      </p>
                    </div>
                    <div>
                      <p className="text-[10px] text-muted">公式推荐</p>
                      <p className="num mt-0.5 text-[13px] font-extrabold text-accent-text">
                        {Math.round(targets.formula_reference.target_kcal)}
                      </p>
                    </div>
                  </div>
                  <p className="num mt-2 text-center text-[10.5px] text-muted">
                    推荐碳蛋脂：蛋 {targets.formula_reference.protein_g}g · 碳{" "}
                    {targets.formula_reference.carbs_g}g · 脂 {targets.formula_reference.fat_g}g
                  </p>
                </div>
              ) : (
                <div className="smoked-glass rounded-2xl p-3 text-[11.5px] leading-relaxed text-muted">
                  暂缺性别/生日/身高，无法自动计算公式参考；你可直接手动填写目标，或{" "}
                  <Link
                    to="/me/settings"
                    onClick={() => setTargetsOpen(false)}
                    className="font-bold text-accent-text"
                  >
                    去完善资料 ›
                  </Link>
                </div>
              )}
              <TargetField label="热量 kcal" value={calDraft} onChange={setCalDraft} />
              <TargetField label="蛋白 g" value={pDraft} onChange={setPDraft} />
              <TargetField label="碳水 g" value={cDraft} onChange={setCDraft} />
              <TargetField label="脂肪 g" value={fDraft} onChange={setFDraft} />
              <TargetField label="饮水 ml" value={wDraft} onChange={setWDraft} />
            </div>
            <div className="flex gap-2 px-5 pb-[max(1rem,env(safe-area-inset-bottom))] pt-1">
              <button
                type="button"
                disabled={targetsMut.isPending}
                onClick={() => submitTargets(true)}
                className="pressable smoked-glass flex-1 rounded-full py-3 text-[13px] font-bold text-[var(--text-secondary)] disabled:opacity-50"
              >
                恢复公式
              </button>
              <button
                type="button"
                disabled={targetsMut.isPending}
                onClick={() => submitTargets(false)}
                className="cta-primary pressable flex-[1.4] rounded-full py-3 text-[13px] font-extrabold text-[var(--accent-ink)] disabled:opacity-50"
              >
                保存
              </button>
            </div>
          </Drawer.Content>
        </Drawer.Portal>
      </Drawer.Root>

      {/* 饮水记录仪表盘抽屉 */}
      <WaterLogDrawer
        open={waterDrawerOpen}
        onOpenChange={setWaterDrawerOpen}
        dateLabel={isToday ? "今日" : dateLabel}
        currentMl={day?.water.ml ?? 0}
        targetMl={day?.water.target_ml ?? 2000}
        busy={waterMut.isPending}
        targetBusy={targetsMut.isPending}
        onDelta={(deltaMl) => waterMut.mutate({ delta_ml: deltaMl })}
        onSetTotal={(setMl) => waterMut.mutate({ set_ml: setMl })}
        onChangeTarget={(waterTargetMl) => targetsMut.mutate({ water_target_ml: waterTargetMl })}
      />

      {/* 编辑单条餐食抽屉 */}
      <Drawer.Root
        open={Boolean(editEntry)}
        onOpenChange={(open) => {
          if (!open) setEditEntry(null);
        }}
        shouldScaleBackground
        repositionInputs={false}
      >
        <Drawer.Portal>
          <Drawer.Overlay className="fixed inset-0 z-40 bg-[var(--mask)] backdrop-blur-md" />
          <Drawer.Content
            style={
              editEntryKbOffset > 0
                ? { bottom: editEntryKbOffset, maxHeight: `calc(100dvh - ${editEntryKbOffset + 24}px)` }
                : undefined
            }
            className="smoked-glass-float fixed inset-x-0 bottom-0 z-50 mx-auto flex max-h-[86dvh] max-w-md flex-col overflow-y-auto rounded-t-[28px] outline-none"
          >
            <Drawer.Handle className="mx-auto mt-3 h-1 w-10 shrink-0 rounded-full bg-[var(--handle-bg)]" />
            <div className="px-5 pb-2 pt-3">
              <Drawer.Title className="truncate text-[17px] font-semibold text-[var(--text-primary)]">
                {editEntry?.food_name || "改这一笔"}
              </Drawer.Title>
              <Drawer.Description className="mt-0.5 text-[12px] text-[var(--text-secondary)]">
                改克数或换餐次
              </Drawer.Description>
            </div>
            <div className="px-5 pb-[max(1rem,env(safe-area-inset-bottom))]" data-vaul-no-drag>
              <div className="mt-1">
                {(() => {
                  const sv = resolveFoodServings({ food_name: editEntry?.food_name });
                  return (
                    <PortionInput
                      key={editEntry?.id ?? "none"}
                      value={editGrams}
                      onChange={setEditGrams}
                      servings={sv.units}
                      preferUnit={sv.preferUnit}
                      ariaLabel="输入份量"
                    />
                  );
                })()}
              </div>
              <p className="mt-4 text-[11px] font-bold text-muted">归属餐次</p>
              <div className="mt-1.5 grid grid-cols-4 gap-1 rounded-full border border-[var(--border-subtle)] p-0.5">
                {MEAL_ORDER.map((mt) => (
                  <button
                    key={mt}
                    type="button"
                    onClick={() => {
                      void hapticLight();
                      setEditMeal(mt);
                    }}
                    className="relative rounded-full py-1.5 text-[12px] font-bold"
                  >
                    {editMeal === mt ? (
                      <motion.span
                        layoutId="edit-entry-meal-type"
                        className="smoked-glass absolute inset-0 rounded-full"
                        transition={SPRING}
                      />
                    ) : null}
                    <span
                      className={`relative z-10 ${
                        editMeal === mt ? "text-accent-text" : "text-[var(--text-secondary)]"
                      }`}
                    >
                      {MEAL_TYPE_LABELS[mt]}
                    </span>
                  </button>
                ))}
              </div>
              <div className="mt-4 flex gap-2">
                <button
                  type="button"
                  disabled={deleteEntryMut.isPending}
                  onClick={() => {
                    if (!editEntry) return;
                    if (!window.confirm("删除这一笔？")) return;
                    deleteEntryMut.mutate(editEntry.id);
                  }}
                  className="pressable smoked-glass flex items-center justify-center gap-1 rounded-full px-4 py-3 text-[13px] font-bold text-muted disabled:opacity-50"
                >
                  <Trash2 size={14} />
                  删除
                </button>
                <button
                  type="button"
                  disabled={patchEntryMut.isPending}
                  onClick={submitEdit}
                  className="cta-primary pressable flex-1 rounded-full py-3 text-[13px] font-extrabold text-[var(--accent-ink)] disabled:opacity-50"
                >
                  保存
                </button>
              </div>
            </div>
          </Drawer.Content>
        </Drawer.Portal>
      </Drawer.Root>

      {/* 存为常吃抽屉 */}
      <Drawer.Root
        open={Boolean(savePresetGroup)}
        onOpenChange={(open) => {
          if (!open) {
            setSavePresetGroup(null);
            setPresetName("");
          }
        }}
        shouldScaleBackground
        repositionInputs={false}
      >
        <Drawer.Portal>
          <Drawer.Overlay className="fixed inset-0 z-40 bg-[var(--mask)] backdrop-blur-md" />
          <Drawer.Content
            style={
              savePresetKbOffset > 0
                ? { bottom: savePresetKbOffset, maxHeight: `calc(100dvh - ${savePresetKbOffset + 24}px)` }
                : undefined
            }
            className="smoked-glass-float fixed inset-x-0 bottom-0 z-50 mx-auto flex max-h-[86dvh] max-w-md flex-col overflow-y-auto rounded-t-[28px] outline-none"
          >
            <Drawer.Handle className="mx-auto mt-3 h-1 w-10 shrink-0 rounded-full bg-[var(--handle-bg)]" />
            <div className="px-5 pb-[max(1rem,env(safe-area-inset-bottom))] pt-3">
              <Drawer.Title className="text-[17px] font-semibold text-[var(--text-primary)]">
                存进我的食谱
              </Drawer.Title>
              <Drawer.Description className="mt-0.5 text-[12px] text-[var(--text-secondary)]">
                {savePresetGroup
                  ? `${MEAL_TYPE_LABELS[asMealType(savePresetGroup.meal_type)]} · ${savePresetGroup.entries.length} 项`
                  : ""}
              </Drawer.Description>
              <input
                value={presetName}
                onChange={(e) => setPresetName(e.target.value)}
                placeholder="如：午餐鸡胸套餐"
                className="smoked-glass mt-3 w-full rounded-xl px-3 py-2.5 text-[16px] text-[var(--text-primary)] outline-none placeholder:text-muted"
              />
              <button
                type="button"
                disabled={createPresetMut.isPending}
                onClick={() => createPresetMut.mutate()}
                className="cta-primary pressable mt-4 w-full rounded-full py-3 text-[13px] font-extrabold text-[var(--accent-ink)] disabled:opacity-50"
              >
                保存组合
              </button>
            </div>
          </Drawer.Content>
        </Drawer.Portal>
      </Drawer.Root>
    </div>
  );
}

function MacroBar({
  label,
  consumed,
  target,
  color,
}: {
  label: string;
  consumed: number;
  target?: number | null;
  color: string;
}) {
  return (
    <div>
      <div className="flex items-center justify-between text-[11px]">
        <span className="flex items-center gap-1.5 font-semibold text-muted">
          <span
            className="h-2 w-2 shrink-0 rounded-full"
            style={{ backgroundColor: color }}
            aria-hidden
          />
          {label}
        </span>
        <span className="num font-bold text-ink">
          {round1(consumed)}
          <span className="font-semibold text-muted">
            {target != null ? ` / ${target}` : ""}g
          </span>
        </span>
      </div>
      <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-[var(--line)]">
        <div
          className="h-full rounded-full transition-[width] duration-300"
          style={{ width: `${barPct(consumed, target)}%`, backgroundColor: color }}
        />
      </div>
    </div>
  );
}

function EntryRow({ entry, onClick }: { entry: MealEntryOut; onClick: () => void }) {
  const photoSrc = resolveFoodImageUrl(entry.photo_url);
  const iconSrc = !photoSrc ? resolveFoodImageUrl(entry.icon_url) : "";
  return (
    <button
      type="button"
      onClick={onClick}
      className="pressable flex w-full items-center gap-3 px-1.5 py-2.5 text-left"
    >
      <span className="grid h-11 w-11 shrink-0 place-items-center overflow-hidden rounded-xl bg-[var(--surface-control)]">
        {photoSrc ? (
          <img src={photoSrc} alt="" className="h-full w-full object-cover" loading="lazy" />
        ) : iconSrc ? (
          <img src={iconSrc} alt="" className="h-9 w-9 object-contain" loading="lazy" />
        ) : (
          <Utensils size={16} className="text-muted" />
        )}
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex items-center justify-between gap-2">
          <span className="truncate text-[14px] font-bold text-ink">{entry.food_name}</span>
          <span className="flex shrink-0 items-center gap-0.5">
            <span className="num text-[13px] font-extrabold text-ink">
              {Math.round(entry.kcal)}
            </span>
            <span className="text-[10.5px] text-muted">kcal</span>
            <ChevronRight size={13} className="ml-0.5 text-muted" />
          </span>
        </span>
        <span className="mt-0.5 block text-[11px] text-muted">
          <span className="num font-semibold text-[var(--text-secondary)]">
            {Math.round(entry.grams)}g
          </span>
          {" · "}
          <span className="num">
            蛋 {round1(entry.protein_g)} · 碳 {round1(entry.carb_g)} · 脂 {round1(entry.fat_g)}
          </span>
        </span>
      </span>
    </button>
  );
}

function TargetField({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
}) {
  return (
    <label className="block">
      <span className="text-[11px] font-bold text-muted">{label}</span>
      <input
        value={value}
        onChange={(e) => onChange(e.target.value)}
        inputMode="decimal"
        className="smoked-glass mt-1 w-full rounded-xl px-3 py-2.5 text-[16px] text-[var(--text-primary)] outline-none"
      />
    </label>
  );
}
