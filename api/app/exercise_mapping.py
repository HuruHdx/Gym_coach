"""Map openGym fields onto gym-coach muscle / modality / gear / roles."""

from __future__ import annotations

from typing import Any, Literal

Modality = Literal["抗阻", "有氧", "HIIT", "灵活性"]
Gear = Literal[
    "杠铃",
    "哑铃",
    "壶铃",
    "史密斯",
    "固定器械",
    "绳索",
    "自重",
    "弹力带与小器械",
    "有氧器械",
]

# Preferred Chinese display names (coach UX) → openGym name_en (exact preferred)
COACH_CORE_BY_EN: dict[str, str] = {
    "dumbbell bench press": "哑铃卧推",
    "barbell bench press": "杠铃卧推",
    "dumbbell incline bench press": "上斜哑铃推",
    "barbell incline bench press": "上斜杠铃卧推",
    "push-up": "俯卧撑",
    "pull-up": "引体向上",
    "chin-up": "反手引体向上",
    "barbell deadlift": "杠铃硬拉",
    "barbell romanian deadlift": "罗马尼亚硬拉",
    "barbell squat": "杠铃深蹲",
    "dumbbell lateral raise": "哑铃侧平举",
    "cable seated row": "坐姿绳索划船",
    "barbell bent over row": "杠铃划船",
    "barbell curl": "杠铃弯举",
    "cable pushdown": "绳索下压",
    "dumbbell seated shoulder press": "坐姿推举",
    "dumbbell arnold press": "阿诺德推举",
    "mountain climber": "登山跑",
    "burpee": "波比跳",
    "jumping jack": "开合跳",
    "kettlebell swing": "壶铃摇摆",
    "farmers walk": "农夫走",
    "hip thrusts": "臀桥",
    "bird dog": "鸟狗式",
    "dead bug": "死虫",
    "cat cow stretch": "猫牛式",
}

BODY_PART_TO_MUSCLE: dict[str, str] = {
    "chest": "胸",
    "back": "背",
    "shoulders": "肩",
    "upper arms": "臂",
    "lower arms": "臂",
    "upper legs": "腿",
    "lower legs": "腿",
    "waist": "核心",
    "neck": "全身",
    "cardio": "全身",
    "full body": "全身",
}

TARGET_TO_MUSCLE: dict[str, str] = {
    "pectorals": "胸",
    "lats": "背",
    "upper back": "背",
    "traps": "背",
    "spine": "背",
    "delts": "肩",
    "levator scapulae": "全身",
    "biceps": "臂",
    "triceps": "臂",
    "forearms": "臂",
    "glutes": "臀",
    "abductors": "臀",
    "quads": "腿",
    "hamstrings": "腿",
    "calves": "腿",
    "adductors": "腿",
    "abs": "核心",
    "serratus anterior": "核心",
    "cardiovascular system": "全身",
}

CATEGORY_TO_MODALITY: dict[str, Modality] = {
    "strength": "抗阻",
    "olympic": "抗阻",
    "calisthenics": "抗阻",
    "isometric": "抗阻",
    "rehab": "抗阻",
    "cardio": "有氧",
    "plyometrics": "HIIT",
    "combat": "HIIT",
    "stretching": "灵活性",
    "mobility": "灵活性",
    "yoga": "灵活性",
    "pilates": "灵活性",
}

EQUIPMENT_TO_GEAR: dict[str, Gear] = {
    "body weight": "自重",
    "assisted": "自重",
    "barbell": "杠铃",
    "ez barbell": "杠铃",
    "olympic barbell": "杠铃",
    "trap bar": "杠铃",
    "landmine": "杠铃",
    "dumbbell": "哑铃",
    "kettlebell": "壶铃",
    "smith machine": "史密斯",
    "leverage machine": "固定器械",
    "sled machine": "固定器械",
    "cable": "绳索",
    "band": "弹力带与小器械",
    "resistance band": "弹力带与小器械",
    "rope": "弹力带与小器械",
    "suspension trainer": "弹力带与小器械",
    "roller": "弹力带与小器械",
    "stability ball": "弹力带与小器械",
    "medicine ball": "弹力带与小器械",
    "bosu ball": "弹力带与小器械",
    "weight plate": "弹力带与小器械",
    "weighted": "弹力带与小器械",
    "wheel roller": "弹力带与小器械",
    "tire": "弹力带与小器械",
    "hammer": "弹力带与小器械",
    "stationary bike": "有氧器械",
    "elliptical machine": "有氧器械",
    "stepmill machine": "有氧器械",
    "skierg machine": "有氧器械",
}

