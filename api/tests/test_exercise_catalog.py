"""openGym catalog mapping + retrieval."""

from app.brain.tools import _stats_match_muscles
from app.exercise_mapping import map_gear, map_modality, map_muscle, map_roles
from app.exercises_catalog import (
    find_catalog_mentions_in_text,
    find_exercises_in_text,
    format_candidates_block,
    is_banned_for_injuries,
    looks_like_exercise_name,
    modalities_of,
    resolve_catalog_detail,
    retrieve_candidates,
    roles_of,
)


def test_map_muscle_and_modality():
    assert map_muscle("chest", "pectorals") == "胸"
    assert map_muscle("upper legs", "glutes") == "臀"
    assert map_muscle("waist", "abs") == "核心"
    assert map_modality("strength") == "抗阻"
    assert map_modality("cardio") == "有氧"
    assert map_modality("plyometrics") == "HIIT"
    assert map_modality("yoga") == "灵活性"
    assert map_gear("dumbbell") == "哑铃"
    assert map_gear("cable") == "绳索"
    assert map_gear("body weight") == "自重"
    assert map_gear("leverage machine") == "固定器械"
    assert map_gear("band") == "弹力带与小器械"


def test_deadlift_roles():
    assert "腿" in map_roles("barbell deadlift", "背")
    assert "臀" in map_roles("barbell deadlift", "背")
    assert "背" in map_roles("barbell romanian deadlift", "腿")


def test_retrieve_candidates_respects_modality_and_injury():
    chest = retrieve_candidates(muscles=["胸"], modalities=["抗阻"], limit=20)
    assert chest
    assert all("胸" in (c.get("roles") or [c["muscle"]]) for c in chest)
    assert any(c.get("coach_core") for c in chest) or any("卧推" in c["name"] for c in chest)

    safe_legs = retrieve_candidates(muscles=["腿"], modalities=["抗阻"], injuries=["膝盖"], limit=20)
    joined = "".join(c["name"] for c in safe_legs)
    assert "深蹲" not in joined
    assert "跳跃" not in joined


def test_candidates_block_format():
    items = retrieve_candidates(muscles=["胸"], modalities=["抗阻"], limit=3)
    block = format_candidates_block(items)
    assert block.startswith("候选动作库：")
    assert "|" in block


def test_catalog_size_loaded():
    from app.exercises_catalog import EXERCISES_DATABASE, ensure_loaded

    ensure_loaded()
    assert len(EXERCISES_DATABASE) > 5000


def test_find_and_ban_smoke():
    # 排课不再做口语热词匹配
    assert find_exercises_in_text("今天杠铃卧推") == []
    assert is_banned_for_injuries("杠铃硬拉", ["腰"])
    assert not is_banned_for_injuries("哑铃卧推", ["腰"])


def test_catalog_mentions_for_memory_not_planning_hotwords():
    """库内子串命中只给档案/排除用；解剖标签不算动作。"""
    assert find_exercises_in_text("今天练腿，以杠铃深蹲为主") == []
    assert "划船(划船机)" in find_catalog_mentions_in_text("健身房没有划船机")
    assert not looks_like_exercise_name("股四头肌")
    assert looks_like_exercise_name("深蹲")


def test_retrieve_skips_anatomy_labels():
    cands = retrieve_candidates(muscles=["腿"], modalities=["抗阻"], focus=["股四头肌"], limit=20)
    names = [c["name"] for c in cands]
    assert "股四头肌" not in names
    assert any("深蹲" in n or "腿举" in n or "硬拉" in n for n in names)


def test_retrieve_shuffles_within_score_band():
    """同档候选应有随机性，不能每次锁死同一套。"""
    sets = []
    for _ in range(8):
        names = tuple(
            c["name"]
            for c in retrieve_candidates(muscles=["腿"], modalities=["抗阻"], limit=8)
        )
        sets.append(names)
    assert len(set(sets)) >= 2


def test_cleaned_high_risk_joint_stress_for_waist_and_shoulder():
    """Step 1: 背杠深蹲/俯身杠铃划船对腰高危；颈后推举/下拉对肩高危（不误伤颈后侧拉伸）。"""
    from app.exercises_catalog import EXERCISE_BY_NAME

    assert is_banned_for_injuries("杠铃深蹲", ["腰"])
    assert is_banned_for_injuries("杠铃前蹲", ["腰"])
    assert is_banned_for_injuries("杠铃全蹲", ["腰"])
    assert is_banned_for_injuries("俯身杠铃划船", ["腰"])
    assert is_banned_for_injuries("史密斯机颈后推举", ["肩"])
    assert is_banned_for_injuries("站姿颈后推举", ["肩"])
    assert EXERCISE_BY_NAME["颈后侧等长收缩"]["joint_stress"]["shoulder"] == "low"
    assert not is_banned_for_injuries("颈后侧等长收缩", ["肩"])

    leg_cands = retrieve_candidates(muscles=["腿"], modalities=["抗阻"], injuries=["腰"], limit=40)
    leg_names = {c["name"] for c in leg_cands}
    assert "杠铃深蹲" not in leg_names
    assert "杠铃前蹲" not in leg_names
    assert "杠铃全蹲" not in leg_names


def test_roles_of_short_names_containment_fallback():
    """历史简称/旧名应能回流肌群，避免 history_get_exercise_stats 按部位过滤空命中。"""
    assert "背" in roles_of("高位下拉")
    assert "背" in roles_of("杠铃划船")
    assert "背" in roles_of("坐姿划船")
    assert "肩" in roles_of("哑铃推举")
    # 优先 coach_core「坐姿哑铃推举」，勿粘到「哑铃推举深蹲」等异部位
    press = resolve_catalog_detail("哑铃推举")
    assert press is not None and press["muscle"] == "肩"
    assert resolve_catalog_detail("高位下拉") is not None
    assert resolve_catalog_detail("杠铃划船") is not None
    # modalities 共用同一解析入口
    assert "抗阻" in modalities_of("高位下拉")
    assert "抗阻" in modalities_of("杠铃划船")
    # 统计部位过滤：简称存档也能按背命中
    assert _stats_match_muscles("高位下拉", ["背"])
    assert _stats_match_muscles("杠铃划船", ["背"])
    assert not _stats_match_muscles("高位下拉", ["胸"])
