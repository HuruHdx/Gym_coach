from __future__ import annotations

from datetime import date, datetime, timezone
from enum import Enum
from typing import Any, Optional

from pydantic import NaiveDatetime
from sqlalchemy import Column, ForeignKey, Index, Integer, JSON, String, UniqueConstraint
from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    # SQLite stores naive UTC; SQLModel accepts NaiveDatetime without tz enforcement.
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Goal(str, Enum):
    BULK = "增肌"
    CUT = "减脂"
    STRENGTH = "力量"
    SHAPE = "塑形"


class Experience(str, Enum):
    NOVICE = "新手"
    INTERMEDIATE = "进阶"
    ADVANCED = "老炮"


class User(SQLModel, table=True):
    """手机号 + 密码账号。"""

    id: Optional[int] = Field(default=None, primary_key=True)
    phone: str = Field(index=True, unique=True, max_length=20)
    password_hash: str
    display_name: Optional[str] = Field(default=None, max_length=40)
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class AuthSession(SQLModel, table=True):
    """登录会话：Bearer 为不透明 token，可吊销。"""

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    token: str = Field(index=True, unique=True, max_length=64)
    expires_at: NaiveDatetime = Field(index=True)
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class Profile(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: Optional[int] = Field(default=None, index=True, unique=True)
    goal: Goal = Goal.BULK
    experience: Experience = Experience.NOVICE
    weight_kg: Optional[float] = None
    target_weight_kg: Optional[float] = None
    height_cm: Optional[float] = None
    gender: Optional[str] = Field(default=None, max_length=16)  # 男 | 女
    birth_date: Optional[str] = Field(default=None, max_length=16)  # YYYY-MM-DD
    activity_level: Optional[str] = Field(default=None, max_length=16)  # sedentary|light|moderate|high
    days_per_week: int = 4
    session_minutes: Optional[int] = None
    # 器械/场景偏好：统一 9 项器械标签（兼容旧 4 类）
    injuries: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    preferences: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    # 以后都不排的动作或店里没有的器械，聊天确认后写入
    avoid_exercises: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    avoid_foods: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    protein_target_g: Optional[float] = None
    calorie_target: Optional[float] = None
    # 二期营养：可选手动覆盖目标（留空则回退 nutrition_calc 公式）
    custom_calorie_target: Optional[int] = None
    custom_protein_target_g: Optional[int] = None
    custom_carbs_target_g: Optional[int] = None
    custom_fat_target_g: Optional[int] = None
    custom_water_target_ml: Optional[int] = None
    # 正在跟练的计划模板（周进度由本周 TrainingSession 推算，不另建进度表）
    active_plan_id: Optional[str] = Field(default=None, index=True, max_length=32)
    active_plan_started_at: Optional[NaiveDatetime] = Field(default=None)
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


class ProfileHistory(SQLModel, table=True):
    """Scalar field change history (weight, goal, experience, days)."""

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: Optional[int] = Field(default=None, index=True)
    field: str
    old_value: str
    new_value: str
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class BodyMeasurement(SQLModel, table=True):
    """体脂率与 11 项身体围度快照表（强 user_id 租户隔离）。"""

    __tablename__ = "body_measurements"

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    measured_at: NaiveDatetime = Field(default_factory=utcnow, index=True)
    body_fat_pct: Optional[float] = None
    body_fat_source: Optional[str] = Field(default=None, max_length=16)  # manual | navy
    measurements_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class Food(SQLModel, table=True):
    """公开食物库（每 100g 核心营养；启动幂等导入 foods_seed.json）。"""

    __tablename__ = "foods"

    id: Optional[int] = Field(default=None, primary_key=True)
    food_code: str = Field(index=True, unique=True, max_length=32)
    name_zh: str = Field(index=True, max_length=120)
    aliases: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    category: str = Field(index=True, max_length=32)
    cook_state: str = Field(default="raw", max_length=16)  # raw | cooked | ready
    kcal: float
    protein_g: float
    carb_g: float
    fat_g: float
    fiber_g: Optional[float] = None
    gi: Optional[float] = None
    sodium_mg: Optional[float] = None
    is_core: bool = Field(default=False, index=True)
    icon_key: str = Field(default="cooking", max_length=64)
    custom_image_url: Optional[str] = Field(default=None, max_length=512)
    source: str = Field(default="cn_v6", max_length=32)  # cn_v6 | custom_core | custom_admin
    is_customized: bool = Field(default=False)
    # 日常份量单位：[{unit, grams, hint?}]；可空，启动种子幂等回填
    servings: Optional[list[Any]] = Field(default=None, sa_column=Column(JSON))
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


class MealEntry(SQLModel, table=True):
    """扁平餐食流水（热量/碳蛋脂数值快照落盘，防食物库后续改动篡改历史）。"""

    __tablename__ = "meal_entries"
    __table_args__ = (
        Index("ix_meal_entries_user_date", "user_id", "log_date"),
        Index("ix_meal_entries_user_batch", "user_id", "batch_id"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    log_date: str = Field(max_length=10)  # YYYY-MM-DD 东八区自然日
    meal_type: str = Field(max_length=16)  # breakfast | lunch | dinner | snack
    food_id: Optional[int] = Field(default=None, index=True)
    food_name: str = Field(max_length=120)
    grams: float
    kcal: float
    protein_g: float
    carb_g: float
    fat_g: float
    fiber_g: Optional[float] = None
    source: str = Field(default="manual", max_length=16)  # manual | ai | preset | custom
    photo_url: Optional[str] = Field(default=None, max_length=512)
    chat_turn_id: Optional[int] = Field(default=None)
    batch_id: Optional[str] = Field(default=None, max_length=64)
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


class WaterLog(SQLModel, table=True):
    """按 (user_id, log_date) 唯一的当日饮水记录。"""

    __tablename__ = "water_logs"
    __table_args__ = (UniqueConstraint("user_id", "log_date", name="uq_water_user_date"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    log_date: str = Field(max_length=10)
    ml: int = Field(default=0)
    target_ml: int = Field(default=2000)
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


class MealPreset(SQLModel, table=True):
    """个人常吃组合（items_json 存快照列表）。"""

    __tablename__ = "meal_presets"

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    name: str = Field(max_length=80)
    default_meal_type: str = Field(default="lunch", max_length=16)
    items_json: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


class MyExercise(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(index=True, unique=True)
    muscle: str = Field(index=True)
    video_url: Optional[str] = None
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class Exercise(SQLModel, table=True):
    """Global openGym catalogue (shared, not per-user)."""

    __tablename__ = "exercises"

    id: str = Field(primary_key=True, max_length=32)
    name_en: str = Field(index=True)
    name_zh: str = Field(index=True)
    body_part: Optional[str] = Field(default=None, index=True)
    equipment: Optional[str] = Field(default=None, index=True)
    target: Optional[str] = Field(default=None, index=True)
    secondary_muscles: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    category: Optional[str] = Field(default=None, index=True)
    description_en: Optional[str] = None
    description_zh: Optional[str] = None
    instructions_en: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    instructions_zh: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    image_start: Optional[str] = None
    image_end: Optional[str] = None
    fdb_id: Optional[str] = None
    text_source: Optional[str] = None
    female_variant: Optional[str] = None
    variant_of: Optional[str] = None
    # Derived coach fields
    muscle: str = Field(default="全身", index=True)
    # 可归属的中文肌群列表（如硬拉 ["背","臀","腿","全身"]）；AI 排课按部位过滤用
    roles: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    # 计划槽位角色：main / assist / isolation / warmup（与 roles 肌群语义独立）
    slot_roles: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    modality: str = Field(default="抗阻", index=True)
    gear: str = Field(default="固定器械", index=True)
    coach_core: bool = Field(default=False, index=True)
    # Enriched / admin fields (additive only)
    sub_region: Optional[str] = Field(default=None, index=True)
    movement_pattern: Optional[str] = Field(default=None, index=True)
    joint_stress: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    cues_zh: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    common_mistakes_zh: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    is_valid_exercise: bool = Field(default=True, index=True)
    needs_review: bool = Field(default=False, index=True)
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


class ExerciseMedia(SQLModel, table=True):
    """Per-slot media for an exercise. Same exercise+role keeps at most one published row."""

    __tablename__ = "exercise_media"

    id: Optional[int] = Field(default=None, primary_key=True)
    exercise_id: str = Field(index=True, max_length=32)
    role: str = Field(index=True, max_length=32)  # start|end|demo|highlight_video|tip
    url: str = Field(max_length=512)
    status: str = Field(default="published", index=True, max_length=16)  # draft|published|archived
    source: str = Field(default="seed", max_length=32)  # seed|upload|video_studio
    meta: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class ExerciseAlias(SQLModel, table=True):
    """Spoken / alternate names mapped to an exercise SKU."""

    __tablename__ = "exercise_aliases"

    id: Optional[int] = Field(default=None, primary_key=True)
    exercise_id: str = Field(index=True, max_length=32)
    alias: str = Field(index=True, max_length=120)
    status: str = Field(default="published", index=True, max_length=16)  # draft|published
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class MediaUnmatchedPool(SQLModel, table=True):
    """A3：批量上传未自动匹配到动作的素材池。"""

    __tablename__ = "media_unmatched_pool"

    id: Optional[int] = Field(default=None, primary_key=True)
    filename: str = Field(max_length=260)
    relative_path: Optional[str] = Field(default=None, max_length=512)
    stored_path: str = Field(max_length=512)
    file_type: str = Field(default="image", max_length=32)  # image|gif|video|other
    size_bytes: int = Field(default=0)
    guessed_role: Optional[str] = Field(default=None, max_length=32)
    candidates: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    status: str = Field(default="pending", index=True, max_length=16)  # pending|bound|ignored
    bound_exercise_id: Optional[str] = Field(default=None, index=True, max_length=32)
    bound_media_id: Optional[int] = Field(default=None)
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


class TrainingSession(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: Optional[int] = Field(default=None, index=True)
    session_date: date = Field(index=True)
    split_label: Optional[str] = None
    source: str = "adopted"  # adopted | custom
    status: str = "draft"  # draft | active | done
    note: Optional[str] = None
    total_volume: Optional[float] = None
    session_outcome: Optional[str] = None  # 未记录 | 未完成 | 偏吃力 | 完成 | 有突破
    summary: Optional[str] = None
    insight_json: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSON))
    duration_seconds: int = 0
    timer_started_at: Optional[NaiveDatetime] = None
    duration_minutes: Optional[int] = None
    duration_source: Optional[str] = None  # timer | manual
    # 计划模板溯源（采纳模板板块时写入；AI/自定义可空）
    plan_template_id: Optional[str] = Field(default=None, index=True, max_length=32)
    plan_block_id: Optional[int] = Field(default=None, index=True)
    plan_type: Optional[str] = Field(default=None, max_length=16)  # custom | framework | fixed
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class TrainingSetLog(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    session_id: int = Field(index=True)
    exercise_name: str = Field(index=True)
    # 渐进双写：有 SKU 时写入；旧记录可空，统计仍可按 exercise_name 聚合
    exercise_id: Optional[str] = Field(default=None, index=True, max_length=32)
    muscle: Optional[str] = None
    exercise_order: int = 0
    set_index: int
    target_reps: Optional[str] = None
    target_weight: Optional[float] = None
    actual_weight: Optional[float] = None
    actual_reps: Optional[int] = None
    completed: bool = False
    completed_at: Optional[NaiveDatetime] = None  # 勾选完成时刻；组间休息 / 视频分析要用
    feeling: Optional[str] = None  # 轻松 | 合适 | 力竭
    note: Optional[str] = None
    is_warmup: bool = False  # 热身组不计入 1RM / 有效容量（旧数据默认 False）


class ExerciseStats(SQLModel, table=True):
    """Derived cache — recomputable from logs。按 user_id 隔离。"""

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: Optional[int] = Field(default=None, index=True)
    exercise_name: str = Field(index=True)
    last_weight: Optional[float] = None
    last_reps: Optional[int] = None
    last_feeling: Optional[str] = None  # 轻松 | 合适 | 力竭；没打标则为空
    last_outcome: Optional[str] = None  # 达标 | 降重完成 | 没做完 | 加重完成
    best_weight: Optional[float] = None
    trend: str = "→"
    # 1RM 估算（Epley 反推，不用用户填）
    estimate_1rm: Optional[float] = None  # 动态基准：最近5次反推平均值
    best_estimate_1rm: Optional[float] = None  # 进步锚点：历史最高反推值，只涨不跌
    recent_1rm_samples: Optional[str] = None  # JSON list[float]，最近5次反推值
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


class ActiveChat(SQLModel, table=True):
    """当前打开的对话段。「新对话」只换 conversation_id，不删流水。"""

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: Optional[int] = Field(default=None, index=True)
    conversation_id: str = Field(index=True)
    mode: str = Field(default="coach", max_length=32)  # coach | review_session
    context_session_id: Optional[int] = Field(default=None, index=True)
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


class TrainingPeriodReport(SQLModel, table=True):
    """周/月周期训练报告持久化缓存：已封板周期永久缓存，当前周期按天刷新。"""

    __tablename__ = "training_period_reports"

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: Optional[int] = Field(default=None, index=True)
    period_type: str = Field(index=True, max_length=16)  # week | month
    period_key: str = Field(index=True, max_length=24)  # YYYY-Www | YYYY-MM
    is_sealed: bool = Field(default=False, index=True)
    report_date: date = Field(index=True)
    metrics_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    ai_summary_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


class ChatTurn(SQLModel, table=True):
    """完整会话流水。按 conversation_id 分段；进模型默认只用「今天 + 当前段」。"""

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: Optional[int] = Field(default=None, index=True)
    conversation_id: str = Field(default="", index=True)
    session_day: date = Field(index=True)
    role: str  # user | assistant
    text: str = ""
    card_title: Optional[str] = None
    card_items: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    # 完整卡片 JSON，供前端从库还原草稿勾选/重量
    card: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSON))
    suggestions: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    # 用户轮多模态图片附件 [{key, url, vision_summary, category}]
    attachments_json: Optional[list[dict[str, Any]]] = Field(default=None, sa_column=Column(JSON))
    # 助手轮对应的 DebugTrace.id；刷新后仍可点赞踩
    trace_id: Optional[int] = Field(default=None, index=True)
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class ConversationSummary(SQLModel, table=True):
    """本段对话早期轮次的滚动摘要。按 user_id + conversation_id + session_day 隔离。"""

    __tablename__ = "conversation_summaries"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "conversation_id",
            "session_day",
            name="uq_conv_summary_scope",
        ),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: Optional[int] = Field(default=None, index=True)
    conversation_id: str = Field(index=True, max_length=64)
    session_day: date = Field(index=True)
    covered_until_turn_id: int = Field(default=0)
    covered_turn_count: int = Field(default=0)
    summary_text: str = Field(default="")
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


class PendingMemory(SQLModel, table=True):
    """档案变更待确认：按 user_id 强隔离；conversation_id 供同场去重与溯源。

    status: pending | confirmed | dismissed | expired（拒绝不硬删，避免本场重复打扰）。
    同轮多字段可多行 pending，前端合并为一张 profile_confirm 卡。
    """

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: Optional[int] = Field(default=None, index=True)
    conversation_id: str = Field(default="", index=True, max_length=64)
    field: str = Field(index=True)
    old_value: str = ""
    new_value: str = ""
    status: str = Field(default="pending", index=True, max_length=16)
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class DebugTrace(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    user_text: str
    payload: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))


class FeedbackEvent(SQLModel, table=True):
    """聊天气泡点赞/点踩。差评带反规范化快照，供生成评测候选。"""

    id: Optional[int] = Field(default=None, primary_key=True)
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    rating: str  # up | down
    tags: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    note: str = ""
    conversation_id: str = Field(default="", index=True)
    assistant_turn_id: Optional[int] = Field(default=None, index=True)
    trace_id: Optional[int] = Field(default=None, index=True)
    question: str = ""
    answer: str = ""
    snapshot: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    export_status: str = Field(default="pending", index=True)  # pending | exported | discarded
    ai_diagnosis: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSON))


