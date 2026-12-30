export const MUSCLE_OPTIONS = ["胸", "背", "肩", "臀", "腿", "臂", "核心", "全身"] as const;
export type Goal = "增肌" | "减脂" | "力量" | "塑形";
export type Experience = "新手" | "进阶" | "老炮";
export type ActivityLevel = "sedentary" | "light" | "moderate" | "high";

export type NutritionTargets = {
  bmr: number;
  tdee: number;
  target_kcal: number;
  protein_g: number;
  carbs_g: number;
  fat_g: number;
  activity_level: ActivityLevel | string;
  activity_label: string;
  pal_factor: number;
  goal_delta_kcal: number;
  age: number;
  formula_note: string;
};

export type Profile = {
  id: number;
  goal: Goal;
  experience: Experience;
  weight_kg: number | null;
  target_weight_kg?: number | null;
  height_cm: number | null;
  gender?: string | null;
  birth_date?: string | null;
  activity_level?: ActivityLevel | string | null;
  days_per_week: number;
  session_minutes: number | null;
  injuries: string[];
  preferences: string[];
  /** 聊天里确认后不再排的动作。旧数据可能没有这个字段。 */
  avoid_exercises?: string[];
  avoid_foods: string[];
  protein_target_g: number | null;
  calorie_target: number | null;
  nutrition?: NutritionTargets | null;
};

export type CardItem = {
  id: string;
  title: string;
  subtitle?: string | null;
  meta: Record<string, unknown>;
  selected: boolean;
};

export type CardBlock = {
  kind: "card";
  card_type: string;
  title: string;
  status: string;
  items: CardItem[];
  actions: string[];
  meta: Record<string, unknown>;
};

export type Block =
  | { kind: "text"; text: string }
  | CardBlock;

export type Suggestion = {
  label: string;
  prompt: string;
};

export type AgentReply = {
  blocks: Block[];
  suggestions?: Suggestion[];
  trace_id?: number | null;
  turn_id?: number | null;
  confirmed_pending_ids?: number[];
  dismissed_pending_ids?: number[];
};

export type ChatAttachment = {
  url: string;
  category?: string | null;
};

export type ConversationMessage = {
  id: string;
  role: "user" | "assistant";
  text: string;
  attachments?: ChatAttachment[];
  card?: CardBlock | null;
  suggestions?: Suggestion[];
  created_at?: string | null;
  turn_id?: number | null;
  trace_id?: number | null;
};

export type SessionReviewBrief = {
  id: number;
  session_date: string;
  split_label?: string | null;
  duration_minutes?: number | null;
  done_sets: number;
  total_sets: number;
  headline?: string | null;
};

export type ConversationState = {
  conversation_id: string;
  mode?: "coach" | "review_session";
  context_session_id?: number | null;
  context_session?: SessionReviewBrief | null;
  suggested_prompts?: Suggestion[];
  messages: ConversationMessage[];
};

export type PeriodReportNutrition = {
  recorded_days: number;
  period_days: number;
  avg_kcal: number;
  avg_protein_g: number;
  avg_carb_g: number;
  avg_fat_g: number;
  calorie_target?: number | null;
  protein_target_g?: number | null;
  target_hit_rate_pct?: number | null;
};

export type TrainingPeriodReport = {
  period: "week" | "month";
  offset: number;
  period_key: string;
  period_label: string;
  start_date: string;
  end_date: string;
  is_sealed: boolean;
  locked: boolean;
  completed_count: number;
  min_required: number;
  stats: {
    sessions: number;
    trained_days: number;
    target_days: number;
    total_minutes: number;
    total_sets: number;
    pr_count: number;
    volume_delta_pct?: number | null;
  };
  muscle_pulse: MusclePulse[];
  key_lifts: KeyLift[];
  nutrition?: PeriodReportNutrition | null;
  ai_status?: "ready" | "pending" | "failed" | "locked";
  ai_summary?: {
    headline: string;
    volume_comment: string;
    balance_comment: string;
    progress_comment?: string;
    next_period_focus: string;
    nutrition_comment?: string | null;
    source?: string;
  } | null;
};

