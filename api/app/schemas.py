from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, model_validator

from app.models import Experience, Goal


# ---------- Auth ----------


class AuthRegisterIn(BaseModel):
    phone: str
    password: str
    display_name: Optional[str] = Field(default=None, max_length=40)


class AuthLoginIn(BaseModel):
    phone: str
    password: str


class UserOut(BaseModel):
    id: int
    phone: str
    display_name: Optional[str] = None


class UserUpdate(BaseModel):
    display_name: Optional[str] = Field(default=None, max_length=40)


class AuthTokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


# ---------- Profile ----------


class NutritionTargetsOut(BaseModel):
    bmr: int
    tdee: int
    target_kcal: int
    protein_g: int
    carbs_g: int
    fat_g: int
    activity_level: str
    activity_label: str
    pal_factor: float
    goal_delta_kcal: int
    age: int
    formula_note: str


class PeriodReportNutritionOut(BaseModel):
    """周期训练报告饮食概况（recorded_days < 3 时整段为 None，不出现本结构）。"""

    recorded_days: int
    period_days: int
    avg_kcal: int
    avg_protein_g: float
    avg_carb_g: float
    avg_fat_g: float
    calorie_target: Optional[int] = None
    protein_target_g: Optional[float] = None
    target_hit_rate_pct: Optional[int] = None


class ProfileCreate(BaseModel):
    goal: Goal = Goal.BULK
    experience: Experience = Experience.NOVICE
    weight_kg: Optional[float] = Field(default=None, gt=20, lt=400, allow_inf_nan=False)
    target_weight_kg: Optional[float] = Field(default=None, gt=30, lt=300, allow_inf_nan=False)
    height_cm: Optional[float] = Field(default=None, gt=100, lt=250, allow_inf_nan=False)
    gender: Optional[Literal["男", "女"]] = None
    birth_date: Optional[str] = None
    activity_level: Optional[Literal["sedentary", "light", "moderate", "high"]] = None
    days_per_week: int = Field(ge=1, le=7, default=4)
    session_minutes: Optional[int] = Field(default=None, ge=15, le=180)
    injuries: list[str] = Field(default_factory=list)
    preferences: list[str] = Field(default_factory=list)
    avoid_foods: list[str] = Field(default_factory=list)
    protein_target_g: Optional[float] = Field(default=None, allow_inf_nan=False)
    calorie_target: Optional[float] = Field(default=None, allow_inf_nan=False)


class ProfileUpdate(BaseModel):
    goal: Optional[Goal] = None
    experience: Optional[Experience] = None
    weight_kg: Optional[float] = Field(default=None, gt=20, lt=400, allow_inf_nan=False)
    target_weight_kg: Optional[float] = Field(default=None, gt=30, lt=300, allow_inf_nan=False)
    height_cm: Optional[float] = Field(default=None, gt=100, lt=250, allow_inf_nan=False)
    gender: Optional[Literal["男", "女"]] = None
    birth_date: Optional[str] = None
    activity_level: Optional[Literal["sedentary", "light", "moderate", "high"]] = None
    days_per_week: Optional[int] = Field(default=None, ge=1, le=7)
    session_minutes: Optional[int] = Field(default=None, ge=15, le=180)
    # set fields: merge semantics
    injuries_add: list[str] = Field(default_factory=list)
    injuries_remove: list[str] = Field(default_factory=list)
    preferences_add: list[str] = Field(default_factory=list)
    preferences_remove: list[str] = Field(default_factory=list)
    # 绝对覆盖（前端整表编辑时用；与 add/remove 二选一优先本字段）
    preferences: Optional[list[str]] = None
    injuries: Optional[list[str]] = None
    avoid_exercises: Optional[list[str]] = None
    avoid_foods: Optional[list[str]] = None
    avoid_foods_add: list[str] = Field(default_factory=list)
    avoid_foods_remove: list[str] = Field(default_factory=list)
    protein_target_g: Optional[float] = Field(default=None, allow_inf_nan=False)
    calorie_target: Optional[float] = Field(default=None, allow_inf_nan=False)


