"""二期营养 · Pydantic 请求/响应模型。"""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, model_validator

MealType = Literal["breakfast", "lunch", "dinner", "snack"]
FoodCategory = Literal[
    "主食谷薯",
    "肉蛋水产",
    "豆奶乳品",
    "蔬菜菌菇",
    "水果",
    "坚果油脂",
    "饮品补剂",
    "常见熟食外食",
]


class FoodServingUnit(BaseModel):
    unit: str = Field(..., min_length=1, max_length=16)
    grams: float = Field(..., gt=0, allow_inf_nan=False)
    hint: Optional[str] = Field(default=None, max_length=80)


class FoodOut(BaseModel):
    id: int
    food_code: str
    name_zh: str
    aliases: list[str] = Field(default_factory=list)
    category: str
    cook_state: str
    kcal: float
    protein_g: float
    carb_g: float
    fat_g: float
    fiber_g: Optional[float] = None
    gi: Optional[float] = None
    sodium_mg: Optional[float] = None
    is_core: bool = False
    icon_key: str
    icon_url: str
    custom_image_url: Optional[str] = None
    source: str
    is_customized: bool = False
    servings: Optional[list[FoodServingUnit]] = None


class FoodSearchOut(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[FoodOut]


class RecentFoodOut(BaseModel):
    food_id: Optional[int] = None
    food_name: str
    grams: float
    kcal_per_100g: Optional[float] = None
    food: Optional[FoodOut] = None


class MealEntryIn(BaseModel):
    meal_type: MealType
    food_id: Optional[int] = Field(default=None, ge=1, le=2_147_483_647)
    food_name: Optional[str] = Field(default=None, max_length=120)
    grams: float = Field(..., gt=0, le=5000, allow_inf_nan=False)
    kcal: Optional[float] = Field(default=None, ge=0, le=10000, allow_inf_nan=False)
    protein_g: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    carb_g: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    fat_g: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    fiber_g: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    source: Optional[Literal["manual", "ai", "preset", "custom"]] = None
    photo_url: Optional[str] = Field(default=None, max_length=512)
    chat_turn_id: Optional[int] = Field(default=None, ge=1, le=2_147_483_647)

    @model_validator(mode="after")
    def _require_food_or_custom(self) -> MealEntryIn:
        if self.food_id is None and not (self.food_name or "").strip():
            raise ValueError("须提供 food_id 或 food_name")
        if self.food_id is None and self.kcal is None:
            raise ValueError("自定义记餐须提供 kcal")
        return self


class MealEntriesBatchIn(BaseModel):
    log_date: Optional[str] = Field(default=None, description="YYYY-MM-DD，缺省东八区今日")
    meal_type: Optional[MealType] = None
    client_batch_id: Optional[str] = Field(default=None, max_length=64)
    items: list[MealEntryIn] = Field(..., min_length=1, max_length=30)


class MealEntryOut(BaseModel):
    id: int
    user_id: int
    log_date: str
    meal_type: str
    food_id: Optional[int] = None
    food_name: str
    grams: float
    kcal: float
    protein_g: float
    carb_g: float
    fat_g: float
    fiber_g: Optional[float] = None
    source: str
    photo_url: Optional[str] = None
    icon_url: Optional[str] = None
    chat_turn_id: Optional[int] = None
    batch_id: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class MealEntriesBatchOut(BaseModel):
    idempotent: bool = False
    batch_id: Optional[str] = None
    log_date: str
    entries: list[MealEntryOut]


class MealEntryPatchIn(BaseModel):
    grams: Optional[float] = Field(default=None, gt=0, le=5000, allow_inf_nan=False)
    meal_type: Optional[MealType] = None
    log_date: Optional[str] = None
    kcal: Optional[float] = Field(default=None, ge=0, le=10000, allow_inf_nan=False)
    protein_g: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    carb_g: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    fat_g: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    fiber_g: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)


class WaterIn(BaseModel):
    log_date: Optional[str] = None
    delta_ml: Optional[int] = Field(default=None, ge=-5000, le=5000)
    set_ml: Optional[int] = Field(default=None, ge=0, le=20000)

    @model_validator(mode="after")
    def _one_of(self) -> WaterIn:
        if self.delta_ml is None and self.set_ml is None:
            raise ValueError("须提供 delta_ml 或 set_ml")
        if self.delta_ml is not None and self.set_ml is not None:
            raise ValueError("delta_ml 与 set_ml 不可同时传")
        return self


class WaterOut(BaseModel):
    log_date: str
    ml: int
    target_ml: int
    updated_at: Optional[str] = None


class NutritionTargetsPatchIn(BaseModel):
    reset: Optional[bool] = False
    calorie_target: Optional[int] = Field(default=None, ge=800, le=8000)
    protein_target_g: Optional[int] = Field(default=None, ge=20, le=500)
    carbs_target_g: Optional[int] = Field(default=None, ge=20, le=1000)
    fat_target_g: Optional[int] = Field(default=None, ge=10, le=400)
    water_target_ml: Optional[int] = Field(default=None, ge=500, le=10000)


class FormulaReferenceOut(BaseModel):
    bmr: int
    tdee: int
    target_kcal: int
    protein_g: int
    carbs_g: int
    fat_g: int
    formula_note: Optional[str] = None


class DayTargetsOut(BaseModel):
    targets_ready: bool
    is_custom: bool
    missing_fields: list[str] = Field(default_factory=list)
    calorie_target: Optional[int] = None
    protein_target_g: Optional[int] = None
    carbs_target_g: Optional[int] = None
    fat_target_g: Optional[int] = None
    water_target_ml: int = 2000
    formula_reference: Optional[FormulaReferenceOut] = None


