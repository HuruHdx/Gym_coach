"""常见可计数食物的日常份量换算（与 H5 `foodServings.ts` 口径对齐，写入 DB 为 SSOT）。"""

from __future__ import annotations

import re
from typing import Any


def normalize_servings(raw: Any) -> list[dict[str, Any]] | None:
    """校验/清洗 servings 列表；非法则返回 None。"""
    if raw is None:
        return None
    if isinstance(raw, str):
        text = raw.strip()
        if not text or text in ("null", "[]"):
            return None
        try:
            import json

            raw = json.loads(text)
        except (TypeError, ValueError, json.JSONDecodeError):
            return None
    if not isinstance(raw, list) or not raw:
        return None
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        unit = str(item.get("unit") or "").strip()
        try:
            grams = float(item.get("grams"))
        except (TypeError, ValueError):
            continue
        if not unit or grams <= 0 or not (grams == grams):  # NaN guard
            continue
        row: dict[str, Any] = {"unit": unit[:16], "grams": round(grams, 2)}
        hint = item.get("hint")
        if hint is not None and str(hint).strip():
            row["hint"] = str(hint).strip()[:80]
        out.append(row)
    return out or None


def servings_equal(a: Any, b: Any) -> bool:
    na = normalize_servings(a) or []
    nb = normalize_servings(b) or []
    if len(na) != len(nb):
        return False
    for x, y in zip(na, nb):
        if x.get("unit") != y.get("unit"):
            return False
        if abs(float(x.get("grams") or 0) - float(y.get("grams") or 0)) > 1e-6:
            return False
        if (x.get("hint") or None) != (y.get("hint") or None):
            return False
    return True


