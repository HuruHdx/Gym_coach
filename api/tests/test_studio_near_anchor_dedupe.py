"""同锚点重复动作自动合并（±10s 名包含 / 同 SKU）。"""

from __future__ import annotations

from app.services.studio_service import (
    _names_mutually_contain,
    dedupe_near_anchor_exercises,
)


def test_names_mutually_contain():
    assert _names_mutually_contain("史密斯上斜", "史密斯上斜推胸")
    assert _names_mutually_contain("史密斯上斜推胸", "史密斯上斜")
    assert not _names_mutually_contain("卧推", "深蹲")
    assert not _names_mutually_contain("a", "ab")  # 短名 < 2


def test_dedupe_near_anchor_by_name_and_sku():
    rows = [
        {
            "id": "a",
            "spoken_name": "史密斯上斜",
            "exercise_name": "史密斯上斜",
            "spoken_at": 60.0,
            "snippet": {"start": 60, "end": 65, "spoken_at": 60},
            "suspect": True,
            "cues": [],
        },
        {
            "id": "b",
            "spoken_name": "史密斯上斜推胸",
            "exercise_name": "史密斯上斜推胸",
            "spoken_at": 66.0,
            "snippet": {"start": 66, "end": 78, "spoken_at": 66},
            "exercise_id": "smith-incline",
            "target_sets": 4,
            "target_reps": "8-10",
            "cues": [{"text": "肩胛回缩", "source_at": 67}],
            "evidence": {"text": "正式组史密斯上斜推胸", "start": 66, "end": 70},
        },
        {
            "id": "c",
            "spoken_name": "飞鸟",
            "exercise_name": "哑铃飞鸟",
            "spoken_at": 120.0,
            "snippet": {"start": 120, "end": 126, "spoken_at": 120},
            "exercise_id": "fly",
        },
        {
            "id": "d",
            "spoken_name": "飞鸟",
            "exercise_name": "哑铃飞鸟",
            "spoken_at": 125.0,
            "snippet": {"start": 125, "end": 130, "spoken_at": 125},
            "exercise_id": "fly",
            "mistakes": [{"text": "别塌腰", "source_at": 126}],
        },
    ]
    merged = dedupe_near_anchor_exercises(rows)
    assert len(merged) == 2
    smith = next(ex for ex in merged if "史密斯" in str(ex.get("exercise_name") or ""))
    assert smith["exercise_id"] == "smith-incline"
    assert smith["exercise_name"] == "史密斯上斜推胸"
    assert smith["cues"][0]["text"] == "肩胛回缩"
    assert smith["evidence"]["text"] == "正式组史密斯上斜推胸"
    assert float(smith["snippet"]["start"]) == 60.0
    assert float(smith["snippet"]["end"]) == 78.0

    fly = next(ex for ex in merged if ex.get("exercise_id") == "fly")
    assert fly["mistakes"][0]["text"] == "别塌腰"


def test_dedupe_skips_far_or_different():
    rows = [
        {
            "id": "a",
            "spoken_name": "史密斯上斜",
            "exercise_name": "史密斯上斜",
            "spoken_at": 10.0,
            "snippet": {"start": 10, "end": 15, "spoken_at": 10},
        },
        {
            "id": "b",
            "spoken_name": "史密斯上斜推胸",
            "exercise_name": "史密斯上斜推胸",
            "spoken_at": 30.0,  # >10s
            "snippet": {"start": 30, "end": 36, "spoken_at": 30},
        },
        {
            "id": "c",
            "spoken_name": "深蹲",
            "exercise_name": "深蹲",
            "spoken_at": 12.0,
            "snippet": {"start": 12, "end": 18, "spoken_at": 12},
            "exercise_id": "squat",
        },
    ]
    merged = dedupe_near_anchor_exercises(rows)
    assert len(merged) == 3
    assert {ex["id"] for ex in merged} == {"a", "b", "c"}


def test_dedupe_order_agnostic_swapped_name():
    """词序颠倒的同动作（如 上斜器械卧推 vs 器械上斜卧推）在 16s 内自动合并。"""
    rows = [
        {
            "id": "a",
            "spoken_name": "上斜器械卧推",
            "exercise_name": "上斜器械卧推",
            "spoken_at": 761.33,
            "snippet": {"start": 815.66, "end": 823.66, "spoken_at": 761.33},
        },
        {
            "id": "b",
            "spoken_name": "器械上斜卧推",
            "exercise_name": "器械上斜卧推",
            "spoken_at": 775.43,
            "snippet": {"start": 806.0, "end": 811.0, "spoken_at": 775.43},
        },
    ]
    merged = dedupe_near_anchor_exercises(rows)
    assert len(merged) == 1


def test_dedupe_skips_missing_anchor():
    """无 spoken_at / snippet.start 时不得因兜底 0s 或同 SKU 误合并。"""
    rows = [
        {
            "id": "a",
            "spoken_name": "飞鸟",
            "exercise_name": "哑铃飞鸟",
            "exercise_id": "fly",
            # 无时间戳
        },
        {
            "id": "b",
            "spoken_name": "飞鸟",
            "exercise_name": "哑铃飞鸟",
            "exercise_id": "fly",
            "spoken_at": 10.0,
            "snippet": {"start": 10, "end": 15, "spoken_at": 10},
        },
        {
            "id": "c",
            "spoken_name": "飞鸟",
            "exercise_name": "哑铃飞鸟",
            "exercise_id": "fly",
            # 同样无时间戳
        },
    ]
    merged = dedupe_near_anchor_exercises(rows)
    assert len(merged) == 3
    assert {ex["id"] for ex in merged} == {"a", "b", "c"}
