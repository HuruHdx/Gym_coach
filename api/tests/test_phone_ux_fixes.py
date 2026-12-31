"""真机联调暴露的 4 类体验/架构修复：伤病闸门、换动作清重、经典检索、脏名过滤。"""

from __future__ import annotations

from sqlmodel import Session, select

from app.brain.memory import Intent
from app.brain.tools import build_tool_context, tool_draft_patch
from app.brain.validate import (
    injuries_relevant_to_session,
    injury_confirm,
    intensity_advice,
    is_intensity_raise,
    named_banned_exercises,
)
from app.db import engine
from app.exercises_catalog import retrieve_candidates
from app.models import Profile


def _db() -> Session:
    return Session(engine)


def test_gear_only_phrase_not_named_banned_for_shoulder_on_leg_day():
    """肩伤 + 练腿草稿语境下说「我要做杠铃的」：不截胡，也不蹦跨部位推举台词。"""
    injuries = ["肩"]
    assert named_banned_exercises("我要做杠铃的", [], injuries) == []
    assert named_banned_exercises("换成哑铃的", ["哑铃的"], injuries) == []
    # 真高危库内动作仍问
    assert "颈后推举" in named_banned_exercises("我想做颈后推举", [], injuries)
    confirm = injury_confirm(injuries, ["颈后推举"], "我想做颈后推举", [], "腿+核心", ["腿", "核心"])
    assert "不过头的推举" not in confirm["text"]
    assert "臀桥" not in confirm["text"]
    assert "贴合本场" in confirm["text"]
    safer_prompt = confirm["suggestions"][0]["prompt"]
    assert "不过头" not in safer_prompt
    assert "腿+核心" in safer_prompt
    assert "颈后" not in safer_prompt
    assert named_banned_exercises(safer_prompt, [], injuries) == []


def test_intensity_raise_ignores_unrelated_shoulder_on_leg_day():
    """肩伤练腿说「腿举太轻加点重量」：不被肩伤 intensity_advice 误拦。"""
    assert is_intensity_raise("腿举太轻了加点重量")
    assert injuries_relevant_to_session(["肩"], ["腿", "核心"]) == []
    assert injuries_relevant_to_session(["肩"], ["肩", "胸"]) == ["肩"]
    assert injuries_relevant_to_session(
        ["肩"],
        [],
        [{"title": "腿举", "meta": {"muscle": "腿"}}],
    ) == []
    # 相关时仍给建议文案
    advice = intensity_advice(["肩"])
    assert "肩" in advice["text"]
    assert "不建议" in advice["text"]


def test_draft_patch_replace_clears_weight_unless_explicit():
    session = _db()
    profile = session.exec(select(Profile).limit(1)).one()
    items = [
        {
            "id": "c1",
            "title": "滑车哈克深蹲",
            "selected": True,
            "meta": {"sets": 4, "reps": "8-12", "weight": 60, "muscle": "腿"},
        },
        {
            "id": "c2",
            "title": "器械坐姿腿弯举",
            "selected": True,
            "meta": {"sets": 3, "reps": "10-12", "weight": 40, "muscle": "腿"},
        },
    ]
    ctx = build_tool_context(
        session,
        Intent(
            expert="training",
            muscles=["腿"],
            raw="换成哑铃高脚杯深蹲",
            params={"draft_relation": "revise"},
        ),
        profile,
        draft_title="腿训",
        draft_items=items,
    )

    cleared = tool_draft_patch(
        ctx,
        {
            "text": "换成哑铃高脚杯深蹲",
            "ops": [{"action": "replace", "target_index": 1, "new_title": "哑铃高脚杯深蹲"}],
        },
    )
    assert cleared["ok"] is True
    first = cleared["plan"]["card"]["items"][0]
    assert first["title"] == "哑铃高脚杯深蹲"
    assert "weight" not in (first.get("meta") or {})

    kept = tool_draft_patch(
        ctx,
        {
            "text": "换成哑铃高脚杯深蹲，还是 60kg",
            "ops": [
                {
                    "action": "replace",
                    "target_index": 1,
                    "new_title": "哑铃高脚杯深蹲",
                    "weight": 60,
                }
            ],
        },
    )
    session.close()
    assert kept["ok"] is True
    assert kept["plan"]["card"]["items"][0]["meta"]["weight"] == 60.0


