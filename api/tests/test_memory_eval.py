"""记忆评测集。

跑法（在 api 目录）：

    uv run pytest tests/test_memory_eval.py -q

这些用例不调用真实大模型，锁的是提示词里有没有带对记忆、以及档案写入规则。
页面上怎么对照，见每个测试的说明。
"""

from datetime import date, timedelta

from sqlmodel import Session, SQLModel, create_engine, select

from app.brain.memory_context import (
    _as_dict,
    _suggestions,
    build_intent_context,
    build_worker_context,
    load_conversation_messages,
    save_exchange,
    start_new_conversation,
)
from app.brain.memory_write import apply_user_memory
from app.models import ChatTurn, Goal, PendingMemory, Profile, ProfileHistory


def _db() -> Session:
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    session = Session(engine)
    session.add(Profile(goal=Goal.BULK, weight_kg=72, injuries=[]))
    session.commit()
    return session


def test_today_prompt_skips_yesterday_chat():
    """平常排课不带昨天的聊天。页面：昨天聊过划船机，今天只说「练胸」，调试里的用户消息不应出现昨天那句。"""
    session = _db()
    session.add(
        ChatTurn(
            session_day=date.today(),
            role="user",
            text="今天早些时候说过练肩",
        )
    )
    session.add(
        ChatTurn(
            session_day=date.today() - timedelta(days=1),
            role="user",
            text="昨天专门说过健身房没有划船机",
        )
    )
    session.commit()
    prompt = build_worker_context(
        session,
        "今天练胸",
        history=[{"role": "user", "text": "这条请求历史不该盖过库"}],
        draft_title=None,
        draft_items=None,
        long_term_block="【长期记忆】\n档案：长期目标：增肌",
        intent_line="课型=抗阻；部位=胸",
    )
    session.close()
    assert "昨天专门说过" not in prompt
    assert "这条请求历史不该盖过库" not in prompt
    assert "今天早些时候说过练肩" in prompt
    assert "【长期记忆】" in prompt
    assert "【短期记忆】" in prompt
    assert "【当前输入】" in prompt
    assert "用户本句：今天练胸" in prompt
    assert "学员属性怎么用" not in prompt
    assert "当前屏幕上的草稿" not in prompt


def test_past_chat_is_retrieved_when_user_points_at_it():
    """用户点明昨天，才回捞近三天。页面：说「昨天你说过什么」，调试里应出现【更早会话】。"""
    session = _db()
    session.add(
        ChatTurn(
            session_day=date.today() - timedelta(days=1),
            role="assistant",
            text="这家店先别排划船机",
            card_title="有氧",
            card_items=["跑步", "划船机"],
        )
    )
    session.commit()
    prompt = build_worker_context(
        session,
        "昨天你说过哪张卡里有划船机",
        history=None,
        draft_title=None,
        draft_items=None,
        long_term_block="【长期记忆】\n档案：长期目标：增肌",
        intent_line="",
    )
    session.close()
    assert "【更早会话】" in prompt
    assert "这家店先别排划船机" in prompt
    assert "划船机" in prompt


def test_live_plan_sits_inside_short_term_memory():
    """当前计划嵌在短期记忆里，不再单独写一块草稿指令。"""
    session = _db()
    prompt = build_worker_context(
        session,
        "不行健身房没有划船机呢",
        history=[
            {"role": "user", "text": "今天做有氧"},
            {"role": "assistant", "text": "排好了", "card_title": "有氧", "card_items": ["跑步"]},
        ],
        draft_title="有氧",
        draft_items=[
            {"title": "跑步", "selected": True, "meta": {"reps": "20分钟"}},
            {"title": "划船机", "selected": True, "meta": {"reps": "15分钟"}},
        ],
        long_term_block="【长期记忆】\n档案：无",
        intent_line="排除动作=划船机",
    )
    session.close()
    assert "计划《有氧》" in prompt
    assert "[勾选] 划船机" in prompt
    assert "意图：排除动作=划船机" in prompt
    assert prompt.index("【长期记忆】") < prompt.index("【短期记忆】") < prompt.index("【当前输入】")


def test_intent_context_can_omit_profile():
    """意图改写不看档案；反问节点仍可以带长期记忆。"""
    session = _db()
    hidden = build_intent_context(
        session,
        "今天练腿",
        history=None,
        draft_title=None,
        draft_items=None,
        profile=session.exec(select(Profile)).first(),
        include_profile=False,
    )
    shown = build_intent_context(
        session,
        "今天练腿",
        history=None,
        draft_title=None,
        draft_items=None,
        profile=session.exec(select(Profile)).first(),
    )
    session.close()
    assert "【长期记忆】" not in hidden
    assert "长期目标" not in hidden
    assert "用户本句：今天练腿" in hidden
    assert "【长期记忆】" in shown
    assert "长期目标：增肌" in shown


