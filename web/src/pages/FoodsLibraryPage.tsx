import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion } from "framer-motion";
import { Drawer } from "vaul";
import NumberFlow from "@number-flow/react";
import {
  BookmarkPlus,
  ChevronDown,
  PenLine,
  Plus,
  Search,
  SearchX,
  Trash2,
  X,
} from "lucide-react";
import { BackButton, goBackOr } from "../components/BackButton";
import { CustomMealDrawer } from "../components/nutrition/CustomMealDrawer";
import { PortionInput } from "../components/nutrition/PortionInput";
import { feedbackError, toast } from "../feedback";
import { resolveFoodServings } from "../lib/foodServings";
import { hapticLight } from "../lib/native";
import {
  batchCreateMeals,
  createPreset,
  defaultMealTypeByHour,
  fetchRecentFoods,
  formatDateKeyLabel,
  invalidateNutritionKeys,
  newClientBatchId,
  resolveFoodImageUrl,
  searchFoods,
  todayCnDateKey,
} from "../lib/nutritionApi";
import {
  getFoodsSavedState,
  setFoodsSavedState,
  type FoodsCartItem,
  type FoodsRailKey,
  type FoodsTraitFilter,
} from "../store/foodsLibraryState";
import { useNutritionPlanDraftStore } from "../store/nutritionPlansStore";
import {
  COOK_STATE_LABELS,
  FOOD_CATEGORIES,
  MEAL_TYPE_LABELS,
  type FoodCategory,
  type FoodOut,
  type FoodServingUnit,
  type MealType,
  type RecentFoodOut,
} from "../types";

type CartItem = FoodsCartItem;
type TraitFilter = FoodsTraitFilter;

type PickerTarget = {
  key: string;
  food_id?: number;
  food_name: string;
  category?: string | null;
  cook_state?: string | null;
  servings?: FoodServingUnit[] | null;
  kcal_per_100: number;
  protein_per_100: number;
  carb_per_100: number;
  fat_per_100: number;
  icon_url?: string;
  defaultGrams: number;
  inCart: boolean;
};

const PAGE_SIZE = 60;
const MEAL_ORDER: MealType[] = ["breakfast", "lunch", "dinner", "snack"];
const ASIDE_BAR_SPRING = { type: "spring" as const, stiffness: 380, damping: 32 };

const QUICK_RAILS: { key: "core" | "recent"; label: string }[] = [
  { key: "core", label: "核心精选" },
  { key: "recent", label: "最近吃过" },
];

const CATEGORY_SHORT_LABELS: Record<FoodCategory, string> = {
  主食谷薯: "主食谷薯",
  肉蛋水产: "肉蛋水产",
  豆奶乳品: "豆奶乳品",
  蔬菜菌菇: "蔬菜菌菇",
  水果: "水果",
  坚果油脂: "坚果油脂",
  饮品补剂: "饮品补剂",
  常见熟食外食: "熟食外食",
};

const TRAIT_OPTIONS: { key: TraitFilter; label: string }[] = [
  { key: "all", label: "全部" },
  { key: "high_protein", label: "高蛋白" },
  { key: "low_kcal", label: "低热量" },
  { key: "low_fat", label: "低脂" },
];

function asMealType(raw: string | null | undefined): MealType | null {
  if (raw === "breakfast" || raw === "lunch" || raw === "dinner" || raw === "snack") {
    return raw;
  }
  return null;
}

function asCategory(raw: string | null | undefined): FoodCategory | null {
  if (raw && (FOOD_CATEGORIES as readonly string[]).includes(raw)) {
    return raw as FoodCategory;
  }
  return null;
}

function round1(n: number): string {
  const v = Math.round(n * 10) / 10;
  return Number.isInteger(v) ? String(v) : v.toFixed(1);
}

function matchTrait(food: FoodOut, trait: TraitFilter): boolean {
  if (trait === "all") return true;
  if (trait === "high_protein") return food.protein_g >= 15;
  if (trait === "low_kcal") return food.kcal <= 100;
  if (trait === "low_fat") return food.fat_g <= 3;
  return true;
}

function AsideBar() {
  return (
    <motion.span
      layoutId="foods-aside-bar"
      className="absolute bottom-1.5 left-0 top-1.5 w-[3px] rounded-r bg-[var(--accent-primary)]"
      transition={ASIDE_BAR_SPRING}
    />
  );
}