export type SetLog = {
  id: number;
  session_id: number;
  exercise_name: string;
  muscle?: string | null;
  set_index: number;
  target_reps?: string | null;
  target_weight?: number | null;
  actual_weight?: number | null;
  actual_reps?: number | null;
  completed: boolean;
  feeling?: string | null;
  note?: string | null;
  is_warmup?: boolean;
};

export type InsightPoint = {
  kind: "highlight" | "caution" | "next";
  label: string;
  text: string;
};

export type SessionInsightMetrics = {
  completion_pct?: number;
  done_sets?: number;
  total_sets?: number;
  working_volume_kg?: number;
  volume_delta_pct?: number | null;
  prev_same_date?: string | null;
  pr_count?: number;
  pr_lifts?: { name: string; kind: string; value: number; delta: number }[];
  sessions_14d?: number;
  primary_muscle?: string | null;
};

export type SessionInsight = {
  status: "pending" | "ready" | "failed";
  headline: string;
  /** 真人私教短评；可用 **...** 标重点。新格式主字段。 */
  comment?: string;
  /** 旧版三标签结构；新格式为空数组，仅兼容历史缓存。 */
  points: InsightPoint[];
  metrics?: SessionInsightMetrics;
  source?: string;
  generated_at?: string | null;
  regenerate_count?: number;
};

export type TrainingSession = {
  id: number;
  session_date: string;
  split_label?: string | null;
  source: string;
  status: string;
  note?: string | null;
  total_volume?: number | null;
  session_outcome?: string | null;
  summary?: string | null;
  insight?: SessionInsight | null;
  estimated_kcal_min?: number | null;
  estimated_kcal_max?: number | null;
  duration_seconds?: number;
  timer_started_at?: string | null;
  duration_minutes?: number | null;
  plan_template_id?: string | null;
  plan_block_id?: number | null;
  plan_type?: "custom" | "framework" | "fixed" | string | null;
  sets: SetLog[];
  progress: { done: number; total: number };
};

export type PlanTemplateCard = {
  id: string;
  title: string;
  subtitle?: string | null;
  author?: string | null;
  badge_label?: string | null;
  template_type: "framework" | "fixed" | string;
  /** 场景标签：三分化 / 四分化 / 博主同款 / 单部位专项 / 新手入门 … */
  scene_tag?: string | null;
  level?: string | null;
  level_label?: string | null;
  days_per_week: number;
  minutes_min?: number | null;
  minutes_max?: number | null;
  minutes_label?: string | null;
  muscle_tags: string[];
  split_summary?: string | null;
  gear_tags: string[];
  cover_url?: string | null;
  description?: string | null;
  block_count?: number;
  /** 各板块标题，计划库搜索可命中「肩臂」「臀腿」等分化日 */
  block_titles?: string[];
  /** 是否为用户自建计划（后端由 owner_user_id 非空派生） */
  is_custom?: boolean;
};

export type FollowingBlockBrief = {
  id: number;
  order_index: number;
  title: string;
  muscles: string[];
  minutes_label?: string | null;
  cover_url?: string | null;
  exercise_count: number;
  preview_names: string[];
};

export type FollowingWeekProgress = {
  completed_block_ids: number[];
  next_block: FollowingBlockBrief | null;
  week_cycle_done: boolean;
  total_blocks: number;
  completed_count: number;
  today_block_id?: number | null;
  today_block_order?: number | null;
  progress_label?: string | null;
};

export type FollowingProgress = {
  active_plan_id: string | null;
  active_plan_started_at?: string | null;
  plan: PlanTemplateCard | null;
  week: FollowingWeekProgress;
};

export type PlanExerciseRow = {
  id: number;
  order_index: number;
  exercise_id?: string | null;
  exercise_name?: string | null;
  role: string;
  role_label?: string;
  lock_level: string;
  target_muscle?: string | null;
  target_sets?: number | null;
  target_reps?: string | null;
  warmup_sets?: number;
  alternatives?: string[];
  note?: string | null;
  thumb_url?: string | null;
  demo_url?: string | null;
  demo_cover_url?: string | null;
  highlight_url?: string | null;
  highlight_cover_url?: string | null;
  cues_zh?: string[];
  common_mistakes_zh?: string[];
  pending?: boolean;
  /** 详情预览时由空槽自动配上的动作，非模板落库名 */
  preview_filled?: boolean;
};

