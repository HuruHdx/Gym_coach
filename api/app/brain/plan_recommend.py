"""教练荐模板：按计划实质维度检索已发布计划（与 H5 scene_tag 展示栏目解耦）。

AI 只看 goal_tags / audience / level / days+muscles+split / gear_tags；
绝不拿 scene_tag 做硬过滤。明确减脂时走 goal_tags 门禁，禁止增肌力量分化兜底。
"""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from app.models import PlanTemplate
from app.services.plan_service import list_published_plans

LEVEL_LABEL = {
    "beginner": "新手",
    "intermediate": "进阶",
    "advanced": "进阶",
}

CUSTOMIZE_TODAY_CHIP = {
    "label": "按部位当场排一场",
    "prompt": "今天按我的情况帮我排一场训练",
}

# 用户明确要减脂方向时，模板实质须真实命中
_FAT_LOSS_PLAN_MARKERS = ("减脂", "燃脂", "瘦身", "有氧", "hiit")

# 旧 scene_tag 仅作夹具/存量兜底推导，不当硬过滤键
_SCENE_TO_GOALS = {
    "增肌专项": ["增肌"],
    "减脂塑形": ["减脂"],
}
_SCENE_TO_AUDIENCE = {
    "女性专项": "女性优先",
    "男性专项": "男性优先",
}

# LLM 失败时的无黑话兜底（主路径应走模型组织人话）
FAT_LOSS_MISS_TEXT = (
    "减脂这条路，核心其实是 **力量保肌 + 练后有氧/HIIT + 温和热量缺口**。\n\n"
    "眼下没有完全对口的成套减脂计划，我可以先给你几个新手友好的燃脂动作参考，"
    "也可以直接当场帮你定制今天的减脂课。"
)

FAT_LOSS_MISS_CHIPS = [
    {
        "label": "排一场燃脂HIIT",
        "prompt": "今天帮我排一场25分钟燃脂HIIT",
    },
    {
        "label": "力量+练后有氧",
        "prompt": "今天帮我排一场力量加练后有氧的减脂课",
    },
    {
        "label": "减脂每天吃多少",
        "prompt": "结合我的档案，减脂期每天大概该吃多少热量和蛋白？",
    },
]


def is_fat_loss_recommend_intent(*, goal: str | None, raw: str) -> bool:
    """本句明确要减脂/燃脂/瘦身，或点名 HIIT/有氧计划。"""
    if str(goal or "").strip() == "减脂":
        return True
    text = str(raw or "")
    if any(k in text for k in ("减脂", "燃脂", "瘦身")):
        return True
    lowered = text.lower()
    if "有氧计划" in text:
        return True
    if "hiit" in lowered and any(k in text for k in ("计划", "课", "推荐", "安排")):
        return True
    return False


def derive_substance_from_legacy(
    *,
    scene_tag: str | None = None,
    title: str | None = None,
    goal_tags: list[Any] | None = None,
    audience: str | None = None,
) -> tuple[list[str], str]:
    """夹具/存量兜底：无显式实质字段时，按旧 scene_tag/title 温和推导；已有值不覆盖。

    audience 一旦显式传入（含「通用」）绝不按 scene_tag 反覆盖。
    """
    goals = [str(g).strip() for g in (goal_tags or []) if str(g).strip()]
    raw_aud = str(audience).strip() if audience is not None else ""
    scene = str(scene_tag or "").strip()
    title_s = str(title or "").strip()

    if not goals:
        if scene in _SCENE_TO_GOALS:
            goals = list(_SCENE_TO_GOALS[scene])
        else:
            blob = f"{scene} {title_s}".lower()
            if any(k in blob for k in ("减脂", "燃脂", "瘦身")):
                goals = ["减脂"]
            elif "增肌" in blob:
                goals = ["增肌"]
            elif "塑形" in blob:
                goals = ["塑形"]
            elif "力量" in blob:
                goals = ["力量"]

    if raw_aud:
        aud = raw_aud
    else:
        aud = "通用"
        if scene in _SCENE_TO_AUDIENCE:
            aud = _SCENE_TO_AUDIENCE[scene]
        elif "女性" in title_s:
            aud = "女性优先"
        elif "男性专项" in title_s or title_s.startswith("男性"):
            aud = "男性优先"

    return goals, aud


