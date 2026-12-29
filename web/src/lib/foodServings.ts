import type { FoodServingUnit } from "../types";

export type ResolvedServings = {
  /** 常见日常单位列表（不含“克”，UI 自动附加“克”） */
  units: FoodServingUnit[];
  /** 是否默认优先选中日常单位（如鸡蛋默认“个”、吐司默认“片”、牛奶默认“盒”） */
  preferUnit: boolean;
};

type FoodLike = {
  name_zh?: string | null;
  food_name?: string | null;
  category?: string | null;
  cook_state?: string | null;
  servings?: FoodServingUnit[] | null;
};

const DEFAULT_UNIT_PREFERRED = new Set(["个", "片", "盒", "瓶", "杯", "根"]);

/**
 * 决定是否默认优先按日常单位展示（底层记账依然统一折算为克）：
 * - 天然按件计数的食材（鸡蛋/吐司/牛奶/酸奶/香蕉/蛋白棒/包子/咖啡等）及蛋白粉(勺)默认按单位；
 * - 称重/散装型食材（坚果油脂、蔬菜菌菇、米饭、生鲜肉类、散装浆果、燕麦、根茎等）默认按克，同时提供顶部一键切换单位。
 */
function shouldPreferUnit(name: string, unit: string, category: string): boolean {
  if (category === "坚果油脂" || category === "蔬菜菌菇") {
    return false;
  }
  if (unit === "勺") {
    return /蛋白粉|肌酸|代餐粉/.test(name);
  }
  if (!DEFAULT_UNIT_PREFERRED.has(unit)) {
    return false;
  }
  // 根茎类、生鲜肉类、燕麦与散装浆果健身称重更习惯默认按克
  if (/红薯|紫薯|地瓜|土豆|马铃薯|山药|芋头|燕麦|蓝莓|草莓|圣女果|车厘子|樱桃|葡萄|提子|鸡胸|牛肉|猪|鱼|虾/.test(name)) {
    return false;
  }
  return true;
}

/**
 * 解析食物常见份量单位：
 * 1. 优先读取后端 DB 下发的 `food.servings`（唯一真相）；
 * 2. 后端字段未下发前，为高频天然可计数食材提供营养学标准换算（底层记账仍统一折算为克 g）。
 */
