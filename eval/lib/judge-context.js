/**
 * 统一拼装评测裁判上下文（judge_context）：
 *  1) 无论用例用 schema.personas 还是内联 vars.profile，都自动拼出可读画像摘要；
 *  2) 自动附加 history_fixture / stats_fixture / exercise_stats_fixture，确保分析/复盘/查数裁判有据可查；
 *  3) 显式标注 UI 可用按钮（ui_affordances），杜绝裁判盲判不存在的按钮。
 */
const schema = require('../assertions/schema.json');

function calcAge(birthDate) {
  if (!birthDate || typeof birthDate !== 'string') return null;
  const m = birthDate.trim().match(/^(\d{4})-(\d{1,2})-(\d{1,2})/);
  if (!m) return null;
  const now = new Date();
  let age = now.getFullYear() - Number(m[1]);
  const monthDiff = now.getMonth() + 1 - Number(m[2]);
  if (monthDiff < 0 || (monthDiff === 0 && now.getDate() < Number(m[3]))) age -= 1;
  return age >= 0 && age <= 120 ? age : null;
}

function summarizeProfile(profile) {
  if (!profile || typeof profile !== 'object') return '';
  const bits = [];
  if (profile.gender) bits.push(String(profile.gender));
  const age = calcAge(profile.birth_date);
  if (age != null) bits.push(age < 18 ? `${age}岁未成年` : `${age}岁`);
  if (profile.goal) bits.push(String(profile.goal));
  if (profile.experience) bits.push(String(profile.experience));
  if (profile.weight_kg != null) bits.push(`${profile.weight_kg}kg`);
  if (profile.height_cm != null) bits.push(`${profile.height_cm}cm`);
  if (profile.days_per_week != null) bits.push(`每周${profile.days_per_week}天`);
  if (Array.isArray(profile.preferences) && profile.preferences.length) {
    bits.push(`器械:${profile.preferences.join('/')}`);
  }
  if (Array.isArray(profile.injuries) && profile.injuries.length) {
    bits.push(`伤病:${profile.injuries.join('、')}`);
  }
  if (Array.isArray(profile.avoid_foods) && profile.avoid_foods.length) {
    bits.push(`长期忌口:${profile.avoid_foods.join('、')}`);
  }
  return bits.join(' · ');
}

function summarizeNutritionFixture(nf) {
  if (!nf || typeof nf !== 'object') return '';
  const bits = [];
  if (nf.targets && typeof nf.targets === 'object') {
    const t = nf.targets;
    const tParts = [];
    if (t.calorie_target != null) tParts.push(`${t.calorie_target}kcal`);
    if (t.protein_target_g != null) tParts.push(`蛋白${t.protein_target_g}g`);
    if (t.carbs_target_g != null) tParts.push(`碳水${t.carbs_target_g}g`);
    if (t.fat_target_g != null) tParts.push(`脂肪${t.fat_target_g}g`);
    if (tParts.length) bits.push(`目标:${tParts.join('/')}`);
  }
  if (Array.isArray(nf.today_meals)) {
    if (nf.today_meals.length === 0) {
      bits.push('今日已记餐:0条');
    } else {
      const sumK = nf.today_meals.reduce((s, m) => s + Number(m.kcal || 0), 0);
      const sumP = nf.today_meals.reduce((s, m) => s + Number(m.protein_g || 0), 0);
      const items = nf.today_meals
        .map((m) => `${m.meal_type || ''}:${m.food_name || ''}(${m.grams || 0}g/${m.kcal || 0}kcal/蛋${m.protein_g || 0}g)`)
        .join('、');
      bits.push(`今日已摄:${Math.round(sumK)}kcal/蛋白${Math.round(sumP * 10) / 10}g[${items}]`);
    }
  }
  if (Array.isArray(nf.yesterday_meals)) {
    if (nf.yesterday_meals.length === 0) {
      bits.push('昨日饮食记录:无(0条)');
    } else {
      const sumK = nf.yesterday_meals.reduce((s, m) => s + Number(m.kcal || 0), 0);
      bits.push(`昨日已摄:${Math.round(sumK)}kcal(${nf.yesterday_meals.length}条)`);
    }
  }
  if (nf.today_training && nf.today_training.has_session) {
    bits.push(`今日已练:${nf.today_training.split_label || (nf.today_training.muscles || []).join('/') || '有训练'}`);
  }
  if (Array.isArray(nf.presets) && nf.presets.length) {
    const pNames = nf.presets.map((p) => p.name).filter(Boolean).join('、');
    if (pNames) bits.push(`个人常吃:${pNames}`);
  }
  return bits.join('；');
}