class ConsumedOut(BaseModel):
    kcal: float
    protein_g: float
    carb_g: float
    fat_g: float
    fiber_g: float = 0


class RemainingOut(BaseModel):
    kcal: float
    protein_g: float
    carb_g: float
    fat_g: float


class MealGroupOut(BaseModel):
    meal_type: str
    subtotal_kcal: float
    subtotal_protein_g: float
    subtotal_carb_g: float
    subtotal_fat_g: float
    entries: list[MealEntryOut] = Field(default_factory=list)


class NutritionDayOut(BaseModel):
    date: str
    targets: DayTargetsOut
    consumed: ConsumedOut
    remaining: Optional[RemainingOut] = None
    water: WaterOut
    meals: list[MealGroupOut]
    training_hint: Optional[dict[str, Any]] = None


class PresetItemIn(BaseModel):
    meal_type: Optional[MealType] = None
    food_id: Optional[int] = Field(default=None, ge=1, le=2_147_483_647)
    food_name: Optional[str] = Field(default=None, max_length=120)
    grams: float = Field(..., gt=0, le=5000, allow_inf_nan=False)
    kcal: float = Field(default=0, ge=0, le=10000, allow_inf_nan=False)
    protein_g: float = Field(default=0, ge=0, allow_inf_nan=False)
    carb_g: float = Field(default=0, ge=0, allow_inf_nan=False)
    fat_g: float = Field(default=0, ge=0, allow_inf_nan=False)
    fiber_g: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)


class MealPresetCreateIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    default_meal_type: MealType = "lunch"
    items: list[PresetItemIn] = Field(..., min_length=1, max_length=30)


class MealPresetPatchIn(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    default_meal_type: Optional[MealType] = None
    items: Optional[list[PresetItemIn]] = Field(default=None, min_length=1, max_length=30)


class MealPresetOut(BaseModel):
    id: int
    user_id: int
    name: str
    default_meal_type: str
    items: list[dict[str, Any]] = Field(default_factory=list)
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class MealPresetApplyIn(BaseModel):
    log_date: Optional[str] = None
    meal_type: Optional[MealType] = None
    client_batch_id: Optional[str] = Field(default=None, max_length=64)


# ---------- 周期汇总（按天/周/月趋势） ----------

NutritionDayTargets = DayTargetsOut
NutritionConsumed = ConsumedOut


class NutritionDailyPoint(BaseModel):
    date: str
    kcal: float
    protein_g: float
    carb_g: float
    fat_g: float
    fiber_g: float = 0
    water_ml: int = 0
    entry_count: int = 0


class NutritionPeriodAveragesOut(ConsumedOut):
    """仅按 logged_days 求均值；无记录天时各字段为 0。"""

    avg_water_ml: int = 0


class NutritionPeriodSummaryOut(BaseModel):
    period: Literal["day", "week", "month"]
    start_date: str
    end_date: str
    total_days: int
    logged_days: int
    targets: NutritionDayTargets
    selected_day: NutritionDailyPoint
    averages: NutritionPeriodAveragesOut
    totals: NutritionConsumed
    target_hit_days: Optional[int] = None
    daily: list[NutritionDailyPoint] = Field(default_factory=list)


# ---------- 管理后台食物库 ----------

CookState = Literal["raw", "cooked", "ready"]
AdminFoodScope = Literal["all", "core", "extended", "custom"]


class AdminFoodCreateIn(BaseModel):
    name_zh: str = Field(..., min_length=1, max_length=120)
    aliases: list[str] = Field(default_factory=list)
    category: FoodCategory
    cook_state: CookState = "raw"
    kcal: float = Field(..., ge=0, le=1200, allow_inf_nan=False)
    protein_g: float = Field(..., ge=0, le=100, allow_inf_nan=False)
    carb_g: float = Field(..., ge=0, le=100, allow_inf_nan=False)
    fat_g: float = Field(..., ge=0, le=100, allow_inf_nan=False)
    fiber_g: Optional[float] = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    gi: Optional[float] = Field(default=None, ge=0, le=200, allow_inf_nan=False)
    sodium_mg: Optional[float] = Field(default=None, ge=0, le=50000, allow_inf_nan=False)
    is_core: bool = True
    icon_key: Optional[str] = Field(default=None, max_length=64)
    servings: Optional[list[FoodServingUnit]] = None


class AdminFoodPatchIn(BaseModel):
    name_zh: Optional[str] = Field(default=None, min_length=1, max_length=120)
    aliases: Optional[list[str]] = None
    category: Optional[FoodCategory] = None
    cook_state: Optional[CookState] = None
    kcal: Optional[float] = Field(default=None, ge=0, le=1200, allow_inf_nan=False)
    protein_g: Optional[float] = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    carb_g: Optional[float] = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    fat_g: Optional[float] = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    fiber_g: Optional[float] = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    gi: Optional[float] = Field(default=None, ge=0, le=200, allow_inf_nan=False)
    sodium_mg: Optional[float] = Field(default=None, ge=0, le=50000, allow_inf_nan=False)
    is_core: Optional[bool] = None
    icon_key: Optional[str] = Field(default=None, max_length=64)
    servings: Optional[list[FoodServingUnit]] = None


class AdminFoodCountsOut(BaseModel):
    all: int
    core: int
    extended: int
    custom: int


class AdminFoodListOut(BaseModel):
    total: int
    page: int
    page_size: int
    counts: AdminFoodCountsOut
    categories: list[str]
    items: list[FoodOut]
