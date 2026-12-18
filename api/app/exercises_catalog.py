"""Exercise catalog: openGym retrieve + LLM pick (no spoken hot-word matching)."""

from __future__ import annotations

import json
import random
import re
import threading
from pathlib import Path
from typing import Any, Literal, NotRequired, TypedDict

from app.exercise_mapping import (
    COACH_CORE_BY_EN,
    enrich_raw,
    injury_joints_for,
    injury_keywords_for,
    map_gear,
    map_muscle,
    matches_injury_keywords,
)
from app.taxonomy import CANONICAL_GEARS, canonicalize_exercise, expand_gear_filter

Modality = Literal["抗阻", "有氧", "HIIT", "灵活性"]
MODALITIES: tuple[Modality, ...] = ("抗阻", "有氧", "HIIT", "灵活性")

_ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets" / "opengym"
_ENRICHED_JSON = _ASSETS_DIR / "opengym_exercises_enriched.json"
_LEGACY_JSON = _ASSETS_DIR / "opengym_exercises_with_media.json"
_ASSETS_JSON = _ENRICHED_JSON if _ENRICHED_JSON.exists() else _LEGACY_JSON
_CURATED_JSON = _ASSETS_DIR / "curated_exercises.json"

# 已停用口语热词表：点名/排除交给意图模型；排课从库检索候选再由 PLAN 模型选，保留定制感与随机性。
SPOKEN_EXERCISE_ALIASES: list[tuple[str, str]] = []

_EXTRA_MODALITIES: dict[str, list[Modality]] = {
    "壶铃摆荡": ["HIIT"],
    "俯卧撑": ["HIIT"],
    "农夫行走": ["HIIT"],
    "登山者": ["HIIT"],
    "波比": ["HIIT"],
    "开合跳": ["HIIT"],
    "战绳": ["HIIT"],
}

# openGym 里会有「股四头肌」这类解剖名词条目；口语「侧重股四头肌」不能当成点名动作
_ANATOMY_NAME_BLOCKLIST = frozenset(
    {
        "胸",
        "背",
        "肩",
        "腿",
        "臂",
        "核心",
        "全身",
        "腹",
        "股四头肌",
        "股四",
        "腘绳肌",
        "股二头肌",
        "臀大肌",
        "臀中肌",
        "胸大肌",
        "背阔肌",
        "三角肌",
        "腹直肌",
        "斜方肌",
        "竖脊肌",
        "小腿",
        "前臂",
        "肱二头肌",
        "肱三头肌",
    }
)
_MOVE_NAME_HINTS = (
    "推",
    "拉",
    "举",
    "蹲",
    "伸",
    "弯",
    "撑",
    "划",
    "飞",
    "夹",
    "压",
    "硬拉",
    "跑",
    "跳",
    "走",
    "爬",
    "摇",
    "拉伸",
    "下拉",
    "卧",
    "桥",
    "鸟",
    "虫",
    "式",
    "机",
    "铃",
    "索",
    "绳",
    "壶",
    "史密斯",
    "哈克",
    "腿举",
)


def looks_like_exercise_name(name: str) -> bool:
    """Filter anatomy labels; keep short movement names like「深蹲」「硬拉」."""
    n = (name or "").strip()
    if not n or n in _ANATOMY_NAME_BLOCKLIST:
        return False
    if n.endswith("肌") and not any(h in n for h in _MOVE_NAME_HINTS):
        return False
    return True


class ExerciseDetail(TypedDict):
    name: str
    muscle: str
    category: str  # gear: 杠铃|哑铃|壶铃|史密斯|固定器械|绳索|自重|弹力带与小器械|有氧器械
    tips: str
    modality: NotRequired[Modality]
    roles: NotRequired[list[str]]
    id: NotRequired[str]
    coach_core: NotRequired[bool]
    name_en: NotRequired[str]
    joint_stress: NotRequired[dict[str, str]]
    sub_region: NotRequired[str]
    movement_pattern: NotRequired[str]
    slot_roles: NotRequired[list[str]]


