"""Tests for public exercise search relevance, modality list filter, and admin batch_set_coach_core."""

from __future__ import annotations

from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app.models import Exercise, ExerciseAlias
from app.services import admin_editor, public_catalog


def _make_session() -> Session:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    return Session(engine)


def test_public_search_orders_prefix_match_ahead_of_alias_core():
    with _make_session() as s:
        s.add(
            Exercise(
                id="3194",
                name_en="barbell frankenstein squat",
                name_zh="弗兰肯斯坦深蹲",
                muscle="腿",
                gear="杠铃",
                modality="抗阻",
                coach_core=True,
                is_valid_exercise=True,
                image_start="/static/exercises/3194/start.jpg",
            )
        )
        s.add(
            ExerciseAlias(
                exercise_id="3194",
                alias="直臂前举深蹲",
                status="published",
            )
        )
        s.add(
            Exercise(
                id="12024",
                name_en="straight arm pulldown",
                name_zh="直臂下压",
                muscle="背",
                gear="绳索",
                modality="抗阻",
                coach_core=False,
                is_valid_exercise=True,
                image_start="/static/exercises/12024_start.jpg",
            )
        )
        s.add(
            Exercise(
                id="0238",
                name_en="cable straight arm pulldown",
                name_zh="绳索直臂下拉",
                muscle="背",
                gear="绳索",
                modality="抗阻",
                coach_core=False,
                is_valid_exercise=True,
                image_start="/static/exercises/0238/start.jpg",
            )
        )
        s.commit()

        res = public_catalog.list_public_exercises(s, q="直臂", page=1, page_size=20)
        names = [item["name_zh"] for item in res["items"]]
        assert names == ["直臂下压", "绳索直臂下拉", "弗兰肯斯坦深蹲"]


def test_public_catalog_supports_comma_separated_modality():
    with _make_session() as s:
        s.add(
            Exercise(
                id="c1",
                name_en="treadmill jog",
                name_zh="跑步机慢跑",
                muscle="全身",
                gear="有氧器械",
                modality="有氧",
                is_valid_exercise=True,
            )
        )
        s.add(
            Exercise(
                id="h1",
                name_en="burpee",
                name_zh="波比跳",
                muscle="全身",
                gear="自重",
                modality="HIIT",
                is_valid_exercise=True,
            )
        )
        s.add(
            Exercise(
                id="s1",
                name_en="barbell bench press",
                name_zh="杠铃卧推",
                muscle="胸",
                gear="杠铃",
                modality="抗阻",
                is_valid_exercise=True,
            )
        )
        s.commit()

        res = public_catalog.list_public_exercises(s, modality="有氧,HIIT", page=1, page_size=20)
        names = {item["name_zh"] for item in res["items"]}
        assert names == {"跑步机慢跑", "波比跳"}


def test_batch_set_coach_core_reset_and_update():
    with _make_session() as s:
        s.add(
            Exercise(
                id="e1",
                name_en="squat",
                name_zh="深蹲",
                muscle="腿",
                gear="杠铃",
                modality="抗阻",
                coach_core=True,
                is_valid_exercise=True,
            )
        )
        s.add(
            Exercise(
                id="e2",
                name_en="bench press",
                name_zh="卧推",
                muscle="胸",
                gear="杠铃",
                modality="抗阻",
                coach_core=True,
                is_valid_exercise=True,
            )
        )
        s.commit()

        reset_res = admin_editor.batch_set_coach_core(s, reset_all=True)
        assert reset_res["ok"] is True
        assert reset_res["changed"] == 2
        assert s.get(Exercise, "e1").coach_core is False
        assert s.get(Exercise, "e2").coach_core is False

        set_res = admin_editor.batch_set_coach_core(s, ids=["e2"], coach_core=True)
        assert set_res["ok"] is True
        assert set_res["changed"] == 1
        assert s.get(Exercise, "e1").coach_core is False
        assert s.get(Exercise, "e2").coach_core is True