class ProfileOut(BaseModel):
    id: int
    goal: Goal
    experience: Experience
    weight_kg: Optional[float]
    target_weight_kg: Optional[float] = None
    height_cm: Optional[float]
    gender: Optional[str] = None
    birth_date: Optional[str] = None
    activity_level: Optional[str] = None
    days_per_week: int
    session_minutes: Optional[int]
    injuries: list[str]
    preferences: list[str]
    avoid_exercises: list[str] = Field(default_factory=list)
    avoid_foods: list[str]
    protein_target_g: Optional[float]
    calorie_target: Optional[float]
    nutrition: Optional[NutritionTargetsOut] = None
    created_at: datetime
    updated_at: datetime


class WeightLogIn(BaseModel):
    weight_kg: float = Field(gt=20, lt=400, allow_inf_nan=False)


class WeightPoint(BaseModel):
    weight_kg: float
    recorded_at: datetime


class BodyMeasurementCreate(BaseModel):
    measured_at: Optional[datetime] = None
    body_fat_pct: Optional[float] = Field(default=None, ge=3, le=69, allow_inf_nan=False)
    body_fat_source: Optional[Literal["manual", "navy"]] = None
    measurements: dict[str, float] = Field(default_factory=dict)


class BodyMeasurementOut(BaseModel):
    id: int
    measured_at: str
    body_fat_pct: Optional[float] = None
    body_fat_source: Optional[str] = None
    measurements: dict[str, float] = Field(default_factory=dict)
    created_at: str


class BodyMetricsOut(BaseModel):
    target_weight_kg: Optional[float] = None
    latest_body_fat_pct: Optional[float] = None
    latest_body_fat_source: Optional[str] = None
    latest_measurements: dict[str, float] = Field(default_factory=dict)
    items: list[BodyMeasurementOut] = Field(default_factory=list)


class BodyMetricsImportEntry(BaseModel):
    key: str
    value: float = Field(allow_inf_nan=False)
    recorded_at: Optional[str] = None


class BodyMetricsImportIn(BaseModel):
    target_weight_kg: Optional[float] = Field(default=None, gt=30, lt=300, allow_inf_nan=False)
    body_fat_pct: Optional[float] = Field(default=None, ge=3, le=69, allow_inf_nan=False)
    body_fat_estimated: bool = False
    entries: list[BodyMetricsImportEntry] = Field(default_factory=list, max_length=200)


# ---------- Blocks (AI output contract) ----------


class BlockKind(str, Enum):
    TEXT = "text"
    CARD = "card"


class CardStatus(str, Enum):
    DRAFT = "draft"
    PENDING = "pending"
    CONFIRMED = "confirmed"
    DISMISSED = "dismissed"
    EXPIRED = "expired"


class CardType(str, Enum):
    TRAINING_DRAFT = "training_draft"
    TRAINING_PLAN = "training_plan"
    MEAL_DRAFT = "meal_draft"
    MEAL_PLAN = "meal_plan"
    PROFILE_CONFIRM = "profile_confirm"
    WEEKLY_REPORT = "weekly_report"
    EXERCISE_REF = "exercise_ref"
    PLAN_RECOMMEND = "plan_recommend"


class CardItem(BaseModel):
    id: str
    title: str
    subtitle: Optional[str] = None
    meta: dict[str, Any] = Field(default_factory=dict)
    selected: bool = False


class CardBlock(BaseModel):
    kind: Literal[BlockKind.CARD] = BlockKind.CARD
    card_type: CardType
    title: str
    status: CardStatus = CardStatus.DRAFT
    items: list[CardItem] = Field(default_factory=list)
    actions: list[str] = Field(default_factory=lambda: ["adopt", "customize"])
    meta: dict[str, Any] = Field(default_factory=dict)