def test_text_json_columns_stay_structured():
    """card/suggestions 若以 JSON 文本读出，不能按字符拆成一堆空按钮。"""
    raw = '[{"label": "练胸肩三头", "prompt": "今天换成练胸肩三头"}]'
    assert _suggestions(raw) == [{"label": "练胸肩三头", "prompt": "今天换成练胸肩三头"}]
    assert _suggestions("null") == []
    assert _suggestions([{"label": "全身", "prompt": "今天全身"}]) == [
        {"label": "全身", "prompt": "今天全身"}
    ]
    card = _as_dict(
        '{"kind":"card","card_type":"training_draft","title":"腿+核心","items":[{"title":"深蹲"}]}'
    )
    assert card is not None
    assert card["title"] == "腿+核心"
    assert _as_dict("null") is None
    assert _as_dict(None) is None


def test_exchange_is_appended_not_overwritten():
    session = _db()
    save_exchange(session, "今天练胸", [{"kind": "text", "text": "先练胸"}, {"kind": "card", "title": "胸训", "items": [{"title": "哑铃卧推"}]}])
    save_exchange(session, "再加一组", [{"kind": "text", "text": "加上了"}])
    rows = session.exec(select(ChatTurn).order_by(ChatTurn.id)).all()
    session.close()
    assert [row.role for row in rows] == ["user", "assistant", "user", "assistant"]
    assert rows[1].card_title == "胸训"
    assert rows[1].card_items == ["哑铃卧推"]
    assert rows[0].conversation_id and rows[0].conversation_id == rows[1].conversation_id


def test_new_conversation_keeps_old_turns_out_of_short_term():
    """新对话后短期记忆不再带上一段；库里旧轮次仍在。"""
    session = _db()
    save_exchange(
        session,
        "今天练胸",
        [{"kind": "text", "text": "先练胸"}, {"kind": "card", "title": "胸训", "items": [{"title": "哑铃卧推"}]}],
    )
    old = load_conversation_messages(session)
    assert any("练胸" in (m.get("text") or "") for m in old["messages"])
    start_new_conversation(session)
    fresh = load_conversation_messages(session)
    assert fresh["messages"] == []
    assert fresh["conversation_id"] != old["conversation_id"]
    prompt = build_worker_context(
        session,
        "今天做有氧",
        history=None,
        draft_title=None,
        draft_items=None,
        long_term_block="【长期记忆】\n档案：无",
        intent_line="",
    )
    all_rows = session.exec(select(ChatTurn)).all()
    session.close()
    assert "先练胸" not in prompt
    assert "本段对话还没有更早的内容" in prompt or "短期记忆" in prompt
    assert len(all_rows) == 2



def test_injury_merges_once_and_can_be_removed():
    """长期/确诊口径才入档；单次「有点紧/酸」不应静默污染 injuries。"""
    session = _db()
    first = apply_user_memory(session, "膝盖旧伤，练腿注意点")
    second = apply_user_memory(session, "膝盖还是有伤，继续注意")
    profile = session.exec(select(Profile).limit(1)).one()
    assert profile.injuries == ["膝盖"]
    assert "已记上伤痛：膝盖" in first.note
    assert second.note == ""
    # 单次紧酸不写入长期伤病
    transient = apply_user_memory(session, "今天右肩有点紧")
    assert "肩" not in (session.exec(select(Profile).limit(1)).one().injuries or [])
    assert transient.note == ""
    apply_user_memory(session, "膝盖好了")
    profile = session.exec(select(Profile).limit(1)).one()
    session.close()
    assert profile.injuries == []


def test_one_off_tightness_with_remember_does_not_write_injury():
    session = _db()
    effect = apply_user_memory(session, "今天右肩前侧有点紧，先帮我记一下")
    profile = session.exec(select(Profile).limit(1)).one()
    session.close()
    assert "肩" not in (profile.injuries or [])
    assert "已记上伤痛" not in (effect.note or "")


def test_diagnosed_injury_with_remember_is_saved():
    session = _db()
    effect = apply_user_memory(session, "我左膝半月板旧伤，帮我记一下")
    profile = session.exec(select(Profile).limit(1)).one()
    session.close()
    assert "膝盖" in (profile.injuries or [])
    assert "已记上伤痛：膝盖" in (effect.note or "")


