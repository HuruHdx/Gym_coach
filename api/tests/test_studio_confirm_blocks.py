"""工坊发布前收束纯热身块，并入时回写部位与每周天数。"""

from __future__ import annotations

from sqlmodel import Session, SQLModel, create_engine, select

from app.models import PlanBlock, PlanExercise, PlanTemplate, StudioTask
from app.services import studio_service


class _Origin:
    def __init__(self, oid: int) -> None:
        self.id = oid


def _open():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    return engine


def test_collapse_warmup_formal_but_keep_real_splits():
    origin = _Origin(1)
    warm = {
        "title": "热身激活",
        "muscles": ["肩"],
        "exercises": [{"exercise_name": "肩环绕", "role": "warmup"}],
    }
    formal = {
        "title": "肩臂训练",
        "muscles": ["臂"],
        "exercises": [
            {"exercise_name": "侧平举", "role": "main"},
            {"exercise_name": "弯举", "role": "warmup"},
        ],
    }
    collapsed = studio_service._collapse_origin_blocks([(origin, warm), (origin, formal)])  # type: ignore[list-item]
    assert len(collapsed) == 1
    block = collapsed[0][1]
    assert block["title"] == "肩臂训练"
    assert block["muscles"] == ["肩", "臂"]
    assert [ex["exercise_name"] for ex in block["exercises"]] == ["肩环绕", "弯举", "侧平举"]
    assert [ex["role"] for ex in block["exercises"]] == ["warmup", "warmup", "main"]

    split = studio_service._collapse_origin_blocks(
        [
            (origin, {"title": "推日", "muscles": ["胸"], "exercises": [{"exercise_name": "卧推", "role": "main"}]}),
            (origin, {"title": "拉日", "muscles": ["背"], "exercises": [{"exercise_name": "划船", "role": "main"}]}),
        ]
    )  # type: ignore[list-item]
    assert [b["title"] for _, b in split] == ["推日", "拉日"]

    two_formal = studio_service._collapse_origin_blocks(
        [
            (origin, {"title": "胸", "muscles": ["胸"], "exercises": [{"exercise_name": "卧推", "role": "main"}]}),
            (origin, {"title": "背", "muscles": ["背"], "exercises": [{"exercise_name": "划船", "role": "main"}]}),
        ]
    )  # type: ignore[list-item]
    assert len(two_formal) == 2

    other = _Origin(2)
    per_task = studio_service._collapse_origin_blocks(
        [(origin, warm), (origin, formal), (other, dict(warm)), (other, dict(formal))]
    )  # type: ignore[list-item]
    assert len(per_task) == 2
    assert [b["title"] for _, b in per_task] == ["肩臂训练", "肩臂训练"]


def _task(session: Session, blocks: list[dict]) -> int:
    task = StudioTask(
        status="done",
        source_type="upload",
        mode="plan_single",
        draft_json={"mode": "plan", "plan_title": "肩臂", "blocks": blocks},
    )
    session.add(task)
    session.commit()
    session.refresh(task)
    return int(task.id)


def _blocks(session: Session, plan_id: str) -> list[PlanBlock]:
    rows = list(session.exec(select(PlanBlock).where(PlanBlock.template_id == plan_id)).all())
    rows.sort(key=lambda b: (b.order_index, b.id or 0))
    return rows


