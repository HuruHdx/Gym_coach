"""荐模板：库内场景闭集 + 按部位附卡（无口语硬匹配 / 无性别加权）。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from app.brain.plan_recommend import (
    FAT_LOSS_MISS_CHIPS,
    is_fat_loss_recommend_intent,
    related_plan_card_blocks,
    resolve_plan_scene,
    retrieve_plans,
)


def _card(
    plan_id: str,
    scene: str,
    *,
    title: str | None = None,
    subtitle: str = "",
    split_summary: str = "三分化",
    muscles: list[str] | None = None,
    days_per_week: int = 3,
    block_count: int = 3,
    sort_order: int = 0,
) -> dict:
    return {
        "id": plan_id,
        "title": title or f"计划{plan_id}",
        "subtitle": subtitle,
        "scene_tag": scene,
        "level": "beginner",
        "level_label": "新手",
        "days_per_week": days_per_week,
        "minutes_label": "45 分钟",
        "split_summary": split_summary,
        "muscle_tags": list(muscles or ["胸", "背"]),
        "cover_url": None,
        "block_count": block_count,
        "sort_order": sort_order,
    }


SAMPLE = [
    _card("hot", "热门计划", muscles=["胸", "背"], sort_order=1),
    _card("female", "女性专项", muscles=["臀", "腿"], sort_order=2),
    _card("chest", "增肌专项", muscles=["胸"], sort_order=3),
]

# 库里只有增肌力量分化时，「我想减脂」不应兜底推出这三套
HYPERTROPHY_ONLY = [
    _card(
        "ppl",
        "热门计划",
        title="热门三分化",
        split_summary="推拉腿三分化",
        muscles=["胸", "背", "腿"],
        sort_order=1,
    ),
    _card(
        "push",
        "增肌专项",
        title="推日力量成品",
        split_summary="推日",
        muscles=["胸", "肩", "臂"],
        days_per_week=1,
        block_count=1,
        sort_order=2,
    ),
    _card(
        "ppl5",
        "热门计划",
        title="经典五分化",
        split_summary="五分化",
        muscles=["胸", "背", "肩", "腿", "臂"],
        days_per_week=5,
        block_count=5,
        sort_order=3,
    ),
]


def test_resolve_plan_scene_only_accepts_library_tags():
    facets = {"scene_tags": {"女性专项": 2, "热门计划": 5}}
    assert resolve_plan_scene(raw="随便", facets=facets, plan_scene="女性专项") == "女性专项"
    assert resolve_plan_scene(raw="随便", facets=facets, plan_scene="男生专属") is None
    assert resolve_plan_scene(raw="我想要女性专项", facets=facets, plan_scene=None) == "女性专项"
    # 口语同义词不算：必须模型填闭集或原文出现库内标签名
    assert resolve_plan_scene(raw="给我女生计划", facets=facets, plan_scene=None) is None


def test_retrieve_plans_by_muscle_without_keyword_q():
    with patch("app.brain.plan_recommend.list_published_plans", return_value=SAMPLE):
        hits = retrieve_plans(None, muscles=["胸"], limit=2)  # type: ignore[arg-type]
    assert hits
    # 有胸标签的排前；不靠口语 q 词表
    assert hits[0]["id"] in {"hot", "chest"}
    assert "胸" in (hits[0].get("muscle_tags") or [])
    assert hits[0]["match_score"] >= 2


def test_related_plan_card_blocks_skips_when_no_muscle_overlap():
    only_back = [_card("back", "热门计划", muscles=["背"], sort_order=1)]
    with patch("app.brain.plan_recommend.list_published_plans", return_value=only_back):
        assert related_plan_card_blocks(None, muscles=["胸"], limit=2) == []  # type: ignore[arg-type]


def test_related_plan_card_blocks_attaches_on_overlap():
    # 附卡只推单日专项：多日三分化不应挂上
    single_day = SAMPLE + [
        _card(
            "chest-day",
            "增肌专项",
            title="单日胸部强化",
            muscles=["胸"],
            days_per_week=1,
            block_count=1,
            sort_order=0,
        )
    ]
    with patch("app.brain.plan_recommend.list_published_plans", return_value=single_day):
        blocks = related_plan_card_blocks(None, muscles=["胸"], limit=2)  # type: ignore[arg-type]
    assert len(blocks) == 1
    assert blocks[0]["card_type"] == "plan_recommend"
    assert blocks[0]["meta"]["attached"] is True
    assert blocks[0]["items"]
    assert blocks[0]["items"][0]["meta"]["plan_id"] == "chest-day"


def test_recommend_empty_and_miss_fallback_to_today_without_chips():
    from app.brain.plan_recommend import recommend_plans_reply

    intent = SimpleNamespace(raw="适合我的计划", muscles=[], params={"plan_kind": "recommend_plan"})
    with patch("app.tenancy.get_current_profile", return_value=None):
        with patch("app.brain.plan_recommend.list_published_plans", return_value=[]):
            empty = recommend_plans_reply(None, intent)  # type: ignore[arg-type]
    assert empty["grounding"]["fallback_to_today"] is True
    assert empty["blocks"] == []
    assert empty["suggestions"] == []

    with patch("app.tenancy.get_current_profile", return_value=None):
        with patch("app.brain.plan_recommend.list_published_plans", return_value=SAMPLE):
            with patch("app.brain.plan_recommend.retrieve_plans", return_value=[]):
                miss = recommend_plans_reply(None, intent)  # type: ignore[arg-type]
    assert miss["grounding"]["fallback_to_today"] is True
    assert miss["suggestions"] == []


def test_fat_loss_intent_detects_goal_and_raw():
    assert is_fat_loss_recommend_intent(goal="减脂", raw="") is True
    assert is_fat_loss_recommend_intent(goal=None, raw="我想减脂") is True
    assert is_fat_loss_recommend_intent(goal=None, raw="帮我安排燃脂HIIT计划") is True
    assert is_fat_loss_recommend_intent(goal=None, raw="有氧计划推荐一下") is True
    assert is_fat_loss_recommend_intent(goal="增肌", raw="推荐个增肌计划") is False


def test_retrieve_plans_fat_loss_gate_skips_hypertrophy_fallback():
    with patch("app.brain.plan_recommend.list_published_plans", return_value=HYPERTROPHY_ONLY):
        hits = retrieve_plans(None, goal_filter="减脂", limit=3)  # type: ignore[arg-type]
    assert hits == []


def test_retrieve_plans_fat_loss_gate_keeps_real_cut_templates():
    cut_lib = HYPERTROPHY_ONLY + [
        _card(
            "cut",
            "减脂塑形",
            title="居家燃脂循环",
            subtitle="力量保肌 + HIIT",
            split_summary="减脂循环",
            muscles=["全身"],
            sort_order=0,
        )
    ]
    with patch("app.brain.plan_recommend.list_published_plans", return_value=cut_lib):
        hits = retrieve_plans(None, goal_filter="减脂", limit=3)  # type: ignore[arg-type]
    assert [c["id"] for c in hits] == ["cut"]
    assert hits[0]["match_score"] > 0


def test_recommend_fat_loss_miss_returns_advice_chips_not_hypertrophy_cards():
    from app.brain.plan_recommend import recommend_plans_reply

    intent = SimpleNamespace(
        raw="我想减脂",
        muscles=[],
        params={"plan_kind": "recommend_plan", "goal": "减脂"},
    )
    with patch("app.brain.plan_recommend.list_published_plans", return_value=HYPERTROPHY_ONLY):
        with patch("app.tenancy.get_current_profile", return_value=None):
            out = recommend_plans_reply(None, intent)  # type: ignore[arg-type]

    assert out["grounding"]["branch"] == "recommend_goal_miss"
    assert out["grounding"].get("fallback_to_today") is not True
    assert not any(
        isinstance(b, dict) and b.get("card_type") == "plan_recommend" for b in out["blocks"]
    )
    text = out["blocks"][0]["text"]
    assert "力量保肌" in text
    assert "**" in text
    # Phase A：禁止内部黑话硬拼；主路径由 graph LLM 组织人话，此处只验检索层契约
    assert "硬塞给你" not in text
    assert "模板库暂无" not in text
    labels = [s["label"] for s in out["suggestions"]]
    assert labels == [c["label"] for c in FAT_LOSS_MISS_CHIPS]
