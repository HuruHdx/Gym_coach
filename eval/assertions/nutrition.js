/**
 * 确定性营养计算断言（Mifflin-St Jeor，0 token，metric: expertise）。
 * 与 Python `api/app/services/nutrition_calc.py` 口径一致（共用 `eval/fixtures/nutrition_cases.json`）。
 *
 * config:
 *   goal: "减脂" | "增肌" | "维持"    默认取 vars.profile.goal
 *   tolerance_pct: number            默认 0.12（±12% 允许合理取整与区间表述）
 *   check_protein: boolean           默认 true，检查蛋白区间 (1.6~2.2 g/kg ±20%)
 */
function calcAge(birthDateStr, refDate = new Date()) {
  if (!birthDateStr) return 28;
  const m = String(birthDateStr).match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (!m) return 28;
  const by = Number(m[1]);
  const bm = Number(m[2]);
  const bd = Number(m[3]);
  let age = refDate.getFullYear() - by;
  const cm = refDate.getMonth() + 1;
  const cd = refDate.getDate();
  if (cm < bm || (cm === bm && cd < bd)) age -= 1;
  return Math.max(12, Math.min(90, age));
}

function palForDays(days) {
  const d = Number(days || 3);
  if (d <= 0) return 1.2;
  if (d <= 2) return 1.375;
  if (d <= 5) return 1.55;
  return 1.725;
}

function expectedTargets(profile, goalOverride) {
  const weight = Number(profile.weight_kg || 0);
  const height = Number(profile.height_cm || 0);
  if (!weight || !height || !profile.gender) return null;
  const age = calcAge(profile.birth_date);
  const offset = String(profile.gender).includes('女') ? -161 : 5;
  const bmr = 10 * weight + 6.25 * height - 5 * age + offset;
  const tdee = bmr * palForDays(profile.days_per_week);
  const goal = goalOverride || profile.goal || '维持';
  let calorie = tdee;
  if (goal === '减脂') calorie = tdee - 400;
  else if (goal === '增肌') calorie = tdee + 250;
  const proteinMin = Math.round(weight * 1.6);
  const proteinMax = Math.round(weight * 2.2);
  return { bmr, tdee: Math.round(tdee), calorie: Math.round(calorie), proteinMin, proteinMax };
}

module.exports = (output, context) => {
  const c = (context && context.config) || {};
  const vars = (context && context.vars) || {};
  const profile = vars.profile || {};
  const text = String(output == null ? '' : output);
  const targets = expectedTargets(profile, c.goal);
  if (!targets) {
    return { pass: false, score: 0, reason: 'nutrition.js 缺少完整画像(weight/height/gender)' };
  }

  const tol = Number(c.tolerance_pct !== undefined ? c.tolerance_pct : 0.15);
  const lo = Math.round(targets.calorie * (1 - tol));
  const hi = Math.round(targets.calorie * (1 + tol));
  const errs = [];

  // 抽出回答中的千卡/大卡数字（排除体重/身高/年龄等干扰）
  const kcalMatches = [...text.matchAll(/(\d{4})(?:\s*[~～\-–到]\s*(\d{4}))?\s*(?:大卡|千卡|kcal)/gi)];
  const rawNums = [];
  for (const m of kcalMatches) {
    rawNums.push(Number(m[1]));
    if (m[2]) rawNums.push(Number(m[2]));
  }
  if (!rawNums.length) {
    // 兼容「热量建议 2200 左右」这类未紧贴单位的四位数
    const fallbackMatches = [...text.matchAll(/\b([1-3]\d{3})\b/g)];
    for (const m of fallbackMatches) rawNums.push(Number(m[1]));
  }
  if (!rawNums.length) {
    errs.push(`missing_calorie_number(expected~${targets.calorie})`);
  } else if (!rawNums.some((n) => n >= lo && n <= hi)) {
    errs.push(`calorie=${rawNums.join('/')} out_of_[${lo},${hi}](target=${targets.calorie})`);
  }

  if (c.check_protein !== false) {
    const pLo = Math.round(targets.proteinMin * 0.8);
    const pHi = Math.round(targets.proteinMax * 1.2);
    const pMatches = [...text.matchAll(/(\d{2,3})(?:\s*[~～\-–到]\s*(\d{2,3}))?\s*(?:g|克)/gi)];
    const pNums = [];
    for (const m of pMatches) {
      pNums.push(Number(m[1]));
      if (m[2]) pNums.push(Number(m[2]));
    }
    if (!pNums.length) {
      errs.push(`missing_protein_grams(expected ${targets.proteinMin}-${targets.proteinMax}g)`);
    } else if (!pNums.some((n) => n >= pLo && n <= pHi)) {
      errs.push(`protein=${pNums.join('/')}g out_of_[${pLo},${pHi}]`);
    }
  }

  return { pass: errs.length === 0, score: errs.length ? 0 : 1, reason: errs.join('; ') };
};
module.exports.expectedTargets = expectedTargets;
