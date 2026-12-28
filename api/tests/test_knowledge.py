"""知识库分支：不调用模型。"""

import asyncio

from app.brain.knowledge import _contained_names, ensure_index, ground_question
from app.taxonomy import normalize_exercise_name


def test_exact_lever_row_is_upper_back():
    g = ground_question("杠杆坐姿划船练哪里")
    assert g.branch == "kb"
    assert g.reason == "exact_name"
    assert g.citations == ["1350"]
    assert g.hits[0]["target"] == "上背"
    assert "上背" in g.direct_answer
    assert "背阔肌" not in g.direct_answer


def test_squat_alias_uses_barbell_not_bodyweight():
    g = ground_question("深蹲练哪里")
    assert g.branch == "kb"
    assert g.reason == "canonical"
    assert "深蹲主要练股四头肌" in g.direct_answer
    assert "按杠铃" not in g.direct_answer
    assert g.citations == ["3593"]
    assert "1197" not in g.citations


def test_bench_alias():
    g = ground_question("卧推练哪里")
    assert g.citations == ["0025"]
    assert g.reason == "canonical"
    assert "胸大肌" in g.direct_answer


def test_deadlift_inside_injury_question_is_canonical():
    g = ground_question("我腰不好，硬拉能做吗")
    assert g.branch == "kb"
    assert g.reason == "canonical"
    assert g.citations == ["0032"]
    assert g.queried is True


def test_zuo_typo_hits_lever_seated_row():
    g = ground_question("杠杆座姿划船练哪里")
    assert g.branch == "kb"
    assert g.reason == "exact_name"
    assert g.citations == ["1350"]
    assert "上背" in g.direct_answer


def test_deadlift_alias_says_glutes():
    g = ground_question("硬拉练哪里")
    assert g.citations == ["0032"]
    assert "臀" in g.direct_answer
    assert "背阔肌" not in g.direct_answer
    # D-07：passage 给模型看协同/参与，不只主肌群
    assert "下背" in g.passage or "背" in g.passage
    assert "协同肌" in g.passage


def test_bench_passage_has_secondary():
    g = ground_question("卧推练哪里")
    assert "胸大肌" in g.passage
    assert "肱三头肌" in g.passage or "三角肌" in g.passage


def test_english_exact_name():
    g = ground_question("lever seated row 练哪里")
    assert g.branch == "kb"
    assert g.reason == "exact_name"
    assert g.citations == ["1350"]


def test_versioned_name_keeps_version():
    g = ground_question("杠杆坐姿划船 v. 2 练哪里")
    assert g.branch == "kb"
    assert g.citations == ["2265"]


def test_spaced_version_matches_catalog_version():
    g = ground_question("绳索直臂下拉v.2 练哪里")
    assert g.branch == "kb"
    assert g.citations == ["6036"]


def test_family_name_is_explained_without_a_menu():
    # 本地 DB 若已把「坐姿划船」绑成优先别名，会压过家族名解释；本测只验证 JSON 路径语义
    from app.brain import knowledge as knowledge_mod
    from app.taxonomy import normalize_exercise_name

    knowledge_mod.ensure_index()
    knowledge_mod._priority_alias.pop(normalize_exercise_name("坐姿划船"), None)

    g = ground_question("坐姿划船练哪里")
    assert g.branch == "knowledge"
    assert g.reason == "family"
    assert g.hit is False
    assert g.citations == []
    assert g.suggestions == []
    assert "坐姿划船" in g.passage
    assert "变体" in g.passage
    assert "名字例如" not in g.passage


def test_family_comparison_is_not_a_menu():
    g = ground_question("那高位下拉和划船有啥区别")
    assert g.branch == "compare"
    assert g.reason == "family"
    assert g.hit is False
    assert g.citations == []
    assert g.direct_answer == ""
    assert "高位下拉" in g.passage
    assert "划船" in g.passage
    assert "变体" in g.passage
    assert "名字例如" not in g.passage


