"""Verify api/assets/foods_seed.json — Phase-1 acceptance gate.

Usage (from api/):
  .\\.venv\\Scripts\\python.exe scripts/verify_foods_seed.py
"""
from __future__ import annotations

import json
import random
import sys
from collections import Counter
from pathlib import Path

API_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = API_DIR.parent
SEED = API_DIR / "assets" / "foods_seed.json"
ICON_DIR = REPO_ROOT / "web" / "public" / "foods" / "3d"
PREVIEW_MD = API_DIR / "assets" / "foods_core_preview.md"

CATEGORIES = {
    "主食谷薯",
    "肉蛋水产",
    "豆奶乳品",
    "蔬菜菌菇",
    "水果",
    "坚果油脂",
    "饮品补剂",
    "常见熟食外食",
}
COOK_STATES = {"raw", "cooked", "ready"}
ZERO_KCAL_WHITELIST = ("白开水", "黑咖啡", "无糖茶", "无糖绿茶", "无糖红茶", "气泡水", "无糖可乐")

SEARCH_QUERIES = [
    "鸡胸肉",
    "米饭",
    "鸡蛋",
    "牛奶",
    "酸奶",
    "香蕉",
    "豆腐",
    "虾",
    "牛肉",
    "三文鱼",
    "燕麦",
    "西兰花",
    "红薯",
    "全麦吐司",
    "蛋白粉",
    "拿铁",
    "美式",
    "包子",
    "番茄炒蛋",
    "辣椒炒肉",
    "鱼香肉丝",
    "牛肉面",
    "蛋炒饭",
    "芝士片",
    "可乐",
    "西红柿",
    "苹果",
    "鸡蛋白",
    "沙拉",
    "汉堡",
]

ANTI = {
    "香蕉": ("香蕉苹果",),
    "酸奶": ("奶疙瘩", "酸奶疙瘩"),
    "虾": ("炸素虾",),
    "西红柿": ("奶柿子",),
    "苹果": ("香蕉苹果", "印度苹果", "伏苹果", "倭锦苹果"),
}

# (predicate_on_item, expected_icon_or_set, label)
ICON_EXPECTATIONS: list[tuple] = [
    (lambda n, a: "蛋白粉" in n or "乳清蛋白" in n or n == "酪蛋白粉", {"glass_of_milk", "cup_with_straw"}, "蛋白粉≠baby_bottle"),
    (
        lambda n, a: n in ("鸡蛋", "鸡蛋白（生）", "水煮蛋清", "卤蛋", "鸭蛋", "鹌鹑蛋", "皮蛋")
        or (n.startswith("鸡蛋") and "灌饼" not in n and "饼" not in n),
        {"egg"},
        "鸡蛋类=egg",
    ),
    (lambda n, a: "汉堡" in n or "板烧" in n or "麦辣" in n, {"hamburger"}, "汉堡=hamburger"),
    (lambda n, a: "拿铁" in n or n in ("冰美式", "黑咖啡"), {"hot_beverage"}, "拿铁/美式=hot_beverage"),
    (lambda n, a: "牛肉面" in n or "拉面" in n or n.endswith("面") and ("牛" in n or "炸酱" in n or "热干" in n), {"steaming_bowl"}, "面类=steaming_bowl"),
    (lambda n, a: n == "辣椒炒肉" or n == "番茄炒蛋" or n == "鱼香肉丝", {"shallow_pan_of_food", "pot_of_food"}, "中式炒菜≠生辣椒/生肉"),
    (lambda n, a: "沙拉" in n, {"green_salad"}, "沙拉=green_salad"),
    (lambda n, a: n.startswith("豆腐") or n in ("豆腐", "北豆腐", "南豆腐"), {"bento_box", "pot_of_food"}, "豆腐≠cooking"),
]


def _token_prefix(text: str, q: str) -> bool:
    if text == q:
        return True
    if not text.startswith(q):
        return False
    return text[len(q)] in "（([【 ·-/_"


def search_score(q: str, item: dict) -> int:
    name = item.get("name_zh") or ""
    aliases = item.get("aliases") or []
    lex = 0
    if name == q:
        lex = 500
    elif _token_prefix(name, q):
        lex = 360
    elif q in name:
        lex = 110
    for a in aliases:
        if a == q:
            lex = max(lex, 480)
        elif _token_prefix(a, q):
            lex = max(lex, 300)
        elif q in a:
            lex = max(lex, 90)
    if lex <= 0:
        return 0
    s = lex + (1000 if item.get("is_core") else 0)
    if q in name and not _token_prefix(name, q) and not name.startswith(q):
        s -= 25
    return s


def search_top(items: list[dict], q: str, k: int = 3) -> list[tuple[int, dict]]:
    scored = [(search_score(q, it), it) for it in items]
    scored = [x for x in scored if x[0] > 0]
    scored.sort(key=lambda x: (-x[0], len(x[1]["name_zh"]), x[1]["name_zh"]))
    return scored[:k]