_lock = threading.Lock()
_loaded = False
_load_db_enabled: bool = True
_rows: list[ExerciseDetail] = []
_by_name: dict[str, ExerciseDetail] = {}
# published ExerciseAlias → 目录条目（canonicalize 后的别名键）
_by_alias: dict[str, ExerciseDetail] = {}
_match_needles: list[tuple[str, str]] = []
_curated_zh: set[str] = set()
_curated_en: set[str] = set()


def _load_curated_sets() -> tuple[set[str], set[str]]:
    if not _CURATED_JSON.exists():
        return set(), set()
    try:
        raw = json.loads(_CURATED_JSON.read_text(encoding="utf-8"))
    except Exception:
        return set(), set()
    zh_set: set[str] = set()
    en_set: set[str] = set()
    for row in raw:
        if not isinstance(row, dict):
            continue
        zh = str(row.get("name_zh") or "").strip()
        if zh:
            zh_set.add(canonicalize_exercise(zh))
        en = str(row.get("name_en") or "").strip().lower()
        if en:
            en_set.add(en)
        for alias in row.get("en_aliases") or []:
            al = str(alias or "").strip().lower()
            if al:
                en_set.add(al)
    return zh_set, en_set


def _is_curated_json_hit(item: ExerciseDetail) -> bool:
    """仅命中 curated_exercises.json 兜底（不含 DB coach_core）。"""
    name = canonicalize_exercise(item["name"])
    if name in _curated_zh:
        return True
    en = str(item.get("name_en") or "").strip().lower()
    return bool(en and en in _curated_en)


def _is_curated_item(item: ExerciseDetail) -> bool:
    """兼容旧调用：DB coach_core 或 curated JSON 命中。分层打分请用字段拆分，勿当唯一梯队。"""
    if item.get("coach_core"):
        return True
    return _is_curated_json_hit(item)


# 非正常训练展示名：数据格式清洗（不是业务动作白名单）；常规排课候选池硬过滤，显式点名可放行
_DIRTY_DISPLAY_MARKERS = (
    "(动作检查)",
    "（动作检查）",
    "(检查)",
    "（检查）",
    "v. 2",
    "v.2",
    "v. 3",
    "v.3",
    "结束姿势",
    "中间姿势",
    "开始姿势",
    "变式二",
    "变式三",
)
_LONG_NAME_CHARS = 8  # 过长偏生僻名轻量降权阈值（按展示字数，非白名单）


def _is_dirty_display_name(name: str) -> bool:
    text = str(name or "")
    return any(marker in text for marker in _DIRTY_DISPLAY_MARKERS)


def _name_cleanliness_penalty(name: str) -> int:
    """括号变体说明或过长展示名轻量降权；不维护任何动作名名单。"""
    text = str(name or "").strip()
    if not text:
        return 0
    if "(" in text or "（" in text or len(text) > _LONG_NAME_CHARS:
        return -8
    return 0


def _tips_from(row: dict[str, Any]) -> str:
    steps = row.get("instructions_zh") or row.get("instructions_en") or []
    if isinstance(steps, list) and steps:
        return str(steps[0])[:120]
    desc = row.get("description_zh") or row.get("description_en") or ""
    return str(desc)[:120]


