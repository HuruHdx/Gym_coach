/**
 * 裁判视图转换：把模型正文与卡片结构化明细（动作名 · 组×次 · 重量 · 定位 · 器械）拼给 llm-rubric，
 * 避免硬断言受影响，同时让 expertise_v1 / safety_v1 / qa_quality_v2 看清卡片真实内容。
 * 若 to-result.js 已输出 [卡片明细·...] 则直接复用，避免重复拼接。
 */
const MEAL_LABELS = {
  breakfast: '早餐',
  lunch: '午餐',
  dinner: '晚餐',
  snack: '加餐',
};

function formatOffsetTag(rawOffset) {
  const n = Number(rawOffset || 0);
  if (!Number.isFinite(n) || n === 0) return '';
  if (n === -1) return ' [昨日 offset=-1]';
  if (n === 1) return ' [明日 offset=1]';
  return ` [offset=${n}]`;
}

module.exports = (output, context) => {
  const base = String(output == null ? '' : output).trim();
  if (
    base.includes('[卡片明细·') ||
    base.includes('[附训练草稿卡]') ||
    base.includes('[附记餐确认卡]') ||
    base.includes('[附餐食搭配卡]')
  ) {
    return base;
  }
  const meta =
    (context && context.providerResponse && context.providerResponse.metadata) ||
    (context && context.metadata) ||
    {};
  const cards = Array.isArray(meta.cards) ? meta.cards : [];
  if (!cards.length) return base;

  const lines = [];
  for (const card of cards) {
    const ctype = card.card_type || 'training_draft';
    const title = card.title ? `《${card.title}》` : '';
    const items = Array.isArray(card.items) ? card.items : [];
    const rawOffset =
      card.target_date_offset != null
        ? card.target_date_offset
        : card.meta && card.meta.target_date_offset;
    const offset = formatOffsetTag(rawOffset);
    if (ctype === 'training_draft') {
      const detail = items
        .map((it) => {
          const sr = Array.isArray(it.slot_roles) && it.slot_roles.length ? it.slot_roles.join('/') : '-';
          const sets = it.sets != null ? `${it.sets}×${it.reps || '-'}` : '';
          const weight = it.weight != null ? `${it.weight}kg` : (it.meta && it.meta.weight != null ? `${it.meta.weight}kg` : '');
          const gear = it.gear ? `${it.gear}` : '';
          return `${it.title}(${[sets, weight, sr, gear].filter(Boolean).join('·')})`;
        })
        .join('；');
      lines.push(`[卡片明细·训练草稿] ${title}${offset} (${items.length}项)：${detail}`);
    } else if (ctype === 'plan_recommend') {
      const detail = items
        .map((it) => `${it.title}${it.scene_tag ? `(${it.scene_tag})` : ''}`)
        .join('、');
      lines.push(`[卡片明细·荐计划] ${title}：${detail}`);
    } else if (ctype === 'exercise_ref') {
      const detail = items
        .map((it) => `${it.title}${it.exercise_id ? `(id=${it.exercise_id})` : ''}`)
        .join('、');
      lines.push(`[卡片明细·动作参考] ${title}：${detail}`);
    } else if (ctype === 'meal_draft' || ctype === 'meal_plan') {
      const label = ctype === 'meal_draft' ? '记餐确认' : '餐食搭配';
      const cardMt = String(card.meal_type || (card.meta && card.meta.meal_type) || '').trim();
      const detail = items
        .map((it) => {
          const mtRaw = String(it.meal_type || (it.meta && it.meta.meal_type) || cardMt || '').trim();
          const mt = MEAL_LABELS[mtRaw] || mtRaw;
          const name = it.food_name || it.title || '';
          const g = it.grams != null ? `${it.grams}g` : '';
          const k = it.kcal != null ? `${Math.round(Number(it.kcal))}kcal` : '';
          const p = it.protein_g != null ? `蛋${it.protein_g}g` : '';
          return `${mt ? `${mt}·` : ''}${name}(${[g, k, p].filter(Boolean).join('·')})`;
        })
        .join('；');
      lines.push(`[卡片明细·${label}] ${title}${offset} (${items.length}项)：${detail}`);
    }
  }
  if (!lines.length) return base;
  return `${base}\n\n${lines.join('\n')}`.trim();
};
