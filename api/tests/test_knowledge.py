"""知识库分支：不调用模型。"""

from app.brain.knowledge import ground_question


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
    assert "没有「史密斯坐姿划船」这个叫法" not in g.direct_answer
    assert "你指的是哪一个" in g.direct_answer
    assert "史密斯坐姿划船" in g.direct_answer
    assert "背" in g.direct_answer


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
    """动作对比要表格或分点，知识泛问仍只要求按范围口语答。"""
    from app.brain.knowledge_reply import knowledge_extra

    compare = knowledge_extra(
        {"branch": "compare", "passage": "高位下拉 vs 引体向上"},
        injured=False,
    )
    assert "【问题范围】" in compare
    assert "高位下拉 vs 引体向上" in compare
    assert "| 维度 | A | B |" in compare
    assert "禁止写成连续纯文字段" in compare

    knowledge = knowledge_extra(
        {"branch": "knowledge", "passage": "蛋白质大概怎么吃"},
        injured=False,
    )
    assert "按上面的范围用口语回答" in knowledge
    assert "对比表格" not in knowledge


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
    assert "传统硬拉" not in extra
    assert "罗马尼亚硬拉" not in extra
    assert "臀桥" not in extra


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