def _card_goal_tags(card: dict[str, Any]) -> list[str]:
    goals = [str(g).strip() for g in (card.get("goal_tags") or []) if str(g).strip()]
    if goals:
        return goals
    derived, _ = derive_substance_from_legacy(
        scene_tag=card.get("scene_tag"),
        title=card.get("title"),
    )
    return derived


def _card_audience(card: dict[str, Any]) -> str:
    """显式 audience（含「通用」）直接返回；仅旧夹具缺字段时才按 scene_tag 兜底。"""
    raw = card.get("audience")
    if raw is not None and str(raw).strip():
        return str(raw).strip()
    _, derived = derive_substance_from_legacy(
        scene_tag=card.get("scene_tag"),
        title=card.get("title"),
        audience=None,
    )
    return derived


def _plan_matches_fat_loss(card: dict[str, Any]) -> bool:
    """优先看 goal_tags；未标注时回落标题/副标题/分化（不看 scene_tag）。"""
    goals = _card_goal_tags(card)
    if "减脂" in goals:
        return True
    blob = " ".join(
        [
            str(card.get("title") or ""),
            str(card.get("subtitle") or ""),
            str(card.get("split_summary") or ""),
        ]
    ).lower()
    return any(marker in blob for marker in _FAT_LOSS_PLAN_MARKERS)


def aggregate_plan_facets(session: Session) -> dict[str, Any]:
    """当前已发布计划的真实筛选项分布（含展示栏目与实质维度）。"""
    # 仅官方模板；个人自建计划不进筛选项统计
    cards = list_published_plans(
        session,
        scope="official",
        where_extra=(PlanTemplate.owner_user_id.is_(None),),
    )
    scenes: dict[str, int] = {}
    levels: dict[str, int] = {}
    days: dict[int, int] = {}
    goals: dict[str, int] = {}
    audiences: dict[str, int] = {}
    for card in cards:
        scene = str(card.get("scene_tag") or "").strip()
        if scene:
            scenes[scene] = scenes.get(scene, 0) + 1
        level = str(card.get("level") or "").strip()
        if level:
            levels[level] = levels.get(level, 0) + 1
        dpw = card.get("days_per_week")
        if isinstance(dpw, int) and dpw > 0:
            days[dpw] = days.get(dpw, 0) + 1
        for g in _card_goal_tags(card):
            goals[g] = goals.get(g, 0) + 1
        aud = _card_audience(card)
        if aud:
            audiences[aud] = audiences.get(aud, 0) + 1
    return {
        "total": len(cards),
        "scene_tags": scenes,
        "levels": levels,
        "days_per_week": days,
        "goal_tags": goals,
        "audiences": audiences,
    }


def published_scene_tags(session: Session) -> list[str]:
    """已发布计划里出现过的 H5 展示栏目（闭集，供意图模型/澄清芯片选用；AI 硬过滤不走此字段）。"""
    facets = aggregate_plan_facets(session)
    scenes = facets.get("scene_tags") or {}
    return sorted(scenes.keys(), key=lambda s: (-int(scenes.get(s) or 0), s))


def resolve_plan_scene(
    *,
    raw: str,
    facets: dict[str, Any],
    plan_scene: str | None,
) -> str | None:
    """只接受库内 scene_tag：优先意图闭集字段，其次原文是否直接出现该标签名。

    仅用于澄清芯片 / 兼容旧意图槽位；retrieve_plans 不再拿它做硬过滤。
    """
    scenes = facets.get("scene_tags") or {}
    if not scenes:
        return None
    if isinstance(plan_scene, str):
        tag = plan_scene.strip()
        if tag in scenes:
            return tag
    text = raw or ""
    for scene in scenes:
        if scene and scene in text:
            return scene
    return None


def _gender_conflict(card: dict[str, Any], gender: str | None, *, allow_opposite: bool = False) -> bool:
    """按 audience 性别互斥；男画像默认不推女性优先，女画像默认不推男性优先。"""
    if allow_opposite or not gender:
        return False
    audience = _card_audience(card)
    if gender == "男" and audience == "女性优先":
        return True
    if gender == "女" and audience == "男性优先":
        return True
    return False


