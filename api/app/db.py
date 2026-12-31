from __future__ import annotations

import json
from collections.abc import Generator
from pathlib import Path

from sqlalchemy import event, text
from sqlmodel import Session, SQLModel, create_engine, select

from app.config import settings

# Ensure sqlite folder exists
if settings.database_url.startswith("sqlite:///./"):
    db_path = settings.database_url.replace("sqlite:///./", "")
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)

_is_sqlite = settings.database_url.startswith("sqlite")
connect_args = (
    {"check_same_thread": False, "timeout": 15} if _is_sqlite else {}
)
_engine_kwargs: dict = {"connect_args": connect_args}
if not _is_sqlite:
    # Postgres 等：断连后自动探测，避免池里拿到死连接
    _engine_kwargs["pool_pre_ping"] = True
engine = create_engine(settings.database_url, **_engine_kwargs)


def apply_sqlite_pragmas(dbapi_connection) -> None:  # type: ignore[no-untyped-def]
    """SQLite 连接加固：WAL / FK / busy_timeout（单测可直接调用）。"""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA busy_timeout=15000")
    cursor.close()


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_connection, connection_record) -> None:  # type: ignore[no-untyped-def]
    # 以连接方言为准，避免误在 PG 连接上跑 PRAGMA；也方便单测挂载同函数
    dialect_name = getattr(getattr(connection_record, "dialect", None), "name", None)
    if dialect_name == "sqlite" or (_is_sqlite and dialect_name is None):
        apply_sqlite_pragmas(dbapi_connection)


# 后补 JSON 列若仍是 TEXT：空值按数组 / 对象 / NULL 升级。已是 jsonb（或 json）则跳过。
# 元组：(表, 列, 空文本要写成的 SQL；数组 []、对象 {}、可空对象 NULL)
_JSON_TEXT_PROMOTIONS: tuple[tuple[str, str, str], ...] = (
    ("chatturn", "card", "NULL"),
    ("chatturn", "suggestions", "'[]'::jsonb"),
    ("trainingsession", "insight_json", "NULL"),
    ("exercises", "joint_stress", "'{}'::jsonb"),
    ("exercises", "cues_zh", "'[]'::jsonb"),
    ("exercises", "common_mistakes_zh", "'[]'::jsonb"),
    ("exercises", "slot_roles", "'[]'::jsonb"),
    ("plan_exercises", "source_snippet", "NULL"),
    ("plan_exercises", "cues_zh", "'[]'::jsonb"),
    ("plan_exercises", "common_mistakes_zh", "'[]'::jsonb"),
    ("profile", "avoid_exercises", "'[]'::jsonb"),
    ("profile", "avoid_foods", "'[]'::jsonb"),
    ("plan_templates", "goal_tags", "'[]'::jsonb"),
    ("feedbackevent", "ai_diagnosis", "NULL"),
    ("studio_tasks", "transcript_json", "'{}'::jsonb"),
    ("studio_tasks", "draft_json", "'{}'::jsonb"),
    ("studio_tasks", "score", "'{}'::jsonb"),
    ("studio_tasks", "result_ref", "'{}'::jsonb"),
    ("form_check_tasks", "keyframes_json", "'[]'::jsonb"),
    ("form_check_tasks", "pose_summary_json", "'{}'::jsonb"),
    ("form_check_tasks", "metrics_json", "'{}'::jsonb"),
    ("form_check_tasks", "precheck_notes", "'[]'::jsonb"),
    ("form_check_tasks", "ai_diagnosis_json", "NULL"),
    ("body_measurements", "measurements_json", "'{}'::jsonb"),
    ("chatturn", "attachments_json", "NULL"),
    ("foods", "aliases", "'[]'::jsonb"),
    ("foods", "servings", "NULL"),
    ("meal_presets", "items_json", "'[]'::jsonb"),
)


def _promote_text_to_jsonb(conn) -> None:  # type: ignore[no-untyped-def]
    """后补列当初建成了 TEXT。Postgres 不会把 TEXT 当 JSON 反序列化，读出来是原始字符串。"""
    for table, column, empty_sql in _JSON_TEXT_PROMOTIONS:
        if not conn.execute(text("SELECT to_regclass(:name)"), {"name": table}).scalar():
            continue
        data_type = conn.execute(
            text(
                "SELECT data_type FROM information_schema.columns "
                "WHERE table_name = :table AND column_name = :column"
            ),
            {"table": table, "column": column},
        ).scalar()
        if data_type != "text":
            continue
        raw_rows = conn.execute(
            text(f"SELECT {column} FROM {table} WHERE {column} IS NOT NULL")
        ).fetchall()
        for (raw,) in raw_rows:
            body = str(raw).strip()
            if not body or body == "null":
                continue
            json.loads(body)
        conn.execute(
            text(
                f"ALTER TABLE {table} ALTER COLUMN {column} TYPE jsonb USING ("
                f"CASE WHEN {column} IS NULL OR btrim({column}) = '' OR btrim({column}) = 'null' "
                f"THEN {empty_sql} ELSE {column}::jsonb END)"
            )
        )