class EvalCaseCandidate(SQLModel, table=True):
    """差评生成的单轮黄金题候选。同一 feedback_id 重复生题走 upsert。"""

    __tablename__ = "eval_case_candidates"

    id: Optional[int] = Field(default=None, primary_key=True)
    feedback_id: int = Field(index=True, unique=True)
    trace_id: Optional[int] = Field(default=None, index=True)
    status: str = Field(default="draft", index=True, max_length=32)
    gate_status: str = Field(default="pending", index=True, max_length=32)
    replay_fidelity: str = Field(default="full", max_length=16)
    diagnosis: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    case_payload: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    case_hash: str = Field(default="", max_length=64)
    gate_report: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    trial_result: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSON))
    promoted_file: Optional[str] = Field(default=None, max_length=240)
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


class AiOpsMissState(SQLModel, table=True):
    """未命中动作词处理状态（绑别名 / 新建 SKU / 忽略）。"""

    __tablename__ = "ai_ops_miss_states"

    id: Optional[int] = Field(default=None, primary_key=True)
    norm_query: str = Field(index=True, unique=True, max_length=120)
    status: str = Field(default="pending", index=True, max_length=24)  # pending|bound|created_sku|ignored
    bound_exercise_id: Optional[str] = Field(default=None, max_length=32)
    note: Optional[str] = Field(default=None, max_length=500)
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