def _is_single_day_plan(card: dict[str, Any]) -> bool:
    """单次排课附带推荐只推单日专项计划，不塞多日大分化。"""
    blocks = card.get("block_count")
    dpw = card.get("days_per_week")
    return blocks == 1 or dpw == 1


def _prefer_goals_from_scene(scene_tag: str | None) -> list[str]:
    """旧意图 plan_scene 映射为实质目标偏好（软加分，非硬过滤）。"""
    return list(_SCENE_TO_GOALS.get(str(scene_tag or "").strip(), []))


def _prefer_audience_from_scene(scene_tag: str | None) -> str | None:
    return _SCENE_TO_AUDIENCE.get(str(scene_tag or "").strip())


def retrieve_plans(
    session: Session,
    *,
    scene_tag: str | None = None,
    level: str | None = None,
    days_per_week: int | None = None,
    muscles: list[str] | None = None,
    q: str | None = None,
    gender: str | None = None,
    allow_opposite_gender: bool = False,
    single_day_only: bool = False,
    goal_filter: str | None = None,
    prefer_goal_tags: list[str] | None = None,
    prefer_audience: str | None = None,
    limit: int = 3,
) -> list[dict[str, Any]]:
    """只查已发布计划，按实质维度粗匹配打分后取前 limit 张摘要。

    scene_tag 参数仅兼容旧调用方：不再做 WHERE 硬过滤，最多映射为实质偏好软加分。
    goal_filter=\"减脂\" 时只保留 goal_tags/标题实质命中减脂或有氧/HIIT 的计划；
    无一命中则返回空列表（禁止把 match_score==0 的增肌力量分化兜底吐出）。
    """
    cards = list_published_plans(
        session,
        # 刻意不传 scene_tag：AI 绝不拿展示栏目硬过滤
        level=level or None,
        muscle=(muscles or [None])[0] if muscles and len(muscles) == 1 else None,
        scope="official",
        # 强隔离：个人自建计划永不进入 AI 荐模板检索
        where_extra=(PlanTemplate.owner_user_id.is_(None),),
    )
    q_norm = (q or "").strip().lower()
    muscle_set = {str(m).strip() for m in (muscles or []) if m and m != "全身"}
    fat_loss_gate = str(goal_filter or "").strip() == "减脂"
    want_goals = {
        str(g).strip()
        for g in list(prefer_goal_tags or []) + _prefer_goals_from_scene(scene_tag)
        if str(g).strip()
    }
    want_audience = (prefer_audience or _prefer_audience_from_scene(scene_tag) or "").strip() or None
    scored: list[tuple[int, dict[str, Any]]] = []
    for card in cards:
        if _gender_conflict(card, gender, allow_opposite=allow_opposite_gender):
            continue
        if single_day_only and not _is_single_day_plan(card):
            continue
        if fat_loss_gate and not _plan_matches_fat_loss(card):
            continue
        score = 0
        title = str(card.get("title") or "")
        subtitle = str(card.get("subtitle") or "")
        split = str(card.get("split_summary") or "")
        goals = _card_goal_tags(card)
        audience = _card_audience(card)
        gear = [str(g) for g in (card.get("gear_tags") or []) if g]
        # 实质 blob：不含 scene_tag
        blob = f"{title} {subtitle} {split} {' '.join(goals)} {audience} {' '.join(gear)}".lower()
        if days_per_week is not None and card.get("days_per_week") == days_per_week:
            score += 3
        if level and card.get("level") == level:
            score += 2
        if want_goals:
            overlap_goals = len(want_goals & set(goals))
            score += overlap_goals * 4
            if any(g in blob for g in want_goals):
                score += 1
        if want_audience and audience == want_audience:
            score += 3
        tags = {str(t) for t in (card.get("muscle_tags") or [])}
        if muscle_set:
            overlap = len(muscle_set & tags)
            score += overlap * 2
        if q_norm:
            if q_norm in blob:
                score += 5
            # 三分化等口语常出现在 split/title
            if "三分化" in q_norm and ("三分化" in title or "三分化" in split):
                score += 4
            if "全身" in q_norm and ("全身" in title or "全身" in tags or "全身" in split):
                score += 4
        if fat_loss_gate:
            score += 5  # 已过门禁，记为真实命中，避免与「零分兜底」混淆
        scored.append((score, card))
    if fat_loss_gate and not scored:
        return []
    scored.sort(key=lambda x: (-x[0], int(x[1].get("sort_order") or 0), str(x[1].get("id") or "")))
    out: list[dict[str, Any]] = []
    for score, card in scored[: max(1, min(limit, 5))]:
        out.append(
            {
                "id": card.get("id"),
                "title": card.get("title"),
                "subtitle": card.get("subtitle"),
                "scene_tag": card.get("scene_tag"),
                "goal_tags": _card_goal_tags(card),
                "audience": _card_audience(card),
                "level": card.get("level"),
                "level_label": card.get("level_label")
                or LEVEL_LABEL.get(str(card.get("level") or ""), card.get("level")),
                "days_per_week": card.get("days_per_week"),
                "minutes_label": card.get("minutes_label"),
                "split_summary": card.get("split_summary"),
                "muscle_tags": list(card.get("muscle_tags") or []),
                "gear_tags": list(card.get("gear_tags") or []),
                "cover_url": card.get("cover_url"),
                "block_count": card.get("block_count"),
                "match_score": score,
            }
        )
    return out