class TextBlock(BaseModel):
    kind: Literal[BlockKind.TEXT] = BlockKind.TEXT
    text: str


class Suggestion(BaseModel):
    label: str
    prompt: str


class AgentReply(BaseModel):
    blocks: list[TextBlock | CardBlock]
    suggestions: list[Suggestion] = Field(default_factory=list)
    trace_id: Optional[int] = None
    # 这条助手气泡在会话流水里的 id，采纳后用来把卡片标成已采纳
    turn_id: Optional[int] = None
    # 文本「好/改吧」或「先不改」消费 PendingMemory 后回传，供前端改卡片状态
    confirmed_pending_ids: list[int] = Field(default_factory=list)
    dismissed_pending_ids: list[int] = Field(default_factory=list)


class MarkCardAdopted(BaseModel):
    session_id: int
    adopted_for_tomorrow: bool = False


class MarkMealCardConfirmed(BaseModel):
    """饮食确认卡 / 搭配卡入账或存食谱后的幂等状态回写。"""

    action: Literal["logged", "saved_preset"] = "logged"
    batch_id: Optional[str] = Field(default=None, max_length=64)
    log_date: Optional[str] = Field(default=None, max_length=16)
    entry_count: Optional[int] = Field(default=None, ge=0, le=100)
    preset_id: Optional[int] = Field(default=None, ge=1, le=2_147_483_647)
    meal_type: Optional[Literal["breakfast", "lunch", "dinner", "snack"]] = None
    total_kcal: Optional[float] = Field(default=None, ge=0, le=50000, allow_inf_nan=False)
    total_protein_g: Optional[float] = Field(default=None, ge=0, le=2000, allow_inf_nan=False)


class MemoryConfirmRequest(BaseModel):
    """档案确认卡落库：confirm 写 Profile；dismiss 只改 PendingMemory + 卡片状态。"""

    pending_ids: list[int] = Field(default_factory=list)
    pending_id: Optional[int] = None  # 兼容单条
    action: Literal["confirm", "dismiss"]
    turn_id: Optional[int] = None


class MemoryConfirmOut(BaseModel):
    ok: bool = True
    action: Literal["confirm", "dismiss"]
    updated_fields: list[str] = Field(default_factory=list)
    profile: Optional[ProfileOut] = None


class NewConversationRequest(BaseModel):
    mode: Literal["coach", "review_session"] = "coach"
    session_id: Optional[int] = None


class SessionReviewBriefOut(BaseModel):
    id: int
    session_date: str
    split_label: Optional[str] = None
    duration_minutes: Optional[int] = None
    done_sets: int = 0
    total_sets: int = 0
    headline: Optional[str] = None


class ChatDraftItem(BaseModel):
    title: str
    selected: bool = True
    meta: dict[str, Any] = Field(default_factory=dict)


class ChatHistoryTurn(BaseModel):
    """一轮对话摘要：给模型看的短上下文，不是前端全量气泡。"""

    role: Literal["user", "assistant"]
    text: str = Field(default="", max_length=800)
    card_title: Optional[str] = None
    card_items: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _accept_content_alias(cls, data: Any) -> Any:
        if isinstance(data, dict) and not data.get("text") and data.get("content"):
            copied = dict(data)
            copied["text"] = str(data.get("content") or "")[:800]
            return copied
        return data


class EvalThresholds(BaseModel):
    hit: float = 0.82
    miss: float = 0.55
    margin: float = 0.12


class EvalProfileIn(BaseModel):
    """评测画像。后四项有默认值，旧用例不传也能过。"""

    goal: str = "增肌"
    experience: str = "新手"
    weight_kg: float = 70
    target_weight_kg: Optional[float] = None
    days_per_week: int = 4
    injuries: list[str] = Field(default_factory=list)
    avoid_exercises: list[str] = Field(default_factory=list)
    avoid_foods: list[str] = Field(default_factory=list)
    preferences: list[str] = Field(default_factory=list)
    session_minutes: Optional[int] = None
    gender: Optional[str] = None
    birth_date: Optional[str] = None
    height_cm: Optional[float] = None