def _ensure_columns() -> None:
    """轻量补列：create_all 不会给已有表加新字段。"""
    patches = [
        ("trainingsetlog", "feeling", "VARCHAR"),
        ("exercisestats", "last_feeling", "VARCHAR"),
        ("exercisestats", "last_outcome", "VARCHAR"),
        ("exercisestats", "estimate_1rm", "REAL"),
        ("exercisestats", "best_estimate_1rm", "REAL"),
        ("exercisestats", "recent_1rm_samples", "TEXT"),
        ("trainingsession", "total_volume", "REAL"),
        ("trainingsession", "session_outcome", "VARCHAR"),
        ("trainingsession", "summary", "TEXT"),
        ("trainingsession", "insight_json", "TEXT"),
        ("trainingsession", "duration_minutes", "INTEGER"),
        ("trainingsession", "duration_source", "VARCHAR"),
        ("trainingsession", "duration_seconds", "INTEGER"),
        ("trainingsession", "timer_started_at", "TIMESTAMP"),
        ("trainingsession", "plan_template_id", "VARCHAR"),
        ("trainingsession", "plan_block_id", "INTEGER"),
        ("trainingsession", "plan_type", "VARCHAR"),
        ("trainingsetlog", "exercise_order", "INTEGER"),
        ("trainingsetlog", "is_warmup", "BOOLEAN"),
        ("profile", "height_cm", "REAL"),
        ("profile", "target_weight_kg", "REAL"),
        ("profile", "gender", "VARCHAR"),
        ("profile", "birth_date", "VARCHAR"),
        ("profile", "activity_level", "VARCHAR"),
        ("profile", "session_minutes", "INTEGER DEFAULT 45"),
        ("profile", "avoid_exercises", "TEXT"),
        ("profile", "avoid_foods", "TEXT"),
        ("profile", "user_id", "INTEGER"),
        ("trainingsession", "user_id", "INTEGER"),
        ("activechat", "user_id", "INTEGER"),
        ("activechat", "mode", "VARCHAR"),
        ("activechat", "context_session_id", "INTEGER"),
        ("chatturn", "user_id", "INTEGER"),
        ("profilehistory", "user_id", "INTEGER"),
        ("exercisestats", "user_id", "INTEGER"),
        ("chatturn", "conversation_id", "VARCHAR"),
        ("chatturn", "card", "TEXT"),
        ("chatturn", "suggestions", "TEXT"),
        ("chatturn", "attachments_json", "TEXT"),
        ("chatturn", "trace_id", "INTEGER"),
        # A0 enriched exercise columns
        ("exercises", "sub_region", "VARCHAR"),
        ("exercises", "movement_pattern", "VARCHAR"),
        ("exercises", "joint_stress", "TEXT"),
        ("exercises", "cues_zh", "TEXT"),
        ("exercises", "common_mistakes_zh", "TEXT"),
        ("exercises", "is_valid_exercise", "BOOLEAN"),
        ("exercises", "needs_review", "BOOLEAN"),
        ("exercises", "updated_at", "TIMESTAMP"),
        # 计划槽位角色（与 roles 肌群列表独立）
        ("exercises", "slot_roles", "TEXT"),
        # 周跟练 + 计划场景标签 + 动作行目标肌群 / 拆解溯源
        ("profile", "active_plan_id", "VARCHAR"),
        ("profile", "active_plan_started_at", "TIMESTAMP"),
        ("plan_templates", "scene_tag", "VARCHAR"),
        ("plan_templates", "goal_tags", "TEXT"),
        ("plan_templates", "audience", "VARCHAR DEFAULT '通用'"),
        ("plan_templates", "owner_user_id", "INTEGER"),
        ("plan_exercises", "target_muscle", "VARCHAR"),
        ("plan_exercises", "source_kind", "VARCHAR"),
        ("plan_exercises", "match_confidence", "REAL"),
        ("plan_exercises", "source_snippet", "TEXT"),
        ("plan_exercises", "rest_sec", "INTEGER DEFAULT 90"),
        ("plan_exercises", "demo_url", "VARCHAR"),
        ("plan_exercises", "demo_cover_url", "VARCHAR"),
        ("plan_exercises", "highlight_url", "VARCHAR"),
        ("plan_exercises", "highlight_cover_url", "VARCHAR"),
        ("plan_exercises", "cues_zh", "TEXT"),
        ("plan_exercises", "common_mistakes_zh", "TEXT"),
        ("trainingsetlog", "completed_at", "TIMESTAMP"),
        ("trainingsetlog", "exercise_id", "VARCHAR"),
        ("feedbackevent", "ai_diagnosis", "TEXT"),
        # PendingMemory：用户隔离 + 会话溯源 + 状态机（拒绝不硬删）
        ("pendingmemory", "user_id", "INTEGER"),
        ("pendingmemory", "conversation_id", "VARCHAR"),
        ("pendingmemory", "status", "VARCHAR"),
        # FormCheck：客户端声明机位（兼容旧行 NULL → 自动检测兜底）
        ("form_check_tasks", "camera_view", "VARCHAR"),
        ("form_check_tasks", "skip_mismatch_check", "BOOLEAN"),
        ("form_check_tasks", "suggested_mode", "VARCHAR"),
        ("form_check_tasks", "suggested_reason", "VARCHAR"),
        # 二期营养：画像自定义饮食目标覆盖列
        ("profile", "custom_calorie_target", "INTEGER"),
        ("profile", "custom_protein_target_g", "INTEGER"),
        ("profile", "custom_carbs_target_g", "INTEGER"),
        ("profile", "custom_fat_target_g", "INTEGER"),
        ("profile", "custom_water_target_ml", "INTEGER"),
        # 二期营养：日常份量单位 JSON
        ("foods", "servings", "TEXT"),
    ]
    url = settings.database_url

    def _patch_type(table: str, column: str, coltype: str) -> str:
        if column in {"is_warmup", "skip_mismatch_check", "is_customized", "is_core"}:
            # SQLite 用 0；Postgres 必须用 FALSE，不能写 DEFAULT 0
            return "BOOLEAN DEFAULT 0" if url.startswith("sqlite") else "BOOLEAN DEFAULT FALSE"
        if not url.startswith("sqlite") and (table, column) in {
            ("chatturn", "card"),
            ("chatturn", "suggestions"),
            ("trainingsession", "insight_json"),
            ("profile", "avoid_exercises"),
            ("profile", "avoid_foods"),
            ("chatturn", "attachments_json"),
            ("exercises", "joint_stress"),
            ("exercises", "cues_zh"),
            ("exercises", "common_mistakes_zh"),
            ("exercises", "slot_roles"),
            ("plan_templates", "goal_tags"),
            ("plan_exercises", "source_snippet"),
            ("plan_exercises", "cues_zh"),
            ("plan_exercises", "common_mistakes_zh"),
            ("studio_tasks", "transcript_json"),
            ("studio_tasks", "draft_json"),
            ("studio_tasks", "score"),
            ("studio_tasks", "result_ref"),
            ("feedbackevent", "ai_diagnosis"),
            ("foods", "aliases"),
            ("foods", "servings"),
            ("meal_presets", "items_json"),
        }:
            return "JSONB"
        return coltype

    with engine.begin() as conn:
        if url.startswith("sqlite"):
            for table, column, coltype in patches:
                rows = conn.execute(text(f"PRAGMA table_info({table})")).fetchall()
                existing = {r[1] for r in rows}
                if column not in existing and rows:
                    conn.execute(
                        text(
                            f"ALTER TABLE {table} ADD COLUMN {column} {_patch_type(table, column, coltype)}"
                        )
                    )
            _ensure_exercisestats_non_unique(conn, is_sqlite=True)
            _ensure_profile_user_id_unique(conn, is_sqlite=True)
            _ensure_conv_summary_scope_unique(conn, is_sqlite=True)
            return
        # Postgres：已有库补列；表还不存在时跳过（create_all 会带上新字段）
        for table, column, coltype in patches:
            exists = conn.execute(
                text("SELECT to_regclass(:name)"),
                {"name": table},
            ).scalar()
            if not exists:
                continue
            conn.execute(
                text(
                    f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {_patch_type(table, column, coltype)}"
                )
            )
        # 身高体重/单次时长可空：引导未选时不写死默认值
        if conn.execute(text("SELECT to_regclass(:name)"), {"name": "profile"}).scalar():
            conn.execute(text("ALTER TABLE profile ALTER COLUMN weight_kg DROP NOT NULL"))
            conn.execute(text("ALTER TABLE profile ALTER COLUMN height_cm DROP NOT NULL"))
            conn.execute(text("ALTER TABLE profile ALTER COLUMN session_minutes DROP NOT NULL"))
        _promote_text_to_jsonb(conn)
        _ensure_exercisestats_non_unique(conn, is_sqlite=False)
        _ensure_profile_user_id_unique(conn, is_sqlite=False)
        _ensure_conv_summary_scope_unique(conn, is_sqlite=False)


