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
                image_start="Treadmill/0.jpg",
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
                coach_core=True,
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
                image_start="Bench/0.jpg",
            )
        )
        s.commit()

        res = public_catalog.list_public_exercises(s, modality="有氧,HIIT", page=1, page_size=20)
        names = {item["name_zh"] for item in res["items"]}
        assert names == {"跑步机慢跑", "波比跳"}


def test_public_list_hides_picturedless_non_core_but_detail_still_resolves():
    from app.models import ExerciseMedia
    from app.services import admin_catalog

    with _make_session() as s:
        s.add(
            Exercise(
                id="core1",
                name_en="core squat",
                name_zh="精选深蹲",
                muscle="腿",
                gear="杠铃",
                modality="抗阻",
                coach_core=True,
                is_valid_exercise=True,
                # 核心无图仍可进列表
            )
        )
        s.add(
            Exercise(
                id="pic1",
                name_en="pictured fly",
                name_zh="有图飞鸟",
                muscle="胸",
                gear="哑铃",
                modality="抗阻",
                coach_core=False,
                is_valid_exercise=True,
                image_start="Fly/0.jpg",
            )
        )
        s.add(
            Exercise(
                id="cold1",
                name_en="obscure variant",
                name_zh="冷门白板变体",
                muscle="胸",
                gear="哑铃",
                modality="抗阻",
                coach_core=False,
                is_valid_exercise=True,
            )
        )
        s.add(
            Exercise(
                id="media1",
                name_en="media only row",
                name_zh="仅媒体有图",
                muscle="背",
                gear="绳索",
                modality="抗阻",
                coach_core=False,
                is_valid_exercise=True,
            )
        )
        s.add(
            ExerciseMedia(
                exercise_id="media1",
                role="start",
                url="Row/0.jpg",
                status="published",
                source="seed",
            )
        )
        s.commit()

        listed = public_catalog.list_public_exercises(s, page=1, page_size=40)
        ids = {item["id"] for item in listed["items"]}
        assert "core1" in ids
        assert "pic1" in ids
        assert "media1" in ids
        assert "cold1" not in ids

        # 详情与按名解析仍可读冷门有效动作（历史记录/计划引用）
        detail = public_catalog.get_public_exercise(s, "cold1")
        assert detail is not None
        assert detail["name_zh"] == "冷门白板变体"
        resolved = public_catalog.resolve_by_names(s, ["冷门白板变体"])
        assert resolved["冷门白板变体"]["id"] == "cold1"

        overview = admin_catalog.build_overview(s)
        totals = overview["totals"]
        assert totals["core_with_media"] == 0  # core1 无图
        assert totals["coach_core"] == 1
        assert totals["active_catalog_count"] == 3  # core1 + pic1 + media1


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