def _to_detail(enriched: dict[str, Any]) -> ExerciseDetail:
    name_en = (enriched.get("name_en") or "").strip().lower()
    modality: Modality = enriched["modality"]  # type: ignore[assignment]
    name = enriched["name_zh"]
    preferred = COACH_CORE_BY_EN.get(name_en)
    raw_gear = str(enriched.get("gear") or "").strip()
    gear = raw_gear if raw_gear in CANONICAL_GEARS else map_gear(enriched.get("equipment"), name=name)
    raw_target = str(enriched.get("target") or "").strip().lower()
    raw_muscle = str(enriched.get("muscle") or "").strip()
    if raw_target in ("glutes", "abductors") or enriched.get("sub_region") == "臀部":
        muscle = "臀"
    elif raw_target == "levator scapulae":
        muscle = "全身"
    else:
        muscle = raw_muscle or map_muscle(enriched.get("body_part"), enriched.get("target"))
    roles = list(enriched.get("roles") or [])
    if muscle == "臀" and "臀" not in roles:
        roles = ["臀"] + [r for r in roles if r != "臀"]
    if not roles:
        roles = [muscle]
    js = enriched.get("joint_stress")
    raw_slots = enriched.get("slot_roles")
    slot_list = [str(r) for r in raw_slots if r] if isinstance(raw_slots, list) else []
    pat = str(enriched.get("movement_pattern") or "").strip()
    from app.exercise_mapping import (
        patch_back_isolation_slot_roles,
        patch_chest_slot_roles,
        patch_lower_isolation_slot_roles,
    )

    patched_pat, patched_slots, _ = patch_chest_slot_roles(
        name, enriched.get("name_en"), muscle, pat, slot_list
    )
    patched_pat, patched_slots, _ = patch_back_isolation_slot_roles(
        name, enriched.get("name_en"), muscle, patched_pat, patched_slots
    )
    patched_pat, patched_slots, _ = patch_lower_isolation_slot_roles(
        name, enriched.get("name_en"), muscle, patched_pat, patched_slots
    )
    detail: ExerciseDetail = {
        "name": name,
        "muscle": muscle,
        "category": gear,
        "tips": _tips_from(enriched),
        "modality": modality,
        "roles": roles,
        "id": str(enriched.get("id") or ""),
        "coach_core": bool(enriched.get("coach_core")),
        "name_en": enriched.get("name_en") or "",
        "joint_stress": dict(js) if isinstance(js, dict) else {},
        "sub_region": str(enriched.get("sub_region") or "").strip(),
        "movement_pattern": patched_pat or "",
        "slot_roles": patched_slots,
    }
    return detail


def _load_db_exercises() -> tuple[dict[str, ExerciseDetail], set[str]]:
    """Load DB exercises to overlay onto JSON catalog (live admin edits)."""
    import sys

    if not _load_db_enabled or "app.db" not in sys.modules:
        return {}, set()
    try:
        from sqlalchemy import inspect
        from sqlmodel import Session, select
        from app.db import engine
        from app.models import Exercise

        if not inspect(engine).has_table("exercises"):
            return {}, set()
        with Session(engine) as session:
            rows = session.exec(select(Exercise)).all()
    except Exception:
        return {}, set()

    overrides: dict[str, ExerciseDetail] = {}
    disabled_ids: set[str] = set()
    for ex in rows:
        eid = str(ex.id or "").strip()
        if not eid:
            continue
        if not bool(ex.is_valid_exercise):
            disabled_ids.add(eid)
            continue
        # 跳过测试/未初始化空表外的真实记录，保留 name_zh
        raw_gear = str(ex.gear or "").strip()
        gear = raw_gear if raw_gear in CANONICAL_GEARS else map_gear(ex.equipment, name=ex.name_zh)
        roles = [str(r) for r in (ex.roles or []) if r]
        if ex.muscle and ex.muscle not in roles:
            roles = [ex.muscle] + roles
        if not roles:
            roles = [ex.muscle or "全身"]
        tips = ""
        if ex.cues_zh:
            tips = str(ex.cues_zh[0])[:120]
        elif ex.instructions_zh:
            tips = str(ex.instructions_zh[0])[:120]
        elif ex.description_zh:
            tips = str(ex.description_zh)[:120]
        overrides[eid] = {
            "name": ex.name_zh,
            "muscle": ex.muscle or "全身",
            "category": gear,
            "tips": tips,
            "modality": (ex.modality or "抗阻"),  # type: ignore[typeddict-item]
            "roles": roles,
            "id": eid,
            "coach_core": bool(ex.coach_core),
            "name_en": ex.name_en or "",
            "joint_stress": dict(ex.joint_stress) if isinstance(ex.joint_stress, dict) else {},
            "sub_region": str(getattr(ex, "sub_region", "") or "").strip(),
            "movement_pattern": str(getattr(ex, "movement_pattern", "") or "").strip(),
            "slot_roles": [str(r) for r in (getattr(ex, "slot_roles", None) or []) if r],
        }
    return overrides, disabled_ids