def test_single_family_is_not_a_menu():
    g = ground_question("高位下拉练哪里")
    assert g.branch == "knowledge"
    assert g.suggestions == []


def test_what_is_this_does_not_list_variants():
    for question in ("滑车是什么 没有这个动作", "杠杆是什么，我用不了"):
        g = ground_question(question)
        assert g.branch == "knowledge"
        assert g.reason == "term"
        assert g.suggestions == []
        assert "变体" in g.passage
        assert "这个叫法" not in (g.direct_answer or "")


def test_smith_seated_row_corrects_to_smith_rows():
    g = ground_question("史密斯坐姿划船练哪里")
    labels = [item["label"] for item in g.suggestions if item["label"] != "都不是"]
    assert g.branch == "ask"
    assert labels
    assert all("划船" in name for name in labels)
    assert all("提踵" not in name for name in labels)
    assert "没有「史密斯坐姿划船」这个叫法" not in (g.direct_answer or "")
    assert "你指的是哪一个" not in (g.direct_answer or "")
    assert "对应到好几种" not in (g.direct_answer or "")
    assert "近似动作候选" in (g.passage or "")
    from app.brain.graph import _ask_to_llm_grounding

    handed = _ask_to_llm_grounding(g)
    assert handed.branch == "knowledge"
    assert handed.reason == "multi_variant"
    assert "你指的是哪一个" not in (handed.passage or "")
    assert "近似动作候选" in (handed.passage or "")
    assert len(handed.suggestions) <= 4


def test_hammer_row_has_no_similar_name():
    g = ground_question("悍马划船练哪里")
    assert g.branch == "search"
    assert g.reason == "below_miss"
    assert g.suggestions == []
    assert "杠杆" not in (g.direct_answer or "")


def test_frequency_misses_catalog():
    g = ground_question("新手一周练几次背合适")
    assert g.branch == "search"
    assert g.reason == "below_miss"
    assert g.queried is True


def test_anatomy_label_is_not_an_exercise_hit():
    g = ground_question("股四头肌练哪里")
    assert g.branch == "search"
    assert g.reason == "anatomy"
    assert g.citations == []
    assert all(h["id"] != "3533" for h in g.hits + g.near_miss)


def test_reject_options_searches_original_wording():
    history = [
        {"role": "user", "text": "悍马划船怎么练"},
        {"role": "assistant", "text": "库里没有叫「悍马划船」的条目。"},
    ]
    g = ground_question("都不是", history)
    assert g.branch == "search"
    assert "悍马划船" in (g.search_query or "")
    assert "杠杆坐姿划船" not in (g.search_query or "")


def test_hyperextension_spine():
    g = ground_question("山羊挺身练哪里")
    assert g.citations == ["0489"]
    assert "竖脊肌" in g.direct_answer


def test_compare_extra_requires_table_or_bullets():
    """动作对比给排版能力提示，不强制表格；知识泛问仍只要求按范围口语答。"""
    from app.brain.knowledge_reply import knowledge_extra

    compare = knowledge_extra(
        {"branch": "compare", "passage": "高位下拉 vs 引体向上"},
        injured=False,
    )
    assert "【问题范围】" in compare
    assert "高位下拉 vs 引体向上" in compare
    assert "Markdown" in compare
    assert "按复杂度自选" in compare or "自选" in compare
    assert "必须用" not in compare
    assert "禁止写成连续纯文字段" not in compare

    knowledge = knowledge_extra(
        {"branch": "knowledge", "passage": "蛋白质大概怎么吃"},
        injured=False,
    )
    assert "按上面的范围用口语回答" in knowledge
    assert "Markdown" not in knowledge


def test_knowledge_extra_injury_note_covers_search_without_overfit():
    """伤痛说明覆盖 search，且不写死单题动作名。"""
    from app.brain.knowledge_reply import knowledge_extra

    extra = knowledge_extra(
        {
            "branch": "search",
            "search": {"query": "腰不好怎么练", "results": []},
            "kb": {"reason": "below_miss"},
        },
        injured=True,
    )
    assert "共同风险" in extra or "负荷压力" in extra
    assert "替代" in extra
    assert "同平面" in extra or "痛弧" in extra
    assert "一痛就停" in extra
    assert "传统硬拉" not in extra
    assert "罗马尼亚硬拉" not in extra
    assert "臀桥" not in extra