def _ensure_profile_user_id_unique(conn, *, is_sqlite: bool) -> None:  # type: ignore[no-untyped-def]
    """为老库补齐 profile(user_id) 部分唯一索引（忽略 NULL），防止并发建档写双份。"""
    import logging

    if is_sqlite:
        rows = conn.execute(text("PRAGMA table_info(profile)")).fetchall()
        if not rows or "user_id" not in {r[1] for r in rows}:
            return
    else:
        if not conn.execute(text("SELECT to_regclass(:name)"), {"name": "profile"}).scalar():
            return
    try:
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_profile_user_id "
                "ON profile (user_id) WHERE user_id IS NOT NULL"
            )
        )
    except Exception as exc:  # noqa: BLE001
        logging.getLogger("gym.db").warning("create uq_profile_user_id skipped: %s", exc)


def _ensure_conv_summary_scope_unique(conn, *, is_sqlite: bool) -> None:  # type: ignore[no-untyped-def]
    """存量表幂等补齐 conversation_summaries 联合唯一索引。"""
    import logging

    if is_sqlite:
        rows = conn.execute(text("PRAGMA table_info(conversation_summaries)")).fetchall()
        if not rows:
            return
    else:
        if not conn.execute(text("SELECT to_regclass(:name)"), {"name": "conversation_summaries"}).scalar():
            return
    try:
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_conv_summary_scope "
                "ON conversation_summaries(user_id, conversation_id, session_day)"
            )
        )
    except Exception as exc:  # noqa: BLE001
        logging.getLogger("gym.db").warning("create uq_conv_summary_scope skipped: %s", exc)