export type PlanBlockDetail = {
  id: number;
  order_index: number;
  title: string;
  muscles: string[];
  minutes_min?: number | null;
  minutes_max?: number | null;
  minutes_label?: string | null;
  cover_url?: string | null;
  note?: string | null;
  exercises: PlanExerciseRow[];
};

export type PlanDetail = PlanTemplateCard & {
  blocks: PlanBlockDetail[];
  is_following?: boolean;
  week_progress?: FollowingWeekProgress | null;
};

export type PlanListResponse = {
  items: PlanTemplateCard[];
  total: number;
};

export type PlanExpandResponse = {
  card: CardBlock;
};

export type CustomPlanExerciseInput = {
  exercise_id?: string | null;
  exercise_name: string;
  target_muscle?: string | null;
  target_sets: number;
  target_reps: string;
};

export type CustomPlanBlockInput = {
  id?: number | null;
  title: string;
  exercises: CustomPlanExerciseInput[];
};

export type CustomPlanUpsertInput = {
  title: string;
  subtitle?: string | null;
  blocks: CustomPlanBlockInput[];
};

export type ExerciseStat = {
  name: string;
  muscle?: string | null;
  last_weight?: number | null;
  last_reps?: number | null;
  last_feeling?: string | null;
  last_outcome?: string | null;
  best_weight?: number | null;
  trend: string;
  estimate_1rm?: number | null;
  best_estimate_1rm?: number | null;
  history?: number[];
  last_date?: string | null;
  session_count?: number;
  delta_kg?: number | null;
  is_new_pr?: boolean;
  best_reps?: number | null;
};

export type ExerciseHistorySet = {
  set_index: number;
  weight?: number | null;
  reps?: number | null;
  feeling?: string | null;
  is_warmup?: boolean;
};

export type ExerciseHistorySession = {
  session_id: number;
  session_date: string;
  split_label?: string | null;
  sets_done: number;
  weight?: number | null;
  reps?: number | null;
  volume?: number | null;
  sets: ExerciseHistorySet[];
};

export type ExerciseHistoryResponse = {
  name: string;
  muscle?: string | null;
  stat?: ExerciseStat | null;
  sessions: ExerciseHistorySession[];
};

export type WeekDayCell = {
  date: string;
  label: string;
  is_today: boolean;
  trained: boolean;
  muscles: string[];
  session_id?: number | null;
  split?: string | null;
  duration_minutes?: number | null;
  completion_pct?: number | null;
};

export type WeekRhythm = {
  days: WeekDayCell[];
  trained_days: number;
  target_days: number;
  sessions: number;
  period?: "week" | "month" | string;
  compare_label?: string;
  volume_kg?: number;
  volume_delta_pct?: number | null;
};

export type MusclePulse = {
  muscle: string;
  days_since?: number | null;
  count_30d: number;
  last_date?: string | null;
  last_session_id?: number | null;
  trend: string;
  status: string;
};

export type LiftDelta = {
  exercise_name: string;
  load: string;
  weight?: number | null;
  reps?: number | null;
  prev_load?: string | null;
  delta_kind: string;
  delta_label: string;
  weight_delta?: number | null;
  reps_delta?: number | null;
};

export type SessionCompare = {
  session_id: number;
  session_date: string;
  split_label?: string | null;
  muscle?: string | null;
  duration_minutes?: number | null;
  done_sets: number;
  total_sets: number;
  quality: string;
  prev_session_id?: number | null;
  prev_date?: string | null;
  lifts: LiftDelta[];
};

export type KeyLift = {
  exercise_name: string;
  muscle?: string | null;
  load: string;
  weight?: number | null;
  reps?: number | null;
  delta_kg: number;
  delta_label: string;
  /** 是否存在更早对比基线；无基线时 delta_label 为「首次记录」 */
  has_baseline?: boolean;
  baseline_weight?: number | null;
  baseline_date?: string | null;
  trend: string;
  is_pr: boolean;
  last_date?: string | null;
  history?: number[];
};