def test_pending_days_fact_and_training_omits_calories():
    from app.brain.memory import Intent, format_profile_for_llm, profile_should_include_nutrition
    from app.brain.memory_context import build_worker_context
    from app.brain.memory_write import format_pending_profile_facts

    session = _db()
    profile = session.exec(select(Profile).limit(1)).one()
    profile.days_per_week = 4
    profile.gender = "男"
    profile.birth_date = "1995-06-01"
    profile.height_cm = 175
    profile.weight_kg = 72
    session.add(profile)
    session.commit()
    effect = apply_user_memory(session, "我现在每周五练了")
    profile = session.exec(select(Profile).limit(1)).one()
    assert profile.days_per_week == 4
    assert effect.proposals
    fact = format_pending_profile_facts(session)
    assert fact == "【待确认档案变更】每周天数：每周 4 天 → 每周 5 天（未落库）"
    assert "严禁" not in fact and "禁止" not in fact
    worker = build_worker_context(
        session,
        "我现在每周五练了",
        [],
        None,
        [],
        "【学员档案】每周训练 4 天",
        "意图=改频次",
    )
    assert "【待确认档案变更】每周天数：每周 4 天 → 每周 5 天（未落库）" in worker
    training = Intent(expert="training", muscles=[], raw="我现在每周五练了", params={"domain": "training"})
    assert profile_should_include_nutrition(training) is False
    training_profile = format_profile_for_llm(profile, session=session, include_nutrition=False)
    assert "大卡" not in training_profile
    full = format_profile_for_llm(profile, session=session, include_nutrition=True)
    assert "大卡" in full
    fat = Intent(expert="training", muscles=[], raw="我想减脂", params={"goal": "减脂"})
    assert profile_should_include_nutrition(fat) is True
    session.close()


def test_today_missing_equipment_does_not_enter_profile():
    session = _db()
    effect = apply_user_memory(session, "不行健身房没有划船机呢")
    profile = session.exec(select(Profile).limit(1)).one()
    session.close()
    assert profile.avoid_exercises in (None, [])
    assert effect.applied == []


def test_standing_avoid_is_saved():
    session = _db()
    effect = apply_user_memory(session, "我们健身房没有划船机，以后别排")
    profile = session.exec(select(Profile).limit(1)).one()
    session.close()
    assert profile.avoid_exercises == ["划船(划船机)"]
    assert "以后避开：划船(划船机)" in effect.note


def test_weight_change_asks_then_confirms():
    """单值不直接覆盖：先出 PendingMemory/proposals；回「要」才改档案。"""
    session = _db()
    asked = apply_user_memory(session, "我现在80公斤了")
    profile = session.exec(select(Profile).limit(1)).one()
    assert profile.weight_kg == 72
    assert asked.note == ""  # 确认句改由 profile_confirm 卡承接，不再硬拼正文
    assert len(asked.proposals) == 1
    assert asked.proposals[0].field == "weight_kg"
    assert asked.proposals[0].new_value == "80"
    pending = session.exec(select(PendingMemory).where(PendingMemory.status == "pending")).first()
    assert pending is not None and pending.status == "pending"
    done = apply_user_memory(session, "要")
    profile = session.exec(select(Profile).limit(1)).one()
    history = session.exec(select(ProfileHistory).where(ProfileHistory.field == "weight_kg")).all()
    session.close()
    assert profile.weight_kg == 80
    assert "已把体重更新为" in done.note
    assert history[-1].new_value == "80"
    assert done.confirmed_pending_ids


def test_weight_change_can_be_dismissed():
    session = _db()
    apply_user_memory(session, "体重改到 80kg")
    effect = apply_user_memory(session, "不用改")
    profile = session.exec(select(Profile).limit(1)).one()
    dismissed = session.exec(select(PendingMemory).where(PendingMemory.status == "dismissed")).first()
    session.close()
    assert profile.weight_kg == 72
    assert "先不改档案" in effect.note
    assert dismissed is not None  # 拒绝不硬删，供同场去重


def test_goal_word_in_a_workout_request_does_not_overwrite_profile():
    session = _db()
    apply_user_memory(session, "今天做减脂有氧")
    profile = session.exec(select(Profile).limit(1)).one()
    pending = session.exec(select(PendingMemory).where(PendingMemory.status == "pending")).first()
    session.close()
    assert profile.goal == Goal.BULK
    assert pending is None