# Keyword soft-ban for injury-aware retrieval (name_zh + name_en)
INJURY_NAME_KEYWORDS: dict[str, list[str]] = {
    "腰": [
        "硬拉",
        "deadlift",
        "早安",
        "good morning",
        "山羊",
        "hyperextension",
        "负重体前屈",
        "杠铃深蹲",
        "杠铃前蹲",
        "杠铃全蹲",
        "barbell squat",
        "barbell front squat",
        "barbell full squat",
        "俯身杠铃划船",
        "barbell bent over row",
    ],
    "腰椎": [
        "硬拉",
        "deadlift",
        "早安",
        "good morning",
        "山羊",
        "hyperextension",
        "杠铃深蹲",
        "杠铃前蹲",
        "杠铃全蹲",
        "barbell squat",
    ],
    "下背": ["硬拉", "deadlift", "早安", "good morning", "杠铃深蹲", "杠铃前蹲", "杠铃全蹲"],
    "脊椎": ["硬拉", "deadlift", "早安", "good morning", "杠铃深蹲", "杠铃前蹲", "杠铃全蹲"],
    "膝盖": ["深蹲", "squat", "箭步", "弓步", "lunge", "跳", "jump", "腿屈伸", "leg extension", "分腿蹲", "split squat"],
    "膝": ["深蹲", "squat", "箭步", "弓步", "lunge", "跳", "jump", "腿屈伸", "leg extension", "分腿蹲", "split squat"],
    "髌骨": ["深蹲", "squat", "lunge", "jump", "腿屈伸"],
    "半月板": ["深蹲", "squat", "lunge", "jump"],
    "肩": ["过头", "overhead", "颈后推", "颈后拉", "颈后肩", "颈后臂", "behind the neck", "behind neck", "直立划船", "upright row", "双杠", "dip"],
    "肩袖": ["过头", "overhead", "颈后推", "颈后拉", "颈后肩", "颈后臂", "behind the neck", "behind neck", "upright row"],
    "手腕": ["杠铃卧推", "barbell bench", "杠铃弯举", "barbell curl"],
    "肘": ["窄距卧推", "close-grip bench", "臂屈伸", "dip", "法式推举", "skull crusher"],
}

ROLE_OVERRIDES_BY_EN: dict[str, list[str]] = {
    "barbell deadlift": ["背", "臀", "腿", "全身"],
    "barbell romanian deadlift": ["臀", "腿", "背"],
    "hip thrusts": ["臀", "腿"],
    "push-up": ["胸", "核心"],
    "chin-up": ["背", "臂"],
    "mountain climber": ["核心", "全身"],
    "kettlebell swing": ["臀", "全身", "腿"],
    "farmers walk": ["全身", "核心"],
    "bird dog": ["核心", "背"],
    "cat cow stretch": ["背", "核心"],
    "burpee": ["全身"],
    "jump squat": ["腿", "臀", "全身"],
}

MODALITY_OVERRIDE_BY_EN: dict[str, Modality] = {
    "mountain climber": "HIIT",
    "burpee": "HIIT",
    "jumping jack": "HIIT",
    "jump squat": "HIIT",
    "high knees butt kicks": "HIIT",
    "walk (high knees)": "HIIT",
    "battling ropes": "HIIT",
}

INJURY_JOINT_KEYS: dict[str, tuple[str, ...]] = {
    "腰": ("waist",),
    "腰椎": ("waist",),
    "下背": ("waist",),
    "脊椎": ("waist",),
    "膝": ("knee",),
    "膝盖": ("knee",),
    "髌骨": ("knee",),
    "半月板": ("knee",),
    "肩": ("shoulder",),
    "肩袖": ("shoulder",),
    "手腕": ("wrist",),
    "腕": ("wrist",),
    "肘": ("elbow",),
}


def injury_joints_for(injuries: list[str] | None) -> set[str]:
    out: set[str] = set()
    for inj in injuries or ():
        clean = (inj or "").strip()
        if not clean:
            continue
        for key, joints in INJURY_JOINT_KEYS.items():
            if key in clean:
                out.update(joints)
    return out


def map_muscle(body_part: str | None, target: str | None) -> str:
    t = (target or "").strip().lower()
    if t in TARGET_TO_MUSCLE:
        return TARGET_TO_MUSCLE[t]
    bp = (body_part or "").strip().lower()
    return BODY_PART_TO_MUSCLE.get(bp, "全身")