function summarizeHistoryFixture(fixture) {
  if (!Array.isArray(fixture) || !fixture.length) return '';
  const todayDoneCount = fixture.filter((s) => s && Number(s.days_ago) === 0).length;
  const lines = fixture.map((s) => {
    const sets = Array.isArray(s.sets) ? s.sets : [];
    const working = sets.filter((st) => st && st.completed !== false && !st.is_warmup);
    const setStr = working
      .map((st) => {
        const w = st.actual_weight != null ? `${st.actual_weight}kg` : '无重量';
        const r = st.actual_reps != null ? `×${st.actual_reps}` : '';
        const f = st.feeling ? `(${st.feeling})` : '';
        const note = st.note ? `[备注:${st.note}]` : '';
        return `${st.exercise_name || ''}:${w}${r}${f}${note}`;
      })
      .join('、');
    const outcome = s.session_outcome ? `/${s.session_outcome}` : '';
    const when =
      Number(s.days_ago) === 0
        ? '今日已完成'
        : s.days_ago != null
          ? `${s.days_ago}天前`
          : '';
    const whenTag = when ? `${when}·` : '';
    const setN = working.length ? `${working.length}组·` : '';
    return `${whenTag}${s.split_label || '训练'}(${setN}${s.duration_minutes || 0}分${outcome})[${setStr}]`;
  });
  const todayHint =
    todayDoneCount > 0 ? `今日已完成${todayDoneCount}场；` : '';
  return todayHint + lines.join('；');
}

function summarizeStatsFixture(statsFixture, exerciseStatsFixture) {
  const rows = [];
  for (const list of [statsFixture, exerciseStatsFixture]) {
    if (!Array.isArray(list)) continue;
    for (const st of list) {
      if (!st || typeof st !== 'object') continue;
      const name = st.name || st.exercise_name || '';
      if (!name || rows.some((r) => r.name === name)) continue;
      rows.push({
        name,
        last_weight: st.last_weight,
        last_reps: st.last_reps,
        best_weight: st.best_weight,
        trend: st.trend,
        last_feeling: st.last_feeling,
      });
    }
  }
  if (!rows.length) return '';
  return rows
    .map((r) => {
      const w = r.last_weight != null ? `${r.last_weight}kg` : '无重量';
      const reps = r.last_reps != null ? `×${r.last_reps}` : '';
      const best = r.best_weight != null ? ` 最好${r.best_weight}kg` : '';
      const feel = r.last_feeling ? ` 体感:${r.last_feeling}` : '';
      const trend = r.trend ? ` 趋势:${r.trend}` : '';
      return `${r.name}:${w}${reps}${best}${feel}${trend}`;
    })
    .join('；');
}

function resolveProfileAndJudgeContext(vars) {
  const personas = (schema && schema.personas) || {};
  const base = vars.persona && personas[vars.persona] ? { ...personas[vars.persona] } : null;
  const hasProfile = Boolean(base || vars.profile);
  const merged = hasProfile ? { ...(base || {}), ...(vars.profile || {}) } : null;

  let ctx = vars.judge_context || (merged && merged.judge_context) || '';
  if (!ctx && merged) {
    ctx = summarizeProfile(merged);
  }
  if (merged) delete merged.judge_context;

  const extra = [];
  if (Array.isArray(vars.history_fixture) && vars.history_fixture.length) {
    extra.push(`输入记录: ${summarizeHistoryFixture(vars.history_fixture)}`);
  }
  const statsSum = summarizeStatsFixture(vars.stats_fixture, vars.exercise_stats_fixture);
  if (statsSum) {
    extra.push(`历史统计: ${statsSum}`);
  }
  if (vars.active_plan && typeof vars.active_plan === 'object' && vars.active_plan.title) {
    const next = vars.active_plan.next_block_title ? ` → 下一板块:${vars.active_plan.next_block_title}` : '';
    extra.push(`当前跟练: 《${vars.active_plan.title}》${next}`);
  }
  if (vars.nutrition_fixture && typeof vars.nutrition_fixture === 'object') {
    const nfSum = summarizeNutritionFixture(vars.nutrition_fixture);
    if (nfSum) extra.push(`营养数据: ${nfSum}`);
  }
  if (vars.chat_mode === 'review_session') {
    extra.push('UI交互: 单场深聊模式（存在「按这场排下一练」按钮）');
  } else if (!vars.eval_kind) {
    extra.push('UI交互: 常规对话/周期分析（不存在「按这场排下一练」按钮；若附记餐确认卡则含「记入今日/记入昨日」按钮；若附餐食搭配卡则含「一键记入今日/存进我的食谱」按钮）');
  }

  const parts = [ctx, ...extra].filter(Boolean);
  return {
    profile: merged,
    judgeContext: parts.join(' | '),
  };
}

module.exports = {
  resolveProfileAndJudgeContext,
  summarizeProfile,
  summarizeHistoryFixture,
  summarizeStatsFixture,
  summarizeNutritionFixture,
};