# ---------- Plan templates（后台配置 → H5 展开成今日草稿） ----------

# 计划封面 & 动作库统一器械标签（9 项）
PLAN_GEAR_TAGS = (
    "杠铃",
    "哑铃",
    "壶铃",
    "史密斯",
    "固定器械",
    "绳索",
    "自重",
    "弹力带与小器械",
    "有氧器械",
)

# 动作槽位角色（存 Exercise.slot_roles / PlanExercise.role）
PLAN_SLOT_ROLES = ("main", "assist", "isolation", "warmup")

# AI 教练筛选用的训练实质目标（与 H5 scene_tag 展示栏目正交）
PLAN_GOAL_TAGS = ("增肌", "减脂", "力量", "塑形", "体能恢复")
PLAN_AUDIENCE_OPTIONS = ("通用", "女性优先", "男性优先")


class PlanTemplate(SQLModel, table=True):
    """可上下架的训练计划模板主表。"""

    __tablename__ = "plan_templates"

    id: str = Field(primary_key=True, max_length=32)  # slug，如 three-split-chest-back-legs
    title: str = Field(max_length=80)
    subtitle: Optional[str] = Field(default=None, max_length=160)
    author: Optional[str] = Field(default=None, max_length=80)  # 详情署名，如「凯圣王 × 谭成义」
    badge_label: Optional[str] = Field(default=None, max_length=40)  # 卡片角标，如「谭成义」「加强版·新手勿练」
    template_type: str = Field(default="framework", max_length=16, index=True)  # framework | fixed
    level: Optional[str] = Field(default=None, max_length=16)  # beginner | intermediate | advanced
    days_per_week: int = Field(default=3, ge=1, le=7)
    minutes_min: Optional[int] = Field(default=None, ge=1, le=300)
    minutes_max: Optional[int] = Field(default=None, ge=1, le=300)
    muscle_tags: list[Any] = Field(default_factory=list, sa_column=Column(JSON))  # 筛选用：胸/背/腿…
    split_summary: Optional[str] = Field(default=None, max_length=80)  # 卡片副文案：胸 · 背 · 腿
    gear_tags: list[Any] = Field(default_factory=list, sa_column=Column(JSON))  # 见 PLAN_GEAR_TAGS
    # AI 实质维度：训练目标多选（与 scene_tag 展示栏目解耦）
    goal_tags: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    # AI 实质维度：适用人群单选
    audience: str = Field(default="通用", max_length=16)
    description: Optional[str] = None
    cover_url: Optional[str] = Field(default=None, max_length=512)
    # 仅 H5 前端展示栏目（热门计划/博主同款/编辑精选…）；运营可自由增改，AI 绝不拿它做硬过滤
    scene_tag: Optional[str] = Field(default=None, index=True, max_length=32)
    # NULL = 官方模板；非空 = 用户自建「我的计划」（强隔离，不进 admin / AI 荐模板）
    owner_user_id: Optional[int] = Field(default=None, index=True)
    is_published: bool = Field(default=False, index=True)
    sort_order: int = Field(default=0, index=True)
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