def _load_from_json() -> list[ExerciseDetail]:
    path = _ENRICHED_JSON if _ENRICHED_JSON.exists() else _LEGACY_JSON
    base_rows: list[ExerciseDetail] = []
    if path.exists():
        raw = json.loads(path.read_text(encoding="utf-8"))
        for row in raw:
            if not isinstance(row, dict):
                continue
            if row.get("is_valid_exercise") is False:
                continue
            if row.get("muscle") and row.get("gear") and row.get("modality"):
                detail = _to_detail(row)
            else:
                detail = _to_detail(enrich_raw(row))
            base_rows.append(detail)

    overrides, disabled_ids = _load_db_exercises()
    if not overrides and not disabled_ids:
        return base_rows

    out: list[ExerciseDetail] = []
    seen_ids: set[str] = set()
    for item in base_rows:
        eid = str(item.get("id") or "")
        if eid in disabled_ids:
            continue
        if eid in overrides:
            out.append(overrides[eid])
            seen_ids.add(eid)
        else:
            out.append(item)
    for eid, item in overrides.items():
        if eid not in seen_ids:
            out.append(item)
    return out


def _prefer_detail(existing: ExerciseDetail | None, candidate: ExerciseDetail) -> ExerciseDetail:
    """Same display name: keep coach_core, then smaller id."""
    if existing is None:
        return candidate
    if bool(candidate.get("coach_core")) and not bool(existing.get("coach_core")):
        return candidate
    if bool(existing.get("coach_core")) and not bool(candidate.get("coach_core")):
        return existing
    return existing if str(existing.get("id") or "") <= str(candidate.get("id") or "") else candidate


# Mutated in place so `from app.exercises_catalog import EXERCISE_BY_NAME` keeps working.
EXERCISES_DATABASE: list[ExerciseDetail] = []
EXERCISE_BY_NAME: dict[str, ExerciseDetail] = {}


def _load_alias_map(by_id: dict[str, ExerciseDetail]) -> dict[str, ExerciseDetail]:
    """Load published ExerciseAlias → catalog detail (for short-name / legacy-name resolve)."""
    import sys

    if not _load_db_enabled or not by_id or "app.db" not in sys.modules:
        return {}
    try:
        from sqlalchemy import inspect
        from sqlmodel import Session, select
        from app.db import engine
        from app.models import ExerciseAlias

        if not inspect(engine).has_table("exercise_aliases"):
            return {}
        with Session(engine) as session:
            rows = session.exec(
                select(ExerciseAlias).where(ExerciseAlias.status == "published")
            ).all()
    except Exception:
        return {}

    out: dict[str, ExerciseDetail] = {}
    for row in rows:
        alias = canonicalize_exercise(str(getattr(row, "alias", "") or ""))
        eid = str(getattr(row, "exercise_id", "") or "").strip()
        detail = by_id.get(eid)
        if not alias or not detail:
            continue
        # 同别名多绑定时优先 coach_core / 更小 id
        out[alias] = _prefer_detail(out.get(alias), detail)
    return out