def map_modality(category: str | None) -> Modality:
    return CATEGORY_TO_MODALITY.get((category or "").strip().lower(), "抗阻")


def map_gear(equipment: str | None, *, name: str | None = None) -> Gear:
    eq = (equipment or "").strip().lower()
    if eq in EQUIPMENT_TO_GEAR:
        return EQUIPMENT_TO_GEAR[eq]
    if "smith" in eq or "史密斯" in (name or ""):
        return "史密斯"
    if "cable" in eq or "龙门架" in (name or ""):
        return "绳索"
    if "dumbbell" in eq or "哑铃" in (name or ""):
        return "哑铃"
    if "kettle" in eq or "壶铃" in (name or ""):
        return "壶铃"
    if "barbell" in eq or "ez " in eq or "杠铃" in (name or ""):
        return "杠铃"
    if any(k in eq for k in ("bike", "elliptical", "stepmill", "skierg", "treadmill", "rower")):
        return "有氧器械"
    if any(k in eq for k in ("band", "ball", "roller", "suspension", "rope", "plate", "weighted")):
        return "弹力带与小器械"
    if "machine" in eq or "lever" in eq or "sled" in eq:
        return "固定器械"
    if "body" in eq or eq in ("", "none"):
        return "自重"
    return "固定器械"


def map_roles(name_en: str | None, muscle: str) -> list[str]:
    en = (name_en or "").strip().lower()
    if en in ROLE_OVERRIDES_BY_EN:
        return list(ROLE_OVERRIDES_BY_EN[en])
    # light heuristics
    roles = [muscle]
    if "deadlift" in en:
        roles = ["背", "臀", "腿", "全身"]
    elif "romanian" in en:
        roles = ["臀", "腿", "背"]
    elif "squat" in en and muscle == "腿":
        roles = ["腿", "臀"]
    elif "chin-up" in en or ("underhand" in en and "pull" in en):
        roles = ["背", "臂"]
    elif "dip" in en:
        roles = ["胸", "臂"]
    elif "push-up" in en or "pushup" in en:
        roles = ["胸", "核心"]
    return list(dict.fromkeys(roles))


def injury_keywords_for(injuries: list[str] | None) -> list[str]:
    if not injuries:
        return []
    out: list[str] = []
    for inj in injuries:
        if not inj:
            continue
        clean = inj.strip()
        for key, words in INJURY_NAME_KEYWORDS.items():
            if key in clean:
                out.extend(words)
    return list(dict.fromkeys(out))


def matches_injury_keywords(name_zh: str, name_en: str, keywords: list[str]) -> bool:
    if not keywords:
        return False
    blob = f"{name_zh} {name_en}".lower()
    return any(k.lower() in blob for k in keywords)


def patch_high_risk_joint_stress(
    name_zh: str | None,
    name_en: str | None,
    joint_stress: dict[str, Any] | None,
) -> tuple[dict[str, str], bool]:
    """Upgrade known high-risk spine/shoulder exercises whose catalog stress was under-labeled."""
    zh = (name_zh or "").strip()
    en = (name_en or "").strip().lower()
    out: dict[str, str] = {
        str(k): str(v) for k, v in (joint_stress or {}).items() if v is not None
    }
    changed = False

    is_waist_high = (
        ("杠铃" in zh and any(k in zh for k in ("深蹲", "前蹲", "全蹲")))
        or ("barbell" in en and "squat" in en)
        or ("杠铃" in zh and "俯身" in zh and "划船" in zh)
        or ("barbell" in en and "bent over" in en and "row" in en)
    )
    if is_waist_high and out.get("waist") != "high":
        out["waist"] = "high"
        changed = True

    is_shoulder_high = (
        any(k in en for k in ("behind neck", "behind the neck", "behind the back push press"))
        or ("颈后" in zh and "颈后侧" not in zh)
    )
    if is_shoulder_high and out.get("shoulder") != "high":
        out["shoulder"] = "high"
        changed = True

    return out, changed