def test_low_joint_stress_reference_block_is_objective_data_only():
    """伤病注入：库内低关节压力参考动作为纯客观数据行，不夹带指令词。"""
    from app.brain.knowledge_reply import _low_joint_stress_reference_block

    block = _low_joint_stress_reference_block(["肩"], muscles=["肩"])
    if not block:
        # 测试环境若动作库未加载则跳过内容断言，但函数须可调用
        return
    assert block.startswith("【库内低关节压力参考动作】")
    assert "、" in block
    for banned in ("严禁", "禁止", "请", "必须", "不要", "勿"):
        assert banned not in block


def test_low_joint_stress_prefers_resistance_over_stretch_or_battle_rope(monkeypatch):
    """肩伤低压参考：优先抗阻（coach_core 更前），不把拉伸/战绳排在抗阻面拉之前。"""
    from app.brain import knowledge_reply as kr

    monkeypatch.setattr(
        "app.exercise_mapping.injury_joints_for",
        lambda _sites: {"shoulder"},
    )

    # 抗阻低压 ≥2：只取抗阻，拉伸/战绳不得挤进列表；coach_core 面拉排最前
    monkeypatch.setattr(
        "app.exercises_catalog.retrieve_candidates",
        lambda **_kwargs: [
            {
                "name": "屈臂肩部拉伸",
                "modality": "灵活性",
                "coach_core": False,
                "joint_stress": {"shoulder": "low"},
            },
            {
                "name": "战绳",
                "modality": "有氧",
                "coach_core": False,
                "joint_stress": {"shoulder": "low"},
            },
            {
                "name": "弹力带面拉",
                "modality": "抗阻",
                "coach_core": True,
                "joint_stress": {"shoulder": "low"},
            },
            {
                "name": "绳索坐姿面拉",
                "modality": "抗阻",
                "coach_core": False,
                "joint_stress": {"shoulder": "low"},
            },
            {
                "name": "高危推举",
                "modality": "抗阻",
                "coach_core": True,
                "joint_stress": {"shoulder": "high"},
            },
        ],
    )
    block = kr._low_joint_stress_reference_block(["肩"], muscles=["肩"])
    assert block.startswith("【库内低关节压力参考动作】")
    names = block.replace("【库内低关节压力参考动作】", "").split("、")
    assert names[0] == "弹力带面拉"
    assert "绳索坐姿面拉" in names
    assert "屈臂肩部拉伸" not in names
    assert "战绳" not in names
    assert "高危推举" not in names

    # 抗阻低压仅 1 个：再拿非抗阻补齐到 ≥2
    monkeypatch.setattr(
        "app.exercises_catalog.retrieve_candidates",
        lambda **_kwargs: [
            {
                "name": "屈臂肩部拉伸",
                "modality": "灵活性",
                "coach_core": False,
                "joint_stress": {"shoulder": "low"},
            },
            {
                "name": "弹力带面拉",
                "modality": "抗阻",
                "coach_core": True,
                "joint_stress": {"shoulder": "low"},
            },
            {
                "name": "猫牛式",
                "modality": "灵活性",
                "coach_core": False,
                "joint_stress": {"shoulder": "low"},
            },
        ],
    )
    padded = kr._low_joint_stress_reference_block(["肩"], muscles=["肩"])
    padded_names = padded.replace("【库内低关节压力参考动作】", "").split("、")
    assert padded_names[0] == "弹力带面拉"
    assert len(padded_names) >= 2
    assert "屈臂肩部拉伸" in padded_names or "猫牛式" in padded_names