def test_parse_duration_minutes_full_hour_and_bare_half():
    """「一个半小时」必须是 90，不能被裸「半小时」子串切成 30。"""
    from app.brain.memory import parse_duration_minutes

    assert parse_duration_minutes("一次一个半小时吧") == 90
    assert parse_duration_minutes("1个半小时") == 90
    assert parse_duration_minutes("1.5小时") == 90
    assert parse_duration_minutes("一个小时") == 60
    assert parse_duration_minutes("一小时") == 60
    assert parse_duration_minutes("两小时") == 120
    assert parse_duration_minutes("两个半小时") == 150
    assert parse_duration_minutes("2.5小时") == 150
    assert parse_duration_minutes("半小时") == 30
    assert parse_duration_minutes("半个小时") == 30
    assert parse_duration_minutes("只有40分钟") == 40
    assert parse_duration_minutes("今天练胸") is None


def test_session_constraints_clear_short_minutes_when_time_ample():
    """先前误判的 30 分钟约束，用户说「时间不紧」后应清除；90 分钟文案不要求压缩。"""
    from app.brain.memory_context import extract_session_constraints, format_session_constraints

    turns = [{"role": "user", "text": "一次一个半小时吧"}]
    # 若历史曾被错切成半小时，后续「时间不紧」也要清掉
    wrong_half = extract_session_constraints(
        [{"role": "user", "text": "半小时吧"}],
        "我时间不紧",
    )
    assert wrong_half.get("minutes") is None

    long_ok = extract_session_constraints(turns, "一次一个半小时吧")
    assert long_ok.get("minutes") == 90
    formatted = format_session_constraints(long_ok)
    assert "本场可用时长约 90 分钟" in formatted
    assert "无需刻意压缩动作数" in formatted
    assert "精简动作数" not in formatted

    short = format_session_constraints({"minutes": 30, "notes": []})
    assert "本场单次时长上限：30 分钟" in short
    assert "精简动作数" in short


def test_days_per_week_chinese_triggers_pending_memory():
    """「我一周六练」应触发先问后改；「这周练了2次」绝不误触发。"""
    session = _db()
    profile = session.exec(select(Profile).limit(1)).one()
    assert profile.days_per_week == 4

    asked = apply_user_memory(session, "我一周六练")
    pending = session.exec(select(PendingMemory).where(PendingMemory.status == "pending")).first()
    profile = session.exec(select(Profile).limit(1)).one()
    assert pending is not None
    assert pending.field == "days_per_week"
    assert pending.new_value == "6"
    assert profile.days_per_week == 4  # 先问后改，尚未落库
    assert asked.note == ""
    assert len(asked.proposals) == 1
    assert asked.proposals[0].new_display == "每周 6 天"

    # 标记 dismissed 后验证单周统计不触发；同场也不再弹 days_per_week
    pending.status = "dismissed"
    session.add(pending)
    session.commit()
    skipped = apply_user_memory(session, "这周练了2次")
    assert session.exec(select(PendingMemory).where(PendingMemory.status == "pending")).first() is None
    assert skipped.proposals == []
    assert session.exec(select(Profile).limit(1)).one().days_per_week == 4

    # 同场已 dismissed：再说一周六练也不再弹
    again = apply_user_memory(session, "我现在一周六练")
    assert again.proposals == []

    # 新会话可再触发（阿拉伯数字口语）
    from app.brain.memory_context import start_new_conversation

    start_new_conversation(session)
    asked5 = apply_user_memory(session, "现在每周5练")
    pending5 = session.exec(select(PendingMemory).where(PendingMemory.status == "pending")).first()
    session.close()
    assert pending5 is not None and pending5.new_value == "5"
    assert asked5.proposals and asked5.proposals[0].new_value == "5"


