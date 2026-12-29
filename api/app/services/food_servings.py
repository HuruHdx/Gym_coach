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
    name_zh: str, category: str | None = None
) -> list[dict[str, Any]] | None:
    """按中文名推断标准日常单位；无法可靠推断则返回 None（不硬塞）。"""
    name = (name_zh or "").strip()
    cat = (category or "").strip()
    if not name:
        return None

    # 蛋类（排除鸡蛋面/灌饼等主食）
    if re.search(r"鸡蛋|水煮蛋|荷包蛋|煎蛋|茶叶蛋|卤蛋|鹌鹑蛋|鸭蛋|鹅蛋", name) and not re.search(
        r"面|饼|炒|羹|汤|糕|卷", name
    ):
        if re.search(r"鸡蛋白|蛋清", name):
            return [{"unit": "个", "grams": 33, "hint": "1个蛋白约33g"}]
        if re.search(r"鸡蛋黄|蛋黄", name):
            return [{"unit": "个", "grams": 17, "hint": "1个蛋黄约17g"}]
        if "鹌鹑蛋" in name:
            return [{"unit": "个", "grams": 10, "hint": "1个约10g"}]
        if "鸭蛋" in name:
            return [{"unit": "个", "grams": 65, "hint": "1个约65g"}]
        return [{"unit": "个", "grams": 50, "hint": "中等1个约50g"}]

    if "吐司" in name:
        return [{"unit": "片", "grams": 35, "hint": "1片约35g"}]
    if re.search(r"全麦面包|切片面包|欧包", name):
        return [{"unit": "片", "grams": 40, "hint": "1片约40g"}]
    if re.search(r"贝果|馒头|花卷|包子|窝头|烧饼|肉夹馍|汉堡|三明治|饭团|鸡蛋灌饼|手抓饼", name):
        g = 70 if re.search(r"包子|窝头", name) else (180 if re.search(r"汉堡|肉夹馍|灌饼|三明治", name) else 100)
        return [{"unit": "个", "grams": g, "hint": f"1个约{g}g"}]
    if re.search(r"饺子|水饺|汤圆|小笼包|烧麦|丸子|鸡胸肉丸", name):
        g = 20 if "丸" in name else 25
        return [{"unit": "个", "grams": g, "hint": f"1个约{g}g"}]

    if re.search(r"蛋白粉|肌酸|代餐粉", name):
        return [{"unit": "勺", "grams": 30, "hint": "1平勺约30g"}]
    if "燕麦" in name and not re.search(r"拿铁|奶|饮", name):
        return [{"unit": "勺", "grams": 20, "hint": "1大勺约20g"}]

    if re.search(r"牛奶|脱脂奶|低脂奶|全脂奶|豆浆|豆奶|椰奶|燕麦奶", name):
        return [{"unit": "盒", "grams": 250, "hint": "1盒约250ml"}]
    if "酸奶" in name:
        return [{"unit": "杯", "grams": 150, "hint": "1小杯约150g"}]
    if re.search(r"拿铁|美式|咖啡|奶茶|果汁|可乐|雪碧|气泡水|运动饮料", name) or cat == "饮品补剂":
        if re.search(r"粉|片|胶囊|软糖", name):
            return None
        return [{"unit": "杯", "grams": 350, "hint": "中杯约350ml"}]

    if "香蕉" in name and "苹果" not in name:
        return [{"unit": "根", "grams": 100, "hint": "中等1根去皮约100g"}]
    if re.search(r"苹果|梨|橙子|橘子|桔子|柑|桃|西柚|柚子|火龙果|石榴|牛油果", name):
        g = 120 if re.search(r"牛油果|橘子|桔子|柑", name) else 180
        return [{"unit": "个", "grams": g, "hint": f"中等1个约{g}g"}]
    if re.search(r"猕猴桃|奇异果|李子|杏|无花果", name):
        return [{"unit": "个", "grams": 80, "hint": "1个约80g"}]
    if re.search(r"草莓|蓝莓|树莓|圣女果|小番茄|葡萄|提子|车厘子|樱桃|大枣|红枣", name):
        return [{"unit": "把", "grams": 50, "hint": "1小把约50g"}]

    if "玉米" in name and not re.search(r"面|片|粥|油|淀粉", name):
        return [{"unit": "根", "grams": 180, "hint": "1根可食部约180g"}]
    if re.search(r"红薯|紫薯|地瓜|土豆|马铃薯", name) and not re.search(r"粉|条|片|泥|丝", name):
        return [{"unit": "个", "grams": 150, "hint": "中等1个约150g"}]
    if re.search(r"米饭|炒饭|盖饭|拌饭|焖饭", name):
        return [{"unit": "碗", "grams": 150, "hint": "1小碗约150g"}]
    if re.search(r"粥|汤|面条|拉面|拌面|米线|粉丝|螺蛳粉|河粉", name):
        return [{"unit": "碗", "grams": 250, "hint": "1碗约250g"}]

    if re.search(r"蛋白棒|能量棒|鸡胸肠|火腿肠|香肠", name):
        g = 55 if re.search(r"蛋白棒|能量棒", name) else 50
        return [{"unit": "根", "grams": g, "hint": f"1根约{g}g"}]
    if re.search(r"鸡胸肉|鸡腿|鸡翅|牛排|三文鱼|巴沙鱼|鳕鱼", name):
        g = 45 if "鸡翅" in name else (120 if "鸡腿" in name else 150)
        unit = "个" if re.search(r"鸡翅|鸡腿", name) else "块"
        return [{"unit": unit, "grams": g, "hint": f"1{unit}约{g}g"}]
    if cat == "坚果油脂":
        if re.search(r"油|酱|黄油", name):
            return [{"unit": "勺", "grams": 10, "hint": "1汤匙约10g"}]
        return [{"unit": "把", "grams": 15, "hint": "1小把约15g"}]

    return None