export function resolveFoodServings(food: FoodLike | null | undefined): ResolvedServings {
  if (!food) return { units: [], preferUnit: false };

  const name = (food.name_zh || food.food_name || "").trim();
  const cat = (food.category || "").trim();
  if (Array.isArray(food.servings) && food.servings.length > 0) {
    const valid = food.servings.filter((s) => s && s.unit && s.grams > 0);
    if (valid.length > 0) {
      return { units: valid, preferUnit: shouldPreferUnit(name, valid[0].unit, cat) };
    }
  }

  if (!name) return { units: [], preferUnit: false };

  // 蛋类（优先排除鸡蛋面/鸡蛋灌饼等主食）
  if (/鸡蛋|水煮蛋|荷包蛋|煎蛋|茶叶蛋|卤蛋|鹌鹑蛋|鸭蛋|鹅蛋/.test(name) && !/面|饼|炒|羹|汤|糕|卷/.test(name)) {
    if (/鸡蛋白|蛋清/.test(name)) {
      return { units: [{ unit: "个", grams: 33, hint: "1个蛋白约33g" }], preferUnit: true };
    }
    if (/鸡蛋黄|蛋黄/.test(name)) {
      return { units: [{ unit: "个", grams: 17, hint: "1个蛋黄约17g" }], preferUnit: true };
    }
    if (/鹌鹑蛋/.test(name)) {
      return { units: [{ unit: "个", grams: 10, hint: "1个约10g" }], preferUnit: true };
    }
    if (/鸭蛋/.test(name)) {
      return { units: [{ unit: "个", grams: 65, hint: "1个约65g" }], preferUnit: true };
    }
    return { units: [{ unit: "个", grams: 50, hint: "中等1个约50g" }], preferUnit: true };
  }

  // 吐司 / 切片面包 / 贝果 / 馒头 / 包子 / 鸡蛋灌饼
  if (/吐司/.test(name)) {
    return { units: [{ unit: "片", grams: 35, hint: "1片约35g" }], preferUnit: true };
  }
  if (/全麦面包|切片面包|欧包/.test(name)) {
    return { units: [{ unit: "片", grams: 40, hint: "1片约40g" }], preferUnit: true };
  }
  if (/贝果|馒头|花卷|包子|窝头|烧饼|肉夹馍|汉堡|三明治|饭团|鸡蛋灌饼|手抓饼/.test(name)) {
    const g = /包子|窝头/.test(name) ? 70 : /汉堡|肉夹馍|灌饼|三明治/.test(name) ? 180 : 100;
    return { units: [{ unit: "个", grams: g, hint: `1个约${g}g` }], preferUnit: true };
  }
  if (/饺子|水饺|汤圆|小笼包|烧麦|丸子|鸡胸肉丸/.test(name)) {
    const g = /丸/.test(name) ? 20 : 25;
    return { units: [{ unit: "个", grams: g, hint: `1个约${g}g` }], preferUnit: true };
  }

  // 蛋白粉 / 补剂粉 / 燕麦
  if (/蛋白粉|肌酸|代餐粉/.test(name)) {
    return { units: [{ unit: "勺", grams: 30, hint: "1平勺约30g" }], preferUnit: true };
  }
  if (/燕麦/.test(name) && !/拿铁|奶|饮/.test(name)) {
    return { units: [{ unit: "勺", grams: 20, hint: "1大勺约20g" }], preferUnit: false };
  }

  // 奶类 / 酸奶 / 咖啡 / 饮品
  if (/牛奶|脱脂奶|低脂奶|全脂奶|豆浆|豆奶|椰奶|燕麦奶/.test(name)) {
    return {
      units: [{ unit: "盒", grams: 250, hint: "1盒约250ml" }],
      preferUnit: true,
    };
  }
  if (/酸奶/.test(name)) {
    return {
      units: [{ unit: "杯", grams: 150, hint: "1小杯约150g" }],
      preferUnit: true,
    };
  }
  if (/拿铁|美式|咖啡|奶茶|果汁|可乐|雪碧|气泡水|运动饮料/.test(name) || cat === "饮品补剂") {
    return {
      units: [{ unit: "杯", grams: 350, hint: "中杯约350ml" }],
      preferUnit: true,
    };
  }

  // 常见水果
  if (/香蕉/.test(name) && !/苹果/.test(name)) {
    return { units: [{ unit: "根", grams: 100, hint: "中等1根去皮约100g" }], preferUnit: true };
  }
  if (/苹果|梨|橙子|橘子|桔子|柑|桃|西柚|柚子|火龙果|石榴|牛油果/.test(name)) {
    const g = /牛油果|橘子|桔子|柑/.test(name) ? 120 : 180;
    return { units: [{ unit: "个", grams: g, hint: `中等1个约${g}g` }], preferUnit: true };
  }
  if (/猕猴桃|奇异果|李子|杏|无花果/.test(name)) {
    return { units: [{ unit: "个", grams: 80, hint: "1个约80g" }], preferUnit: true };
  }
  if (/草莓|蓝莓|树莓|圣女果|小番茄|葡萄|提子|车厘子|樱桃|大枣|红枣/.test(name)) {
    return { units: [{ unit: "把", grams: 50, hint: "1小把约50g" }], preferUnit: false };
  }

  // 根茎 / 主食碗装
  if (/玉米/.test(name) && !/面|片|粥|油|淀粉/.test(name)) {
    return { units: [{ unit: "根", grams: 180, hint: "1根可食部约180g" }], preferUnit: true };
  }
  if (/红薯|紫薯|地瓜|土豆|马铃薯/.test(name) && !/粉|条|片|泥|丝/.test(name)) {
    return { units: [{ unit: "个", grams: 150, hint: "中等1个约150g" }], preferUnit: false };
  }
  if (/米饭|炒饭|盖饭|拌饭|焖饭/.test(name)) {
    return { units: [{ unit: "碗", grams: 150, hint: "1小碗约150g" }], preferUnit: false };
  }
  if (/粥|汤|面条|拉面|拌面|米线|粉丝|螺蛳粉|河粉/.test(name)) {
    return { units: [{ unit: "碗", grams: 250, hint: "1碗约250g" }], preferUnit: false };
  }

  // 肉排 / 鸡胸 / 鸡腿 / 坚果 / 蛋白棒
  if (/蛋白棒|能量棒|鸡胸肠|火腿肠|香肠/.test(name)) {
    const g = /蛋白棒|能量棒/.test(name) ? 55 : 50;
    return { units: [{ unit: "根", grams: g, hint: `1根约${g}g` }], preferUnit: true };
  }
  if (/鸡胸肉|鸡腿|鸡翅|牛排|三文鱼|巴沙鱼|鳕鱼/.test(name)) {
    const g = /鸡翅/.test(name) ? 45 : /鸡腿/.test(name) ? 120 : 150;
    const unit = /鸡翅|鸡腿/.test(name) ? "个" : "块";
    return { units: [{ unit, grams: g, hint: `1${unit}约${g}g` }], preferUnit: false };
  }
  if (cat === "坚果油脂") {
    if (/油|酱|黄油/.test(name)) {
      return { units: [{ unit: "勺", grams: 10, hint: "1汤匙约10g" }], preferUnit: false };
    }
    return { units: [{ unit: "把", grams: 15, hint: "1小把约15g" }], preferUnit: false };
  }

  return { units: [], preferUnit: false };
}