def test_retrieve_candidates_filters_dirty_and_prefers_classics():
    dirty_markers = ("(动作检查)", "v. 2", "v.2", "变式二", "变式三", "结束姿势", "中间姿势")
    for muscles in (["腿"], ["核心"]):
        cands = retrieve_candidates(muscles=muscles, modalities=["抗阻"], limit=24)
        assert cands
        joined = " | ".join(c["name"] for c in cands)
        for marker in dirty_markers:
            assert marker not in joined, f"{muscles} pool leaked dirty marker {marker!r}: {joined}"

    # 分层以 DB/目录 coach_core 字段为 SSOT（单测隔离本地 DB 时读 JSON 同源字段）
    leg = retrieve_candidates(muscles=["腿"], modalities=["抗阻"], limit=40)
    leg_names = [c["name"] for c in leg]
    front = leg[:12]
    assert sum(1 for c in front if c.get("coach_core")) >= 6, [c["name"] for c in front]
    # 括号变体不应挤满前排（干净度降权，非动作名白名单）
    assert sum(1 for c in front if "(" in c["name"] or "（" in c["name"]) <= 3
    present = [
        n
        for n in ("杠铃深蹲", "哑铃高脚杯深蹲", "水平腿举", "坐姿腿举", "杠铃罗马尼亚硬拉")
        if n in leg_names
    ]
    assert len(present) >= 2, leg_names

    core = retrieve_candidates(muscles=["核心"], modalities=["抗阻"], limit=40)
    core_names = [c["name"] for c in core]
    assert "反向卷腹变式二" not in core_names
    assert "反向卷腹变式三" not in core_names
    assert "死虫式" in core_names or "反向卷腹" in core_names, core_names

    # 用户显式点名脏名时可放行
    focused = retrieve_candidates(
        muscles=["核心"],
        modalities=["抗阻"],
        focus=["反向卷腹变式二"],
        limit=8,
    )
    assert any("变式二" in c["name"] for c in focused)


def test_migrate_classic_coach_core_labels_hits_every_name_zh():
    """迁移名单必须 100% 命中本地有效 name_zh（禁止盲写）。"""
    from sqlmodel import col, select

    from app.db import (
        _align_cross_machine_exercise_names,
        _migrate_classic_coach_core_labels,
        _migrate_leverage_machine_names,
        engine,
    )
    from app.models import Exercise

    # 不应因缺名抛错；跑完再核对 promote/demote 目标态
    _align_cross_machine_exercise_names()
    _migrate_leverage_machine_names()
    _migrate_classic_coach_core_labels()

    demote = {
        "反向卷腹变式二",
        "反向卷腹变式三",
        "器械椅式深蹲",
        "杠铃挂链深蹲",
        "史密斯机弗兰肯斯坦深蹲",
        "弗兰肯斯坦深蹲",
        "滑车哈克深蹲",
    }
    promote = {
        "哈克深蹲",
        "水平腿举",
        "坐姿腿举",
        "杠铃深蹲",
        "史密斯机深蹲",
        "哑铃高脚杯深蹲",
        "杠铃罗马尼亚硬拉",
        "器械坐姿腿弯举",
        "器械腿屈伸",
        "反向卷腹",
        "死虫式",
        "平板杠铃卧推",
        "上斜哑铃卧推",
        "哑铃卧推",
        "上斜杠铃卧推",
        "俯身杠铃划船",
        "坐姿绳索划船",
        "引体向上",
        "绳索下拉",
        "坐姿哑铃推举",
        "哑铃侧平举",
        "绳索下压",
    }
    names = list(demote | promote)
    with Session(engine) as session:
        rows = [
            r
            for r in session.exec(select(Exercise).where(col(Exercise.name_zh).in_(names))).all()
            if bool(r.is_valid_exercise)
        ]
        by = {str(r.name_zh): r for r in rows}
        missing = sorted(set(names) - set(by))
        assert missing == [], f"migration name_zh miss: {missing}"
        for n in demote:
            assert bool(by[n].coach_core) is False, n
        for n in promote:
            assert bool(by[n].coach_core) is True, n
        smith = by["史密斯机深蹲"]
        assert smith.muscle == "腿"
        assert "腿" in (smith.roles or [])
        assert "臀" in (smith.roles or [])