def patch_chest_slot_roles(
    name_zh: str | None,
    name_en: str | None,
    muscle: str | None,
    movement_pattern: str | None,
    slot_roles: list[str] | None,
) -> tuple[str | None, list[str], bool]:
    """Fix mislabeled chest isolation (fly/pec-deck) vs compound (chest dips) slot_roles."""
    zh = (name_zh or "").strip()
    en = (name_en or "").strip().lower()
    m = (muscle or "").strip()
    roles = [str(r).strip() for r in (slot_roles or []) if str(r).strip()]
    pat = (movement_pattern or "").strip() or None
    if m != "胸" or "warmup" in roles:
        return pat, roles, False

    changed = False
    is_fly = ("夹胸" in zh or "飞鸟" in zh or "fly" in en or "pec deck" in en) and "双杠" not in zh
    is_chest_dip = ("双杠臂屈伸" in zh or "chest dip" in en) and "夹胸" not in zh

    if is_fly and roles != ["isolation"]:
        roles = ["isolation"]
        changed = True
    elif is_chest_dip:
        if roles != ["main", "assist"]:
            roles = ["main", "assist"]
            changed = True
        if pat in (None, "", "肘屈伸(弯举/臂屈伸)"):
            pat = "水平推"
            changed = True

    return pat, roles, changed


def patch_back_isolation_slot_roles(
    name_zh: str | None,
    name_en: str | None,
    muscle: str | None,
    movement_pattern: str | None,
    slot_roles: list[str] | None,
) -> tuple[str | None, list[str], bool]:
    """Fix mislabeled back shoulder-extension isolation (straight-arm pulldown / pullover).

    直臂下拉等单关节肩伸在 taxonomy 上常挂「垂直拉」，启发式会标成 assist/main；
    交卷排序自愈因此把它当复合主项放行。此处幂等收成 isolation，不碰高位下拉/划船/引体。
    """
    zh = (name_zh or "").strip()
    en = (name_en or "").strip().lower()
    m = (muscle or "").strip()
    roles = [str(r).strip() for r in (slot_roles or []) if str(r).strip()]
    pat = (movement_pattern or "").strip() or None
    if m != "背" or "warmup" in roles:
        return pat, roles, False

    # 明显复合拉：划船 / 引体 / 普通高位下拉（无直臂）一律不动
    compound_zh = any(k in zh for k in ("划船", "引体", "硬拉"))
    compound_en = any(k in en for k in (" row", "row ", "pull-up", "pull up", "chin-up", "chin up", "deadlift"))
    if compound_zh or compound_en:
        return pat, roles, False
    # 「高位下拉」本身是复合；仅当同时带直臂才走孤立
    if "高位下拉" in zh and "直臂" not in zh:
        return pat, roles, False
    if "pulldown" in en and "straight" not in en and "pullover" not in en:
        return pat, roles, False

    # 复合杂糅：上拉转推举 / 接住 等
    if any(k in zh for k in ("转推举", "接住")) or "to press" in en or "catch" in en:
        return pat, roles, False

    is_straight_arm_pulldown = ("直臂" in zh and any(k in zh for k in ("下拉", "下压", "上拉"))) or (
        ("straight arm" in en or "straight-arm" in en)
        and any(k in en for k in ("pulldown", "pull down", "pullover"))
    )
    is_pullover = (
        "pullover" in en
        or ("仰卧" in zh and "上拉" in zh)
        or ("直臂" in zh and "上拉" in zh)
    )
    if not (is_straight_arm_pulldown or is_pullover):
        return pat, roles, False

    if roles == ["isolation"]:
        return pat, roles, False
    return pat, ["isolation"], True


def patch_lower_isolation_slot_roles(
    name_zh: str | None,
    name_en: str | None,
    muscle: str | None,
    movement_pattern: str | None,
    slot_roles: list[str] | None,
) -> tuple[str | None, list[str], bool]:
    """下肢单关节孤立（腿屈伸/腿弯举/提踵/髋外展内收）收成 isolation。

    不碰深蹲、腿举、硬拉、箭步蹲等复合动作。脏数据对齐只发生在加载/迁移，不进排课热路径黑名单。
    """
    zh = (name_zh or "").strip()
    en = (name_en or "").strip().lower()
    m = (muscle or "").strip()
    roles = [str(r).strip() for r in (slot_roles or []) if str(r).strip()]
    pat = (movement_pattern or "").strip() or None
    if m not in ("腿", "臀") or "warmup" in roles:
        return pat, roles, False

    compound_zh = any(k in zh for k in ("深蹲", "腿举", "硬拉", "箭步", "弓步", "登阶", "哈克"))
    compound_en = any(
        k in en
        for k in ("squat", "leg press", "deadlift", "lunge", "step-up", "step up", "hack squat")
    )
    if compound_zh or compound_en:
        return pat, roles, False

    is_iso = any(k in zh for k in ("腿屈伸", "腿弯举", "提踵", "髋外展", "髋内收", "臀外展", "臀内收")) or any(
        k in en
        for k in (
            "leg extension",
            "leg curl",
            "calf raise",
            "hip abduction",
            "hip adduction",
        )
    )
    if not is_iso:
        return pat, roles, False
    if roles == ["isolation"]:
        return pat, roles, False
    return pat, ["isolation"], True