export type TrainingDashboard = {
  as_of: string;
  headline: string;
  week: WeekRhythm;
  muscle_pulse: MusclePulse[];
  session_compare?: SessionCompare | null;
  key_lifts: KeyLift[];
};

export type ExerciseOption = {
  name: string;
  muscle: string;
  category: string;
  tips?: string | null;
  id?: string | null;
  thumb_url?: string | null;
};

export type AlternativesResponse = {
  muscle: string;
  options: string[];
  items: ExerciseOption[];
  banned_injuries: string[];
};

export function rebuildSubtitle(meta: Record<string, unknown>): string {
  const sets = meta.sets;
  const reps = (meta.reps as string) || "-";
  const weight = meta.weight;
  const timed = /分钟|秒/.test(reps) || meta.no_load === true;
  const parts: string[] = [];
  if (timed) parts.push(String(reps));
  else if (sets != null) parts.push(`${sets}×${reps}`);
  else parts.push(String(reps));
  if (weight != null && !timed) parts.push(`建议 ${weight}kg`);
  return parts.join(" · ");
}

/* ---------- 二期营养 ---------- */

export type MealType = "breakfast" | "lunch" | "dinner" | "snack";

export type FoodCategory =
  | "主食谷薯"
  | "肉蛋水产"
  | "豆奶乳品"
  | "蔬菜菌菇"
  | "水果"
  | "坚果油脂"
  | "饮品补剂"
  | "常见熟食外食";

export type CookState = "raw" | "cooked" | "ready";

export type FoodServingUnit = {
  unit: string;
  grams: number;
  hint?: string;
};

export type FoodOut = {
  id: number;
  food_code: string;
  name_zh: string;
  aliases: string[];
  category: string;
  cook_state: string;
  kcal: number;
  protein_g: number;
  carb_g: number;
  fat_g: number;
  fiber_g?: number | null;
  gi?: number | null;
  sodium_mg?: number | null;
  is_core: boolean;
  icon_key: string;
  icon_url: string;
  custom_image_url?: string | null;
  source: string;
  is_customized: boolean;
  /** 可选常见份量换算（后端落库后直出，前端优先消费） */
  servings?: FoodServingUnit[] | null;
};

export type FoodSearchOut = {
  total: number;
  limit: number;
  offset: number;
  items: FoodOut[];
};

export type RecentFoodOut = {
  food_id?: number | null;
  food_name: string;
  grams: number;
  kcal_per_100g?: number | null;
  food?: FoodOut | null;
};

export type MealEntryOut = {
  id: number;
  user_id: number;
  log_date: string;
  meal_type: string;
  food_id?: number | null;
  food_name: string;
  grams: number;
  kcal: number;
  protein_g: number;
  carb_g: number;
  fat_g: number;
  fiber_g?: number | null;
  source: string;
  icon_url?: string | null;
  photo_url?: string | null;
  chat_turn_id?: number | null;
  batch_id?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
};

export type MealEntryIn = {
  meal_type: MealType;
  food_id?: number | null;
  food_name?: string | null;
  grams: number;
  kcal?: number | null;
  protein_g?: number | null;
  carb_g?: number | null;
  fat_g?: number | null;
  fiber_g?: number | null;
  source?: "manual" | "ai" | "preset" | "custom" | null;
  photo_url?: string | null;
  chat_turn_id?: number | null;
};

export type MealEntriesBatchIn = {
  log_date?: string | null;
  meal_type?: MealType | null;
  client_batch_id?: string | null;
  items: MealEntryIn[];
};

export type MealEntriesBatchOut = {
  idempotent: boolean;
  batch_id?: string | null;
  log_date: string;
  entries: MealEntryOut[];
};

export type MealEntryPatchIn = {
  grams?: number | null;
  meal_type?: MealType | null;
  log_date?: string | null;
  kcal?: number | null;
  protein_g?: number | null;
  carb_g?: number | null;
  fat_g?: number | null;
  fiber_g?: number | null;
};

export type WaterOut = {
  log_date: string;
  ml: number;
  target_ml: number;
  updated_at?: string | null;
};