def ensure_loaded() -> None:
    global _loaded, _rows, _by_name, _by_alias, _match_needles, _curated_zh, _curated_en
    if _loaded:
        return
    with _lock:
        if _loaded:
            return
        _curated_zh, _curated_en = _load_curated_sets()
        _rows = _load_from_json()
        by_name: dict[str, ExerciseDetail] = {}
        by_id: dict[str, ExerciseDetail] = {}
        for it in _rows:
            key = canonicalize_exercise(it["name"])
            by_name[key] = _prefer_detail(by_name.get(key), it)
            eid = str(it.get("id") or "").strip()
            if eid:
                by_id[eid] = _prefer_detail(by_id.get(eid), it)
        _by_name = by_name
        _by_alias = _load_alias_map(by_id)
        # 不再用热词/全库扫用户句；点名由意图模型给出。
        _match_needles = []
        EXERCISES_DATABASE.clear()
        EXERCISES_DATABASE.extend(_rows)
        EXERCISE_BY_NAME.clear()
        EXERCISE_BY_NAME.update(_by_name)
        _loaded = True


def reload_catalog() -> None:
    global _loaded
    with _lock:
        _loaded = False
    ensure_loaded()


def reload_all() -> None:
    """Hot-reload catalog + knowledge index after admin edits."""
    reload_catalog()
    try:
        from app.brain import knowledge as knowledge_mod

        knowledge_mod.reload_index()
    except Exception:
        # Knowledge is optional during early boot / unit isolation.
        pass


def _get_rows() -> list[ExerciseDetail]:
    ensure_loaded()
    return _rows


def _get_by_name() -> dict[str, ExerciseDetail]:
    ensure_loaded()
    return _by_name


def _pick_containment_detail(key: str, rows: list[ExerciseDetail]) -> ExerciseDetail | None:
    """简称/旧名兜底：规范化后 key 是目录全称的子串时归并命中。"""
    if len(key) < 2:
        return None
    matches = [it for it in rows if key in canonicalize_exercise(it["name"])]
    if not matches:
        return None
    core = [it for it in matches if it.get("coach_core")]
    pool = core if core else matches
    if len(pool) == 1:
        return pool[0]
    # 主肌群众数归并，避免「哑铃推举」误粘到「哑铃推举深蹲」等异部位动作
    votes: dict[str, int] = {}
    for it in pool:
        m = str(it.get("muscle") or "全身")
        votes[m] = votes.get(m, 0) + 1
    top_muscle = max(votes.items(), key=lambda kv: (kv[1], kv[0] != "全身", -len(kv[0])))[0]
    pool = [it for it in pool if str(it.get("muscle") or "全身") == top_muscle] or pool
    curated = [it for it in pool if _is_curated_item(it)]
    pool = curated if curated else pool
    return min(pool, key=lambda it: str(it.get("id") or ""))


def resolve_catalog_detail(name: str | None) -> ExerciseDetail | None:
    """Resolve catalog row by exact name, published alias, then containment fallback.

    Used by roles_of / modalities_of so history stats stored under spoken short names
    (e.g. 「高位下拉」「杠铃划船」) still map to muscle/modality.
    """
    raw = (name or "").strip()
    if not raw:
        return None
    key = canonicalize_exercise(raw)
    by_name = _get_by_name()
    hit = by_name.get(key)
    if hit:
        return hit
    ensure_loaded()
    alias_hit = _by_alias.get(key)
    if alias_hit:
        return alias_hit
    return _pick_containment_detail(key, _get_rows())


def modalities_of(name: str | None = None, detail: ExerciseDetail | None = None) -> list[Modality]:
    row = detail if detail is not None else (resolve_catalog_detail(name) if name else None)
    if not row:
        return ["抗阻"]
    primary: Modality = row.get("modality") or "抗阻"  # type: ignore[assignment]
    out: list[Modality] = [primary]
    for extra in _EXTRA_MODALITIES.get(row["name"], []):
        if extra not in out:
            out.append(extra)
    return out


def roles_of(name: str | None = None, detail: ExerciseDetail | None = None) -> list[str]:
    row = detail if detail is not None else (resolve_catalog_detail(name) if name else None)
    if not row:
        return []
    roles = row.get("roles")
    if roles:
        return list(roles)
    return [row["muscle"]]