def _item_from_plan(card: dict[str, Any], *, selected: bool = True) -> dict[str, Any]:
    plan_id = str(card.get("id") or "")
    days = card.get("days_per_week")
    minutes = card.get("minutes_label") or "—"
    split = card.get("split_summary") or "—"
    subtitle_bits = []
    if days:
        subtitle_bits.append(f"每周 {days} 天")
    if minutes and minutes != "—":
        subtitle_bits.append(str(minutes))
    if split and split != "—":
        subtitle_bits.append(str(split))
    return {
        "id": f"plan-{plan_id}",
        "title": card.get("title") or plan_id,
        "subtitle": " · ".join(subtitle_bits) if subtitle_bits else (card.get("subtitle") or ""),
        "selected": selected,
        "meta": {
            "plan_id": plan_id,
            "scene_tag": card.get("scene_tag"),
            "goal_tags": list(card.get("goal_tags") or _card_goal_tags(card)),
            "audience": card.get("audience") or _card_audience(card),
            "level_label": card.get("level_label"),
            "days_per_week": card.get("days_per_week"),
            "minutes_label": card.get("minutes_label"),
            "split_summary": card.get("split_summary"),
            "cover_url": card.get("cover_url"),
            "muscle_tags": list(card.get("muscle_tags") or []),
            "gear_tags": list(card.get("gear_tags") or []),
        },
    }


def build_plan_recommend_card(
    plans: list[dict[str, Any]],
    *,
    title: str | None = None,
    source: str = "plan_recommend",
    attached: bool = False,
    limit: int = 3,
) -> dict[str, Any] | None:
    """正式 plan_recommend 卡：带 cover_url / days_per_week / actions，供 H5 与 Harness Artifact 复用。"""
    cleaned = [p for p in plans if isinstance(p, dict) and (p.get("id") or p.get("title"))]
    if not cleaned:
        return None
    items = [_item_from_plan(card, selected=i == 0) for i, card in enumerate(cleaned[: max(1, limit)])]
    n = len(items)
    meta: dict[str, Any] = {"source": source}
    if attached:
        meta["attached"] = True
    return {
        "kind": "card",
        "card_type": "plan_recommend",
        "title": title or f"为你挑了 {n} 套可跟计划",
        "status": "draft",
        "items": items,
        "actions": [],
        "meta": meta,
    }