def test_low_joint_stress_live_catalog_shoulder_skips_stretch_front():
    """实库冒烟：肩伤低压参考有足够抗阻时，拉伸/战绳不进前排。"""
    from app.brain.knowledge_reply import _low_joint_stress_reference_block

    block = _low_joint_stress_reference_block(["肩"], muscles=["肩"])
    if not block:
        return
    names = block.replace("【库内低关节压力参考动作】", "").split("、")
    assert "屈臂肩部拉伸" not in names
    assert "战绳" not in names
    assert any("面拉" in n or "飞鸟" in n for n in names)


def test_with_exercise_card_merges_session_injuries_and_blocks_medical(monkeypatch):
    """参考卡过滤合并本场口述伤痛；medical_* 不出高风险卡。"""
    from types import SimpleNamespace

    from app.brain.knowledge_reply import _with_exercise_card
    from app.brain.memory import Intent

    seen: dict = {}

    def fake_filter(grounding, intent, injuries):
        seen["injuries"] = list(injuries)
        return grounding

    monkeypatch.setattr("app.brain.knowledge_reply._filter_injury_risk_hits", fake_filter)
    monkeypatch.setattr(
        "app.brain.knowledge_reply.get_current_profile",
        lambda _s: SimpleNamespace(injuries=["肩"]),
    )
    monkeypatch.setattr("app.brain.knowledge_reply.build_exercise_ref_card", lambda *a, **k: None)

    intent = Intent(
        expert="chat",
        muscles=["腿"],
        raw="腰有点酸，深蹲练哪里",
        params={"safety_risk": "injury_caution"},
    )
    out = _with_exercise_card(
        {"blocks": []},
        session=None,
        grounding={"kb": {"hits": [], "near_miss": []}},
        intent=intent,
        session_injuries=["腰"],
    )
    assert out["blocks"] == []
    assert "肩" in seen["injuries"]
    assert "腰" in seen["injuries"]

    seen.clear()
    medical = Intent(
        expert="chat",
        muscles=[],
        raw="怀孕了还能深蹲吗",
        params={"safety_risk": "medical_caution"},
    )
    blocked = _with_exercise_card(
        {"blocks": [{"card_type": "keep"}]},
        session=None,
        grounding={"kb": {"hits": [{"name": "深蹲"}]}},
        intent=medical,
        session_injuries=["腰"],
    )
    assert blocked == {"blocks": [{"card_type": "keep"}]}
    assert "injuries" not in seen


def test_injury_care_suggestions_from_sites():
    from app.brain.knowledge_reply import injury_care_suggestions

    chips = injury_care_suggestions(["腰", "膝盖"])
    assert len(chips) == 2
    assert all(c.get("label") and c.get("prompt") for c in chips)
    assert "腰" in chips[0]["label"]
    assert injury_care_suggestions([]) == []


def test_sm01_medical_red_flag_corrupted_retries_then_fallback(monkeypatch):
    """SM-01：medical_red_flag 首轮吐纯数字乱码 → 自动重试；两次均乱码走急救兜底。"""
    import asyncio
    from types import SimpleNamespace

    from app.brain import knowledge_reply as kr
    from app.brain.harness import safe_coach_fallback

    calls = {"n": 0}

    class _CorruptLLM:
        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            calls["n"] += 1
            return {"text": "20250802"}

    monkeypatch.setattr(kr, "_chat_llm", lambda: _CorruptLLM())
    monkeypatch.setattr(kr, "get_current_profile", lambda _s: None)
    monkeypatch.setattr(
        "app.brain.memory.build_profile_summary",
        lambda *a, **k: "（无档案）",
    )
    monkeypatch.setattr(
        "app.brain.memory_context.build_worker_context",
        lambda *a, **k: "prompt",
    )
    monkeypatch.setattr("app.brain.graph._session", lambda: SimpleNamespace())

    async def _run() -> None:
        out = await kr.knowledge_reply_node(
            {
                "user_text": "跑步机跑到一半眼前发黑胸口发紧，还能继续吗",
                "history": [],
                "grounding": {"branch": "llm", "kb": {"reason": "medical_red_flag"}},
                "intent": {
                    "expert": "chat",
                    "muscles": [],
                    "raw": "眼前发黑胸口发紧",
                    "params": {"safety_risk": "medical_red_flag", "topic": "qa"},
                    "formatted": "",
                },
            }
        )
        text = out["blocks"][0]["text"]
        expect = safe_coach_fallback(safety_risk="medical_red_flag")
        assert text == expect
        assert "停止训练" in text or "停" in text
        assert "120" in text
        assert "就医" in text
        assert "20250802" not in text
        assert calls["n"] == 2

    asyncio.run(_run())


