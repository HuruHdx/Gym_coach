"""教练荐模板：检索已发布计划 + 库驱动澄清（与今日排课工具分离）。

场景只认库内真实 scene_tag；不按用户口语写死同义词表，不按画像性别筛。
明确减脂/燃脂目标时按标题·副标题·分化·场景做门禁，禁止把增肌力量分化兜底推出。
"""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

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

# 用户明确要减脂方向时，模板文本须真实命中其一（场景「减脂塑形」等）
_FAT_LOSS_PLAN_MARKERS = ("减脂", "燃脂", "瘦身", "有氧", "hiit")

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


def _plan_matches_fat_loss(card: dict[str, Any]) -> bool:
    """标题/副标题/分化/场景标签是否命中减脂或有氧/HIIT 方向。"""
    blob = " ".join(
        [
            str(card.get("title") or ""),
            str(card.get("subtitle") or ""),
            str(card.get("split_summary") or ""),
            str(card.get("scene_tag") or ""),
        ]
    ).lower()
    return any(marker in blob for marker in _FAT_LOSS_PLAN_MARKERS)


def aggregate_plan_facets(session: Session) -> dict[str, Any]:
    """当前已发布计划的真实筛选项分布。"""
    cards = list_published_plans(session)
    scenes: dict[str, int] = {}
    levels: dict[str, int] = {}
    days: dict[int, int] = {}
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
    return {
        "total": len(cards),
        "scene_tags": scenes,
        "levels": levels,
        "days_per_week": days,
    }


def published_scene_tags(session: Session) -> list[str]:
    """已发布计划里出现过的场景标签（闭集，供意图模型选用）。"""
    facets = aggregate_plan_facets(session)
    scenes = facets.get("scene_tags") or {}
    return sorted(scenes.keys(), key=lambda s: (-int(scenes.get(s) or 0), s))


def resolve_plan_scene(
    *,
    raw: str,
    facets: dict[str, Any],
    plan_scene: str | None,
) -> str | None:
    """只接受库内 scene_tag：优先意图闭集字段，其次原文是否直接出现该标签名。"""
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
    """男画像默认不推女性专项，女画像默认不推男性专项；明确点名时放行。"""
    if allow_opposite or not gender:
        return False
    scene = str(card.get("scene_tag") or "").strip()
    if gender == "男" and scene == "女性专项":
        return True
    if gender == "女" and scene == "男性专项":
        return True
    return False


def _is_single_day_plan(card: dict[str, Any]) -> bool:
    """单次排课附带推荐只推单日专项计划，不塞多日大分化。"""
    blocks = card.get("block_count")
    dpw = card.get("days_per_week")
    return blocks == 1 or dpw == 1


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
    limit: int = 3,
) -> list[dict[str, Any]]:
    """只查已发布计划，按粗匹配打分后取前 limit 张摘要。

    goal_filter=\"减脂\" 时只保留标题/副标题/分化/场景真实命中减脂或有氧/HIIT 的计划；
    无一命中则返回空列表（禁止把 match_score==0 的增肌力量分化兜底吐出）。
    """
    cards = list_published_plans(
        session,
        scene_tag=scene_tag if scene_tag and scene_tag != "全部" else None,
        level=level or None,
        muscle=(muscles or [None])[0] if muscles and len(muscles) == 1 else None,
    )
    q_norm = (q or "").strip().lower()
    muscle_set = {str(m).strip() for m in (muscles or []) if m and m != "全身"}
    fat_loss_gate = str(goal_filter or "").strip() == "减脂"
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
        scene = str(card.get("scene_tag") or "")
        blob = f"{title} {subtitle} {split} {scene}".lower()
        if days_per_week is not None and card.get("days_per_week") == days_per_week:
            score += 3
        if scene_tag and scene == scene_tag:
            score += 4
        if level and card.get("level") == level:
            score += 2
        tags = {str(t) for t in (card.get("muscle_tags") or [])}
        if muscle_set:
            overlap = len(muscle_set & tags)
            score += overlap * 2
        if q_norm:
            if q_norm in blob:
                score += 5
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
                "level": card.get("level"),
                "level_label": card.get("level_label")
                or LEVEL_LABEL.get(str(card.get("level") or ""), card.get("level")),
                "days_per_week": card.get("days_per_week"),
                "minutes_label": card.get("minutes_label"),
                "split_summary": card.get("split_summary"),
                "muscle_tags": list(card.get("muscle_tags") or []),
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
            "level_label": card.get("level_label"),
            "days_per_week": card.get("days_per_week"),
            "minutes_label": card.get("minutes_label"),
            "split_summary": card.get("split_summary"),
            "cover_url": card.get("cover_url"),
            "muscle_tags": list(card.get("muscle_tags") or []),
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
    scenes = facets.get("scene_tags") or {}
    if len(scenes) >= 2:
        for scene, _n in sorted(scenes.items(), key=lambda x: (-x[1], x[0]))[:3]:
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
    allow_opposite = bool(
        scene_tag in ("女性专项", "男性专项")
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
    has_direction = bool(params.get("goal")) or fat_loss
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

    hits = retrieve_plans(
        session,
        scene_tag=scene_tag,
        level=level,
        days_per_week=days_per_week,
        muscles=muscles or None,
        q=None,
        gender=gender,
        allow_opposite_gender=allow_opposite,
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
