from __future__ import annotations

from datetime import date, timedelta

from sqlmodel import Session, SQLModel, create_engine

from app.brain.plan_recommend import related_plan_card_blocks, retrieve_plans
from app.models import PlanBlock, PlanExercise, PlanTemplate, Profile
from app.schemas import AdoptRequest, DraftItemIn
from app.services.session_service import (
    abandon_session_by_id,
    adopt_draft,
    get_today_active,
    get_tomorrow_active,
    list_sessions,
    promote_session_to_today,
)
from app.tenancy import set_current_user_id


def _seed_plan(
    db: Session,
    *,
    pid: str,
    title: str,
    scene_tag: str,
    days_per_week: int,
    block_count: int,
    muscle: str,
    audience: str = "通用",
    goal_tags: list[str] | None = None,
) -> None:
    db.add(
        PlanTemplate(
            id=pid,
            title=title,
            scene_tag=scene_tag,
            audience=audience,
            goal_tags=list(goal_tags or []),
            level="intermediate",
            days_per_week=days_per_week,
            split_summary="测试分化",
            muscle_tags=[muscle],
            is_published=True,
        )
    )
    for idx in range(block_count):
        block = PlanBlock(
            template_id=pid,
            order_index=idx + 1,
            title=f"板块{idx + 1}",
            muscles=[muscle],
        )
        db.add(block)
        db.flush()
        db.add(
            PlanExercise(
                block_id=block.id or 0,
                order_index=1,
                slot_name="杠铃深蹲",
                target_muscle=muscle,
                sets=4,
                reps="8-10",
            )
        )
    db.commit()


def test_gender_filter_and_single_day_attached_recommend():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as db:
        _seed_plan(
            db,
            pid="split3",
            title="热门三分化",
            scene_tag="热门计划",
            days_per_week=3,
            block_count=3,
            muscle="腿",
            goal_tags=["增肌"],
        )
        _seed_plan(
            db,
            pid="female-leg",
            title="女性臀腿塑形",
            scene_tag="女性专项",
            days_per_week=1,
            block_count=1,
            muscle="腿",
            audience="女性优先",
            goal_tags=["塑形"],
        )
        _seed_plan(
            db,
            pid="single-leg",
            title="单日腿部强化",
            scene_tag="增肌专项",
            days_per_week=1,
            block_count=1,
            muscle="腿",
            goal_tags=["增肌"],
        )

        # 男画像：按 audience 过滤女性优先，只保留单日同部位
        male_hits = retrieve_plans(db, muscles=["腿"], gender="男", limit=5)
        male_ids = {c["id"] for c in male_hits}
        assert "female-leg" not in male_ids
        assert "single-leg" in male_ids

        # 附带推荐：只推单日且不过滤出错性别
        attached = related_plan_card_blocks(db, muscles=["腿"], gender="男", limit=2)
        assert len(attached) == 1
        attached_ids = [it["meta"]["plan_id"] for it in attached[0]["items"]]
        assert attached_ids == ["single-leg"]

        # 明确要女性优先时允许放行（scene_tag 不再硬过滤）
        explicit = retrieve_plans(
            db,
            prefer_audience="女性优先",
            gender="男",
            allow_opposite_gender=True,
            limit=3,
        )
        assert explicit[0]["id"] == "female-leg"


def test_tomorrow_session_lifecycle_does_not_overwrite_today():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Profile(user_id=1, weight_kg=72))
        db.commit()
        set_current_user_id(1)
        try:
            # 先有今日进行中的训练
            today_sess = adopt_draft(
                db,
                AdoptRequest(
                    title="今日胸训",
                    split_label="胸",
                    items=[DraftItemIn(title="杠铃卧推", meta={"sets": 4, "reps": "8", "muscle": "胸"})],
                ),
            )
            # 再设为明日待练：不得覆盖今日进行中场次
            tmr_sess = adopt_draft(
                db,
                AdoptRequest(
                    title="明日腿训",
                    split_label="腿",
                    target_date_offset=1,
                    items=[DraftItemIn(title="杠铃深蹲", meta={"sets": 4, "reps": "8", "muscle": "腿"})],
                ),
            )
            assert tmr_sess.session_date == (date.today() + timedelta(days=1)).isoformat()
            assert get_today_active(db).id == today_sess.id
            assert get_tomorrow_active(db).id == tmr_sess.id
            # 历史列表不应包含明天待练
            history_ids = [s.id for s in list_sessions(db, limit=10)]
            assert today_sess.id in history_ids
            assert tmr_sess.id not in history_ids

            # 提前到今天开练（覆盖今日未完成）
            promoted = promote_session_to_today(db, tmr_sess.id)
            assert promoted.session_date == date.today().isoformat()
            assert get_today_active(db).id == tmr_sess.id
            assert get_tomorrow_active(db) is None

            # 新设明日待练并取消
            tmr2 = adopt_draft(
                db,
                AdoptRequest(
                    title="明日背训",
                    split_label="背",
                    target_date_offset=1,
                    items=[DraftItemIn(title="高位下拉", meta={"sets": 4, "reps": "10", "muscle": "背"})],
                ),
            )
            abandon_session_by_id(db, tmr2.id)
            assert get_tomorrow_active(db) is None
        finally:
            set_current_user_id(None)