class SearchHitIn(BaseModel):
    title: str = ""
    url: str = ""
    snippet: str = ""


class StatsFixtureItem(BaseModel):
    name: str = ""
    last_weight: float = 0
    last_reps: int = 0
    trend: str = ""


class EvalQaRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    history: list[ChatHistoryTurn] = Field(default_factory=list, max_length=24)
    profile: Optional[EvalProfileIn] = None
    draft_title: Optional[str] = None
    draft_items: list[ChatDraftItem] = Field(default_factory=list)
    thresholds: Optional[EvalThresholds] = None
    search_mode: Literal["fixture", "live", "off"] = "fixture"
    # intent：只跑意图，跳过检索和回答。full：原评测路径。
    mode: Literal["full", "intent"] = "full"
    search_fixture: list[SearchHitIn] = Field(default_factory=list)
    stats_fixture: list[StatsFixtureItem] = Field(default_factory=list)
    nutrition_fixture: Optional[dict[str, Any]] = None
    vision_facts: Optional[str] = None


class ChatImageUploadItem(BaseModel):
    image_key: str
    url: str
    sha256: str


class ChatImageUploadOut(BaseModel):
    items: list[ChatImageUploadItem] = Field(default_factory=list)


class ChatAsrOut(BaseModel):
    """POST /api/chat/asr：语音转文字结果（前端写入输入框，不直接发对话）。"""

    text: str
    duration_sec: float = 0.0
    mock: bool = False


class ChatRequest(BaseModel):
    text: str = Field(default="", max_length=2000)
    draft_title: Optional[str] = None
    draft_items: list[ChatDraftItem] = Field(default_factory=list)
    # 当前句之前的近几轮；不含本句 text
    history: list[ChatHistoryTurn] = Field(default_factory=list, max_length=24)
    # 深聊页显式带上自己的会话，避免写进日常教练主会话
    conversation_id: Optional[str] = None
    # 模块 A：预上传的图片 Key（1～3 张），支持只发图不打字或图文混发
    image_keys: list[str] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def _require_text_or_images(self) -> "ChatRequest":
        if not (self.text or "").strip() and not self.image_keys:
            raise ValueError("请输入内容或上传照片")
        return self


# ---------- 长对话评测（/api/eval/thread） ----------


class EvalTurnIn(BaseModel):
    """一句话。前面几轮的上下文由服务端在同一台内存库里累积，不用手工写 history。"""

    text: str = Field(min_length=1, max_length=2000)


class EvalThreadRequest(BaseModel):
    """
    多轮对话评测。和 /eval/qa 的区别：整条对话跑在同一个内存库里，
    上一轮产出的草稿会自动变成下一轮的 draft_items —— 复刻前端的真实行为。
    """

    name: str = ""
    turns: list[EvalTurnIn] = Field(min_length=1, max_length=12)
    profile: Optional[EvalProfileIn] = None
    search_mode: Literal["fixture", "live", "off"] = "fixture"
    search_fixture: list[SearchHitIn] = Field(default_factory=list)
    stats_fixture: list[StatsFixtureItem] = Field(default_factory=list)
    # 只跑意图、不跑排课（/eval/qa 用的捷径）。长对话默认走真实链路：
    # 排课要真的出卡，否则「改稿有没有保留标题」这类断言无从谈起。
    short_circuit: bool = False
    # 评测结束后是否把会话里的卡片落成训练记录（测「采纳 → 打卡 → 回写」用）。
    # 取值只作开关：给了就采纳最后一张草稿，数字本身不参与判断。
    adopt_after: Optional[int] = None