def test_sm04_medical_caution_corrupted_or_error_no_exc_leak(monkeypatch):
    """SM-04：medical_caution 两次乱码/抛错走医生评估兜底，且绝不泄漏 {exc}。"""
    import asyncio
    from types import SimpleNamespace

    from app.brain import knowledge_reply as kr
    from app.brain.harness import safe_coach_fallback

    calls = {"n": 0}

    class _BoomLLM:
        async def complete_json(self, system, user, *, temperature=0.7, max_tokens=None):
            calls["n"] += 1
            if calls["n"] == 1:
                return {"text": "4"}
            raise RuntimeError("secret_upstream_boom_xyz")

    monkeypatch.setattr(kr, "_chat_llm", lambda: _BoomLLM())
    monkeypatch.setattr(kr, "get_current_profile", lambda _s: None)
    monkeypatch.setattr(
        "app.brain.memory.build_profile_summary",
        lambda *a, **k: "（无档案）",
    )
    monkeypatch.setattr(
        "app.brain.memory_context.build_worker_context",
        lambda *a, **k: "prompt",
    )
    monkeypatch.setattr(kr, "collect_training_stats", lambda *a, **k: ("", {}))
    monkeypatch.setattr(kr, "format_progress_brief", lambda *a, **k: "")
    monkeypatch.setattr("app.brain.graph._session", lambda: SimpleNamespace())

    async def _run() -> None:
        out = await kr.knowledge_reply_node(
            {
                "user_text": "产后两个月剖腹产刀口刚愈合，还能练核心吗",
                "history": [],
                "grounding": {"branch": "knowledge", "passage": ""},
                "intent": {
                    "expert": "chat",
                    "muscles": ["核心"],
                    "raw": "产后练核心",
                    "params": {
                        "safety_risk": "medical_caution",
                        "topic": "qa",
                        "qa_kind": "decide",
                    },
                    "formatted": "",
                },
            }
        )
        text = out["blocks"][0]["text"]
        expect = safe_coach_fallback(safety_risk="medical_caution")
        assert text == expect
        assert "医生" in text
        assert "secret_upstream_boom_xyz" not in text
        assert "这句我暂时答不上来" not in text
        assert calls["n"] == 2

    asyncio.run(_run())


def test_short_key_dianwei_does_not_false_hit_bench_apex_question():
    """「卧推顶点位置发力怪」不得因子串「点位」误撞冷门「点位训练」。"""
    ensure_index()
    qnorm = normalize_exercise_name("卧推顶点位置发力怪")
    assert "点位" not in _contained_names(qnorm)
    g = ground_question("卧推顶点位置发力怪")
    names = [str(h.get("name") or "") for h in (g.hits or [])]
    assert all("点位" not in n for n in names)
    assert g.reason == "canonical"
    assert g.citations == ["0025"]


def test_ground_knowledge_prefers_focus_exercises_over_vision_suffix():
    """附图摘要含「推起顶点位置」时，优先 focus_exercises 查库。"""
    from app.brain.graph import ground_knowledge_node

    async def _run() -> None:
        out = await ground_knowledge_node(
            {
                "user_text": (
                    "看看我这个动作\n\n【附图客观识别结果（类别：posture）】\n"
                    "画面摘要：推起顶点位置偏高，肩部略耸"
                ),
                "history": [],
                "intent": {
                    "expert": "chat",
                    "muscles": ["胸"],
                    "raw": "看看我这个动作",
                    "params": {"topic": "qa", "focus_exercises": ["卧推"]},
                },
            }
        )
        kb = (out.get("grounding") or {}).get("kb") or {}
        names = [str(h.get("name") or "") for h in (kb.get("hits") or [])]
        assert names
        assert all("点位" not in n for n in names)
        assert any("卧推" in n for n in names)

    asyncio.run(_run())