def build_clarify_suggestions(facets: dict[str, Any]) -> list[dict[str, str]]:
    """仅从库里真实存在且选项 ≥2 的维度生成澄清芯片。"""
    suggestions: list[dict[str, str]] = []
    # 优先用实质目标澄清，其次才用 H5 展示栏目
    goals = facets.get("goal_tags") or {}
    if len(goals) >= 2:
        for goal, _n in sorted(goals.items(), key=lambda x: (-x[1], x[0]))[:3]:
            suggestions.append(
                {
                    "label": goal,
                    "prompt": f"推荐一个{goal}方向的训练计划",
                }
            )
    scenes = facets.get("scene_tags") or {}
    if len(scenes) >= 2 and len(suggestions) < 3:
        for scene, _n in sorted(scenes.items(), key=lambda x: (-x[1], x[0]))[:3]:
            if len(suggestions) >= 3:
                break
            suggestions.append(
                {
                    "label": scene,
                    "prompt": f"推荐一个{scene}方向的训练计划",
                }
            )
    levels = facets.get("levels") or {}
    if len(levels) >= 2 and len(suggestions) < 4:
        for level, label in (
            ("beginner", "新手入门"),
            ("intermediate", "进阶"),
            ("advanced", "进阶强化"),
        ):
            if level in levels and len(suggestions) < 4:
                suggestions.append(
                    {
                        "label": label,
                        "prompt": f"推荐适合{label}的训练计划",
                    }
                )
    days = facets.get("days_per_week") or {}
    if len(days) >= 2 and len(suggestions) < 4:
        for dpw, _n in sorted(days.items(), key=lambda x: (-x[1], x[0]))[:2]:
            suggestions.append(
                {
                    "label": f"每周 {dpw} 练",
                    "prompt": f"推荐每周能练{dpw}天的计划",
                }
            )
    return suggestions[:4]


def related_plan_card_blocks(
    session: Session,
    *,
    muscles: list[str] | None,
    gender: str | None = None,
    limit: int = 2,
) -> list[dict[str, Any]]:
    """今日草稿后的附卡：仅附同部位且符合性别的单日专项模板；无命中则空。"""
    muscle_list = [m for m in (muscles or []) if m and m != "全身"]
    if not muscle_list:
        return []
    hits = retrieve_plans(
        session,
        muscles=muscle_list[:1],
        gender=gender,
        single_day_only=True,
        limit=max(limit, 5),
    )
    # 至少有一个 muscle_tags 与部位相交才附，避免「全库前两名」乱挂
    filtered: list[dict[str, Any]] = []
    want = set(muscle_list)
    for card in hits:
        tags = {str(t) for t in (card.get("muscle_tags") or [])}
        if tags & want:
            filtered.append(card)
    if not filtered:
        return []
    card = build_plan_recommend_card(
        filtered[:limit],
        title=f"库里有 {min(len(filtered), limit)} 套同部位单日计划",
        source="plan_recommend_attach",
        attached=True,
        limit=limit,
    )
    return [card] if card else []