def test_confirm_append_collapses_warmup_and_syncs_tags():
    engine = _open()
    try:
        with Session(engine) as session:
            session.add(
                PlanTemplate(
                    id="exist-plan",
                    title="已有计划",
                    template_type="fixed",
                    days_per_week=1,
                    muscle_tags=["胸"],
                    is_published=True,
                )
            )
            session.add(PlanBlock(template_id="exist-plan", order_index=0, title="胸日", muscles=["胸"]))
            session.commit()
            tid = _task(
                session,
                [
                    {
                        "title": "热身",
                        "muscles": ["肩"],
                        "exercises": [{"exercise_name": "肩环绕", "role": "warmup"}],
                    },
                    {
                        "title": "肩臂训练",
                        "muscles": ["臂"],
                        "exercises": [
                            {"exercise_name": "侧平举", "role": "main"},
                            {"exercise_name": "弯举", "role": "main"},
                        ],
                    },
                ],
            )
            out = studio_service.confirm_plan(
                session,
                task_id=tid,
                append_to_plan_id="exist-plan",
                publish=True,
            )
            assert out["ok"] is True
            assert len(out["block_ids"]) == 1
            tpl = session.get(PlanTemplate, "exist-plan")
            assert tpl is not None
            assert list(tpl.muscle_tags or []) == ["胸", "肩", "臂"]
            assert tpl.days_per_week == 2
            blocks = _blocks(session, "exist-plan")
            assert [b.title for b in blocks] == ["胸日", "肩臂训练"]
            assert list(blocks[1].muscles or []) == ["肩", "臂"]
            rows = list(
                session.exec(select(PlanExercise).where(PlanExercise.block_id == blocks[1].id)).all()
            )
            rows.sort(key=lambda r: (r.order_index, r.id or 0))
            assert [r.exercise_name for r in rows] == ["肩环绕", "侧平举", "弯举"]
            assert [r.role for r in rows] == ["warmup", "main", "main"]
    finally:
        engine.dispose()


def test_confirm_append_keeps_manual_days_and_real_split():
    engine = _open()
    try:
        with Session(engine) as session:
            session.add(
                PlanTemplate(
                    id="manual-days",
                    title="手工天数",
                    template_type="fixed",
                    days_per_week=4,
                    muscle_tags=["胸"],
                    is_published=False,
                )
            )
            session.add(PlanBlock(template_id="manual-days", order_index=0, title="胸日", muscles=["胸"]))
            session.commit()
            tid = _task(
                session,
                [
                    {
                        "title": "热身",
                        "muscles": ["肩"],
                        "exercises": [{"exercise_name": "肩环绕", "role": "warmup"}],
                    },
                    {
                        "title": "肩臂训练",
                        "muscles": ["臂"],
                        "exercises": [{"exercise_name": "侧平举", "role": "main"}],
                    },
                ],
            )
            studio_service.confirm_plan(session, task_id=tid, append_to_plan_id="manual-days", publish=False)
            tpl = session.get(PlanTemplate, "manual-days")
            assert tpl is not None
            assert tpl.days_per_week == 4
            assert list(tpl.muscle_tags or []) == ["胸", "肩", "臂"]
            assert tpl.is_published is False
            assert len(_blocks(session, "manual-days")) == 2

            session.add(
                PlanTemplate(
                    id="split-plan",
                    title="分化",
                    template_type="fixed",
                    days_per_week=1,
                    muscle_tags=["腿"],
                    is_published=True,
                )
            )
            session.add(PlanBlock(template_id="split-plan", order_index=0, title="腿日", muscles=["腿"]))
            session.commit()
            split_id = _task(
                session,
                [
                    {
                        "title": "推日",
                        "muscles": ["胸"],
                        "exercises": [{"exercise_name": "卧推", "role": "main"}],
                    },
                    {
                        "title": "拉日",
                        "muscles": ["背"],
                        "exercises": [{"exercise_name": "划船", "role": "main"}],
                    },
                ],
            )
            out = studio_service.confirm_plan(
                session, task_id=split_id, append_to_plan_id="split-plan", publish=True
            )
            assert len(out["block_ids"]) == 2
            split_tpl = session.get(PlanTemplate, "split-plan")
            assert split_tpl is not None
            assert split_tpl.days_per_week == 3
            assert list(split_tpl.muscle_tags or []) == ["腿", "胸", "背"]
            assert [b.title for b in _blocks(session, "split-plan")] == ["腿日", "推日", "拉日"]
    finally:
        engine.dispose()
