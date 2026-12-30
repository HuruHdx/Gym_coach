import type { FoodServingUnit } from "../types";

const LIQUID_SERVING_UNITS = new Set(["杯", "瓶", "听", "罐", "ml", "毫升"]);
const LIQUID_NAME_RE =
  /(奶茶|果茶|柠檬茶|拿铁|美式|咖啡|可乐|雪碧|气泡水|苏打水|椰子水|果汁|橙汁|苹果汁|电解质|运动饮料|饮料|豆浆|牛奶|纯奶|鲜奶|酸奶|乳酸菌|奶昔|啤酒|红酒|白酒|黄酒|汤|豆花|小米粥|白粥|瘦肉粥|燕麦粥)/;
const SOLID_OVERRIDE_RE = /(粉|干|片|糖|饼|糕|包|卷|面|饭|肉|酥|冻干|酱)/;

function cleanCount(ratio: number): string | null {
  const candidates = [0.5, 1, 1.5, 2, 2.5, 3, 4, 5];
  for (const c of candidates) {
    if (Math.abs(ratio - c) / c <= 0.1) {
      return Number.isInteger(c) ? String(c) : String(c);
    }
  }
  return null;
}

export function resolveFoodBaseUnit(opts: {
  displayUnit?: string | null;
  category?: string | null;
  servings?: FoodServingUnit[] | null;
  foodName?: string | null;
}): "ml" | "g" {
  const explicit = (opts.displayUnit || "").trim().toLowerCase();
  if (explicit === "ml" || explicit === "g") return explicit;

  if (opts.category === "饮品补剂") {
    const name = (opts.foodName || "").trim();
    // 蛋白粉/肌酸/咖啡粉仍按 g
    if (!/(粉|棒|片|胶囊|丸)/.test(name)) return "ml";
  }

  for (const s of opts.servings || []) {
    const hint = (s.hint || "").toLowerCase();
    if (hint.includes("ml") || hint.includes("毫升")) return "ml";
    if (LIQUID_SERVING_UNITS.has((s.unit || "").trim())) return "ml";
  }

  const name = (opts.foodName || "").trim();
  if (name && LIQUID_NAME_RE.test(name) && !SOLID_OVERRIDE_RE.test(name)) {
    return "ml";
  }
  return "g";
}

/**
 * 格式化食物份量展示：
 * - 液态饮品/奶/汤显示 ml（如 500ml），固态显示 g（如 150g）；
 * - 命中自然份量（如 1碗 / 1杯 / 2个）时直观合并展示（如「1杯 · 500ml」「1碗 · 150g」）。
 */
export function formatFoodPortionLabel(
  grams: number,
  opts: {
    displayUnit?: string | null;
    category?: string | null;
    servings?: FoodServingUnit[] | null;
    foodName?: string | null;
  } = {},
): string {
  const safeG = Math.max(0, Math.round(grams));
  const unit = resolveFoodBaseUnit(opts);
  const baseText = `${safeG}${unit}`;

  if (safeG <= 0) return baseText;
  for (const s of opts.servings || []) {
    if (!s.unit || !Number.isFinite(s.grams) || s.grams <= 0) continue;
    const ratio = safeG / s.grams;
    const pretty = cleanCount(ratio);
    if (pretty) {
      return `${pretty}${s.unit} · ${baseText}`;
    }
  }
  return baseText;
}
