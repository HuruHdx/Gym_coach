import type { FoodCategory, MealType } from "../types";

export type FoodsCartItem = {
  key: string;
  food_id?: number;
  food_name: string;
  grams: number;
  kcal_per_100: number;
  protein_per_100: number;
  carb_per_100: number;
  fat_per_100: number;
  icon_url?: string;
};

export type FoodsRailKey = "core" | "recent" | FoodCategory;
export type FoodsTraitFilter = "all" | "high_protein" | "low_kcal" | "low_fat";
export type FoodsLibraryMode = "browse" | "plan";

export type SavedFoodsLibraryState = {
  q: string;
  rail: FoodsRailKey;
  trait: FoodsTraitFilter;
  mealType: MealType;
  logDate: string;
  cart: FoodsCartItem[];
  mainScrollTop: number;
  asideScrollTop: number;
};

let browseState: SavedFoodsLibraryState | null = null;
let planPickerState: SavedFoodsLibraryState | null = null;

export function getFoodsSavedState(mode: FoodsLibraryMode = "browse"): SavedFoodsLibraryState | null {
  return mode === "plan" ? planPickerState : browseState;
}

export function setFoodsSavedState(
  next: SavedFoodsLibraryState | null,
  mode: FoodsLibraryMode = "browse",
) {
  if (mode === "plan") {
    planPickerState = next;
  } else {
    browseState = next;
  }
}

/** 在食谱选品模式下从食物详情页直接加入待选篮，返回食物库时保留搜索词与完整待选篮 */
export function appendFoodToPlanPickerCart(item: FoodsCartItem, mealType: MealType, logDate: string) {
  const prev = planPickerState;
  const baseCart = prev && prev.mealType === mealType ? prev.cart : [];
  const exists = baseCart.some((x) => x.key === item.key);
  const nextCart = exists
    ? baseCart.map((x) => (x.key === item.key ? { ...x, grams: item.grams } : x))
    : [...baseCart, item];

  planPickerState = {
    q: prev?.q ?? "",
    rail: prev?.rail ?? "core",
    trait: prev?.trait ?? "all",
    mealType,
    logDate,
    cart: nextCart,
    mainScrollTop: prev?.mainScrollTop ?? 0,
    asideScrollTop: prev?.asideScrollTop ?? 0,
  };
}

/** 切换账号或退出登录时清理双模式食物库缓存，防串号 */
export function clearFoodsSavedState() {
  browseState = null;
  planPickerState = null;
}