def find_exercises_in_text(text: str) -> list[str]:
    """已停用规则热词；排课点名交给意图模型。保留签名以免调用方炸掉。"""
    return []


def _mention_surfaces(name: str) -> list[str]:
    """Catalog display name + parenthetical + meaningful prefixes（椭圆机步行→椭圆机）。"""
    surfaces = [name]
    for part in re.findall(r"\(([^)]+)\)", name):
        part = part.strip()
        if part and part not in surfaces:
            surfaces.append(part)
    # 前缀：用户说「椭圆机」能对上「椭圆机步行」；最短 3 字避免误伤
    for i in range(len(name) - 1, 2, -1):
        stem = name[:i]
        if stem not in surfaces:
            surfaces.append(stem)
    return surfaces


def find_catalog_mentions_in_text(text: str) -> list[str]:
    """从动作库条目做子串命中（非口语热词表）。供档案「以后别排」/改稿排除。"""
    t = (text or "").strip()
    if not t:
        return []
    ensure_loaded()
    hits: list[tuple[int, str]] = []
    for item in _rows:
        name = item["name"]
        if not looks_like_exercise_name(name):
            continue
        best = 0
        for surface in _mention_surfaces(name):
            if len(surface) < 3:
                continue
            if surface in t and len(surface) > best:
                best = len(surface)
        if best:
            hits.append((best, name))
    hits.sort(key=lambda x: (-x[0], x[1]))
    out: list[str] = []
    for _, name in hits:
        if name not in out:
            out.append(name)
    return out[:12]


def _matches_high_joint_stress(item: ExerciseDetail | dict[str, Any] | None, bad_joints: set[str]) -> bool:
    if not item or not bad_joints:
        return False
    js = item.get("joint_stress")
    if not isinstance(js, dict):
        return False
    return any(str(js.get(j) or "").strip().lower() == "high" for j in bad_joints)


def is_banned_for_injuries(title: str, injuries: list[str]) -> bool:
    """Injury soft-ban: name keywords + high joint_stress from DB/JSON."""
    t = canonicalize_exercise(title)
    detail = _get_by_name().get(t)
    name_zh = detail["name"] if detail else t
    name_en = (detail or {}).get("name_en") or ""
    keywords = injury_keywords_for(injuries)
    if matches_injury_keywords(name_zh, str(name_en), keywords):
        return True
    if _matches_high_joint_stress(detail, injury_joints_for(injuries)):
        return True
    for inj in injuries or []:
        if inj and inj.strip() in t:
            return True
    return False


def _is_core_item(item: ExerciseDetail) -> bool:
    """只信主肌群字段：muscle==核心。标错了去后台改数据，不在这里写动作名。"""
    return (item.get("muscle") or "") == "核心"