def infer_default_servings(
    name_zh: str,
    category: str | None = None,
    cook_state: str | None = None,
) -> list[dict[str, Any]] | None:
    """按中文名、分类与生熟态分层推断标准日常单位；
    遵循「干粉/补剂/蛋白棒 → 成品主食/汉堡/寿司/套饭/熟面汤 → 液态奶/饮品 → 坚果油脂 → 家常炒炖菜 → 蛋类 → 水果 → 根茎 → 单肉」优先级，
    彻底防复合成品、干粉、坚果、奶酪、生干面条、叶菜被单原料词或熟食碗装误劫持。
    无法可靠推断则返回 None（不硬塞）。
    """
    name = (name_zh or "").strip()
    cat = (category or "").strip()
    cs = (cook_state or "").strip().lower()
    if not name:
        return None
    is_raw_or_dry = cs == "raw" or bool(re.search(r"[（(][^）)]*(?:生|干)[^）)]*[）)]|干切面|脱水", name))

    # ── 1. 干粉 / 冲调粉 / 补剂 / 蛋白棒 / 芝士片（优先于液态奶与饮品分类，防全脂奶粉变 250ml、蛋白棒变 350ml） ──
    if re.search(r"蛋白粉|肌酸|代餐粉", name):
        return [{"unit": "勺", "grams": 30, "hint": "1平勺约30g"}]
    if re.search(r"蛋白棒|能量棒|鸡胸肠|火腿肠|香肠|油条", name):
        g = 55 if re.search(r"蛋白棒|能量棒", name) else 50
        return [{"unit": "根", "grams": g, "hint": f"1根约{g}g"}]
    if re.search(r"奶粉|豆浆粉|豆奶粉|咖啡粉|奶茶粉|可可粉|藕粉", name):
        return [{"unit": "勺", "grams": 25, "hint": "1大勺约25g"}]
    if re.search(r"芝士片|奶酪片", name):
        return [{"unit": "片", "grams": 20, "hint": "1片约20g"}]
    if "燕麦" in name and not re.search(r"拿铁|奶|饮", name):
        return [{"unit": "勺", "grams": 20, "hint": "1大勺约20g"}]

    # ── 2. 成品主食 / 汉堡 / 寿司 / 套饭 / 熟面粥汤（优先于单原料词，防鸡腿堡/鸡腿饭/三文鱼寿司被原料劫持） ──
    if "吐司" in name:
        return [{"unit": "片", "grams": 35, "hint": "1片约35g"}]
    if re.search(r"全麦面包|切片面包|欧包", name):
        return [{"unit": "片", "grams": 40, "hint": "1片约40g"}]
    if "寿司" in name:
        return [{"unit": "个", "grams": 35, "hint": "1贯约35g"}]
    if cat != "肉蛋水产" and re.search(
        r"贝果|馒头|花卷|包子|窝头|烧饼|肉夹馍|汉堡|鸡腿堡|牛肉堡|鱼堡|虾堡|鸡肉堡|三明治|饭团|鸡蛋灌饼|煎饼果子|手抓饼|葱油饼|肉粽|粽子",
        name,
    ):
        g = (
            70
            if re.search(r"包子|窝头", name)
            else (
                180
                if re.search(r"汉堡|鸡腿堡|牛肉堡|鱼堡|虾堡|鸡肉堡|肉夹馍|灌饼|煎饼果子|三明治", name)
                else (120 if re.search(r"肉粽|粽子", name) else 100)
            )
        )
        return [{"unit": "个", "grams": g, "hint": f"1个约{g}g"}]
    if re.search(r"饺子|水饺|蒸饺|锅贴|汤圆|小笼包|烧麦|丸子|鸡胸肉丸", name):
        g = 20 if "丸" in name else 25
        return [{"unit": "个", "grams": g, "hint": f"1个约{g}g"}]
    if re.search(r"炒饭|盖饭|盖浇饭|拌饭|焖饭|煲仔饭|鸡腿饭|牛肉饭|卤肉饭|排骨饭|烤肉饭|猪脚饭|黄焖鸡米饭", name):
        return [{"unit": "份", "grams": 350, "hint": "1份约350g"}]
    if "米饭" in name and not is_raw_or_dry:
        return [{"unit": "碗", "grams": 150, "hint": "1小碗约150g"}]
    if re.search(r"粥|汤|面条|拉面|拌面|炒面|汤面|牛肉面|炸酱面|热干面|小面|荞麦面|意面|米线|粉丝|螺蛳粉|酸辣粉|河粉", name):
        # 排除鲜叶菜「汤菜」与汤中纯肉项
        if cat == "蔬菜菌菇" or re.search(r"汤菜|（肉）|\(肉\)", name):
            return None
        # 生/干面条、干粉丝、干河粉热密度 300~430kcal/100g，严禁按熟面 250g 碗装（防 800~1090kcal/碗）
        if is_raw_or_dry and not re.search(r"粥|汤", name):
            return None
        return [{"unit": "碗", "grams": 250, "hint": "1碗约250g"}]

    # ── 3. 液态乳品 / 饮品（排除干粉、奶酪芝士、菜品；注意不用裸「糖」以免误杀无糖豆浆/零乳糖牛奶） ──
    if re.search(r"牛奶|脱脂奶|低脂奶|全脂奶|调制乳|豆浆|豆奶|椰奶|燕麦奶", name) and not re.search(
        r"粉|酪|芝士|干|片|奶糖|糖果|糕|油|饼|酥|球|贝", name
    ):
        return [{"unit": "盒", "grams": 250, "hint": "1盒约250ml"}]
    if "酸奶" in name and not re.search(r"疙瘩|奶糖|球|溶豆|冻干", name):
        return [{"unit": "杯", "grams": 150, "hint": "1小杯约150g"}]
    if re.search(r"红酒|葡萄酒", name):
        return [{"unit": "杯", "grams": 150, "hint": "1标准杯约150ml"}]
    if re.search(r"拿铁|美式|咖啡|奶茶|果汁|可乐|雪碧|气泡水|运动饮料", name) or cat == "饮品补剂":
        if re.search(r"粉|片|胶囊|软糖|鸡翅|蛋", name):
            return None
        return [{"unit": "杯", "grams": 350, "hint": "中杯约350ml"}]

    # ── 4. 坚果油脂（优先于水果，防杏仁/核桃被「杏/桃」劫持；油仅匹配食用油/黄油/酱，不劫持油炸/奶油香坚果） ──
    if cat == "坚果油脂" or re.search(r"杏仁|核桃|腰果|巴旦木|开心果|夏威夷果|碧根果|榛子|松子|黄油", name):
        if re.search(r"蛤蟆油|蜂蛹|罐头", name):
            return None
        if re.search(r"(?:^|[^油])油$|油[（(]|酱|黄油", name) and not re.search(r"油炸|过油|奶油香", name):
            return [{"unit": "勺", "grams": 10, "hint": "1汤匙约10g"}]
        if not re.search(r"牛奶|豆奶|椰奶|燕麦奶|杏仁奶|核桃奶|露|饮|糊|粉", name):
            return [{"unit": "把", "grams": 15, "hint": "1小把约15g"}]

    # ── 5. 复合家常炒/炖/焖/烩菜 ──
    if re.search(r"炖|焖|烩|炒|煲", name) and cat == "常见熟食外食":
        return [{"unit": "份", "grams": 250, "hint": "1份约250g"}]

    # ── 6. 蛋类（排除蛋粉、复合菜/主食） ──
    if re.search(r"鸡蛋|水煮蛋|荷包蛋|煎蛋|茶叶蛋|卤蛋|皮蛋|鹌鹑蛋|鸭蛋|鹅蛋", name) and not re.search(
        r"粉|面|饼|炒|炖|焖|羹|汤|糕|卷|饭", name
    ):
        if re.search(r"鸡蛋白|蛋清", name):
            return [{"unit": "个", "grams": 33, "hint": "1个蛋白约33g"}]
        if "鸭蛋白" in name:
            return [{"unit": "个", "grams": 40, "hint": "1个蛋白约40g"}]
        if "鹅蛋白" in name:
            return [{"unit": "个", "grams": 70, "hint": "1个蛋白约70g"}]
        if re.search(r"鸡蛋黄|蛋黄", name):
            return [{"unit": "个", "grams": 17, "hint": "1个蛋黄约17g"}]
        if "鹌鹑蛋" in name:
            return [{"unit": "个", "grams": 10, "hint": "1个约10g"}]
        if "皮蛋" in name:
            return [{"unit": "个", "grams": 60, "hint": "1个约60g"}]
        if "鸭蛋" in name:
            return [{"unit": "个", "grams": 65, "hint": "1个约65g"}]
        if "鹅蛋" in name:
            return [{"unit": "个", "grams": 130, "hint": "1个约130g"}]
        return [{"unit": "个", "grams": 50, "hint": "中等1个约50g"}]

    # ── 7. 水果（按分类隔离 + 多字具体名优先于单字「桃/梨/葡萄」，防樱桃/猕猴桃/鳄梨/葡萄柚/棠梨花/樱桃萝卜误判） ──
    if re.search(r"圣女果|小番茄|樱桃番茄", name) and not re.search(r"干|脯|酱|汁|罐头", name):
        return [{"unit": "把", "grams": 50, "hint": "1小把约50g"}]
    is_fruit_cat = (cat == "水果") or (not cat and not re.search(r"花|萝卜|缨|菜|叶|苗|奶|调制乳", name))
    if is_fruit_cat and not re.search(r"干|脯|酱|汁|茶|罐头|饼|糕|派|仁", name):
        if "香蕉" in name and "苹果" not in name:
            return [{"unit": "根", "grams": 100, "hint": "中等1根去皮约100g"}]
        if re.search(r"草莓|蓝莓|树莓|车厘子|樱桃|大枣|红枣", name):
            return [{"unit": "把", "grams": 50, "hint": "1小把约50g"}]
        if re.search(r"猕猴桃|奇异果|李子|无花果", name) or (cat == "水果" and "杏" in name):
            return [{"unit": "个", "grams": 80, "hint": "1个约80g"}]
        if re.search(r"牛油果|鳄梨|橘子|桔子|柑", name):
            return [{"unit": "个", "grams": 120, "hint": "中等1个约120g"}]
        if re.search(r"西柚|葡萄柚", name):
            return [{"unit": "个", "grams": 180, "hint": "中等1个约180g"}]
        if re.search(r"苹果|梨|橙子|桃|柚子|火龙果|石榴", name):
            return [{"unit": "个", "grams": 180, "hint": "中等1个约180g"}]
        if re.search(r"葡萄|提子", name):
            return [{"unit": "把", "grams": 50, "hint": "1小把约50g"}]

    # ── 8. 根茎谷物（排除叶菜、脱水/干制/罐头/切丁、玉米笋、复合菜） ──
    if "玉米" in name and not re.search(r"面|片|粥|油|淀粉|炒|炖|汤|羹|粒|糁|干|笋|罐头", name):
        return [{"unit": "根", "grams": 180, "hint": "1根可食部约180g"}]
    if re.search(r"红薯|紫薯|地瓜|土豆|马铃薯", name) and not re.search(
        r"粉|条|片|泥|丝|丁|块|脱水|干|罐头|炖|炒|焖|烧|汤|沙拉|叶|苗|尖|藤", name
    ):
        return [{"unit": "个", "grams": 150, "hint": "中等1个约150g"}]

    # ── 9. 单一肉排 ──
    if re.search(r"鸡胸肉|鸡腿|鸡翅|牛排|三文鱼|巴沙鱼|鳕鱼", name) and not re.search(
        r"饭|面|堡|卷|饼|炒|炖|焖|汤|粥|沙拉|干|寿司|丸|泥|松|罐头|串|丝|丁|片", name
    ):
        g = 45 if "鸡翅" in name else (120 if "鸡腿" in name else 150)
        unit = "个" if re.search(r"鸡翅|鸡腿", name) else "块"
        return [{"unit": unit, "grams": g, "hint": f"1{unit}约{g}g"}]

    return None