export function FoodsLibraryPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const qc = useQueryClient();
  const todayKey = todayCnDateKey();

  const paramDate = searchParams.get("date");
  const paramMeal = asMealType(searchParams.get("meal"));
  const paramCat = asCategory(searchParams.get("category"));
  const paramTab = searchParams.get("tab");
  const pickForPlan = searchParams.get("pickFor") === "plan";
  const stateMode = pickForPlan ? "plan" : "browse";
  const appendToPlanDraft = useNutritionPlanDraftStore((s) => s.appendItems);

  const saved = getFoodsSavedState(stateMode);
  const initialDate =
    paramDate && /^\d{4}-\d{2}-\d{2}$/.test(paramDate)
      ? paramDate
      : saved?.logDate || todayKey;
  const initialMeal = paramMeal || saved?.mealType || defaultMealTypeByHour();
  const initialRail: FoodsRailKey =
    paramCat || (paramTab === "recent" ? "recent" : saved?.rail || "core");

  const [logDate, setLogDate] = useState(initialDate);
  const [mealType, setMealType] = useState<MealType>(initialMeal);
  const [rail, setRail] = useState<FoodsRailKey>(initialRail);
  const [q, setQ] = useState(saved?.q || "");
  const [debouncedQ, setDebouncedQ] = useState((saved?.q || "").trim());
  const [trait, setTrait] = useState<TraitFilter>(saved?.trait || "all");
  const [cart, setCart] = useState<CartItem[]>(() => {
    if (!saved) return [];
    if (pickForPlan) {
      return saved.mealType === initialMeal ? saved.cart : [];
    }
    return saved.logDate === initialDate ? saved.cart : [];
  });
  const [cartExpanded, setCartExpanded] = useState(false);
  // 购物袋顺手存为常吃抽屉
  const [saveComboOpen, setSaveComboOpen] = useState(false);
  const [comboName, setComboName] = useState("");

  // 份量快选小抽屉
  const [picker, setPicker] = useState<PickerTarget | null>(null);
  const [pickerGramsStr, setPickerGramsStr] = useState("100");
  // 搜索无结果时可唤起独立自定义抽屉
  const [customOpen, setCustomOpen] = useState(false);

  const mainRef = useRef<HTMLElement>(null);
  const asideRef = useRef<HTMLElement>(null);
  const sentinelRef = useRef<HTMLDivElement>(null);
  const restoredScrollRef = useRef(false);
  const mainScrollTopRef = useRef(saved?.mainScrollTop ?? 0);
  const asideScrollTopRef = useRef(saved?.asideScrollTop ?? 0);

  useEffect(() => {
    if (paramDate && /^\d{4}-\d{2}-\d{2}$/.test(paramDate)) setLogDate(paramDate);
    if (paramMeal) setMealType(paramMeal);
    if (paramCat) setRail(paramCat);
    else if (paramTab === "recent") setRail("recent");
  }, [paramDate, paramMeal, paramCat, paramTab]);

  useEffect(() => {
    const t = window.setTimeout(() => setDebouncedQ(q.trim()), 200);
    return () => window.clearTimeout(t);
  }, [q]);

  useEffect(() => {
    setFoodsSavedState(
      {
        q,
        rail,
        trait,
        mealType,
        logDate,
        cart,
        mainScrollTop: mainScrollTopRef.current,
        asideScrollTop: asideScrollTopRef.current,
      },
      stateMode,
    );
  }, [stateMode, q, rail, trait, mealType, logDate, cart]);

  const isSearching = debouncedQ.length > 0;
  const isRecentMode = !isSearching && rail === "recent";
  const activeCategory = !isSearching && rail !== "core" && rail !== "recent" ? rail : undefined;
  const isCoreOnly = !isSearching && rail === "core";

  const { data: recent = [], isLoading: recentLoading } = useQuery({
    queryKey: ["nutrition-recent"],
    queryFn: () => fetchRecentFoods(30),
    enabled: isRecentMode,
  });

  const foodsQuery = useInfiniteQuery({
    queryKey: ["nutrition-foods-inf", debouncedQ, activeCategory ?? null, isCoreOnly],
    initialPageParam: 0,
    staleTime: 5 * 60 * 1000,
    gcTime: 15 * 60 * 1000,
    enabled: !isRecentMode,
    queryFn: ({ pageParam }) =>
      searchFoods({
        q: debouncedQ || undefined,
        category: activeCategory,
        core_only: isCoreOnly,
        limit: PAGE_SIZE,
        offset: pageParam,
      }),
    getNextPageParam: (last) => {
      const nextOffset = last.offset + last.items.length;
      return nextOffset < last.total && last.items.length > 0 ? nextOffset : undefined;
    },
  });

  const allLoadedFoods = useMemo(
    () => foodsQuery.data?.pages.flatMap((p) => p.items) ?? [],
    [foodsQuery.data],
  );
  const totalCount = foodsQuery.data?.pages[0]?.total ?? 0;

  const visibleFoods = useMemo(
    () => allLoadedFoods.filter((f) => matchTrait(f, trait)),
    [allLoadedFoods, trait],
  );

  // 开启属性筛选（如高蛋白）时，若当前已载入页命中偏少且还有下一页，自动补拉一页避免显得空荡
  useEffect(() => {
    if (isRecentMode || trait === "all") return;
    const pageCount = foodsQuery.data?.pages.length ?? 0;
    if (
      visibleFoods.length < 15 &&
      foodsQuery.hasNextPage &&
      !foodsQuery.isFetchingNextPage &&
      !foodsQuery.isFetchNextPageError &&
      pageCount < 6
    ) {
      void foodsQuery.fetchNextPage();
    }
  }, [
    isRecentMode,
    trait,
    visibleFoods.length,
    foodsQuery.hasNextPage,
    foodsQuery.isFetchingNextPage,
    foodsQuery.isFetchNextPageError,
    foodsQuery.data?.pages.length,
    foodsQuery.fetchNextPage,
  ]);

  // 触底自动加载下一页
  useEffect(() => {
    if (isRecentMode) return;
    const sentinel = sentinelRef.current;
    const root = mainRef.current;
    if (!sentinel || !root) return;
    if (
      !foodsQuery.hasNextPage ||
      foodsQuery.isFetchingNextPage ||
      foodsQuery.isFetchNextPageError
    ) {
      return;
    }

    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          void foodsQuery.fetchNextPage();
        }
      },
      { root, rootMargin: "240px" },
    );
    io.observe(sentinel);
    return () => io.disconnect();
  }, [
    isRecentMode,
    foodsQuery.hasNextPage,
    foodsQuery.isFetchingNextPage,
    foodsQuery.isFetchNextPageError,
    foodsQuery.fetchNextPage,
    visibleFoods.length,
  ]);

  // 从食物详情页返回时恢复双栏滚动位置
  useLayoutEffect(() => {
    if (restoredScrollRef.current) return;
    if (isRecentMode ? recentLoading : foodsQuery.isLoading) return;
    restoredScrollRef.current = true;
    if (asideRef.current && asideScrollTopRef.current > 0) {
      asideRef.current.scrollTop = asideScrollTopRef.current;
    }
    if (mainRef.current && mainScrollTopRef.current > 0) {
      mainRef.current.scrollTop = mainScrollTopRef.current;
    }
  }, [isRecentMode, recentLoading, foodsQuery.isLoading, visibleFoods.length]);

  function resetMainScroll() {
    mainScrollTopRef.current = 0;
    if (mainRef.current) mainRef.current.scrollTop = 0;
  }

  function selectRail(next: FoodsRailKey) {
    void hapticLight();
    setQ("");
    setDebouncedQ("");
    setRail(next);
    resetMainScroll();
  }

  const cartByKey = useMemo(() => {
    const map = new Map<string, CartItem>();
    for (const it of cart) map.set(it.key, it);
    return map;
  }, [cart]);

  const cartTotalKcal = useMemo(
    () =>
      Math.round(cart.reduce((s, it) => s + (it.kcal_per_100 * it.grams) / 100, 0)),
    [cart],
  );

  const pickerGrams = useMemo(() => {
    const n = Number(pickerGramsStr);
    if (!Number.isFinite(n) || n <= 0) return 0;
    return Math.min(5000, Math.round(n * 10) / 10);
  }, [pickerGramsStr]);

  const submitCartMut = useMutation({
    mutationFn: async () => {
      if (cart.length === 0) throw new Error("请先选择食物");
      return batchCreateMeals({
        log_date: logDate,
        client_batch_id: newClientBatchId("cart"),
        items: cart.map((it) =>
          it.food_id != null
            ? { meal_type: mealType, food_id: it.food_id, grams: it.grams }
            : {
                meal_type: mealType,
                food_name: it.food_name,
                grams: it.grams,
                kcal: Math.round((it.kcal_per_100 * it.grams) / 100),
                protein_g: Math.round(((it.protein_per_100 * it.grams) / 100) * 10) / 10,
                carb_g: Math.round(((it.carb_per_100 * it.grams) / 100) * 10) / 10,
                fat_g: Math.round(((it.fat_per_100 * it.grams) / 100) * 10) / 10,
              },
        ),
      });
    },
    onSuccess: () => {
      void hapticLight();
      toast.ok(`已记入${formatDateKeyLabel(logDate, todayKey)} · ${MEAL_TYPE_LABELS[mealType]}`);
      setCart([]);
      setCartExpanded(false);
      setFoodsSavedState(null, "browse");
      invalidateNutritionKeys(qc, logDate);
      goBackOr(navigate, "/nutrition");
    },
    onError: (e) => toast.err(feedbackError(e)),
  });

  const quickLogSingleMut = useMutation({
    mutationFn: async ({ target, grams }: { target: PickerTarget; grams: number }) => {
      if (!(grams > 0 && grams <= 5000)) throw new Error("克数需在 1～5000");
      return batchCreateMeals({
        log_date: logDate,
        client_batch_id: newClientBatchId("single"),
        items: [
          target.food_id != null
            ? { meal_type: mealType, food_id: target.food_id, grams }
            : {
                meal_type: mealType,
                food_name: target.food_name,
                grams,
                kcal: Math.round((target.kcal_per_100 * grams) / 100),
                protein_g: Math.round(((target.protein_per_100 * grams) / 100) * 10) / 10,
                carb_g: Math.round(((target.carb_per_100 * grams) / 100) * 10) / 10,
                fat_g: Math.round(((target.fat_per_100 * grams) / 100) * 10) / 10,
              },
        ],
      });
    },
    onSuccess: (_res, vars) => {
      void hapticLight();
      toast.ok(
        `已记入${formatDateKeyLabel(logDate, todayKey)} · ${MEAL_TYPE_LABELS[mealType]}`,
      );
      setCart((prev) => prev.filter((x) => x.key !== vars.target.key));
      setPicker(null);
      invalidateNutritionKeys(qc, logDate);
    },
    onError: (e) => toast.err(feedbackError(e)),
  });

  const saveCartPresetMut = useMutation({
    mutationFn: async () => {
      const trimmed = comboName.trim();
      if (!trimmed) throw new Error("请填写组合名称");
      if (cart.length === 0) throw new Error("请先选择食物");
      return createPreset({
        name: trimmed,
        default_meal_type: mealType,
        items: cart.map((it) => ({
          food_id: it.food_id ?? null,
          food_name: it.food_name,
          grams: it.grams,
          kcal: Math.round((it.kcal_per_100 * it.grams) / 100),
          protein_g: Math.round(((it.protein_per_100 * it.grams) / 100) * 10) / 10,
          carb_g: Math.round(((it.carb_per_100 * it.grams) / 100) * 10) / 10,
          fat_g: Math.round(((it.fat_per_100 * it.grams) / 100) * 10) / 10,
        })),
      });
    },
    onSuccess: () => {
      void hapticLight();
      toast.ok(`已存为常吃「${comboName.trim()}」`);
      invalidateNutritionKeys(qc, logDate);
      setSaveComboOpen(false);
      setComboName("");
    },
    onError: (e) => toast.err(feedbackError(e)),
  });

  function commitCartToPlanDraft() {
    if (cart.length === 0) return;
    void hapticLight();
    appendToPlanDraft(
      mealType,
      cart.map((it) => ({
        food_id: it.food_id ?? null,
        food_name: it.food_name,
        grams: it.grams,
        kcal_per_100: it.kcal_per_100,
        protein_per_100: it.protein_per_100,
        carb_per_100: it.carb_per_100,
        fat_per_100: it.fat_per_100,
        icon_url: it.icon_url,
      })),
    );
    toast.ok(`已将 ${cart.length} 项加入食谱 · ${MEAL_TYPE_LABELS[mealType]}`);
    setCart([]);
    setCartExpanded(false);
    setFoodsSavedState(null, "plan");
    goBackOr(navigate, "/nutrition/plans/edit");
  }

  function openFoodPicker(food: FoodOut, explicitGrams?: number) {
    void hapticLight();
    const key = `f-${food.id}`;
    const existing = cartByKey.get(key);
    const sv = resolveFoodServings(food);
    const fallbackGrams = sv.preferUnit && sv.units[0] ? sv.units[0].grams : 100;
    const grams = existing ? existing.grams : (explicitGrams ?? fallbackGrams);
    setPickerGramsStr(String(Math.round(grams)));
    setPicker({
      key,
      food_id: food.id,
      food_name: food.name_zh,
      category: food.category,
      cook_state: food.cook_state,
      servings: food.servings,
      kcal_per_100: food.kcal,
      protein_per_100: food.protein_g,
      carb_per_100: food.carb_g,
      fat_per_100: food.fat_g,
      icon_url: food.icon_url,
      defaultGrams: grams,
      inCart: Boolean(existing),
    });
  }

  function openRecentPicker(r: RecentFoodOut) {
    if (r.food) {
      openFoodPicker(r.food, r.grams || 100);
      return;
    }
    void hapticLight();
    const key = r.food_id != null ? `f-${r.food_id}` : `n-${r.food_name}`;
    const existing = cartByKey.get(key);
    const grams = existing ? existing.grams : r.grams || 100;
    setPickerGramsStr(String(Math.round(grams)));
    setPicker({
      key,
      food_id: r.food_id ?? undefined,
      food_name: r.food_name,
      kcal_per_100: r.kcal_per_100g ?? 0,
      protein_per_100: 0,
      carb_per_100: 0,
      fat_per_100: 0,
      defaultGrams: grams,
      inCart: Boolean(existing),
    });
  }

  function openCartItemPicker(it: CartItem) {
    void hapticLight();
    setPickerGramsStr(String(Math.round(it.grams)));
    setPicker({
      key: it.key,
      food_id: it.food_id,
      food_name: it.food_name,
      kcal_per_100: it.kcal_per_100,
      protein_per_100: it.protein_per_100,
      carb_per_100: it.carb_per_100,
      fat_per_100: it.fat_per_100,
      icon_url: it.icon_url,
      defaultGrams: it.grams,
      inCart: true,
    });
  }

  function savePickerToCart() {
    if (!picker) return;
    if (!(pickerGrams > 0 && pickerGrams <= 5000)) {
      toast.err("克数需在 1～5000");
      return;
    }
    void hapticLight();
    setCart((prev) => {
      const exists = prev.some((x) => x.key === picker.key);
      if (exists) {
        return prev.map((x) => (x.key === picker.key ? { ...x, grams: pickerGrams } : x));
      }
      return [
        ...prev,
        {
          key: picker.key,
          food_id: picker.food_id,
          food_name: picker.food_name,
          grams: pickerGrams,
          kcal_per_100: picker.kcal_per_100,
          protein_per_100: picker.protein_per_100,
          carb_per_100: picker.carb_per_100,
          fat_per_100: picker.fat_per_100,
          icon_url: picker.icon_url,
        },
      ];
    });
    setPicker(null);
  }

  function openFoodDetail(foodId: number) {
    void hapticLight();
    setFoodsSavedState(
      {
        q,
        rail,
        trait,
        mealType,
        logDate,
        cart,
        mainScrollTop: mainScrollTopRef.current,
        asideScrollTop: asideScrollTopRef.current,
      },
      stateMode,
    );
    navigate(
      `/nutrition/foods/${foodId}?date=${encodeURIComponent(logDate)}&meal=${encodeURIComponent(mealType)}${
        pickForPlan ? "&pickFor=plan" : ""
      }`,
      { state: { date: logDate, mealType, pickForPlan } },
    );
  }

  const dateLabel = formatDateKeyLabel(logDate, todayKey);
  const hasCart = cart.length > 0;
  const listMotionKey = isSearching ? `search-${debouncedQ}-${trait}` : `${rail}-${trait}`;
  const bottomPadCls = hasCart
    ? "pb-[calc(152px+env(safe-area-inset-bottom))]"
    : "pb-[max(24px,env(safe-area-inset-bottom))]";

  return (
    <div className="flex h-full flex-col overflow-hidden bg-[var(--bg-canvas)] rise-in">
      {/* 紧凑单行顶栏：返回 + 圆角搜索框（对齐动作库） */}
      <header className="shrink-0 border-b border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-3 py-2.5">
        <div className="flex items-center gap-1.5">
          <BackButton variant="glass" to={pickForPlan ? "/nutrition/plans/edit" : "/nutrition"} />

          <label className="smoked-glass flex flex-1 items-center gap-2 rounded-full px-3.5 py-2">
            <Search size={16} className="shrink-0 text-[var(--text-secondary)]" />
            <input
              value={q}
              onChange={(e) => {
                setQ(e.target.value);
                resetMainScroll();
              }}
              placeholder="搜鸡胸肉、米饭、拿铁、番茄炒蛋…"
              className="w-full bg-transparent text-[16px] leading-snug text-[var(--text-primary)] outline-none placeholder:text-[var(--text-secondary)]"
            />
            {q ? (
              <button
                type="button"
                onClick={() => {
                  setQ("");
                  setDebouncedQ("");
                  resetMainScroll();
                }}
                aria-label="清空搜索"
                className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-[var(--surface-control)] text-[var(--text-secondary)]"
              >
                <X size={12} strokeWidth={2.4} />
              </button>
            ) : null}
          </label>
        </div>

        {pickForPlan ? (
          <p className="mt-2 px-1 text-[11px] font-semibold text-muted">
            正在搭配食谱 ·{" "}
            <span className="font-bold text-accent-text">{MEAL_TYPE_LABELS[mealType]}</span>
            （可连续多选多项，选完点底部「完成添加」）
          </p>
        ) : null}
      </header>

      {/* 双栏主体：左固定分类轨 + 右独立滚动列表 */}
      <div className="flex min-h-0 flex-1">
        {/* 左栏：快捷单品（精选 / 最近）+ 8 大真实食材分类 */}
        <aside
          ref={asideRef}
          onScroll={(e) => {
            asideScrollTopRef.current = e.currentTarget.scrollTop;
          }}
          className={`no-scrollbar w-[88px] shrink-0 overflow-y-auto border-r border-[var(--border-subtle)] bg-[var(--bg-canvas)] pt-1.5 ${bottomPadCls}`}
        >
          {QUICK_RAILS.map((item) => {
            const active = !isSearching && rail === item.key;
            return (
              <button
                key={item.key}
                type="button"
                onClick={() => selectRail(item.key)}
                className={`relative flex w-full items-center px-2.5 py-2.5 text-left text-[12px] transition-colors ${
                  active
                    ? "bg-[var(--surface-control)] font-extrabold text-[var(--accent-text)]"
                    : "font-medium text-[var(--text-secondary)]"
                }`}
              >
                {active ? <AsideBar /> : null}
                <span className="truncate">{item.label}</span>
              </button>
            );
          })}

          <div className="mx-2.5 my-1.5 border-t border-[var(--border-subtle)]" />

          {FOOD_CATEGORIES.map((cat) => {
            const active = !isSearching && rail === cat;
            return (
              <button
                key={cat}
                type="button"
                onClick={() => selectRail(cat)}
                className={`relative flex w-full items-center px-2.5 py-2.5 text-left text-[12px] transition-colors ${
                  active
                    ? "bg-[var(--surface-control)] font-extrabold text-[var(--accent-text)]"
                    : "font-medium text-[var(--text-secondary)]"
                }`}
              >
                {active ? <AsideBar /> : null}
                <span className="truncate">{CATEGORY_SHORT_LABELS[cat]}</span>
              </button>
            );
          })}
        </aside>

        {/* 右栏：吸顶营养属性筛选 + 单列紧凑食物行 */}
        <main
          ref={mainRef}
          onScroll={(e) => {
            mainScrollTopRef.current = e.currentTarget.scrollTop;
          }}
          className={`min-w-0 flex-1 overflow-y-auto px-3 ${bottomPadCls}`}
        >
          {/* 吸顶筛选栏（最近模式只显示轻标题） */}
          {!isRecentMode ? (
            <div className="sticky top-0 z-10 -mx-3 mb-2.5 border-b border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-3 py-2">
              <div className="no-scrollbar flex items-center gap-1.5 overflow-x-auto">
                {TRAIT_OPTIONS.map((opt) => {
                  const active = trait === opt.key;
                  return (
                    <button
                      key={opt.key}
                      type="button"
                      onClick={() => {
                        void hapticLight();
                        setTrait(opt.key);
                        resetMainScroll();
                      }}
                      className={`pressable shrink-0 rounded-full px-2.5 py-1 text-[11.5px] font-bold transition-colors ${
                        active
                          ? "bg-[var(--accent-primary)] text-[var(--accent-ink)]"
                          : "smoked-glass text-[var(--text-secondary)] [@media(hover:hover)]:hover:text-[var(--text-primary)]"
                      }`}
                    >
                      {opt.label}
                    </button>
                  );
                })}
                {!foodsQuery.isLoading && totalCount > 0 ? (
                  <span className="num ml-auto shrink-0 pl-1 text-[10.5px] text-muted">
                    {trait === "all" ? `${totalCount}项` : `${visibleFoods.length}项`}
                  </span>
                ) : null}
              </div>
            </div>
          ) : (
            <div className="sticky top-0 z-10 -mx-3 mb-2.5 flex items-center justify-between border-b border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-3 py-2.5">
              <span className="text-[12px] font-extrabold text-[var(--text-primary)]">
                最近吃过的单品
              </span>
              {recent.length > 0 ? (
                <span className="num text-[11px] text-muted">{recent.length} 项</span>
              ) : null}
            </div>
          )}

          {isRecentMode ? (
            recentLoading ? (
              <FoodListSkeleton />
            ) : recent.length === 0 ? (
              <div className="mt-10 flex flex-col items-center px-3 text-center">
                <p className="text-[13.5px] font-bold text-ink">还没有最近吃过的记录</p>
                <p className="mt-1 text-[12px] text-muted">
                  记过常见食材后，常吃单品会自动出现在这里
                </p>
                <button
                  type="button"
                  onClick={() => selectRail("core")}
                  className="pressable smoked-glass mt-4 rounded-full px-4 py-1.5 text-[12px] font-bold text-accent-text"
                >
                  去逛核心精选
                </button>
              </div>
            ) : (
              <motion.div
                key="rail-recent"
                initial={{ opacity: 0, y: 5 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.15 }}
                className="space-y-2"
              >
                {recent.map((r) => {
                  const key = r.food_id != null ? `f-${r.food_id}` : `n-${r.food_name}`;
                  const inCart = cartByKey.get(key);
                  if (r.food) {
                    return (
                      <FoodRow
                        key={key}
                        food={r.food}
                        badgeHint={`上次 ${Math.round(r.grams)}g`}
                        selectedGrams={inCart?.grams}
                        onOpen={() => openFoodDetail(r.food!.id)}
                        onPick={() => openRecentPicker(r)}
                      />
                    );
                  }
                  return (
                    <div
                      key={key}
                      className="smoked-glass flex items-center justify-between gap-2.5 rounded-[18px] px-3 py-2.5"
                    >
                      <div className="min-w-0">
                        <p className="truncate text-[13.5px] font-bold text-ink">{r.food_name}</p>
                        <p className="num mt-0.5 text-[11px] text-muted">
                          常用 {Math.round(r.grams)}g
                          {r.kcal_per_100g != null
                            ? ` · ${Math.round(r.kcal_per_100g)} kcal/100g`
                            : ""}
                        </p>
                      </div>
                      <button
                        type="button"
                        onClick={() => openRecentPicker(r)}
                        className={`pressable flex shrink-0 items-center justify-center rounded-full font-bold ${
                          inCart
                            ? "cta-primary h-8 min-w-[44px] px-2 text-[11px] text-[var(--accent-ink)]"
                            : "h-8 w-8 bg-[rgb(var(--accent-rgb)/0.16)] text-accent-text"
                        }`}
                      >
                        {inCart ? (
                          <span className="num">{inCart.grams}g</span>
                        ) : (
                          <Plus size={15} strokeWidth={2.4} />
                        )}
                      </button>
                    </div>
                  );
                })}
              </motion.div>
            )
          ) : (
            <>
              {foodsQuery.isLoading ? <FoodListSkeleton /> : null}

              {foodsQuery.isError ? (
                <div className="mt-10 flex flex-col items-center gap-2.5 text-center">
                  <p className="text-[13px] font-semibold text-danger">
                    加载失败：{feedbackError(foodsQuery.error)}
                  </p>
                  <button
                    type="button"
                    onClick={() => void foodsQuery.refetch()}
                    className="pressable smoked-glass rounded-full px-4 py-1.5 text-[12px] font-bold text-ink"
                  >
                    重新加载
                  </button>
                </div>
              ) : null}

              {!foodsQuery.isLoading && !foodsQuery.isError && visibleFoods.length === 0 ? (
                <div className="mt-10 flex flex-col items-center px-3 text-center">
                  <div className="grid h-12 w-12 place-items-center rounded-full bg-[var(--accent-soft)] text-accent-text">
                    <SearchX size={21} strokeWidth={1.8} />
                  </div>
                  <p className="mt-3 text-[13.5px] font-bold text-ink">
                    {isSearching ? `没有找到「${debouncedQ}」` : "该条件下暂无匹配食物"}
                  </p>
                  <p className="mt-1 text-[11.5px] text-muted">
                    {isSearching
                      ? "试试更短的关键词，或直接手动自定义记一笔"
                      : "切换属性筛选或换个分类看看"}
                  </p>
                  <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
                    {trait !== "all" ? (
                      <button
                        type="button"
                        onClick={() => {
                          void hapticLight();
                          setTrait("all");
                        }}
                        className="pressable smoked-glass rounded-full px-3.5 py-1.5 text-[12px] font-bold text-ink"
                      >
                        查看全部
                      </button>
                    ) : null}
                    {isSearching ? (
                      <button
                        type="button"
                        onClick={() => {
                          void hapticLight();
                          setCustomOpen(true);
                        }}
                        className="pressable inline-flex items-center gap-1 rounded-full bg-[rgb(var(--accent-rgb)/0.16)] px-3.5 py-1.5 text-[12px] font-bold text-accent-text"
                      >
                        <PenLine size={12.5} />
                        自定义记一笔
                      </button>
                    ) : null}
                  </div>
                </div>
              ) : null}

              {visibleFoods.length > 0 ? (
                <motion.div
                  key={listMotionKey}
                  initial={{ opacity: 0, y: 5 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.15 }}
                  className="space-y-2"
                >
                  {visibleFoods.map((f) => {
                    const inCart = cartByKey.get(`f-${f.id}`);
                    return (
                      <FoodRow
                        key={f.id}
                        food={f}
                        selectedGrams={inCart?.grams}
                        onOpen={() => openFoodDetail(f.id)}
                        onPick={() => openFoodPicker(f)}
                      />
                    );
                  })}
                </motion.div>
              ) : null}

              <div ref={sentinelRef} className="h-2" />

              {foodsQuery.isFetchingNextPage ? (
                <p className="py-3 text-center text-[11.5px] text-muted">加载更多食物…</p>
              ) : null}
              {foodsQuery.isFetchNextPageError ? (
                <div className="py-3 text-center">
                  <button
                    type="button"
                    onClick={() => void foodsQuery.fetchNextPage()}
                    className="pressable smoked-glass rounded-full px-4 py-1.5 text-[12px] font-bold text-ink"
                  >
                    加载失败，点击重试
                  </button>
                </div>
              ) : null}
              {!foodsQuery.isLoading && !foodsQuery.hasNextPage && visibleFoods.length > 0 ? (
                <p className="py-3.5 text-center text-[11px] text-muted">已显示全部</p>
              ) : null}
            </>
          )}
        </main>
      </div>

      {/* 吸底多选购物袋浮条（点条目克数可直接弹窗精确输入） */}
      <div className="pointer-events-none fixed inset-x-0 bottom-0 z-30 mx-auto max-w-md px-4 pb-[max(12px,env(safe-area-inset-bottom))]">
        <AnimatePresence>
          {hasCart ? (
            <motion.div
              initial={{ y: 28, opacity: 0 }}
              animate={{ y: 0, opacity: 1 }}
              exit={{ y: 28, opacity: 0 }}
              transition={{ type: "spring", stiffness: 360, damping: 30 }}
              className="pointer-events-auto smoked-glass-float overflow-hidden rounded-[24px]"
            >
              {cartExpanded ? (
                <div className="max-h-48 space-y-2 overflow-y-auto border-b border-[var(--border-subtle)] px-3.5 py-2.5">
                  {cart.map((it) => (
                    <div key={it.key} className="flex items-center gap-2 text-[12.5px]">
                      <button
                        type="button"
                        onClick={() => openCartItemPicker(it)}
                        className="min-w-0 flex-1 truncate text-left font-semibold text-ink"
                      >
                        {it.food_name}
                      </button>
                      <button
                        type="button"
                        onClick={() => openCartItemPicker(it)}
                        className="num pressable min-w-[52px] rounded-full bg-[rgb(var(--accent-rgb)/0.14)] px-2.5 py-1 text-center text-[11.5px] font-bold text-accent-text"
                      >
                        {it.grams}g
                      </button>
                      <button
                        type="button"
                        aria-label="移除"
                        className="pressable grid h-7 w-7 place-items-center rounded-full text-muted"
                        onClick={() => setCart((prev) => prev.filter((x) => x.key !== it.key))}
                      >
                        <X size={13} />
                      </button>
                    </div>
                  ))}
                </div>
              ) : null}

              <div className="flex items-center gap-1.5 border-b border-[var(--border-subtle)] px-3 py-2">
                <span className="shrink-0 text-[10.5px] font-bold text-muted">
                  {pickForPlan ? "加入餐次" : dateLabel}
                </span>
                <div className="grid flex-1 grid-cols-4 gap-1">
                  {MEAL_ORDER.map((mt) => (
                    <button
                      key={mt}
                      type="button"
                      onClick={() => {
                        void hapticLight();
                        setMealType(mt);
                      }}
                      className={`pressable rounded-full py-1 text-[11px] font-bold ${
                        mealType === mt
                          ? "bg-[rgb(var(--accent-rgb)/0.20)] text-accent-text"
                          : "bg-[var(--surface-control)] text-muted"
                      }`}
                    >
                      {MEAL_TYPE_LABELS[mt]}
                    </button>
                  ))}
                </div>
              </div>

              <div className="flex items-center gap-2 p-2">
                <button
                  type="button"
                  onClick={() => {
                    void hapticLight();
                    setCartExpanded((v) => !v);
                  }}
                  className="pressable flex min-w-0 flex-1 items-center gap-1.5 rounded-2xl px-2 py-2 text-left"
                >
                  <ChevronDown
                    size={16}
                    className={`shrink-0 text-muted transition-transform duration-200 ${
                      cartExpanded ? "rotate-180" : "rotate-0"
                    }`}
                  />
                  <span className="min-w-0">
                    <span className="block text-[13px] font-extrabold text-ink">
                      已选 <span className="num">{cart.length}</span> 项
                    </span>
                    <span className="num block text-[11px] font-semibold text-muted">
                      {cartTotalKcal} kcal · 点此改克数
                    </span>
                  </span>
                </button>
                {!pickForPlan ? (
                  <button
                    type="button"
                    onClick={() => {
                      void hapticLight();
                      setComboName(`${MEAL_TYPE_LABELS[mealType]}常吃`);
                      setSaveComboOpen(true);
                    }}
                    className="smoked-glass pressable inline-flex shrink-0 items-center gap-1 rounded-full px-3 py-2.5 text-[12px] font-bold text-[var(--text-primary)]"
                  >
                    <BookmarkPlus size={14} className="text-accent-text" />
                    存常吃
                  </button>
                ) : null}
                <button
                  type="button"
                  disabled={!pickForPlan && submitCartMut.isPending}
                  onClick={() =>
                    pickForPlan ? commitCartToPlanDraft() : submitCartMut.mutate()
                  }
                  className="cta-primary pressable shrink-0 rounded-full px-4 py-2.5 text-[13px] font-extrabold text-[var(--accent-ink)] disabled:opacity-60"
                >
                  {pickForPlan
                    ? `完成 · 加入${MEAL_TYPE_LABELS[mealType]}`
                    : submitCartMut.isPending
                      ? "记入中…"
                      : `记入${MEAL_TYPE_LABELS[mealType]}`}
                </button>
              </div>
            </motion.div>
          ) : null}
        </AnimatePresence>
      </div>

      {/* 份量快选小抽屉 */}
      <Drawer.Root
        open={Boolean(picker)}
        onOpenChange={(open) => {
          if (!open) setPicker(null);
        }}
        shouldScaleBackground
        repositionInputs={false}
      >
        <Drawer.Portal>
          <Drawer.Overlay className="fixed inset-0 z-40 bg-[var(--mask)] backdrop-blur-md" />
          <Drawer.Content className="smoked-glass-float fixed inset-x-0 bottom-0 z-50 mx-auto flex max-w-md flex-col rounded-t-[28px] outline-none">
            <Drawer.Handle className="mx-auto mt-3 h-1 w-10 shrink-0 rounded-full bg-[var(--handle-bg)]" />
            {picker ? (
              <div
                className="px-5 pb-[max(1.2rem,env(safe-area-inset-bottom))] pt-3"
                data-vaul-no-drag
              >
                <div className="flex items-center gap-3">
                  <span className="grid h-12 w-12 shrink-0 place-items-center overflow-hidden rounded-2xl bg-[rgb(var(--accent-rgb)/0.10)]">
                    {resolveFoodImageUrl(picker.icon_url) ? (
                      <img
                        src={resolveFoodImageUrl(picker.icon_url)}
                        alt=""
                        className={
                          picker.icon_url && !picker.icon_url.startsWith("/foods/")
                            ? "h-full w-full object-cover"
                            : "h-10 w-10 object-contain"
                        }
                      />
                    ) : (
                      <span className="text-[11px] font-bold text-muted">食</span>
                    )}
                  </span>
                  <div className="min-w-0 flex-1">
                    <Drawer.Title className="truncate text-[16px] font-extrabold text-[var(--text-primary)]">
                      {picker.food_name}
                    </Drawer.Title>
                    <Drawer.Description className="num mt-0.5 text-[11.5px] text-muted">
                      {Math.round(picker.kcal_per_100)} kcal / 100g
                    </Drawer.Description>
                  </div>
                  <div className="text-right">
                    <p className="num text-[18px] font-extrabold leading-none text-ink">
                      <NumberFlow value={Math.round((picker.kcal_per_100 * pickerGrams) / 100)} />
                      <span className="ml-0.5 text-[11px] font-semibold text-muted">kcal</span>
                    </p>
                    <p className="num mt-1 text-[10.5px] text-muted">
                      蛋 {round1((picker.protein_per_100 * pickerGrams) / 100)} · 碳{" "}
                      {round1((picker.carb_per_100 * pickerGrams) / 100)} · 脂{" "}
                      {round1((picker.fat_per_100 * pickerGrams) / 100)}
                    </p>
                  </div>
                </div>

                <div className="mt-4">
                  {(() => {
                    const sv = resolveFoodServings(picker);
                    return (
                      <PortionInput
                        key={picker.key}
                        value={pickerGramsStr}
                        onChange={setPickerGramsStr}
                        servings={sv.units}
                        preferUnit={sv.preferUnit}
                        ariaLabel="输入份量"
                      />
                    );
                  })()}
                </div>

                {!pickForPlan ? (
                  <div className="mt-3.5">
                    <p className="text-[11px] font-bold text-muted">记入餐次（{dateLabel}）</p>
                    <div className="mt-1.5 grid grid-cols-4 gap-1.5">
                      {MEAL_ORDER.map((mt) => (
                        <button
                          key={mt}
                          type="button"
                          onClick={() => {
                            void hapticLight();
                            setMealType(mt);
                          }}
                          className={`pressable rounded-full py-1.5 text-[12px] font-bold ${
                            mealType === mt
                              ? "bg-[rgb(var(--accent-rgb)/0.18)] text-accent-text"
                              : "smoked-glass text-[var(--text-secondary)]"
                          }`}
                        >
                          {MEAL_TYPE_LABELS[mt]}
                        </button>
                      ))}
                    </div>
                  </div>
                ) : null}

                <div className="mt-4 flex items-center gap-2">
                  {picker.inCart ? (
                    <button
                      type="button"
                      onClick={() => {
                        void hapticLight();
                        setCart((prev) => prev.filter((x) => x.key !== picker.key));
                        setPicker(null);
                      }}
                      className="smoked-glass pressable flex items-center justify-center gap-1 rounded-full px-3.5 py-3 text-[12.5px] font-bold text-danger"
                    >
                      <Trash2 size={14} />
                      移除
                    </button>
                  ) : null}
                  {pickForPlan ? (
                    <button
                      type="button"
                      disabled={pickerGrams <= 0}
                      onClick={savePickerToCart}
                      className="cta-primary pressable flex-1 rounded-full py-3 text-[13px] font-extrabold text-[var(--accent-ink)] disabled:opacity-45"
                    >
                      {picker.inCart
                        ? "更新克数"
                        : `加入${MEAL_TYPE_LABELS[mealType]}待选（继续挑）`}
                    </button>
                  ) : (
                    <>
                      <button
                        type="button"
                        disabled={pickerGrams <= 0}
                        onClick={savePickerToCart}
                        className="smoked-glass pressable flex-1 rounded-full py-3 text-[13px] font-bold text-ink disabled:opacity-45"
                      >
                        {picker.inCart ? "更新克数" : "加入购物袋"}
                      </button>
                      <button
                        type="button"
                        disabled={quickLogSingleMut.isPending || pickerGrams <= 0}
                        onClick={() =>
                          quickLogSingleMut.mutate({ target: picker, grams: pickerGrams })
                        }
                        className="cta-primary pressable flex-[1.2] rounded-full py-3 text-[13px] font-extrabold text-[var(--accent-ink)] disabled:opacity-50"
                      >
                        {quickLogSingleMut.isPending
                          ? "记入中…"
                          : `直接记入${MEAL_TYPE_LABELS[mealType]}`}
                      </button>
                    </>
                  )}
                </div>
              </div>
            ) : null}
          </Drawer.Content>
        </Drawer.Portal>
      </Drawer.Root>

      {/* 购物袋顺手存为常吃抽屉 */}
      <Drawer.Root
        open={saveComboOpen}
        onOpenChange={setSaveComboOpen}
        shouldScaleBackground
        repositionInputs={false}
      >
        <Drawer.Portal>
          <Drawer.Overlay className="fixed inset-0 z-40 bg-[var(--mask)] backdrop-blur-md" />
          <Drawer.Content className="smoked-glass-float fixed inset-x-0 bottom-0 z-50 mx-auto flex max-w-md flex-col rounded-t-[28px] outline-none">
            <Drawer.Handle className="mx-auto mt-3 h-1 w-10 shrink-0 rounded-full bg-[var(--handle-bg)]" />
            <div className="px-5 pb-[max(1rem,env(safe-area-inset-bottom))] pt-3" data-vaul-no-drag>
              <Drawer.Title className="text-[17px] font-semibold text-[var(--text-primary)]">
                把已选食物存为常吃组合
              </Drawer.Title>
              <Drawer.Description className="num mt-0.5 text-[12px] text-muted">
                {MEAL_TYPE_LABELS[mealType]} · {cart.length} 项 · 约 {cartTotalKcal} kcal
              </Drawer.Description>
              <input
                value={comboName}
                onChange={(e) => setComboName(e.target.value)}
                placeholder="如：工作日鸡胸午餐"
                className="smoked-glass mt-3 w-full rounded-xl px-3 py-2.5 text-[16px] text-[var(--text-primary)] outline-none placeholder:text-muted"
              />
              <button
                type="button"
                disabled={saveCartPresetMut.isPending}
                onClick={() => saveCartPresetMut.mutate()}
                className="cta-primary pressable mt-4 w-full rounded-full py-3 text-[13px] font-extrabold text-[var(--accent-ink)] disabled:opacity-50"
              >
                {saveCartPresetMut.isPending ? "保存中…" : "保存常吃组合"}
              </button>
            </div>
          </Drawer.Content>
        </Drawer.Portal>
      </Drawer.Root>

      {/* 搜索无结果时的独立自定义兜底抽屉 */}
      <CustomMealDrawer
        open={customOpen}
        onOpenChange={setCustomOpen}
        logDate={logDate}
        defaultMealType={mealType}
        initialName={debouncedQ}
        onLogged={() => goBackOr(navigate, "/nutrition")}
      />
    </div>
  );
}

