"""Canonical taxonomy for muscles and exercise name normalization."""

from __future__ import annotations

import re
from enum import Enum


class Muscle(str, Enum):
    CHEST = "胸"
    BACK = "背"
    SHOULDER = "肩"
    GLUTE = "臀"
    LEG = "腿"
    ARM = "臂"
    CORE = "核心"
    FULL = "全身"


CANONICAL_MUSCLES: tuple[str, ...] = ("胸", "背", "肩", "臀", "腿", "臂", "核心", "全身")

CANONICAL_GEARS: tuple[str, ...] = (
    "杠铃",
    "哑铃",
    "壶铃",
    "史密斯",
    "固定器械",
    "绳索",
    "自重",
    "弹力带与小器械",
    "有氧器械",
)

LEGACY_GEAR_EXPANSION: dict[str, set[str]] = {
    "自由重量": {"杠铃", "哑铃", "壶铃", "自由重量"},
    "器械": {"固定器械", "史密斯", "有氧器械", "器械"},
    "固定器械": {"固定器械", "器械"},
    "绳索": {"绳索"},
    "自重": {"自重"},
    "弹力带": {"弹力带与小器械", "弹力带"},
    "弹力带与小器械": {"弹力带与小器械", "弹力带"},
    "杠铃": {"杠铃", "自由重量"},
    "哑铃": {"哑铃", "自由重量"},
    "壶铃": {"壶铃", "自由重量"},
    "史密斯": {"史密斯", "器械"},
    "有氧器械": {"有氧器械", "器械"},
}


def expand_gear_filter(gears: list[str] | set[str] | None) -> set[str]:
    """Expand canonical or legacy gear tags for filtering."""
    out: set[str] = set()
    for g in gears or ():
        key = str(g or "").strip()
        if not key:
            continue
        out.add(key)
        out.update(LEGACY_GEAR_EXPANSION.get(key, set()))
    return out


MUSCLE_ALIASES: dict[str, Muscle] = {
    "胸": Muscle.CHEST,
    "胸部": Muscle.CHEST,
    "卧推": Muscle.CHEST,
    "背": Muscle.BACK,
    "背部": Muscle.BACK,
    "肩": Muscle.SHOULDER,
    "肩膀": Muscle.SHOULDER,
    "臀": Muscle.GLUTE,
    "臀部": Muscle.GLUTE,
    "翘臀": Muscle.GLUTE,
    "臀大肌": Muscle.GLUTE,
    "臀中肌": Muscle.GLUTE,
    "腿": Muscle.LEG,
    "下肢": Muscle.LEG,
    "股四": Muscle.LEG,
    "腘绳": Muscle.LEG,
    "小腿": Muscle.LEG,
    "臂": Muscle.ARM,
    "手臂": Muscle.ARM,
    "二头": Muscle.ARM,
    "三头": Muscle.ARM,
    "核心": Muscle.CORE,
    "腹": Muscle.CORE,
    "全身": Muscle.FULL,
    "上半身": Muscle.CHEST,  # coarse; intent may expand to multi
}


def normalize_muscle(raw: str | None) -> Muscle | None:
    if not raw:
        return None
    key = raw.strip().lower()
    for alias, muscle in MUSCLE_ALIASES.items():
        if alias in key or key in alias:
            return muscle
    return None


def normalize_exercise_name(name: str) -> str:
    """Collapse spacing/punctuation/fullwidth; strip filler display noise.

    不做「深蹲→杠铃深蹲」硬改写。含糊口播的枚举匹配见 ``exercise_match``。
    """
    s = name.strip()
    s = s.replace("\u3000", " ")
    s = re.sub(r"\s+", "", s)
    s = s.replace("（", "(").replace("）", ")")
    # 全半角数字/字母粗统一
    trans = str.maketrans(
        "ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ０１２３４５６７８９",
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789",
    )
    s = s.translate(trans)
    for w in ("标准", "正确", "健身", "训练", "动作", "教程", "教学"):
        s = s.replace(w, "")
    return s


# 同义词 → 规范名（排课/去重用）。
# 注意：工坊口播匹配不要先 canonicalize 再搜，否则「深蹲」会被钉死成杠铃深蹲、候选消失。
# 含糊词（深蹲/硬拉/卧推）在匹配链路里只作加分线索，见 exercise_match。
EXERCISE_CANONICAL: dict[str, str] = {
    "哑铃平板卧推": "哑铃卧推",
    "哑铃平卧推": "哑铃卧推",
    "杠铃平板卧推": "杠铃卧推",
    "上斜杠铃卧推": "杠铃上斜卧推",
    "上斜哑铃推": "哑铃上斜卧推",
    "罗马尼亚硬拉": "杠铃罗马尼亚硬拉",
    "直腿硬拉": "杠铃罗马尼亚硬拉",
    "半程硬拉": "杠铃硬拉",
    "硬拉": "杠铃硬拉",
    "哈克深蹲": "滑车哈克深蹲",
    "深蹲": "杠铃深蹲",
    "坐姿器械夹胸": "龙门架坐姿夹胸",
    "器械夹胸": "龙门架坐姿夹胸",
    "跑步机": "跑步机跑步",
    "跑步机慢跑": "跑步机跑步",
    "平卧推": "平板卧推",
    "平卧": "平板",
}


def canonicalize_exercise(name: str) -> str:
    n = normalize_exercise_name(name)
    return EXERCISE_CANONICAL.get(n, n)