def patch_shoulder_accessory_slot_roles(
    name_zh: str | None,
    name_en: str | None,
    muscle: str | None,
    movement_pattern: str | None,
    slot_roles: list[str] | None,
) -> tuple[str | None, list[str], bool]:
    """肩/上背辅助孤立（面拉/耸肩/反向飞鸟/肩内外旋/YTW）从含 main 收成 assist/isolation。

    不碰推举/划船/胸部双杠臂屈伸/深蹲等真正多关节复合，也不碰外旋推举类杂糅动作。
    """
    zh = (name_zh or "").strip()
    en = (name_en or "").strip().lower()
    m = (muscle or "").strip()
    roles = [str(r).strip() for r in (slot_roles or []) if str(r).strip()]
    pat = (movement_pattern or "").strip() or None
    if m not in ("肩", "背") or "warmup" in roles:
        return pat, roles, False
    if "main" not in roles:
        return pat, roles, False

    # 真正复合：推举/划船/深蹲/箭步/硬拉/胸部双杠臂屈伸；外旋推举等杂糅也不碰
    compound_zh = any(
        k in zh
        for k in ("推举", "划船", "深蹲", "箭步", "弓步", "硬拉", "双杠臂屈伸", "腿举", "卧推")
    )
    compound_en = any(
        k in en
        for k in (
            " press",
            "press ",
            " row",
            "row ",
            "squat",
            "lunge",
            "deadlift",
            "chest dip",
            "leg press",
            "bench press",
        )
    )
    if compound_zh or compound_en:
        return pat, roles, False
    if "plank" in en or "平板" in zh or "侧平板" in zh:
        return pat, roles, False

    is_face_pull = "面拉" in zh or "face pull" in en
    is_shrug = "耸肩" in zh or "shrug" in en
    is_rev_fly = (
        any(k in zh for k in ("反向飞鸟", "后飞鸟", "后束飞鸟", "后三角肌飞鸟"))
        or "reverse fly" in en
        or "rear fly" in en
        or "rear delt fly" in en
        or "reverse delt fly" in en
    )
    is_rotation = (
        any(k in zh for k in ("外旋", "内旋"))
        or "external rotation" in en
        or "internal rotation" in en
        or "lateral rotation" in en
        or "medial rotation" in en
    )
    is_ytw = (
        any(k in zh for k in ("Y字", "T字", "W字", "Y形", "T形", "W形"))
        or any(
            k in en
            for k in (
                "y-raise",
                "y raise",
                "t-raise",
                "t raise",
                "w-raise",
                "w raise",
                "y elevation",
                "prone y",
                "prone t",
                "prone w",
                "lying prone y",
                "lying prone t",
                "lying prone w",
            )
        )
    )
    if not (is_face_pull or is_shrug or is_rev_fly or is_rotation or is_ytw):
        return pat, roles, False

    target = ["assist", "isolation"] if is_face_pull else ["isolation"]
    if roles == target:
        return pat, roles, False
    return pat, target, True


def enrich_raw(row: dict[str, Any]) -> dict[str, Any]:
    """Add derived coach fields onto an openGym JSON row (non-destructive copy)."""
    name_en = row.get("name_en") or ""
    name_zh = (row.get("name_zh") or name_en or "").strip()
    muscle = map_muscle(row.get("body_part"), row.get("target"))
    en_key = name_en.strip().lower()
    modality = MODALITY_OVERRIDE_BY_EN.get(en_key) or map_modality(row.get("category"))
    gear = map_gear(row.get("equipment"), name=name_zh)
    roles = map_roles(name_en, muscle)
    preferred = COACH_CORE_BY_EN.get(en_key)
    coach_core = False
    display = preferred or name_zh
    return {
        **row,
        "name_zh": name_zh,
        "muscle": muscle,
        "modality": modality,
        "gear": gear,
        "roles": roles,
        "coach_core": coach_core,
        "display_name": display,
    }