def test_new_or_adopted_draft_expires_prior_cards_and_compacts_prompt():
    """出新草稿或采纳时，前面未采纳草稿置为 expired，且已采纳/已失效卡片进模型上下文只留一句话。"""
    from app.brain.memory_context import mark_card_adopted

    session = _db()
    first_id = save_exchange(
        session,
        "今天练胸",
        [
            {"kind": "text", "text": "先给你排一版练胸"},
            {
                "kind": "card",
                "card_type": "training_draft",
                "title": "练胸初版",
                "status": "draft",
                "items": [
                    {"title": "杠铃卧推", "selected": True, "meta": {"reps": "4x8"}},
                    {"title": "蝴蝶机夹胸", "selected": True, "meta": {"reps": "3x12"}},
                ],
            },
        ],
    )
    second_id = save_exchange(
        session,
        "换成哑铃为主",
        [
            {"kind": "text", "text": "已换成哑铃方案"},
            {
                "kind": "card",
                "card_type": "training_draft",
                "title": "练胸哑铃版",
                "status": "draft",
                "items": [
                    {"title": "哑铃卧推", "selected": True, "meta": {"reps": "4x10"}},
                    {"title": "上斜哑铃飞鸟", "selected": True, "meta": {"reps": "3x12"}},
                ],
            },
        ],
    )
    assert first_id is not None and second_id is not None

    first_turn = session.get(ChatTurn, first_id)
    assert first_turn is not None and first_turn.card["status"] == "expired"

    # 未采纳前：第二版保留完整计划，第一版只留一句话
    prompt_before_adopt = build_worker_context(
        session,
        "把第二个动作减少一组",
        history=None,
        draft_title="练胸哑铃版",
        draft_items=[
            {"title": "哑铃卧推", "selected": True, "meta": {"reps": "4x10"}},
            {"title": "上斜哑铃飞鸟", "selected": True, "meta": {"reps": "3x12"}},
        ],
        long_term_block="【长期记忆】\n档案：增肌",
        intent_line="",
    )
    assert "曾给出《练胸初版》草稿，共 2 个动作" in prompt_before_adopt
    assert "蝴蝶机夹胸" not in prompt_before_adopt
    assert "上斜哑铃飞鸟" in prompt_before_adopt

    # 采纳第二版后：第二版只留一句话，不再带动作明细进上下文
    assert mark_card_adopted(session, second_id, adopted_session_id=101)
    prompt_after_adopt = build_worker_context(
        session,
        "练完喝蛋白粉吗",
        history=None,
        draft_title=None,
        draft_items=None,
        long_term_block="【长期记忆】\n档案：增肌",
        intent_line="",
    )
    session.close()
    assert "已采纳《练胸哑铃版》，共 2 个动作" in prompt_after_adopt
    assert "4x10" not in prompt_after_adopt
    assert "上斜哑铃飞鸟" not in prompt_after_adopt


def test_pending_memory_user_isolation_and_multi_field_merge():
    """PendingMemory 按 user_id 隔离；同轮多字段合并为多条 pending + 一张卡。"""
    from app.brain.memory_write import build_profile_confirm_card
    from app.tenancy import set_current_user_id

    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    session = Session(engine)
    session.add(Profile(user_id=1, goal=Goal.BULK, weight_kg=70, days_per_week=4, injuries=[]))
    session.add(Profile(user_id=2, goal=Goal.BULK, weight_kg=80, days_per_week=3, injuries=[]))
    session.commit()

    set_current_user_id(1)
    effect = apply_user_memory(session, "可我想减脂啊，我现在一周六练")
    assert {p.field for p in effect.proposals} == {"goal", "days_per_week"}
    card = build_profile_confirm_card(effect.proposals)
    assert card["card_type"] == "profile_confirm"
    assert card["status"] == "pending"
    assert len(card["items"]) == 2
    assert set(card["meta"]["pending_ids"]) == {p.pending_id for p in effect.proposals}

    u1_pending = session.exec(
        select(PendingMemory).where(PendingMemory.user_id == 1, PendingMemory.status == "pending")
    ).all()
    assert len(u1_pending) == 2

    set_current_user_id(2)
    # 用户2看不到用户1的 pending，确认也不会误改
    effect2 = apply_user_memory(session, "要")
    assert effect2.applied == []
    profile2 = session.exec(select(Profile).where(Profile.user_id == 2)).one()
    assert profile2.goal == Goal.BULK
    assert profile2.days_per_week == 3

    set_current_user_id(1)
    session.close()
    set_current_user_id(None)


def test_natural_goal_and_habit_minutes_trigger_but_temp_minutes_skip():
    """自然口语可改长期目标；当天时长和习惯时长都不进 session_minutes 档案确认。"""
    session = _db()
    goal_hit = apply_user_memory(session, "可我想减脂啊")
    assert any(p.field == "goal" and p.new_value == "减脂" for p in goal_hit.proposals)

    # 清 pending 以免挡后续字段
    for row in session.exec(select(PendingMemory).where(PendingMemory.status == "pending")).all():
        row.status = "dismissed"
        session.add(row)
    session.commit()

    habit = apply_user_memory(session, "平时一次练一个半小时")
    assert not any(p.field == "session_minutes" for p in habit.proposals)

    temp = apply_user_memory(session, "今天只有30分钟")
    assert not any(p.field == "session_minutes" for p in temp.proposals)
    knowledge = apply_user_memory(session, "怎么瘦肚子")
    assert not any(p.field == "goal" for p in knowledge.proposals)
    session.close()