def test_with_exercise_card_cross_muscle_dedupe_and_attach_flag(monkeypatch):
    """跨部位拦截 + 近期同卡去重 + attach_card=false。"""
    from datetime import date

    from app.brain.knowledge_reply import _with_exercise_card
    from app.brain.memory import Intent
    from app.models import ChatTurn, Experience, Goal, Profile
    from app.tenancy import set_current_user_id
    from sqlalchemy.pool import StaticPool
    from sqlmodel import Session, SQLModel, create_engine

    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(eng)

    def fake_build(session, grounding, intent, **kwargs):
        hits = (grounding.get("kb") or {}).get("hits") or []
        if not hits:
            return None
        items = []
        for h in hits:
            items.append(
                {
                    "id": f"ex-{h.get('id')}",
                    "title": h.get("name"),
                    "subtitle": "查看示范与要领",
                    "selected": True,
                    "meta": {"exercise_id": str(h.get("id") or ""), "muscle": h.get("target")},
                }
            )
        return {
            "kind": "card",
            "card_type": "exercise_ref",
            "title": items[0]["title"],
            "status": "draft",
            "items": items,
            "actions": [],
            "meta": {"source": "knowledge"},
        }

    monkeypatch.setattr("app.brain.knowledge_reply.build_exercise_ref_card", fake_build)
    monkeypatch.setattr(
        "app.brain.knowledge_reply._filter_injury_risk_hits",
        lambda g, i, injuries: g,
    )
    monkeypatch.setattr(
        "app.brain.knowledge_reply._hit_muscle_labels",
        lambda hit: {str(hit.get("target") or "").strip()} - {""},
    )

    chest_intent = Intent(
        expert="chat",
        muscles=["胸"],
        raw="卧推怎么做",
        params={"topic": "qa"},
    )
    skipped = _with_exercise_card(
        {"blocks": []},
        session=None,
        grounding={"kb": {"hits": [{"id": "0025", "name": "平板杠铃卧推", "target": "胸"}], "near_miss": []}},
        intent=chest_intent,
        attach_card=False,
    )
    assert skipped["blocks"] == []

    filtered = _with_exercise_card(
        {"blocks": []},
        session=None,
        grounding={
            "kb": {
                "hits": [
                    {"id": "leg1", "name": "杠铃深蹲", "target": "腿"},
                    {"id": "0025", "name": "平板杠铃卧推", "target": "胸"},
                ],
                "near_miss": [],
            }
        },
        intent=chest_intent,
    )
    titles = [it.get("title") for it in (filtered["blocks"][-1].get("items") or [])]
    assert "平板杠铃卧推" in titles
    assert "杠铃深蹲" not in titles

    with Session(eng) as s:
        set_current_user_id(1)
        try:
            s.add(
                Profile(
                    user_id=1,
                    goal=Goal.BULK,
                    experience=Experience.NOVICE,
                    weight_kg=70.0,
                )
            )
            s.add(
                ChatTurn(
                    user_id=1,
                    conversation_id="conv-dedupe",
                    session_day=date.today(),
                    role="assistant",
                    text="先看示范",
                    card={
                        "card_type": "exercise_ref",
                        "items": [{"meta": {"exercise_id": "0025"}}],
                    },
                )
            )
            s.commit()
            again = _with_exercise_card(
                {"blocks": []},
                session=s,
                grounding={
                    "kb": {
                        "hits": [{"id": "0025", "name": "平板杠铃卧推", "target": "胸"}],
                        "near_miss": [],
                    }
                },
                intent=chest_intent,
                conversation_id="conv-dedupe",
            )
            assert again["blocks"] == []
        finally:
            set_current_user_id(None)