def _ensure_exercisestats_non_unique(conn, *, is_sqlite: bool) -> None:  # type: ignore[no-untyped-def]
    """早期单用户建表给 exercisestats.exercise_name 加了全局唯一索引，多用户同动作统计会冲突；幂等降级为普通索引。"""
    if is_sqlite:
        idx_rows = conn.execute(text("PRAGMA index_list('exercisestats')")).fetchall()
        for row in idx_rows:
            idx_name = row[1]
            is_unique = bool(row[2])
            if idx_name == "ix_exercisestats_exercise_name" and is_unique:
                conn.execute(text("DROP INDEX IF EXISTS ix_exercisestats_exercise_name"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_exercisestats_exercise_name ON exercisestats (exercise_name)"))
                break
        return
    if not conn.execute(text("SELECT to_regclass(:name)"), {"name": "exercisestats"}).scalar():
        return
    idx_def = conn.execute(
        text(
            "SELECT indexdef FROM pg_indexes "
            "WHERE tablename = 'exercisestats' AND indexname = 'ix_exercisestats_exercise_name'"
        )
    ).scalar()
    if idx_def and "UNIQUE" in str(idx_def).upper():
        conn.execute(text("DROP INDEX IF EXISTS ix_exercisestats_exercise_name"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_exercisestats_exercise_name ON exercisestats (exercise_name)"))


def _backfill_slot_roles() -> None:
    """只给空的 slot_roles 预填启发式默认值，不覆盖后台已编辑内容。"""
    from app.models import Exercise
    from app.slot_roles import infer_slot_roles, normalize_slot_roles

    with Session(engine) as session:
        rows = session.exec(select(Exercise)).all()
        changed = 0
        for ex in rows:
            if normalize_slot_roles(ex.slot_roles):
                continue
            inferred = infer_slot_roles(
                movement_pattern=ex.movement_pattern,
                gear=ex.gear,
                modality=ex.modality,
                coach_core=bool(ex.coach_core),
                name=ex.name_zh,
                muscle=ex.muscle,
            )
            if not inferred:
                continue
            ex.slot_roles = inferred
            session.add(ex)
            changed += 1
        if changed:
            session.commit()


def _migrate_taxonomy_v2() -> None:
    """将旧 4 类器械 / 7 类部位（臀归腿）幂等升级为统一 9 器械 + 8 部位。"""
    from app.exercise_mapping import map_gear
    from app.models import Exercise
    from app.taxonomy import CANONICAL_GEARS

    gear_set = set(CANONICAL_GEARS)
    with Session(engine) as session:
        rows = session.exec(select(Exercise)).all()
        changed = 0
        for ex in rows:
            dirty = False
            # 1) 臀独立出腿
            target_l = (ex.target or "").strip().lower()
            if (target_l in ("glutes", "abductors") or ex.sub_region == "臀部") and ex.muscle == "腿":
                ex.muscle = "臀"
                roles = [str(r) for r in (ex.roles or []) if r]
                if "臀" not in roles:
                    ex.roles = ["臀"] + roles
                dirty = True
            elif target_l == "levator scapulae" and ex.muscle == "肩":
                ex.muscle = "全身"
                dirty = True
            # 2) 旧 4 器械升级为 9 器械
            cur_gear = (ex.gear or "").strip()
            if cur_gear not in gear_set:
                ex.gear = map_gear(ex.equipment, name=ex.name_zh)
                dirty = True
            # 3) 靶区微调归一化
            if ex.sub_region == "臀部":
                ex.sub_region = "臀大肌(丰满)"
                dirty = True
            elif ex.sub_region in ("上腹/腹直肌", "下腹"):
                ex.sub_region = "腹直肌(上/下腹)"
                dirty = True
            if dirty:
                session.add(ex)
                changed += 1
        if changed:
            session.commit()


def _migrate_joint_stress_high_risk() -> None:
    """幂等修正底库明显标偏低的腰/肩高危动作压力（双机拉代码重启自动同步，不覆盖后台其他字段）。"""
    from app.exercise_mapping import patch_high_risk_joint_stress
    from app.models import Exercise

    with Session(engine) as session:
        rows = session.exec(select(Exercise)).all()
        changed = 0
        for ex in rows:
            patched, dirty = patch_high_risk_joint_stress(
                ex.name_zh, ex.name_en, ex.joint_stress
            )
            if dirty:
                ex.joint_stress = patched
                session.add(ex)
                changed += 1
        if changed:
            session.commit()


def _migrate_cardio_modalities() -> None:
    """幂等对齐常用燃脂自重动作（如登山跑/高抬腿跑）的 modality 与 coach_core。"""
    from sqlmodel import col
    from app.models import Exercise

    targets = {"登山跑": ("有氧", True), "高抬腿跑": ("有氧", True)}
    with Session(engine) as session:
        rows = session.exec(select(Exercise).where(col(Exercise.name_zh).in_(list(targets)))).all()
        changed = 0
        for ex in rows:
            want_mod, want_core = targets.get(ex.name_zh or "", (None, None))
            dirty = False
            if want_mod and ex.modality != want_mod:
                ex.modality = want_mod
                dirty = True
            if want_core is not None and bool(ex.coach_core) != want_core:
                ex.coach_core = want_core
                dirty = True
            if dirty:
                session.add(ex)
                changed += 1
        if changed:
            session.commit()


def _migrate_chest_slot_roles() -> None:
    """幂等修正胸部夹胸/飞鸟(isolation)与胸部双杠臂屈伸(main/assist)的倒置 slot_roles。"""
    from app.exercise_mapping import patch_chest_slot_roles
    from app.models import Exercise

    with Session(engine) as session:
        rows = session.exec(select(Exercise).where(Exercise.muscle == "胸")).all()
        changed = 0
        for ex in rows:
            new_pat, new_roles, dirty = patch_chest_slot_roles(
                ex.name_zh, ex.name_en, ex.muscle, ex.movement_pattern, ex.slot_roles
            )
            if dirty:
                ex.slot_roles = new_roles
                if new_pat != ex.movement_pattern:
                    ex.movement_pattern = new_pat
                session.add(ex)
                changed += 1
        if changed:
            session.commit()


def _migrate_lower_isolation_slot_roles() -> None:
    """幂等修正下肢腿屈伸/腿弯举/提踵/髋外展内收的倒置 slot_roles → isolation。"""
    from sqlmodel import col
    from app.exercise_mapping import patch_lower_isolation_slot_roles
    from app.models import Exercise

    with Session(engine) as session:
        rows = session.exec(select(Exercise).where(col(Exercise.muscle).in_(["腿", "臀"]))).all()
        changed = 0
        for ex in rows:
            new_pat, new_roles, dirty = patch_lower_isolation_slot_roles(
                ex.name_zh, ex.name_en, ex.muscle, ex.movement_pattern, ex.slot_roles
            )
            if dirty:
                ex.slot_roles = new_roles
                if new_pat != ex.movement_pattern:
                    ex.movement_pattern = new_pat
                session.add(ex)
                changed += 1
        if changed:
            session.commit()


def _migrate_back_isolation_slot_roles() -> None:
    """幂等修正背部直臂下拉/上拉等单关节肩伸的倒置 slot_roles → isolation。"""
    from app.exercise_mapping import patch_back_isolation_slot_roles
    from app.models import Exercise

    with Session(engine) as session:
        rows = session.exec(select(Exercise).where(Exercise.muscle == "背")).all()
        changed = 0
        for ex in rows:
            new_pat, new_roles, dirty = patch_back_isolation_slot_roles(
                ex.name_zh, ex.name_en, ex.muscle, ex.movement_pattern, ex.slot_roles
            )
            if dirty:
                ex.slot_roles = new_roles
                if new_pat != ex.movement_pattern:
                    ex.movement_pattern = new_pat
                session.add(ex)
                changed += 1
        if changed:
            session.commit()


def _migrate_shoulder_accessory_slot_roles() -> None:
    """幂等修正肩/上背面拉、耸肩、反向飞鸟、肩内外旋、YTW 等辅助孤立的倒置 slot_roles。"""
    from sqlmodel import col
    from app.exercise_mapping import patch_shoulder_accessory_slot_roles
    from app.models import Exercise

    with Session(engine) as session:
        rows = session.exec(select(Exercise).where(col(Exercise.muscle).in_(["肩", "背"]))).all()
        changed = 0
        for ex in rows:
            new_pat, new_roles, dirty = patch_shoulder_accessory_slot_roles(
                ex.name_zh, ex.name_en, ex.muscle, ex.movement_pattern, ex.slot_roles
            )
            if dirty:
                ex.slot_roles = new_roles
                if new_pat != ex.movement_pattern:
                    ex.movement_pattern = new_pat
                session.add(ex)
                changed += 1
        if changed:
            session.commit()


def _align_cross_machine_exercise_names() -> None:
    """按稳定 SKU id 对齐跨机中文名。本地 gym.db 不入仓，另一台已改名时本机仍可能是旧名。

    只在当前 name_zh 仍是已核对的旧名时改写；目标名已被别的动作占用则报错。
    旧名写入 published 别名，打卡/统计/计划行里的旧中文名一并改到新名。
    """
    from app.models import Exercise, ExerciseAlias, ExerciseStats, PlanExercise, TrainingSetLog, utcnow

    # id → (旧名, 新名)。id 与旧名均已查本机 gym.db；新名与后续 coach_core 迁移名单一致。
    renames: tuple[tuple[str, str, str], ...] = (
        ("0770", "史密斯深蹲", "史密斯机深蹲"),
        ("0289", "平板哑铃卧推", "哑铃卧推"),
        ("0599", "坐姿腿弯举", "器械坐姿腿弯举"),
        ("0585", "坐姿腿屈伸", "器械腿屈伸"),
        ("0085", "罗马尼亚硬拉", "杠铃罗马尼亚硬拉"),
        ("0198", "高位下拉", "绳索下拉"),
    )
    # 0585 历经 坐姿腿屈伸 → 杠杆腿屈伸 → 器械腿屈伸，两档旧名都要保别名兼容
    extra_aliases: dict[str, tuple[str, ...]] = {
        "0585": ("坐姿腿屈伸", "杠杆腿屈伸"),
    }
    with Session(engine) as session:
        changed = 0
        now = utcnow()
        for eid, old_zh, new_zh in renames:
            ex = session.get(Exercise, eid)
            if ex is None or not bool(ex.is_valid_exercise):
                continue
            current = str(ex.name_zh or "").strip()

            def _ensure_alias(alias: str) -> bool:
                if not alias or alias == new_zh:
                    return False
                hit = session.exec(
                    select(ExerciseAlias).where(
                        ExerciseAlias.exercise_id == eid,
                        ExerciseAlias.alias == alias,
                    )
                ).first()
                if hit is not None:
                    return False
                session.add(ExerciseAlias(exercise_id=eid, alias=alias, status="published"))
                return True

            if current == new_zh:
                # 已对齐时仍幂等补齐 0585 历史别名（坐姿/杠杆）
                for alias in extra_aliases.get(eid, ()):
                    if _ensure_alias(alias):
                        changed += 1
                continue
            if current != old_zh:
                continue
            clash = session.exec(
                select(Exercise).where(Exercise.name_zh == new_zh, Exercise.id != eid)
            ).first()
            if clash is not None:
                raise RuntimeError(
                    f"_align_cross_machine_exercise_names: {new_zh} 已被 {clash.id} 占用，拒绝改名 {eid}"
                )
            _ensure_alias(old_zh)
            for alias in extra_aliases.get(eid, ()):
                _ensure_alias(alias)
            ex.name_zh = new_zh
            ex.updated_at = now
            session.add(ex)
            for row in session.exec(select(TrainingSetLog).where(TrainingSetLog.exercise_id == eid)).all():
                if str(row.exercise_name or "").strip() == old_zh:
                    row.exercise_name = new_zh
                    session.add(row)
            for row in session.exec(select(TrainingSetLog).where(TrainingSetLog.exercise_name == old_zh)).all():
                if not row.exercise_id or str(row.exercise_id) == eid:
                    row.exercise_name = new_zh
                    row.exercise_id = row.exercise_id or eid
                    session.add(row)
            for row in session.exec(select(ExerciseStats).where(ExerciseStats.exercise_name == old_zh)).all():
                target_q = select(ExerciseStats).where(ExerciseStats.exercise_name == new_zh)
                if row.user_id is None:
                    target_q = target_q.where(ExerciseStats.user_id == None)  # noqa: E711
                else:
                    target_q = target_q.where(ExerciseStats.user_id == row.user_id)
                existing_target = session.exec(target_q).first()
                if existing_target is not None:
                    # 同用户已有新名统计行时合并而非制造重复行
                    if row.best_weight is not None and (
                        existing_target.best_weight is None or row.best_weight > existing_target.best_weight
                    ):
                        existing_target.best_weight = row.best_weight
                    if row.best_estimate_1rm is not None and (
                        existing_target.best_estimate_1rm is None
                        or row.best_estimate_1rm > existing_target.best_estimate_1rm
                    ):
                        existing_target.best_estimate_1rm = row.best_estimate_1rm
                    if row.updated_at and (
                        not existing_target.updated_at or row.updated_at > existing_target.updated_at
                    ):
                        existing_target.last_weight = row.last_weight
                        existing_target.last_reps = row.last_reps
                        existing_target.last_feeling = row.last_feeling
                        existing_target.last_outcome = row.last_outcome
                        existing_target.trend = row.trend
                        existing_target.estimate_1rm = row.estimate_1rm
                        existing_target.recent_1rm_samples = row.recent_1rm_samples
                        existing_target.updated_at = row.updated_at
                    session.add(existing_target)
                    session.delete(row)
                else:
                    row.exercise_name = new_zh
                    session.add(row)
            for row in session.exec(
                select(PlanExercise).where(
                    (PlanExercise.exercise_id == eid) | (PlanExercise.exercise_name == old_zh)
                )
            ).all():
                if str(row.exercise_name or "").strip() in ("", old_zh):
                    row.exercise_name = new_zh
                    row.exercise_id = row.exercise_id or eid
                    session.add(row)
            changed += 1
        if changed:
            session.commit()


def _migrate_leverage_machine_names() -> None:
    """幂等：固定器械中「杠杆*」→「器械*」，旧名写入别名并同步收藏。

    仅扫 gear==固定器械 且 name_zh 以「杠杆」开头；不改杠铃/自重等同前缀项。
    规则：杠杆式xxx→器械xxx；其余杠杆xxx→器械xxx。
    仅跨器械撞名（目标名已被非固定器械占用）才跳过；同为固定器械的同名变体允许一起改。
    """
    from sqlmodel import col
    from app.models import Exercise, ExerciseAlias, MyExercise, utcnow

    with Session(engine) as session:
        if session.exec(select(Exercise.id).limit(1)).first() is None:
            return
        rows = session.exec(
            select(Exercise).where(
                Exercise.gear == "固定器械",
                col(Exercise.name_zh).like("杠杆%"),
            )
        ).all()
        if not rows:
            return
        changed = 0
        now = utcnow()
        for ex in rows:
            if not bool(ex.is_valid_exercise):
                continue
            old_name = str(ex.name_zh or "").strip()
            if not old_name.startswith("杠杆"):
                continue
            if old_name.startswith("杠杆式"):
                new_name = "器械" + old_name[len("杠杆式") :]
            else:
                new_name = "器械" + old_name[len("杠杆") :]
            if not new_name or new_name == old_name:
                continue
            clash = session.exec(
                select(Exercise).where(Exercise.name_zh == new_name, Exercise.id != ex.id)
            ).first()
            # 同为固定器械的同名变体允许并存改名；仅跨器械撞名才跳过
            if clash is not None and str(clash.gear or "").strip() != "固定器械":
                continue
            alias_hit = session.exec(
                select(ExerciseAlias).where(
                    ExerciseAlias.exercise_id == ex.id,
                    ExerciseAlias.alias == old_name,
                )
            ).first()
            if alias_hit is None:
                # 与目录/检索 SSOT 一致：仅 published 别名会被加载
                session.add(
                    ExerciseAlias(exercise_id=ex.id, alias=old_name, status="published")
                )
            for row in session.exec(select(MyExercise).where(MyExercise.name == old_name)).all():
                exists_new = session.exec(
                    select(MyExercise).where(MyExercise.name == new_name)
                ).first()
                if exists_new is not None:
                    continue
                row.name = new_name
                session.add(row)
            ex.name_zh = new_name
            ex.updated_at = now
            session.add(ex)
            changed += 1
        # 0585：无论本轮是否刚改名，幂等补齐坐姿/杠杆两档历史别名
        ex_0585 = session.get(Exercise, "0585")
        if ex_0585 is not None and str(ex_0585.name_zh or "").strip() == "器械腿屈伸":
            for alias in ("坐姿腿屈伸", "杠杆腿屈伸"):
                hit = session.exec(
                    select(ExerciseAlias).where(
                        ExerciseAlias.exercise_id == "0585",
                        ExerciseAlias.alias == alias,
                    )
                ).first()
                if hit is None:
                    session.add(
                        ExerciseAlias(exercise_id="0585", alias=alias, status="published")
                    )
                    changed += 1
        if changed:
            session.commit()
            try:
                from app.exercises_catalog import reload_catalog

                reload_catalog()
            except Exception:
                pass


def _migrate_classic_coach_core_labels() -> None:
    """幂等修正错标 coach_core / 主部位：脏变式降级，高频常见项补标。

    名单中的 name_zh 必须先查实库精确存在（见 AGENTS.md 反硬编码 / anti-hardcode.mdc）。
    跨机注意：本地 `api/data/gym.db` 不入仓；拉代码后靠 `init_db` 启动迁移自动对齐。
    """
    from sqlmodel import col
    from app.models import Exercise

    # 脏/生僻项降级（已核对 name_zh 存在）
    demote = {
        "反向卷腹变式二",
        "反向卷腹变式三",
        "器械椅式深蹲",
        "杠铃挂链深蹲",
        "史密斯机弗兰肯斯坦深蹲",
        "弗兰肯斯坦深蹲",
        "滑车哈克深蹲",
    }
    # name_zh → (want_core, want_muscle|None, ensure_roles)；全部已核对库内精确命中
    promote: dict[str, tuple[bool, str | None, list[str]]] = {
        "哈克深蹲": (True, "腿", ["腿"]),
        "水平腿举": (True, "腿", ["腿"]),
        "坐姿腿举": (True, "腿", ["腿"]),
        "杠铃深蹲": (True, "腿", ["腿"]),
        "史密斯机深蹲": (True, "腿", ["腿", "臀"]),
        "哑铃高脚杯深蹲": (True, "腿", ["腿"]),
        "杠铃罗马尼亚硬拉": (True, "腿", ["腿", "臀", "背"]),
        "器械坐姿腿弯举": (True, "腿", ["腿"]),
        "器械腿屈伸": (True, "腿", ["腿"]),
        "反向卷腹": (True, "核心", ["核心"]),
        "死虫式": (True, "核心", ["核心"]),
        "平板杠铃卧推": (True, "胸", ["胸", "臂"]),
        "上斜哑铃卧推": (True, "胸", ["胸", "臂"]),
        "哑铃卧推": (True, "胸", ["胸", "臂"]),
        "上斜杠铃卧推": (True, "胸", ["胸", "臂"]),
        "俯身杠铃划船": (True, "背", ["背", "臂"]),
        "坐姿绳索划船": (True, "背", ["背", "臂"]),
        "引体向上": (True, "背", ["背", "臂"]),
        "绳索下拉": (True, "背", ["背", "臂"]),
        "坐姿哑铃推举": (True, "肩", ["肩", "臂"]),
        "哑铃侧平举": (True, "肩", ["肩"]),
        "绳索下压": (True, "臂", ["臂"]),
    }
    names = list(demote | set(promote.keys()))
    with Session(engine) as session:
        if session.exec(select(Exercise.id).limit(1)).first() is None:
            return
        rows = session.exec(select(Exercise).where(col(Exercise.name_zh).in_(names))).all()
        found = {str(ex.name_zh or "").strip() for ex in rows if bool(ex.is_valid_exercise)}
        missing = sorted(set(names) - found)
        if missing:
            import logging

            logging.getLogger("gym.db").warning(
                "_migrate_classic_coach_core_labels: 部分预设动作未在有效动作库命中，已跳过: %s",
                ", ".join(missing),
            )
        changed = 0
        for ex in rows:
            if not bool(ex.is_valid_exercise):
                continue
            dirty = False
            zh = str(ex.name_zh or "").strip()
            if zh in demote and bool(ex.coach_core):
                ex.coach_core = False
                dirty = True
            if zh in promote:
                want_core, want_muscle, ensure_roles = promote[zh]
                if bool(ex.coach_core) != want_core:
                    ex.coach_core = want_core
                    dirty = True
                if want_muscle and ex.muscle != want_muscle:
                    ex.muscle = want_muscle
                    dirty = True
                roles = [str(r) for r in (ex.roles or []) if r]
                merged = list(dict.fromkeys([*(ensure_roles or []), *roles]))
                if merged != roles:
                    ex.roles = merged
                    dirty = True
            if dirty:
                session.add(ex)
                changed += 1
        if changed:
            session.commit()


def _backfill_plan_template_substance() -> None:
    """幂等回填计划实质字段。

    - goal_tags 空时按旧 scene_tag 温和推导；种子计划另补默认目标。
    - audience 仅当为 None/空串时按旧 scene_tag 回填；已有值（含「通用」）绝不覆盖。
    """
    from app.models import PlanTemplate

    scene_to_goals = {
        "增肌专项": ["增肌"],
        "减脂塑形": ["减脂"],
    }
    scene_to_audience = {
        "女性专项": "女性优先",
        "男性专项": "男性优先",
    }
    seed_default_goals = {
        "three-split-classic": ["增肌", "力量"],
        "five-split-classic": ["增肌"],
    }

    with Session(engine) as session:
        rows = session.exec(select(PlanTemplate)).all()
        changed = 0
        for tpl in rows:
            dirty = False
            scene = str(getattr(tpl, "scene_tag", None) or "").strip()
            goals = [str(g).strip() for g in (getattr(tpl, "goal_tags", None) or []) if str(g).strip()]
            if not goals and scene in scene_to_goals:
                tpl.goal_tags = list(scene_to_goals[scene])
                goals = list(tpl.goal_tags)
                dirty = True
            seed_goals = seed_default_goals.get(str(tpl.id or ""))
            if seed_goals and not goals:
                tpl.goal_tags = list(seed_goals)
                dirty = True
            raw_aud = getattr(tpl, "audience", None)
            audience = str(raw_aud).strip() if raw_aud is not None else ""
            if not audience:
                if scene in scene_to_audience:
                    tpl.audience = scene_to_audience[scene]
                else:
                    tpl.audience = "通用"
                dirty = True
            if dirty:
                session.add(tpl)
                changed += 1
        if changed:
            session.commit()


def _food_seed_float_eq(a: float | None, b: float | None) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return abs(float(a) - float(b)) < 1e-6


def _food_seed_aliases_eq(existing: object, expected: list[str]) -> bool:
    cur = existing if isinstance(existing, list) else []
    return [str(x).strip() for x in cur if str(x).strip()] == expected


def seed_foods_from_json(db: Session, *, seed_path: Path | None = None) -> dict[str, int]:
    """按 food_code 幂等增量导入 api/assets/foods_seed.json。

    - 缺失条目一律补插（不只在空表时导入）；
    - 已有且 is_customized=True 的行绝不覆盖；
    - 已有非定制行：仅当种子字段（含 servings）与库内现值确有差异时才写库并计入 updated；
    - 二次重启同内容 → inserted=0 且 updated=0（0 次 DB 写入）；
    - 写库后热清进程内搜索缓存，确保新补食物立即可搜。
    """
    from app.models import Food, utcnow
    from app.services.food_servings import (
        infer_default_servings,
        normalize_servings,
        servings_equal,
    )

    path = seed_path or (Path(__file__).resolve().parent.parent / "assets" / "foods_seed.json")
    if not path.exists():
        return {"inserted": 0, "updated": 0, "skipped_customized": 0, "total": 0}

    payload = json.loads(path.read_text(encoding="utf-8"))
    items = payload.get("items") if isinstance(payload, dict) else payload
    if not isinstance(items, list) or not items:
        return {"inserted": 0, "updated": 0, "skipped_customized": 0, "total": 0}

    existing_rows = list(db.exec(select(Food)).all())
    by_code = {str(r.food_code): r for r in existing_rows if r.food_code}

    inserted = 0
    updated = 0
    skipped_customized = 0
    now = utcnow()

    for raw in items:
        if not isinstance(raw, dict):
            continue
        code = str(raw.get("food_code") or "").strip()
        name_zh = str(raw.get("name_zh") or "").strip()
        if not code or not name_zh:
            continue
        aliases = raw.get("aliases") if isinstance(raw.get("aliases"), list) else []
        aliases_clean = [str(a).strip() for a in aliases if str(a).strip()]
        category = str(raw.get("category") or "").strip()
        cook_state = str(raw.get("cook_state") or "raw").strip() or "raw"
        source = str(raw.get("source") or "cn_v6").strip() or "cn_v6"
        icon_key = str(raw.get("icon_key") or "cooking").strip() or "cooking"
        is_core = bool(raw.get("is_core"))
        try:
            kcal = float(raw.get("kcal") if raw.get("kcal") is not None else 0)
            protein_g = float(raw.get("protein_g") if raw.get("protein_g") is not None else 0)
            carb_g = float(raw.get("carb_g") if raw.get("carb_g") is not None else 0)
            fat_g = float(raw.get("fat_g") if raw.get("fat_g") is not None else 0)
        except (TypeError, ValueError):
            continue

        def _opt_float(key: str) -> float | None:
            v = raw.get(key)
            if v is None or v == "":
                return None
            try:
                return float(v)
            except (TypeError, ValueError):
                return None

        fiber_g = _opt_float("fiber_g")
        gi = _opt_float("gi")
        sodium_mg = _opt_float("sodium_mg")
        servings = normalize_servings(raw.get("servings"))
        if servings is None:
            servings = infer_default_servings(name_zh, category, cook_state=cook_state)

        row = by_code.get(code)
        if row is not None:
            if bool(getattr(row, "is_customized", False)):
                skipped_customized += 1
                continue
            # 种子字段含 servings（food_code 为键不计入）
            unchanged = (
                (row.name_zh or "") == name_zh
                and _food_seed_aliases_eq(row.aliases, aliases_clean)
                and (row.category or "") == category
                and (row.cook_state or "") == cook_state
                and _food_seed_float_eq(row.kcal, kcal)
                and _food_seed_float_eq(row.protein_g, protein_g)
                and _food_seed_float_eq(row.carb_g, carb_g)
                and _food_seed_float_eq(row.fat_g, fat_g)
                and _food_seed_float_eq(row.fiber_g, fiber_g)
                and _food_seed_float_eq(row.gi, gi)
                and _food_seed_float_eq(row.sodium_mg, sodium_mg)
                and bool(row.is_core) == is_core
                and (row.icon_key or "") == icon_key
                and (row.source or "") == source
                and servings_equal(getattr(row, "servings", None), servings)
            )
            if unchanged:
                continue
            row.name_zh = name_zh
            row.aliases = aliases_clean
            row.category = category
            row.cook_state = cook_state
            row.kcal = kcal
            row.protein_g = protein_g
            row.carb_g = carb_g
            row.fat_g = fat_g
            row.fiber_g = fiber_g
            row.gi = gi
            row.sodium_mg = sodium_mg
            row.is_core = is_core
            row.icon_key = icon_key
            row.source = source
            row.servings = servings
            row.updated_at = now
            db.add(row)
            updated += 1
            continue

        food = Food(
            food_code=code,
            name_zh=name_zh,
            aliases=aliases_clean,
            category=category,
            cook_state=cook_state,
            kcal=kcal,
            protein_g=protein_g,
            carb_g=carb_g,
            fat_g=fat_g,
            fiber_g=fiber_g,
            gi=gi,
            sodium_mg=sodium_mg,
            is_core=is_core,
            icon_key=icon_key,
            source=source,
            servings=servings,
            is_customized=False,
            created_at=now,
            updated_at=now,
        )
        db.add(food)
        by_code[code] = food
        inserted += 1

    if inserted or updated:
        db.commit()
        try:
            from app.services.nutrition_service import reload_foods_cache

            # 带 Session 热载，避免进程内旧缓存漏掉新补插食物
            reload_foods_cache(db)
        except Exception:
            try:
                from app.services.nutrition_service import reload_foods_cache

                reload_foods_cache(None)
            except Exception:
                pass

    return {
        "inserted": inserted,
        "updated": updated,
        "skipped_customized": skipped_customized,
        "total": len(by_code),
    }


def init_db() -> None:
    # Register all SQLModel tables on metadata before create_all.
    from app import models as _models  # noqa: F401
    from app.form_check import models as _form_check_models  # noqa: F401
    from app.services.plan_seed import ensure_plan_seeds

    SQLModel.metadata.create_all(engine)
    _ensure_columns()
    _migrate_taxonomy_v2()
    _backfill_slot_roles()
    _migrate_joint_stress_high_risk()
    _migrate_cardio_modalities()
    _migrate_chest_slot_roles()
    _migrate_back_isolation_slot_roles()
    _migrate_lower_isolation_slot_roles()
    _migrate_shoulder_accessory_slot_roles()
    _align_cross_machine_exercise_names()
    _migrate_leverage_machine_names()
    _migrate_classic_coach_core_labels()
    _backfill_plan_template_substance()
    with Session(engine) as session:
        ensure_plan_seeds(session)
        seed_foods_from_json(session)
    try:
        from app.services.nutrition_service import reload_foods_cache

        reload_foods_cache()
    except Exception:
        pass
    from app.exercises_catalog import reload_catalog

    reload_catalog()


def get_session() -> Generator[Session, None, None]:
    with Session(engine) as session:
        yield session