function FoodListSkeleton() {
  return (
    <div className="space-y-2 pt-0.5">
      {Array.from({ length: 7 }).map((_, idx) => (
        <div key={idx} className="smoked-glass flex items-center gap-2.5 rounded-[18px] px-2.5 py-2.5">
          <div className="h-11 w-11 shrink-0 animate-pulse rounded-xl bg-[var(--surface-control)]" />
          <div className="min-w-0 flex-1 space-y-1.5">
            <div className="h-3.5 w-2/3 animate-pulse rounded bg-[var(--surface-control)]" />
            <div className="h-3 w-1/2 animate-pulse rounded bg-[var(--surface-control)] opacity-75" />
            <div className="h-2.5 w-4/5 animate-pulse rounded bg-[var(--surface-control)] opacity-50" />
          </div>
          <div className="h-8 w-8 shrink-0 animate-pulse rounded-full bg-[var(--surface-control)]" />
        </div>
      ))}
    </div>
  );
}

function FoodRow({
  food,
  badgeHint,
  selectedGrams,
  onOpen,
  onPick,
}: {
  food: FoodOut;
  badgeHint?: string;
  selectedGrams?: number;
  onOpen: () => void;
  onPick: () => void;
}) {
  const src = resolveFoodImageUrl(food.icon_url);
  const cookLabel = food.cook_state ? COOK_STATE_LABELS[food.cook_state] || food.cook_state : null;
  const highProtein = food.protein_g >= 18;
  return (
    <div className="smoked-glass flex items-center gap-2.5 rounded-[18px] px-2.5 py-2.5">
      <button
        type="button"
        onClick={onOpen}
        className="flex min-w-0 flex-1 items-center gap-2.5 text-left"
      >
        <span className="grid h-11 w-11 shrink-0 place-items-center overflow-hidden rounded-xl bg-[var(--surface-control)]">
          {src ? (
            <img
              src={src}
              alt=""
              className={
                food.custom_image_url ? "h-full w-full object-cover" : "h-9 w-9 object-contain"
              }
              loading="lazy"
            />
          ) : (
            <span className="text-[11px] font-bold text-muted">食</span>
          )}
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex items-center gap-1">
            <span className="truncate text-[13.5px] font-bold text-[var(--text-primary)]">
              {food.name_zh}
            </span>
            {cookLabel ? (
              <span className="shrink-0 rounded border border-[var(--border-subtle)] px-1 py-0.5 text-[9.5px] font-semibold leading-none text-muted">
                {cookLabel}
              </span>
            ) : null}
            {highProtein ? (
              <span className="shrink-0 rounded bg-[rgb(var(--accent-rgb)/0.14)] px-1 py-0.5 text-[9.5px] font-bold leading-none text-accent-text">
                高蛋白
              </span>
            ) : null}
          </span>
          <span className="mt-0.5 flex items-baseline gap-1 text-[11px]">
            <span className="num text-[12.5px] font-extrabold text-[var(--text-primary)]">
              {Math.round(food.kcal)}
            </span>
            <span className="text-[10px] text-muted">kcal/100g</span>
            {badgeHint ? (
              <span className="num ml-auto shrink-0 text-[10px] font-semibold text-muted">
                {badgeHint}
              </span>
            ) : null}
          </span>
          <span className="num mt-0.5 block truncate text-[10.5px] text-muted">
            蛋 {round1(food.protein_g)} · 碳 {round1(food.carb_g)} · 脂 {round1(food.fat_g)}
          </span>
        </span>
      </button>

      <button
        type="button"
        aria-label={`选择${food.name_zh}克数`}
        onClick={onPick}
        className={`pressable flex shrink-0 items-center justify-center rounded-full font-bold ${
          selectedGrams
            ? "cta-primary h-8 min-w-[44px] px-2 text-[11px] text-[var(--accent-ink)]"
            : "h-8 w-8 bg-[rgb(var(--accent-rgb)/0.16)] text-accent-text"
        }`}
      >
        {selectedGrams ? (
          <span className="num">{selectedGrams}g</span>
        ) : (
          <Plus size={15} strokeWidth={2.4} />
        )}
      </button>
    </div>
  );
}