def retrieve_candidates(
    *,
    muscles: list[str] | None = None,
    modalities: list[str] | None = None,
    equipment: list[str] | None = None,
    injuries: list[str] | None = None,
    exclude: list[str] | None = None,
    focus: list[str] | None = None,
    boost_names: list[str] | None = None,
    limit: int = 30,
    primary_muscle_first: bool = True,
    drop_synergy_if_primary_ge: int | None = None,
) -> list[ExerciseDetail]:
    """Small candidate pool for PLAN prompts / swap.

    primary_muscle_first: 主练肌群 item.muscle 完全一致大幅加分，协同 roles 仅次级。
    drop_synergy_if_primary_ge: 换动作用；主练梯队达到 N 个后丢弃仅协同候选。
    """
    ensure_loaded()
    want_mods = [m for m in (modalities or []) if m]
    want_muscles = [m for m in (muscles or []) if m and m != "全身"]
    allow_core = "核心" in want_muscles or not want_muscles
    gear_allow = expand_gear_filter(equipment)
    exclude_set = {canonicalize_exercise(x) for x in (exclude or []) if x}
    focus_set = {canonicalize_exercise(x) for x in (focus or []) if x}
    boost_set = {canonicalize_exercise(x) for x in (boost_names or []) if x}
    keywords = injury_keywords_for(injuries)
    bad_joints = injury_joints_for(injuries)

    scored: list[tuple[int, ExerciseDetail, bool]] = []
    for item in _rows:
        name = canonicalize_exercise(item["name"])
        if not looks_like_exercise_name(item["name"]):
            continue
        if name in exclude_set:
            continue
        focused = any(f and (f in item["name"] or item["name"] in f) for f in focus_set)
        # 脏展示名默认踢出常规候选池；仅用户显式点名时放行
        if _is_dirty_display_name(item["name"]) and not focused:
            continue
        if want_mods and not any(m in modalities_of(detail=item) for m in want_mods):
            continue
        if not allow_core and _is_core_item(item):
            continue
        if want_muscles and item.get("muscle") not in want_muscles:
            continue
        if gear_allow and item["category"] not in gear_allow:
            continue
        if keywords and matches_injury_keywords(item["name"], str(item.get("name_en") or ""), keywords):
            continue
        if bad_joints and _matches_high_joint_stress(item, bad_joints):
            continue

        primary_hit = bool(want_muscles) and any(m == item.get("muscle") for m in want_muscles)
        synergy_only = False

        db_core = bool(item.get("coach_core"))
        curated_json = _is_curated_json_hit(item)
        in_history = name in boost_set

        score = 0
        # 1. 用户本句点名（模型给出）最高优先级
        if focused:
            score += 200
        # 2. 主练肌群严格优先于协同肌
        if primary_muscle_first and want_muscles:
            if primary_hit:
                score += 120
        # 3. 分层：个人历史 > DB coach_core（后台可维护 SSOT）> curated JSON 兜底 > 长尾
        if in_history:
            score += 60
        if db_core:
            score += 50
        elif curated_json:
            score += 20
        # 4. 展示名干净度：括号变体/过长名轻量降权（格式启发式，非动作白名单）
        if not focused:
            score += _name_cleanliness_penalty(item["name"])
        if len(item["name"]) <= 2 and not db_core and not curated_json and not in_history:
            score -= 15
        scored.append((score, item, synergy_only))

    # 换动作：主练梯队够用时丢掉仅协同
    if drop_synergy_if_primary_ge is not None and drop_synergy_if_primary_ge > 0:
        primary_n = sum(1 for _, _, synergy in scored if not synergy)
        if primary_n >= drop_synergy_if_primary_ge:
            scored = [(s, it, syn) for s, it, syn in scored if not syn]

    # coach_core / curated / 历史 / 点名已足够排课时，不为了凑满 limit 硬混冷门长尾
    strong = [
        (s, it, syn)
        for s, it, syn in scored
        if it.get("coach_core")
        or _is_curated_json_hit(it)
        or it["name"] in boost_set
        or any(f and (f in it["name"] or it["name"] in f) for f in focus_set)
    ]
    if len(strong) >= 12:
        scored = strong

    # 同梯队（同分）内适度打乱；DB coach_core 分高于 curated JSON 兜底
    by_band: dict[int, list[ExerciseDetail]] = {}
    for score, item, _ in scored:
        by_band.setdefault(score, []).append(item)
    ordered_scores = sorted(by_band.keys(), reverse=True)
    out: list[ExerciseDetail] = []
    seen: set[str] = set()
    for score in ordered_scores:
        band = by_band[score]
        random.shuffle(band)
        for item in band:
            n = item["name"]
            if n in seen:
                continue
            seen.add(n)
            out.append(item)
            if len(out) >= limit:
                return out
    return out


_SLOT_ZH = {"main": "主项", "assist": "辅助", "isolation": "孤立", "warmup": "热身"}
_JOINT_ZH = {"shoulder": "肩", "knee": "膝", "waist": "腰", "elbow": "肘", "wrist": "腕"}
_LEVEL_ZH = {"high": "高", "medium": "中"}