def is_alcohol(name: str, aliases: list[str]) -> bool:
    blob = name + " ".join(aliases)
    return any(k in blob for k in ("啤酒", "红酒", "葡萄酒", "白酒", "黄酒", "米酒", "清酒", "酒精"))


def is_zero_whitelist(name: str, aliases: list[str]) -> bool:
    blob = name + " ".join(aliases)
    return any(k in blob for k in ZERO_KCAL_WHITELIST)


def main() -> int:
    if not SEED.exists():
        print("ERROR: missing", SEED)
        return 1
    data = json.loads(SEED.read_text(encoding="utf-8"))
    items: list[dict] = data["items"]
    icons = {p.stem for p in ICON_DIR.glob("*.webp")} if ICON_DIR.exists() else set()

    errors: list[str] = []
    warnings: list[str] = []

    print("=" * 72)
    print("foods_seed verification report")
    print("=" * 72)
    print(f"seed: {SEED}")
    print(f"version: {data.get('version')}  declared_count={data.get('count')}  core={data.get('core_count')}")
    print()

    total = len(items)
    core = [x for x in items if x.get("is_core")]
    ext = [x for x in items if not x.get("is_core")]
    gb_core = [x for x in core if x.get("source") == "cn_v6"]
    custom_core = [x for x in core if x.get("source") == "custom_core"]
    by_cat = Counter(x.get("category") for x in items)
    by_src = Counter(x.get("source") for x in items)
    print(f"[1] counts  total={total}  core={len(core)}  extension={len(ext)}")
    print(f"    cn_v6_core={len(gb_core)}  custom_core={len(custom_core)}  sources={dict(by_src)}")
    print("    category distribution:")
    for c in sorted(CATEGORIES):
        print(f"      {c}: {by_cat.get(c, 0)}")
    extra_cats = set(by_cat) - CATEGORIES
    if extra_cats:
        errors.append(f"illegal categories: {extra_cats}")
    if not (150 <= len(gb_core) <= 200):
        warnings.append(f"cn_v6 core {len(gb_core)} outside preferred 150–200")
    print()

    # --- core name uniqueness (HARD) ---
    print("[1b] core name_zh uniqueness")
    core_names = [x.get("name_zh") for x in core]
    dup_names = [n for n, c in Counter(core_names).items() if c > 1]
    print(f"    duplicate core name_zh: {len(dup_names)}")
    if dup_names:
        print("      e.g.", dup_names[:10])
        errors.append(f"core name_zh duplicates: {dup_names[:10]}")
    print()

    # --- egg sanity ---
    print("[1c] egg code sanity")
    by_code = {x["food_code"]: x for x in items}
    e102 = by_code.get("111102")
    e105 = by_code.get("111105")
    if e102:
        print(f"    111102: {e102['name_zh']} kcal={e102['kcal']} core={e102['is_core']}")
        if e102["name_zh"] != "鸡蛋（白皮）":
            errors.append(f"111102 should be 鸡蛋（白皮）, got {e102['name_zh']}")
        if e102["is_core"]:
            errors.append("111102 鸡蛋（白皮） must be is_core=false")
        if abs(float(e102["kcal"]) - 138) > 5 and "蛋白" in e102["name_zh"]:
            errors.append("111102 still looks like mislabeled egg white")
    else:
        errors.append("missing food_code 111102")
    if e105:
        print(f"    111105: {e105['name_zh']} kcal={e105['kcal']} core={e105['is_core']}")
        if "鸡蛋白" not in e105["name_zh"]:
            errors.append(f"111105 should be 鸡蛋白（生）, got {e105['name_zh']}")
        if not e105["is_core"]:
            errors.append("111105 鸡蛋白（生） should be core")
        if abs(float(e105["kcal"]) - 60) > 8:
            warnings.append(f"111105 kcal={e105['kcal']} expected ~60")
    else:
        errors.append("missing food_code 111105")
    print()

    # --- integrity ---
    print("[2] integrity")
    codes = [x.get("food_code") for x in items]
    dup = [c for c, n in Counter(codes).items() if n > 1]
    empty_kcal = []
    neg = []
    bad_enum = []
    null_macro = []
    for x in items:
        name = x.get("name_zh") or ""
        aliases = x.get("aliases") or []
        kcal = x.get("kcal")
        if kcal is None or (kcal == 0 and not is_zero_whitelist(name, aliases)):
            if kcal is None or kcal == 0:
                empty_kcal.append(name)
        if kcal is not None and kcal < 0:
            neg.append(("kcal", name, kcal))
        for field in ("protein_g", "carb_g", "fat_g"):
            v = x.get(field)
            if v is None:
                null_macro.append((name, field))
            elif v < 0:
                neg.append((field, name, v))
        if x.get("category") not in CATEGORIES:
            bad_enum.append(("category", name, x.get("category")))
        if x.get("cook_state") not in COOK_STATES:
            bad_enum.append(("cook_state", name, x.get("cook_state")))
        if x.get("source") not in ("cn_v6", "custom_core"):
            bad_enum.append(("source", name, x.get("source")))

    print(f"    duplicate food_code: {len(dup)}")
    print(f"    empty/zero kcal (non-whitelist): {len(empty_kcal)}")
    print(f"    negative values: {len(neg)}")
    print(f"    null P/C/F: {len(null_macro)}")
    print(f"    illegal enums: {len(bad_enum)}")
    if empty_kcal:
        errors.append(f"{len(empty_kcal)} empty/zero kcal outside whitelist")
    if neg:
        errors.append(f"{len(neg)} negative nutrient values")
    if null_macro:
        errors.append(f"{len(null_macro)} null P/C/F")
    if bad_enum:
        errors.append(f"{len(bad_enum)} illegal enums")
    if dup:
        errors.append("duplicate food_code present")
    print()

    # --- 4-4-9 ---
    print("[3] 4-4-9 thermodynamic audit  (threshold 20%)")
    true_anom = []
    justified = []
    for x in items:
        kcal = float(x.get("kcal") or 0)
        if kcal <= 0:
            continue
        p = float(x.get("protein_g") or 0)
        c = float(x.get("carb_g") or 0)
        f = float(x.get("fat_g") or 0)
        expected = p * 4 + c * 4 + f * 9
        rel = abs(expected - kcal) / kcal
        if rel <= 0.20:
            continue
        fiber = x.get("fiber_g")
        high_fiber = fiber is not None and float(fiber) >= 5
        alcohol = is_alcohol(x.get("name_zh") or "", x.get("aliases") or [])
        entry = {
            "name": x.get("name_zh"),
            "kcal": kcal,
            "expected": round(expected, 1),
            "rel_pct": round(rel * 100, 1),
            "reason": "alcohol" if alcohol else ("high_fiber" if high_fiber else "TRUE_ANOMALY"),
        }
        if alcohol or high_fiber:
            justified.append(entry)
        else:
            true_anom.append(entry)
    print(f"    justified (high fiber / alcohol): {len(justified)}")
    for e in justified[:6]:
        print(f"      · {e['name']}: kcal={e['kcal']} calc={e['expected']} Δ={e['rel_pct']}% ({e['reason']})")
    print(f"    TRUE anomalies: {len(true_anom)}")
    for e in true_anom[:15]:
        print(f"      ✗ {e['name']}: kcal={e['kcal']} calc={e['expected']} Δ={e['rel_pct']}%")
    if true_anom:
        errors.append(f"{len(true_anom)} true 4-4-9 anomalies")
    print()

    # --- icons existence ---
    print("[4] icon_key file existence")
    missing_icons = []
    used = Counter()
    for x in items:
        key = x.get("icon_key") or ""
        used[key] += 1
        if key not in icons:
            missing_icons.append((x.get("name_zh"), key))
    print(f"    icon files on disk: {len(icons)}")
    print(f"    unique icon_key used: {len(used)}")
    print(f"    missing / 404: {len(missing_icons)}")
    if missing_icons:
        errors.append(f"{len(missing_icons)} icon 404s")
    total_icon_bytes = sum(p.stat().st_size for p in ICON_DIR.glob("*.webp")) if ICON_DIR.exists() else 0
    print(f"    3D pack size: {total_icon_bytes/1024:.1f} KB ({total_icon_bytes/1024/1024:.2f} MB)")
    print()

    # --- high-risk icon mismatches ---
    print("[4b] high-risk icon mismatch checks")
    icon_fails = 0
    for x in core:
        name = x.get("name_zh") or ""
        aliases = x.get("aliases") or []
        ic = x.get("icon_key") or ""
        for pred, expected, label in ICON_EXPECTATIONS:
            if not pred(name, aliases):
                continue
            if ic not in expected:
                print(f"    ✗ {label}: {name} → {ic} (want {expected})")
                icon_fails += 1
                errors.append(f"icon mismatch {label}: {name}={ic}")
            # hard bans
            if ("蛋白粉" in name or "乳清" in name or "酪蛋白" in name) and ic == "baby_bottle":
                errors.append(f"protein powder uses baby_bottle: {name}")
            if ("鸡蛋" in name or "蛋清" in name or "卤蛋" in name) and ic == "poultry_leg":
                errors.append(f"egg uses poultry_leg: {name}")
            if name == "辣椒炒肉" and ic in ("hot_pepper", "cut_of_meat"):
                errors.append(f"辣椒炒肉 bad icon {ic}")
    if icon_fails == 0:
        print("    all high-risk icon expectations OK")
    print()

    # --- search ---
    print(f"[5] search ranking — {len(SEARCH_QUERIES)} queries (Top 3)")
    print("-" * 72)
    search_fail = 0
    for q in SEARCH_QUERIES:
        top = search_top(items, q, 3)
        print(f"  「{q}」")
        for rank, (sc, it) in enumerate(top, 1):
            core_tag = "CORE" if it.get("is_core") else "ext "
            print(
                f"    #{rank} [{core_tag} score={sc}] {it['name_zh']}  "
                f"({it['kcal']}kcal) icon={it.get('icon_key')} aliases={it.get('aliases')[:4]}"
            )
        names = [it["name_zh"] for _, it in top]
        if not top:
            print("    !! FAIL: no hits")
            search_fail += 1
            errors.append(f"search「{q}」no hits")
            continue
        if not any(it.get("is_core") for _, it in top):
            print("    !! FAIL: no core hit in Top3")
            search_fail += 1
            errors.append(f"search「{q}」no core in Top3")
        antis = ANTI.get(q, ())
        top1 = names[0]
        if any(a in top1 for a in antis):
            print(f"    !! FAIL: Top1 anti-pattern {antis}")
            search_fail += 1
            errors.append(f"search「{q}」Top1 anti-pattern {top1}")
        if q == "鸡胸肉" and "鸡胸" not in top1:
            search_fail += 1
            errors.append(f"search「鸡胸肉」Top1={top1}")
        if q == "西红柿" and "番茄" not in top1 and "西红柿" not in top1:
            search_fail += 1
            errors.append(f"search「西红柿」Top1={top1}")
        if q == "鸡蛋" and top1 not in ("鸡蛋",) and not top1.startswith("鸡蛋"):
            # allow 鸡蛋 exact only as #1 ideally
            if "蛋白" in top1 and "白皮" not in top1:
                search_fail += 1
                errors.append(f"search「鸡蛋」Top1 should not be egg white: {top1}")
    print("-" * 72)
    print(f"    search hard fails: {search_fail}")
    print()

    # --- preview ---
    custom = [x for x in items if x.get("source") == "custom_core" and x.get("is_core")]
    custom.sort(key=lambda x: x["food_code"])
    sample_gb = sorted(random.Random(42).sample(gb_core, min(30, len(gb_core))), key=lambda x: x["name_zh"]) if gb_core else []

    lines = [
        "# 核心池抽查预览（阶段 1 · 审计修复后）",
        "",
        f"- 核心池总计：**{len(core)}**（国标精选 {len(gb_core)} + 自定义成品 {len(custom)}）",
        f"- 扩展池：**{len(ext)}**",
        f"- 全库：**{total}**",
        "",
        "## 新增成品 / 家常菜 / 快餐 / 饮品（custom_core 入核心）",
        "",
        "| code | 名称 | 分类 | 生熟 | kcal | P | C | F | icon | 别名 |",
        "|---|---|---|---|---:|---:|---:|---:|---|---|",
    ]
    for x in custom:
        aliases = "、".join(x.get("aliases") or [])[:40]
        lines.append(
            f"| {x['food_code']} | {x['name_zh']} | {x['category']} | {x['cook_state']} | "
            f"{x['kcal']:g} | {x['protein_g']:g} | {x['carb_g']:g} | {x['fat_g']:g} | "
            f"{x.get('icon_key','')} | {aliases} |"
        )
    lines += [
        "",
        "## 国标核心精选抽样（随机 30 条）",
        "",
        "| code | 名称 | 分类 | kcal | P | C | F | icon | 别名 |",
        "|---|---|---|---:|---:|---:|---:|---|---|",
    ]
    for x in sample_gb:
        aliases = "、".join(x.get("aliases") or [])[:40]
        lines.append(
            f"| {x['food_code']} | {x['name_zh']} | {x['category']} | "
            f"{x['kcal']:g} | {x['protein_g']:g} | {x['carb_g']:g} | {x['fat_g']:g} | "
            f"{x.get('icon_key','')} | {aliases} |"
        )
    lines.append("")
    PREVIEW_MD.write_text("\n".join(lines), encoding="utf-8")
    print(f"[6] wrote preview {PREVIEW_MD} ({len(custom)} custom + {len(sample_gb)} GB sample)")
    print()

    print("=" * 72)
    if errors:
        print(f"RESULT: FAIL  ({len(errors)} errors, {len(warnings)} warnings)")
        for e in errors:
            print("  ✗", e)
        for w in warnings:
            print("  ·", w)
        return 1
    print(f"RESULT: PASS  ({len(warnings)} warnings)")
    for w in warnings:
        print("  ·", w)
    return 0


if __name__ == "__main__":
    sys.exit(main())