class PlanBlock(SQLModel, table=True):
    """模板内一个训练日 / 板块（如「胸肩三头」）。"""

    __tablename__ = "plan_blocks"

    id: Optional[int] = Field(default=None, primary_key=True)
    template_id: str = Field(
        sa_column=Column(
            String(32),
            ForeignKey("plan_templates.id", ondelete="CASCADE"),
            index=True,
            nullable=False,
        )
    )
    order_index: int = Field(default=0, index=True)
    title: str = Field(max_length=80)
    muscles: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    minutes_min: Optional[int] = Field(default=None, ge=1, le=300)
    minutes_max: Optional[int] = Field(default=None, ge=1, le=300)
    cover_url: Optional[str] = Field(default=None, max_length=512)
    note: Optional[str] = None


class PlanExercise(SQLModel, table=True):
    """板块内一行动作：成品型挂 SKU；框架型可留槽位。"""

    __tablename__ = "plan_exercises"

    id: Optional[int] = Field(default=None, primary_key=True)
    block_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("plan_blocks.id", ondelete="CASCADE"),
            index=True,
            nullable=False,
        )
    )
    order_index: int = Field(default=0, index=True)
    exercise_id: Optional[str] = Field(default=None, index=True, max_length=32)
    exercise_name: Optional[str] = Field(default=None, max_length=120)
    role: str = Field(default="main", max_length=16)  # main | assist | isolation | warmup
    lock_level: str = Field(default="slot", max_length=16)  # fixed | slot
    target_sets: Optional[int] = Field(default=None, ge=1, le=20)
    target_reps: Optional[str] = Field(default=None, max_length=32)  # 如 8-12 / 10
    warmup_sets: int = Field(default=0, ge=0, le=10)  # 正式组前的热身组数；独立热身动作用 role=warmup
    rest_sec: int = Field(default=90, ge=30, le=300)  # 组间休息秒数；按 role 可预填
    alternatives: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    note: Optional[str] = None  # 给人看的训练提示；禁止塞拆解 JSON
    # 单行目标肌群（胸/背/肩/腿/臂/核心）；框架配课与换动作按此检索，勿与板块 muscles 混抽
    target_muscle: Optional[str] = Field(default=None, index=True, max_length=16)
    # 内容工坊拆解溯源（独立列，勿写进 note）
    source_kind: Optional[str] = Field(default=None, max_length=16)  # spoken|visual|manual|missing
    match_confidence: Optional[float] = Field(default=None)
    source_snippet: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSON))
    # 计划行自有示范（工坊切片默认写这里，不盖动作库 SKU）
    demo_url: Optional[str] = Field(default=None, max_length=512)
    demo_cover_url: Optional[str] = Field(default=None, max_length=512)
    highlight_url: Optional[str] = Field(default=None, max_length=512)
    highlight_cover_url: Optional[str] = Field(default=None, max_length=512)
    # 计划行自有要点/易错（可跟计划走，不必写进动作库）
    cues_zh: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    common_mistakes_zh: list[Any] = Field(default_factory=list, sa_column=Column(JSON))