def format_candidates_block(items: list[ExerciseDetail]) -> str:
    if not items:
        return ""
    lines = ["候选动作库："]
    for it in items:
        parts = [it["name"]]
        sub = str(it.get("sub_region") or "").strip()
        if sub:
            parts.append(f"细分={sub}")
        mp = str(it.get("movement_pattern") or "").strip()
        if mp:
            parts.append(f"模式={mp}")
        slots = [_SLOT_ZH.get(r, r) for r in (it.get("slot_roles") or []) if r]
        if slots:
            parts.append(f"定位={'/'.join(slots[:2])}")
        mod = it.get("modality") or "抗阻"
        if mod != "抗阻":
            parts.append(f"课型={mod}")
        parts.append(f"器械={it['category']}")
        js = it.get("joint_stress") or {}
        stress = [
            f"{_JOINT_ZH[k]}{_LEVEL_ZH[v]}"
            for k, v in js.items()
            if k in _JOINT_ZH and v in _LEVEL_ZH
        ]
        if stress:
            parts.append(f"压力={','.join(stress)}")
        lines.append(f"- {' | '.join(parts)}")
    return "\n".join(lines)


def alternatives(
    muscle: str,
    exclude: str | None = None,
    injuries: list[str] | None = None,
    modality: Modality | None = None,
) -> list[str]:
    details = alternatives_rich(muscle, exclude=exclude, injuries=injuries, modality=modality)
    return [d["name"] for d in details]


def alternatives_rich(
    muscle: str,
    exclude: str | None = None,
    injuries: list[str] | None = None,
    modality: Modality | None = None,
) -> list[ExerciseDetail]:
    """换动作：主练肌群第一梯队；协同梯队仅在主练不足 8 个时保留。"""
    ex = canonicalize_exercise(exclude) if exclude else None
    want: Modality | None = modality
    if want is None and ex:
        detail = _get_by_name().get(ex)
        if detail:
            want = detail.get("modality") or "抗阻"  # type: ignore[assignment]
    if want is None:
        want = "抗阻"
    return retrieve_candidates(
        muscles=[muscle] if muscle else None,
        modalities=[want],
        injuries=injuries,
        exclude=[ex] if ex else None,
        limit=40,
        primary_muscle_first=True,
        drop_synergy_if_primary_ge=8,
    )


def suggest_weight_from_stats(
    last_weight: float | None,
    experience: str,
    last_feeling: str | None = None,
    last_outcome: str | None = None,
) -> float | None:
    if last_weight is None:
        return None
    if last_feeling == "力竭":
        return last_weight
    if last_feeling == "轻松":
        bump = 2.5 if experience in ("进阶", "老炮") else 1.25
        return round(last_weight + bump, 1)
    if last_feeling == "合适":
        return last_weight
    if last_outcome in ("次数未达标", "没做完", "降重完成"):
        return last_weight
    if last_outcome == "超额完成":
        bump = 2.5 if experience in ("进阶", "老炮") else 1.25
        return round(last_weight + bump, 1)
    if last_outcome in ("加重完成", "达标"):
        return last_weight
    return last_weight


# Re-export mapping helpers for import script / tests
__all__ = [
    "MODALITIES",
    "ExerciseDetail",
    "SPOKEN_EXERCISE_ALIASES",
    "EXERCISES_DATABASE",
    "EXERCISE_BY_NAME",
    "modalities_of",
    "roles_of",
    "find_exercises_in_text",
    "find_catalog_mentions_in_text",
    "looks_like_exercise_name",
    "is_banned_for_injuries",
    "retrieve_candidates",
    "format_candidates_block",
    "alternatives",
    "alternatives_rich",
    "suggest_weight_from_stats",
    "ensure_loaded",
    "reload_catalog",
    "reload_all",
]