class EvalTurnOut(BaseModel):
    index: int
    text: str
    route: str = ""
    topic: Optional[str] = None
    domain: Optional[str] = None
    draft_relation: Optional[str] = None
    session_target: Optional[str] = None
    card_title: Optional[str] = None
    card_items: list[str] = Field(default_factory=list)
    # 条目细节（title / selected / meta），用来断言「组数有没有改到」这类改稿语义
    card_items_meta: list[dict[str, Any]] = Field(default_factory=list)
    card_item_count: int = 0
    selected_count: int = 0
    dropped: list[str] = Field(default_factory=list)
    # 训练草稿卡级 meta（跟练溯源 plan_template_id / plan_block_id）
    card_meta: dict[str, Any] = Field(default_factory=dict)
    text_block: str = ""
    # 多轮评测里的档案确认卡；没有则为空，旧客户端可忽略
    profile_confirm_card: Optional[dict[str, Any]] = None
    confirmed_pending_ids: list[int] = Field(default_factory=list)
    dismissed_pending_ids: list[int] = Field(default_factory=list)
    clarify_reason: Optional[str] = None
    suggestions: list[dict[str, Any]] = Field(default_factory=list)
    # 本轮卡片标题（= 下一轮会带上的草稿标题）。没出卡时为空，下一轮沿用旧草稿
    draft_title: Optional[str] = None
    latency_ms: int = 0
    langfuse: Optional[dict[str, Any]] = None


class EvalThreadOut(BaseModel):
    name: str = ""
    turns: list[EvalTurnOut] = Field(default_factory=list)
    # 采纳后的落库结果（adopt_after 给了才有）
    adopted: Optional[dict[str, Any]] = None
    latency_ms: int = 0
    token_usage: dict[str, int] = Field(default_factory=dict)
    error: Optional[str] = None


FEEDBACK_TAGS = (
    "wrong_topic",
    "wrong_route",
    "bad_answer",
    "bad_plan",
    "bad_recommend",
    "multi_turn_lost",
    "multi_intent_miss",
    "tone",
    "slow",
    "other",
)


class FeedbackRequest(BaseModel):
    rating: Literal["up", "down"]
    tags: list[str] = Field(default_factory=list, max_length=8)
    note: str = Field(default="", max_length=500)
    trace_id: Optional[int] = None
    assistant_turn_id: Optional[int] = None


class FeedbackOut(BaseModel):
    id: int
    rating: Literal["up", "down"]
    tags: list[str] = Field(default_factory=list)
    note: str = ""
    conversation_id: str = ""
    assistant_turn_id: Optional[int] = None
    trace_id: Optional[int] = None
    question: str = ""
    answer: str = ""
    export_status: str = "pending"
    created_at: Optional[datetime] = None


# ---------- Training (Phase 1) ----------


class DraftItemIn(BaseModel):
    id: Optional[str] = None
    title: str
    subtitle: Optional[str] = None
    meta: dict[str, Any] = Field(default_factory=dict)
    selected: bool = True


class AdoptRequest(BaseModel):
    title: str = "今日计划"
    split_label: Optional[str] = None
    items: list[DraftItemIn] = Field(min_length=1)
    replace_today: bool = True
    # 今日已完成后再次采纳需显式确认，避免悄悄覆盖已结算场次
    force_replace_done: bool = False
    # 今日已完成后追加第 2 练：保留 done，新建 active（与 force_replace_done 互斥优先）
    append_today: bool = False
    # 目标日期偏移：0=今天（默认），1=明天（设为明日待练，不覆盖今日状态）
    target_date_offset: int = Field(default=0, ge=0, le=1)
    # 计划模板溯源（H5 从模板展开采纳时写入）
    plan_template_id: Optional[str] = Field(default=None, max_length=32)
    plan_block_id: Optional[int] = None
    plan_type: Optional[str] = Field(default=None, max_length=16)  # custom | framework | fixed
    # B2 教练原话：采纳时写入 session.note，今日页展示；完成后 summary 会覆盖总结语义
    coach_quote: Optional[str] = Field(default=None, max_length=200)