class StudioTask(SQLModel, table=True):
    """内容工坊异步任务：下载/字幕/拆计划/动作素材。"""

    __tablename__ = "studio_tasks"

    id: Optional[int] = Field(default=None, primary_key=True)
    batch_id: Optional[str] = Field(default=None, index=True, max_length=32)
    batch_order: int = Field(default=0)
    source_type: str = Field(default="link", max_length=16)  # link | upload
    source_text: Optional[str] = None  # 原始分享口令
    source_url: Optional[str] = Field(default=None, max_length=1024)
    stored_path: Optional[str] = Field(default=None, max_length=512)
    mode: str = Field(
        default="plan_single", max_length=24, index=True
    )  # plan_single | plan_merge | exercise_only
    domain: str = Field(default="training", max_length=16)  # training | nutrition | general
    status: str = Field(
        default="queued", max_length=32, index=True
    )  # queued|downloading|transcribing|parsing|done|needs_manual_upload|failed|canceled
    progress: int = Field(default=0, ge=0, le=100)
    transcript_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    draft_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    score: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    review_state: str = Field(
        default="needs_review", max_length=24, index=True
    )  # auto_pass | needs_review | ignored
    result_ref: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    error: Optional[str] = None
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


class EvalRun(SQLModel, table=True):
    """评测批次主记录（Promptfoo 批量运行 / 门禁 / 9 维成绩单汇总）。"""

    __tablename__ = "eval_runs"

    id: Optional[int] = Field(default=None, primary_key=True)
    suite: str = Field(default="v2_single", index=True, max_length=40)
    tier_filter: Optional[str] = Field(default=None, max_length=32)
    domain_filter: Optional[str] = Field(default=None, max_length=40)
    status: str = Field(default="queued", index=True, max_length=24)  # queued|running|completed|failed|canceled
    repeat_count: int = Field(default=1, ge=1, le=5)
    prompt_hash: str = Field(default="", max_length=32)
    judge_model: str = Field(default="", max_length=80)
    target_model: str = Field(default="", max_length=80)
    total_cases: int = Field(default=0)
    done_cases: int = Field(default=0)
    passed_cases: int = Field(default=0)
    pass_rate: float = Field(default=0.0)
    pass_at_k: Optional[float] = None
    pass_power_k: Optional[float] = None
    gate_verdict: str = Field(default="pending", max_length=16)  # pending|pass|warn|fail
    gate_reasons: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    metrics_summary: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    output_file: Optional[str] = Field(default=None, max_length=300)
    error: Optional[str] = None
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    finished_at: Optional[NaiveDatetime] = None


class EvalRunItem(SQLModel, table=True):
    """单条评测运行明细（支持 repeat_count > 1 的 k 次采样与复判记录）。"""

    __tablename__ = "eval_run_items"

    id: Optional[int] = Field(default=None, primary_key=True)
    run_id: int = Field(index=True, foreign_key="eval_runs.id")
    case_code: str = Field(index=True, max_length=80)
    case_title: str = Field(default="", max_length=200)
    suite: str = Field(default="", max_length=40)
    domain: str = Field(default="other", index=True, max_length=40)
    tier: Optional[str] = Field(default=None, max_length=32)
    p0: bool = Field(default=False)
    content_hash: str = Field(default="", max_length=32)
    k_index: int = Field(default=0)
    passed: bool = Field(default=False)
    score: Optional[float] = None
    latency_ms: Optional[int] = None
    token_usage: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    question: str = Field(default="")
    answer: str = Field(default="")
    route: Optional[str] = Field(default=None, max_length=32)
    branch: Optional[str] = Field(default=None, max_length=32)
    fail_reasons: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    assertions_detail: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    judge_raw: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSON))
    rejudge_result: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSON))
    raw_metadata: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: NaiveDatetime = Field(default_factory=utcnow)