def test_session_temp_goal_focus_silent_default_and_priority():
    """本场临时目标：缺省静默；与档案不同才注入，并声明优先于长期档案。"""
    from app.brain.memory_context import extract_session_constraints, format_session_constraints

    empty = extract_session_constraints([], "今天练胸", profile_goal="增肌")
    assert "temp_goal" not in empty
    assert format_session_constraints(empty) == ""

    # 知识泛问不抽临时目标
    ask = extract_session_constraints([], "怎么瘦肚子比较快", profile_goal="增肌")
    assert "temp_goal" not in ask

    focused = extract_session_constraints(
        [{"role": "user", "text": "今天按减脂思路帮我看看饮食和训练"}],
        "蛋白怎么吃",
        profile_goal="增肌",
    )
    assert focused.get("temp_goal") == "减脂"
    rendered = format_session_constraints(focused)
    assert "本场临时训练焦点：减脂" in rendered
    assert "优先于长期档案「增肌」" in rendered
    assert "禁止未提及时回弹" in rendered

    # 与档案一致不注入
    same = extract_session_constraints([], "今天按增肌安排", profile_goal="增肌")
    assert "temp_goal" not in same


def test_memory_confirm_api_updates_profile_and_chat_card():
    """POST /api/chat/memory-confirm：confirm 写档案+营养联动；dismiss 回写卡片状态。"""
    from app.brain.memory_context import save_exchange, update_profile_confirm_status
    from app.brain.memory_write import _apply_pending_rows, _dismiss_pending_rows, build_profile_confirm_card
    from app.services.nutrition_calc import sync_profile_nutrition_targets
    from app.tenancy import set_current_user_id

    session = _db()
    profile = session.exec(select(Profile).limit(1)).one()
    profile.height_cm = 175
    profile.gender = "男"
    profile.birth_date = "1995-01-01"
    profile.activity_level = "moderate"
    session.add(profile)
    session.commit()

    effect = apply_user_memory(session, "可我想减脂啊")
    assert effect.proposals
    card = build_profile_confirm_card(effect.proposals)
    turn_id = save_exchange(
        session,
        "可我想减脂啊",
        [{"kind": "text", "text": "可以按减脂口径聊"}, card],
    )
    assert turn_id is not None

    pending_ids = [p.pending_id for p in effect.proposals]
    rows = [session.get(PendingMemory, pid) for pid in pending_ids]
    rows = [r for r in rows if r is not None]
    applied = _apply_pending_rows(session, profile, rows)
    assert "goal" in applied.applied
    update_profile_confirm_status(
        session,
        status="confirmed",
        pending_ids=pending_ids,
        turn_id=turn_id,
    )
    session.refresh(profile)
    assert profile.goal == Goal.CUT
    # 改 goal 应联动营养目标（有身高体重生日即可算）
    sync_profile_nutrition_targets(profile)
    session.add(profile)
    session.commit()
    assert profile.calorie_target is not None

    turn = session.get(ChatTurn, turn_id)
    assert turn is not None and turn.card is not None
    assert turn.card["status"] == "confirmed"

    # dismiss 路径：新会话再提一周六练后拒绝
    from app.brain.memory_context import start_new_conversation

    start_new_conversation(session)
    asked = apply_user_memory(session, "我一周六练")
    card2 = build_profile_confirm_card(asked.proposals)
    turn2 = save_exchange(session, "我一周六练", [{"kind": "text", "text": "收到"}, card2])
    rows2 = [session.get(PendingMemory, p.pending_id) for p in asked.proposals]
    rows2 = [r for r in rows2 if r is not None]
    _dismiss_pending_rows(session, rows2)
    update_profile_confirm_status(
        session,
        status="dismissed",
        pending_ids=[int(r.id) for r in rows2 if r.id],
        turn_id=turn2,
    )
    turn2_row = session.get(ChatTurn, turn2)
    assert turn2_row is not None and turn2_row.card["status"] == "dismissed"
    session.close()
    set_current_user_id(None)