def recommend_plans_reply(
    session: Session,
    intent: Any,
) -> dict[str, Any]:
    """返回 blocks + suggestions；可能是澄清、推荐卡、减脂无匹配短评、或空库 fallback。"""
    from app.tenancy import get_current_profile

    params = dict(getattr(intent, "params", None) or {})
    raw = str(getattr(intent, "raw", "") or "")
    muscles = list(getattr(intent, "muscles", None) or [])
    profile = get_current_profile(session)
    gender = getattr(profile, "gender", None) if profile else None
    facets = aggregate_plan_facets(session)
    total = int(facets.get("total") or 0)
    fat_loss = is_fat_loss_recommend_intent(goal=params.get("goal"), raw=raw)

    scene_tag = resolve_plan_scene(
        raw=raw,
        facets=facets,
        plan_scene=params.get("plan_scene"),
    )
    prefer_goals = _prefer_goals_from_scene(scene_tag)
    if fat_loss and "减脂" not in prefer_goals:
        prefer_goals = ["减脂"]
    prefer_audience = _prefer_audience_from_scene(scene_tag)
    allow_opposite = bool(
        prefer_audience in ("女性优先", "男性优先")
        or any(k in raw for k in ("女性", "女生", "男性", "男生"))
    )
    # 天数/水平不靠口语词表猜；有则来自意图槽位（由模型填）
    level = params.get("plan_level") if params.get("plan_level") in (
        "beginner",
        "intermediate",
        "advanced",
    ) else None
    days_raw = params.get("plan_days_per_week")
    days_per_week = int(days_raw) if isinstance(days_raw, int) and 2 <= days_raw <= 6 else None

    # 明确目标（含减脂/燃脂口语）算有方向，不进泛澄清
    has_direction = bool(params.get("goal")) or fat_loss or bool(prefer_goals) or bool(prefer_audience)
    vague = (
        not scene_tag
        and not level
        and days_per_week is None
        and not muscles
        and not has_direction
    )

    if total == 0:
        if fat_loss:
            # 空库 + 明确减脂：给思路短评与行动胶囊，不硬兜底今日草稿卡
            return {
                "blocks": [{"kind": "text", "text": FAT_LOSS_MISS_TEXT}],
                "suggestions": list(FAT_LOSS_MISS_CHIPS),
                "grounding": {"branch": "recommend_goal_miss", "goal": "减脂"},
            }
        # 空库：不反问、不丢芯片，由图路由兜底直接排今日草稿
        return {
            "blocks": [],
            "suggestions": [],
            "grounding": {"branch": "recommend_empty", "fallback_to_today": True},
        }

    skip_clarify = total <= 4 or not vague
    if vague and total > 4:
        suggestions = build_clarify_suggestions(facets)
        if suggestions:
            suggestions = suggestions + [CUSTOMIZE_TODAY_CHIP]
            return {
                "blocks": [
                    {
                        "kind": "text",
                        "text": "库里有几套可跟计划。先选个方向，我再给你挑合适的；也可以按部位当场排一场。",
                    }
                ],
                "suggestions": suggestions[:5],
                "grounding": {"branch": "recommend_clarify", "facets": facets},
            }

    # 口语检索：把原话里的分化关键词带进 q，帮助命中 split_summary/title
    q_hint = None
    for kw in ("三分化", "四分化", "五分化", "全身", "推拉腿"):
        if kw in raw:
            q_hint = kw
            break

    hits = retrieve_plans(
        session,
        # scene_tag 仅映射实质偏好，不做硬过滤
        scene_tag=scene_tag,
        level=level,
        days_per_week=days_per_week,
        muscles=muscles or None,
        q=q_hint,
        gender=gender,
        allow_opposite_gender=allow_opposite,
        prefer_goal_tags=prefer_goals or None,
        prefer_audience=prefer_audience,
        goal_filter="减脂" if fat_loss else None,
        limit=3,
    )
    if not hits:
        if fat_loss:
            return {
                "blocks": [{"kind": "text", "text": FAT_LOSS_MISS_TEXT}],
                "suggestions": list(FAT_LOSS_MISS_CHIPS),
                "grounding": {"branch": "recommend_goal_miss", "goal": "减脂"},
            }
        # 有库但无匹配：同样直接兜底今日草稿，不让用户再点一遍
        return {
            "blocks": [],
            "suggestions": [],
            "grounding": {"branch": "recommend_miss", "fallback_to_today": True},
        }

    card = build_plan_recommend_card(hits, source="plan_recommend", limit=3)
    n = len((card or {}).get("items") or [])
    if fat_loss:
        text = (
            f"为你挑了 {n} 套减脂向可跟计划。"
            "训练这边侧重 **保肌加消耗**，饮食同步控热量缺口与蛋白；"
            "点进去看详情或直接加入跟练，也可以按部位当场排一场。"
        )
    elif skip_clarify or not vague:
        text = f"为你挑了 {n} 套可跟计划，点进去看详情或直接加入跟练。也可以按部位当场排一场。"
    else:
        text = f"按你的方向挑了 {n} 套，可先看详情再决定跟哪套。"
    blocks: list[dict[str, Any]] = [{"kind": "text", "text": text}]
    if card:
        blocks.append(card)
    return {
        "blocks": blocks,
        "suggestions": [CUSTOMIZE_TODAY_CHIP],
        "grounding": {
            "branch": "recommend",
            "recommended_plan_ids": [str(c.get("id")) for c in hits if c.get("id")],
            "plan_scene": scene_tag,
            "goal": "减脂" if fat_loss else params.get("goal"),
        },
    }