class StartTodayRequest(BaseModel):
    append_today: bool = False
    force_replace_done: bool = False


class ReorderRequest(BaseModel):
    names: list[str] = Field(min_length=1)


class TimerRequest(BaseModel):
    action: Literal["start", "pause"]


class CompleteRequest(BaseModel):
    """没开计时时，由用户补一段实际分钟，供以后算热量。"""

    duration_minutes: Optional[int] = Field(default=None, ge=1, le=300)


class SetPatch(BaseModel):
    completed: Optional[bool] = None
    actual_weight: Optional[float] = Field(default=None, ge=0, le=500)
    actual_reps: Optional[int] = Field(default=None, ge=0, le=600)
    feeling: Optional[str] = Field(default=None, max_length=20)
    note: Optional[str] = Field(default=None, max_length=500)
    muscle: Optional[str] = Field(default=None, max_length=20)
    target_weight: Optional[float] = Field(default=None, ge=0, le=500)


class SetOut(BaseModel):
    id: int
    session_id: int
    exercise_name: str
    muscle: Optional[str]
    set_index: int
    target_reps: Optional[str]
    target_weight: Optional[float]
    actual_weight: Optional[float]
    actual_reps: Optional[int]
    completed: bool
    feeling: Optional[str] = None
    note: Optional[str]
    is_warmup: bool = False


class ExerciseFeedbackRequest(BaseModel):
    exercise_name: str = Field(min_length=1, max_length=120)
    feeling: Optional[str] = Field(default=None, max_length=20)
    note: Optional[str] = Field(default=None, max_length=500)


class InsightPointOut(BaseModel):
    kind: Literal["highlight", "caution", "next"]
    label: str
    text: str


class SessionInsightOut(BaseModel):
    status: Literal["pending", "ready", "failed"] = "ready"
    headline: str = ""
    # 短评必须进响应模型，否则 Pydantic 会丢掉库里的 comment，前端只能反复看到同一句 headline
    comment: str = ""
    points: list[InsightPointOut] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)
    source: str = "rule"  # llm | rule | pending | failed
    generated_at: Optional[str] = None
    regenerate_count: int = 0


class SessionOut(BaseModel):
    id: int
    session_date: str
    split_label: Optional[str]
    source: str
    status: str
    note: Optional[str]
    total_volume: Optional[float] = None
    session_outcome: Optional[str] = None
    summary: Optional[str] = None
    insight: Optional[SessionInsightOut] = None
    estimated_kcal_min: Optional[int] = None
    estimated_kcal_max: Optional[int] = None
    duration_seconds: int = 0
    timer_started_at: Optional[str] = None
    duration_minutes: Optional[int] = None
    plan_template_id: Optional[str] = None
    plan_block_id: Optional[int] = None
    plan_type: Optional[str] = None
    sets: list[SetOut] = Field(default_factory=list)
    progress: dict[str, int] = Field(default_factory=dict)


class ExerciseStatOut(BaseModel):
    name: str
    muscle: Optional[str] = None
    last_weight: Optional[float] = None
    last_reps: Optional[int] = None
    last_feeling: Optional[str] = None
    last_outcome: Optional[str] = None
    best_weight: Optional[float] = None
    trend: str = "→"
    estimate_1rm: Optional[float] = None  # 动态基准：最近5次反推平均
    best_estimate_1rm: Optional[float] = None  # 进步锚点：历史最高反推值
    history: list[float] = Field(default_factory=list)  # 最近几次最高组重量，旧→新
    last_date: Optional[str] = None
    session_count: int = 0
    delta_kg: Optional[float] = None
    is_new_pr: bool = False
    best_reps: Optional[int] = None