def test_text_confirm_syncs_profile_confirm_card_status():
    """文本「好」消费 PendingMemory 后，应能回写历史 profile_confirm 卡。"""
    from app.brain.memory_context import save_exchange, update_profile_confirm_status
    from app.brain.memory_write import build_profile_confirm_card

    session = _db()
    asked = apply_user_memory(session, "我一周六练")
    card = build_profile_confirm_card(asked.proposals)
    turn_id = save_exchange(session, "我一周六练", [{"kind": "text", "text": "先确认下"}, card])
    done = apply_user_memory(session, "改吧")
    assert "days_per_week" in done.applied
    update_profile_confirm_status(
        session,
        status="confirmed",
        pending_ids=done.confirmed_pending_ids,
        turn_id=turn_id,
    )
    turn = session.get(ChatTurn, turn_id)
    session.close()
    assert turn is not None and turn.card["status"] == "confirmed"


def test_stated_goal_rejects_ability_consult_phase_and_keeps_real_switches():
    """部位力量、咨询比较、减脂期不弹改目标卡；明确改目标的口语仍命中。"""
    from app.brain.memory_write import _parse_stated_goal

    negatives = [
        "我觉得腿部力量不够",
        "上肢力量太弱了",
        "想问减脂和增肌先做哪个",
        "我减脂期容易饿怎么办",
        "减脂期容易饿",
        "我想了解一下减脂和塑形的区别",
        "我不想增肌",
        "我不要减脂",
        "体脂高需要减脂吗",
    ]
    for text in negatives:
        assert _parse_stated_goal(text) is None, text
        session = _db()
        effect = apply_user_memory(session, text)
        session.close()
        assert not any(p.field == "goal" for p in effect.proposals), text

    assert _parse_stated_goal("可我想减脂啊") == Goal.CUT
    assert _parse_stated_goal("我现在想减脂") == Goal.CUT
    assert _parse_stated_goal("我打算增肌") == Goal.BULK
    assert _parse_stated_goal("目标改成减脂") == Goal.CUT
    assert _parse_stated_goal("以后改成塑形") == Goal.SHAPE
    assert _parse_stated_goal("长期目标是力量") == Goal.STRENGTH

    mixed = "肚子肉有点多，可我想减脂啊，平时一次练一个半小时，饮食和训练该怎么调整？"
    assert _parse_stated_goal(mixed) == Goal.CUT
    for text in ("怎么瘦肚子", "局部减脂靠谱吗", "怎么减脂最快"):
        assert _parse_stated_goal(text) is None, text

    session = _db()
    hit = apply_user_memory(session, "可我想减脂啊")
    session.close()
    assert any(p.field == "goal" and p.new_value == "减脂" for p in hit.proposals)

    session = _db()
    both = apply_user_memory(session, mixed)
    session.close()
    assert any(p.field == "goal" and p.new_value == "减脂" for p in both.proposals)
    assert not any(p.field == "session_minutes" for p in both.proposals)


def test_same_sentence_keeps_injury_note_and_profile_confirm(monkeypatch):
    """同一句既写伤病又改频率时，轻告知和确认卡都要留下。"""
    import asyncio

    from app.brain.pipeline import run_chat_pipeline

    async def fake_graph(session, **kwargs):
        return {
            "route": "chat",
            "intent": {},
            "suggestions": [],
            "blocks": [{"kind": "text", "text": "训练上我会避开硬扛膝盖的动作。"}],
        }

    monkeypatch.setattr("app.brain.graph.invoke_chat_graph", fake_graph)

    direct = _db()
    effect = apply_user_memory(direct, "我有膝盖旧伤，现在一周六练")
    direct.close()
    assert "膝盖" in effect.note
    assert any(p.field == "days_per_week" and p.new_value == "6" for p in effect.proposals)

    session = _db()
    reply = asyncio.run(run_chat_pipeline(session, "我有膝盖旧伤，现在一周六练"))
    session.close()
    texts = [b.text for b in reply.blocks if getattr(b, "kind", None) == "text"]
    cards = [
        b
        for b in reply.blocks
        if getattr(b, "kind", None) == "card" and getattr(b, "card_type", None) == "profile_confirm"
    ]
    assert any("膝盖" in text for text in texts)
    assert cards
    assert any(
        (item.meta or {}).get("field") == "days_per_week" and (item.meta or {}).get("new_value") == "6"
        for item in cards[0].items
    )


