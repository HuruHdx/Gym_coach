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
  const cs = (food.cook_state || "").trim().toLowerCase();
  const isRawOrDry =
    cs === "raw" || /[（(][^）)]*(?:生|干)[^）)]*[）)]|干切面|脱水/.test(name);

  // 1. 干粉 / 冲调粉 / 补剂 / 蛋白棒 / 芝士片（优先于液态奶与饮品分类，防全脂奶粉变 250ml、蛋白棒变 350ml）
  if (/蛋白粉|肌酸|代餐粉/.test(name)) {
    return { units: [{ unit: "勺", grams: 30, hint: "1平勺约30g" }], preferUnit: true };
  }
  if (/蛋白棒|能量棒|鸡胸肠|火腿肠|香肠|油条/.test(name)) {
    const g = /蛋白棒|能量棒/.test(name) ? 55 : 50;
    return { units: [{ unit: "根", grams: g, hint: `1根约${g}g` }], preferUnit: true };
  }
  if (/奶粉|豆浆粉|豆奶粉|咖啡粉|奶茶粉|可可粉|藕粉/.test(name)) {
    return { units: [{ unit: "勺", grams: 25, hint: "1大勺约25g" }], preferUnit: true };
  }
  if (/芝士片|奶酪片/.test(name)) {
    return { units: [{ unit: "片", grams: 20, hint: "1片约20g" }], preferUnit: true };
  }
  if (/燕麦/.test(name) && !/拿铁|奶|饮/.test(name)) {
    return { units: [{ unit: "勺", grams: 20, hint: "1大勺约20g" }], preferUnit: false };
  }

  // 2. 成品主食 / 汉堡 / 寿司 / 套饭 / 熟面粥汤（优先于单一原料词，防鸡腿堡/鸡腿饭/三文鱼寿司被劫持）
  if (/吐司/.test(name)) {
    return { units: [{ unit: "片", grams: 35, hint: "1片约35g" }], preferUnit: true };
  }
  if (/全麦面包|切片面包|欧包/.test(name)) {
    return { units: [{ unit: "片", grams: 40, hint: "1片约40g" }], preferUnit: true };
  }
  if (/寿司/.test(name)) {
    return { units: [{ unit: "个", grams: 35, hint: "1贯约35g" }], preferUnit: true };
  }
  if (
    cat !== "肉蛋水产" &&
    /贝果|馒头|花卷|包子|窝头|烧饼|肉夹馍|汉堡|鸡腿堡|牛肉堡|鱼堡|虾堡|鸡肉堡|三明治|饭团|鸡蛋灌饼|煎饼果子|手抓饼|葱油饼|肉粽|粽子/.test(
      name,
    )
  ) {
    const g = /包子|窝头/.test(name)
      ? 70
      : /汉堡|鸡腿堡|牛肉堡|鱼堡|虾堡|鸡肉堡|肉夹馍|灌饼|煎饼果子|三明治/.test(name)
        ? 180
        : /肉粽|粽子/.test(name)
          ? 120
          : 100;
    return { units: [{ unit: "个", grams: g, hint: `1个约${g}g` }], preferUnit: true };
  }
  if (/饺子|水饺|蒸饺|锅贴|汤圆|小笼包|烧麦|丸子|鸡胸肉丸/.test(name)) {
    const g = /丸/.test(name) ? 20 : 25;
    return { units: [{ unit: "个", grams: g, hint: `1个约${g}g` }], preferUnit: true };
  }
  if (/炒饭|盖饭|盖浇饭|拌饭|焖饭|煲仔饭|鸡腿饭|牛肉饭|卤肉饭|排骨饭|烤肉饭|猪脚饭|黄焖鸡米饭/.test(name)) {
    return { units: [{ unit: "份", grams: 350, hint: "1份约350g" }], preferUnit: false };
  }
  if (/米饭/.test(name) && !isRawOrDry) {
    return { units: [{ unit: "碗", grams: 150, hint: "1小碗约150g" }], preferUnit: false };
  }
  if (/粥|汤|面条|拉面|拌面|炒面|汤面|牛肉面|炸酱面|热干面|小面|荞麦面|意面|米线|粉丝|螺蛳粉|酸辣粉|河粉/.test(name)) {
    if (cat === "蔬菜菌菇" || /汤菜|（肉）|\(肉\)/.test(name)) {
      return { units: [], preferUnit: false };
    }
    if (isRawOrDry && !/粥|汤/.test(name)) {
      return { units: [], preferUnit: false };
    }
    return { units: [{ unit: "碗", grams: 250, hint: "1碗约250g" }], preferUnit: false };
  }

  // 3. 液态乳品 / 饮品（排除干粉、奶酪芝士、菜品；不用裸「糖」防误杀无糖豆浆/零乳糖牛奶）
  if (
    /牛奶|脱脂奶|低脂奶|全脂奶|调制乳|豆浆|豆奶|椰奶|燕麦奶/.test(name) &&
    !/粉|酪|芝士|干|片|奶糖|糖果|糕|油|饼|酥|球|贝/.test(name)
  ) {
    return {
      units: [{ unit: "盒", grams: 250, hint: "1盒约250ml" }],
      preferUnit: true,
    };
  }
  if (/酸奶/.test(name) && !/疙瘩|奶糖|球|溶豆|冻干/.test(name)) {
    return {
      units: [{ unit: "杯", grams: 150, hint: "1小杯约150g" }],
      preferUnit: true,
    };
  }
  if (/红酒|葡萄酒/.test(name)) {
    return {
      units: [{ unit: "杯", grams: 150, hint: "1标准杯约150ml" }],
      preferUnit: true,
    };
  }
  if (/拿铁|美式|咖啡|奶茶|果汁|可乐|雪碧|气泡水|运动饮料/.test(name) || cat === "饮品补剂") {
    if (/粉|片|胶囊|软糖|鸡翅|蛋/.test(name)) {
      return { units: [], preferUnit: false };
    }
    return {
      units: [{ unit: "杯", grams: 350, hint: "中杯约350ml" }],
      preferUnit: true,
    };
  }

  // 4. 坚果油脂（优先于水果，防杏仁/核桃被「杏/桃」劫持；油仅匹配食用油/黄油/酱，不劫持油炸/奶油香坚果）
  if (cat === "坚果油脂" || /杏仁|核桃|腰果|巴旦木|开心果|夏威夷果|碧根果|榛子|松子|黄油/.test(name)) {
    if (/蛤蟆油|蜂蛹|罐头/.test(name)) {
      return { units: [], preferUnit: false };
    }
    if (/(?:^|[^油])油$|油[（(]|酱|黄油/.test(name) && !/油炸|过油|奶油香/.test(name)) {
      return { units: [{ unit: "勺", grams: 10, hint: "1汤匙约10g" }], preferUnit: false };
    }
    if (!/牛奶|豆奶|椰奶|燕麦奶|杏仁奶|核桃奶|露|饮|糊|粉/.test(name)) {
      return { units: [{ unit: "把", grams: 15, hint: "1小把约15g" }], preferUnit: false };
    }
  }

  // 5. 复合家常炒/炖/焖/烩菜
  if (/炖|焖|烩|炒|煲/.test(name) && cat === "常见熟食外食") {
    return { units: [{ unit: "份", grams: 250, hint: "1份约250g" }], preferUnit: false };
  }

  // 6. 蛋类（排除蛋粉、复合菜/主食）
  if (
    /鸡蛋|水煮蛋|荷包蛋|煎蛋|茶叶蛋|卤蛋|皮蛋|鹌鹑蛋|鸭蛋|鹅蛋/.test(name) &&
    !/粉|面|饼|炒|炖|焖|羹|汤|糕|卷|饭/.test(name)
  ) {
    if (/鸡蛋白|蛋清/.test(name)) {
      return { units: [{ unit: "个", grams: 33, hint: "1个蛋白约33g" }], preferUnit: true };
    }
    if (/鸭蛋白/.test(name)) {
      return { units: [{ unit: "个", grams: 40, hint: "1个蛋白约40g" }], preferUnit: true };
    }
    if (/鹅蛋白/.test(name)) {
      return { units: [{ unit: "个", grams: 70, hint: "1个蛋白约70g" }], preferUnit: true };
    }
    if (/鸡蛋黄|蛋黄/.test(name)) {
      return { units: [{ unit: "个", grams: 17, hint: "1个蛋黄约17g" }], preferUnit: true };
    }
    if (/鹌鹑蛋/.test(name)) {
      return { units: [{ unit: "个", grams: 10, hint: "1个约10g" }], preferUnit: true };
    }
    if (/皮蛋/.test(name)) {
      return { units: [{ unit: "个", grams: 60, hint: "1个约60g" }], preferUnit: true };
    }
    if (/鸭蛋/.test(name)) {
      return { units: [{ unit: "个", grams: 65, hint: "1个约65g" }], preferUnit: true };
    }
    if (/鹅蛋/.test(name)) {
      return { units: [{ unit: "个", grams: 130, hint: "1个约130g" }], preferUnit: true };
    }
    return { units: [{ unit: "个", grams: 50, hint: "中等1个约50g" }], preferUnit: true };
  }

  // 7. 水果（按分类隔离 + 多字具体名优先于单字「桃/梨/葡萄」）
  if (/圣女果|小番茄|樱桃番茄/.test(name) && !/干|脯|酱|汁|罐头/.test(name)) {
    return { units: [{ unit: "把", grams: 50, hint: "1小把约50g" }], preferUnit: false };
  }
  const isFruitCat = cat === "水果" || (!cat && !/花|萝卜|缨|菜|叶|苗|奶|调制乳/.test(name));
  if (isFruitCat && !/干|脯|酱|汁|茶|罐头|饼|糕|派|仁/.test(name)) {
    if (/香蕉/.test(name) && !/苹果/.test(name)) {
      return { units: [{ unit: "根", grams: 100, hint: "中等1根去皮约100g" }], preferUnit: true };
    }
    if (/草莓|蓝莓|树莓|车厘子|樱桃|大枣|红枣/.test(name)) {
      return { units: [{ unit: "把", grams: 50, hint: "1小把约50g" }], preferUnit: false };
    }
    if (/猕猴桃|奇异果|李子|无花果/.test(name) || (cat === "水果" && /杏/.test(name))) {
      return { units: [{ unit: "个", grams: 80, hint: "1个约80g" }], preferUnit: true };
    }
    if (/牛油果|鳄梨|橘子|桔子|柑/.test(name)) {
      return { units: [{ unit: "个", grams: 120, hint: "中等1个约120g" }], preferUnit: true };
    }
    if (/西柚|葡萄柚/.test(name)) {
      return { units: [{ unit: "个", grams: 180, hint: "中等1个约180g" }], preferUnit: true };
    }
    if (/苹果|梨|橙子|桃|柚子|火龙果|石榴/.test(name)) {
      return { units: [{ unit: "个", grams: 180, hint: "中等1个约180g" }], preferUnit: true };
    }
    if (/葡萄|提子/.test(name)) {
      return { units: [{ unit: "把", grams: 50, hint: "1小把约50g" }], preferUnit: false };
    }
  }

  // 8. 根茎谷物（排除叶菜、脱水/干制/罐头/切丁、玉米笋、复合菜）
  if (/玉米/.test(name) && !/面|片|粥|油|淀粉|炒|炖|汤|羹|粒|糁|干|笋|罐头/.test(name)) {
    return { units: [{ unit: "根", grams: 180, hint: "1根可食部约180g" }], preferUnit: true };
  }
  if (/红薯|紫薯|地瓜|土豆|马铃薯/.test(name) && !/粉|条|片|泥|丝|丁|块|脱水|干|罐头|炖|炒|焖|烧|汤|沙拉|叶|苗|尖|藤/.test(name)) {
    return { units: [{ unit: "个", grams: 150, hint: "中等1个约150g" }], preferUnit: false };
  }

  // 9. 单一肉排
  if (/鸡胸肉|鸡腿|鸡翅|牛排|三文鱼|巴沙鱼|鳕鱼/.test(name) && !/饭|面|堡|卷|饼|炒|炖|焖|汤|粥|沙拉|干|寿司|丸|泥|松|罐头|串|丝|丁|片/.test(name)) {
    const g = /鸡翅/.test(name) ? 45 : /鸡腿/.test(name) ? 120 : 150;
    const unit = /鸡翅|鸡腿/.test(name) ? "个" : "块";
    return { units: [{ unit, grams: g, hint: `1${unit}约${g}g` }], preferUnit: false };
  }

  return { units: [], preferUnit: false };
}