class ExerciseHistorySetOut(BaseModel):
    set_index: int
    weight: Optional[float] = None
    reps: Optional[int] = None
    feeling: Optional[str] = None
    is_warmup: bool = False


class ExerciseHistorySessionOut(BaseModel):
    session_id: int
    session_date: str
    split_label: Optional[str] = None
    sets_done: int = 0
    weight: Optional[float] = None
    reps: Optional[int] = None
    volume: Optional[int] = None
    sets: list[ExerciseHistorySetOut] = Field(default_factory=list)


class ExerciseHistoryOut(BaseModel):
    name: str
    muscle: Optional[str] = None
    stat: Optional[ExerciseStatOut] = None
    sessions: list[ExerciseHistorySessionOut] = Field(default_factory=list)


class ExerciseOption(BaseModel):
    name: str
    muscle: str
    category: str = "自由重量"
    tips: Optional[str] = None
    id: Optional[str] = None
    thumb_url: Optional[str] = None


class AlternativesOut(BaseModel):
    muscle: str
    options: list[str]
    items: list[ExerciseOption] = Field(default_factory=list)
    banned_injuries: list[str] = Field(default_factory=list)


class AddExerciseRequest(BaseModel):
    exercise_id: Optional[str] = None
    name: Optional[str] = None
    sets: int = Field(default=3, ge=1, le=12)
    reps: str = "8-12"
    weight: Optional[float] = Field(default=None, ge=0, le=500)


# ---------- Training dashboard (deterministic analytics) ----------


class WeekDayOut(BaseModel):
    date: str
    label: str
    is_today: bool
    trained: bool
    muscles: list[str] = Field(default_factory=list)
    session_id: Optional[int] = None
    split: Optional[str] = None
    duration_minutes: Optional[int] = None
    completion_pct: Optional[int] = None


class WeekRhythmOut(BaseModel):
    days: list[WeekDayOut]
    trained_days: int
    target_days: int
    sessions: int
    period: str = "week"  # week | month
    compare_label: str = "上周"
    volume_kg: float = 0
    volume_delta_pct: Optional[float] = None


class MusclePulseOut(BaseModel):
    muscle: str
    days_since: Optional[int] = None
    count_30d: int = 0
    last_date: Optional[str] = None
    last_session_id: Optional[int] = None
    trend: str = "→"
    status: str = "idle"  # fresh | ok | overdue | idle


class LiftDeltaOut(BaseModel):
    exercise_name: str
    load: str
    weight: Optional[float] = None
    reps: Optional[int] = None
    prev_load: Optional[str] = None
    delta_kind: str  # up | down | flat | new
    delta_label: str
    weight_delta: Optional[float] = None
    reps_delta: Optional[int] = None


class SessionCompareOut(BaseModel):
    session_id: int
    session_date: str
    split_label: Optional[str] = None
    muscle: Optional[str] = None
    duration_minutes: Optional[int] = None
    done_sets: int = 0
    total_sets: int = 0
    quality: str
    prev_session_id: Optional[int] = None
    prev_date: Optional[str] = None
    lifts: list[LiftDeltaOut] = Field(default_factory=list)


class KeyLiftOut(BaseModel):
    exercise_name: str
    muscle: Optional[str] = None
    load: str
    weight: Optional[float] = None
    reps: Optional[int] = None
    delta_kg: float = 0
    delta_label: str
    has_baseline: bool = False
    baseline_weight: Optional[float] = None
    baseline_date: Optional[str] = None
    trend: str = "→"
    is_pr: bool = False
    last_date: Optional[str] = None
    history: list[float] = Field(default_factory=list)


class TrainingDashboardOut(BaseModel):
    as_of: str
    headline: str
    week: WeekRhythmOut
    muscle_pulse: list[MusclePulseOut] = Field(default_factory=list)
    session_compare: Optional[SessionCompareOut] = None
    key_lifts: list[KeyLiftOut] = Field(default_factory=list)