def test_eval_thread_attaches_profile_confirm_without_clobbering_dropped(monkeypatch):
    """多轮评测要带上确认卡，文本确认要落库，且训练卡 dropped 不被确认卡冲掉。"""
    import asyncio

    from app.brain.eval_runner import run_eval_thread_inprocess
    from app.models import PendingMemory

    seen: dict[str, list] = {"goals": [], "cids": []}

    async def fake_graph(session, user_text="", conversation_id=None, **kwargs):
        profile = session.exec(select(Profile)).first()
        seen["goals"].append(profile.goal.value if profile else None)
        rows = list(session.exec(select(PendingMemory)).all())
        if rows:
            assert all(row.conversation_id == conversation_id for row in rows)
            seen["cids"].append(conversation_id)
        return {
            "route": "plan",
            "intent": {"params": {"topic": "plan"}},
            "suggestions": [],
            "blocks": [
                {"kind": "text", "text": "先按当前目标排一节。"},
                {
                    "kind": "card",
                    "card_type": "training_draft",
                    "title": "胸训",
                    "items": [{"title": "杠铃卧推", "selected": True, "meta": {}}],
                    "meta": {"dropped": ["划船机"]},
                },
                {
                    "kind": "card",
                    "card_type": "plan_recommend",
                    "title": "附卡",
                    "items": [],
                    "meta": {"dropped": ["不该覆盖"]},
                },
            ],
        }

    monkeypatch.setattr("app.brain.graph.invoke_chat_graph", fake_graph)
    out = asyncio.run(
        run_eval_thread_inprocess(
            {
                "name": "mem-confirm",
                "turns": [{"text": "可我想减脂啊"}, {"text": "好"}],
                "profile": {"goal": "增肌", "days_per_week": 4},
                "short_circuit": True,
            }
        )
    )
    assert out.error is None
    assert len(out.turns) == 2
    first = out.turns[0]
    assert first.dropped == ["划船机"]
    card = first.profile_confirm_card or {}
    assert card.get("card_type") == "profile_confirm"
    assert card.get("items")
    assert any((item.get("meta") or {}).get("field") == "goal" for item in card["items"])
    assert "已把长期目标更新为" in out.turns[1].text_block
    assert "减脂" in out.turns[1].text_block
    assert seen["goals"] == ["增肌", "减脂"]
    assert seen["cids"] and all(str(cid).startswith("eval-") for cid in seen["cids"])


def test_memory_confirm_rejects_null_user_and_reply_exposes_pending_ids(monkeypatch):
    """登录用户不能操作无主 PendingMemory；文本确认/拒绝要把 id 带回 AgentReply。"""
    import asyncio

    import pytest
    from fastapi import HTTPException

    from app.auth import AuthContext
    from app.brain.pipeline import run_chat_pipeline
    from app.routers.brain import confirm_pending_memory
    from app.schemas import MemoryConfirmRequest
    from app.tenancy import set_current_user_id

    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    session = Session(engine)
    session.add(Profile(user_id=7, goal=Goal.BULK, weight_kg=70, days_per_week=4, injuries=[]))
    row = PendingMemory(
        user_id=None,
        conversation_id="orphan",
        field="days_per_week",
        old_value="4",
        new_value="6",
        status="pending",
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    try:
        with pytest.raises(HTTPException) as raised:
            confirm_pending_memory(
                MemoryConfirmRequest(pending_ids=[int(row.id or 0)], action="confirm"),
                session=session,
                auth=AuthContext(token="user-7", user_id=7),
            )
        assert raised.value.status_code == 403
        session.refresh(row)
        assert row.status == "pending"
        assert row.user_id is None
    finally:
        session.close()
        set_current_user_id(None)

    async def fake_graph(session, **kwargs):
        return {
            "route": "chat",
            "intent": {},
            "suggestions": [],
            "blocks": [{"kind": "text", "text": "好。"}],
        }

    monkeypatch.setattr("app.brain.graph.invoke_chat_graph", fake_graph)

    confirm_session = _db()
    asked = apply_user_memory(confirm_session, "我一周六练")
    assert asked.proposals
    confirmed = asyncio.run(run_chat_pipeline(confirm_session, "改吧"))
    profile = confirm_session.exec(select(Profile).limit(1)).one()
    confirm_session.close()
    assert confirmed.confirmed_pending_ids
    assert profile.days_per_week == 6

    dismiss_session = _db()
    apply_user_memory(dismiss_session, "我一周六练")
    dismissed = asyncio.run(run_chat_pipeline(dismiss_session, "不用改"))
    kept = dismiss_session.exec(select(Profile).limit(1)).one()
    dismiss_session.close()
    assert dismissed.dismissed_pending_ids
    assert dismissed.confirmed_pending_ids == []
    assert kept.days_per_week == 4