export type NutritionFormulaReference = {
  bmr: number;
  tdee: number;
  target_kcal: number;
  protein_g: number;
  carbs_g: number;
  fat_g: number;
  formula_note?: string | null;
};

export type NutritionDayTargets = {
  targets_ready: boolean;
  is_custom: boolean;
  missing_fields: string[];
  calorie_target?: number | null;
  protein_target_g?: number | null;
  carbs_target_g?: number | null;
  fat_target_g?: number | null;
  water_target_ml: number;
  formula_reference?: NutritionFormulaReference | null;
};

export type NutritionConsumed = {
  kcal: number;
  protein_g: number;
  carb_g: number;
  fat_g: number;
  fiber_g: number;
};

export type NutritionRemaining = {
  kcal: number;
  protein_g: number;
  carb_g: number;
  fat_g: number;
};

export type MealGroupOut = {
  meal_type: string;
  subtotal_kcal: number;
  subtotal_protein_g: number;
  subtotal_carb_g: number;
  subtotal_fat_g: number;
  entries: MealEntryOut[];
};

export type NutritionTrainingHint = {
  has_session: boolean;
  sessions?: Array<{
    id?: number;
    status?: string;
    split_label?: string | null;
    muscles?: string[];
    set_count?: number;
  }>;
  note?: string;
};

export type NutritionDayOut = {
  date: string;
  targets: NutritionDayTargets;
  consumed: NutritionConsumed;
  remaining?: NutritionRemaining | null;
  water: WaterOut;
  meals: MealGroupOut[];
  training_hint?: NutritionTrainingHint | null;
};

export type NutritionSummaryPeriod = "day" | "week" | "month";

export type NutritionDailyPoint = {
  date: string;
  kcal: number;
  protein_g: number;
  carb_g: number;
  fat_g: number;
  fiber_g: number;
  water_ml: number;
  entry_count: number;
};

export type NutritionPeriodAverages = NutritionConsumed & {
  avg_water_ml: number;
};

export type NutritionPeriodSummaryOut = {
  period: NutritionSummaryPeriod;
  start_date: string;
  end_date: string;
  total_days: number;
  logged_days: number;
  targets: NutritionDayTargets;
  selected_day: NutritionDailyPoint;
  averages: NutritionPeriodAverages;
  totals: NutritionConsumed;
  target_hit_days?: number | null;
  daily: NutritionDailyPoint[];
};

export type NutritionTargetsPatchIn = {
  reset?: boolean | null;
  calorie_target?: number | null;
  protein_target_g?: number | null;
  carbs_target_g?: number | null;
  fat_target_g?: number | null;
  water_target_ml?: number | null;
};

export type MealPresetItem = {
  meal_type?: MealType | null;
  food_id?: number | null;
  food_name?: string | null;
  grams: number;
  kcal: number;
  protein_g: number;
  carb_g: number;
  fat_g: number;
  fiber_g?: number | null;
};

export type MealPresetOut = {
  id: number;
  user_id: number;
  name: string;
  default_meal_type: string;
  items: MealPresetItem[];
  created_at?: string | null;
  updated_at?: string | null;
};

export type MealPresetCreateIn = {
  name: string;
  default_meal_type?: MealType;
  items: MealPresetItem[];
};

export type MealPresetPatchIn = {
  name?: string;
  default_meal_type?: MealType;
  items?: MealPresetItem[];
};

export type MealPresetApplyIn = {
  log_date?: string | null;
  meal_type?: MealType | null;
  client_batch_id?: string | null;
};

export const FOOD_CATEGORIES: FoodCategory[] = [
  "主食谷薯",
  "肉蛋水产",
  "豆奶乳品",
  "蔬菜菌菇",
  "水果",
  "坚果油脂",
  "饮品补剂",
  "常见熟食外食",
];

export const MEAL_TYPE_LABELS: Record<MealType, string> = {
  breakfast: "早餐",
  lunch: "午餐",
  dinner: "晚餐",
  snack: "加餐",
};

export const COOK_STATE_LABELS: Record<string, string> = {
  raw: "生",
  cooked: "熟",
  ready: "即食",
};
