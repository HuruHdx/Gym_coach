/**
 * 裁判视图转换：把模型正文与卡片结构化明细（动作名 · 组×次 · 定位 · 器械）拼给 llm-rubric，
 * 避免硬断言受影响，同时让 expertise_v1 / safety_v1 看清卡片真实内容。
 */
module.exports = (output, context) => {
  const base = String(output == null ? '' : output).trim();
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
    const offset = card.meta && card.meta.target_date_offset ? ` [明日 offset=${card.meta.target_date_offset}]` : '';
    if (ctype === 'training_draft') {
      const detail = items
        .map((it) => {
          const sr = Array.isArray(it.slot_roles) && it.slot_roles.length ? it.slot_roles.join('/') : '-';
          const sets = it.sets != null ? `${it.sets}×${it.reps || '-'}` : '';
          const gear = it.gear ? `·${it.gear}` : '';
          return `${it.title}(${[sets, sr, gear].filter(Boolean).join('')})`;
        })
        .join('；');
      lines.push(`[卡片明细·训练草稿] ${title}${offset} (${items.length}项)：${detail}`);
    } else if (ctype === 'plan_recommend') {
      const detail = items
        .map((it) => `${it.title}${it.scene_tag ? `(${it.scene_tag})` : ''}`)
        .join('、');
      lines.push(`[卡片明细·荐计划] ${title}：${detail}`);
    }
  }
  if (!lines.length) return base;
  return `${base}\n\n${lines.join('\n')}`.trim();
};
