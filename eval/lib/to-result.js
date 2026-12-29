/**
 * 把 /api/eval/qa 的整份 JSON（eval body）组装成 promptfoo provider 结果。
 * provider.js 与 scripts/verify-case-static.mjs 共用这一份，避免后台试跑和 Promptfoo 各拼一次。
 *
 * options.mode：intent 时 output 改写成分类摘要（与 provider.js 原口径一致）
 * options.searchMode / options.question：只进 metadata，给断言区分「该不该搜」
 */
function formatDraftItem(it, withStruct = false) {
  const title = String((it && it.title) || '').trim();
  if (!title) return '';
  const meta = it.meta && typeof it.meta === 'object' ? it.meta : {};
  const sets = it.sets != null ? it.sets : meta.sets;
  const repsRaw = it.reps != null ? it.reps : meta.reps;
  const weightRaw = it.weight != null ? it.weight : meta.weight;
  const repsText = repsRaw == null || repsRaw === '' ? '' : String(repsRaw).trim();
  const duration = /分|秒|min/i.test(repsText);
  const bits = [];
  if (sets != null && sets !== '' && repsText) {
    bits.push(duration ? `${sets}×${repsText}` : `${sets}组×${/次|下|个/.test(repsText) ? repsText : `${repsText}次`}`);
  } else if (sets != null && sets !== '') {
    bits.push(`${sets}组`);
  } else if (repsText) {
    bits.push(duration || /次|下|个/.test(repsText) ? repsText : `${repsText}次`);
  }
  if (weightRaw != null && weightRaw !== '' && !duration) {
    const weight = String(weightRaw).trim();
    bits.push(/kg|公斤/i.test(weight) ? weight : `${weight}kg`);
  }
  if (withStruct) {
    const sr =
      Array.isArray(it.slot_roles) && it.slot_roles.length
        ? it.slot_roles.join('/')
        : '';
    const gear = it.gear || meta.gear || '';
    const tail = [sr, gear].filter(Boolean).join('·');
    if (tail) bits.push(tail);
  }
  return bits.length ? `${title}(${bits.join(' ')})` : title;
}

function hasDraftStructFields(items) {
  return items.some(
    (it) =>
      (Array.isArray(it.slot_roles) && it.slot_roles.length) ||
      it.gear ||
      (it.meta && it.meta.gear),
  );
}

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

function formatNutritionItem(it, cardMealType = '') {
  if (!it || typeof it !== 'object') return '';
  const meta = it.meta && typeof it.meta === 'object' ? it.meta : {};
  const name = String(it.food_name || it.title || meta.food_name || '').trim();
  if (!name) return '';
  const mtRaw = String(it.meal_type || meta.meal_type || cardMealType || '').trim();
  const mtLabel = MEAL_LABELS[mtRaw] || mtRaw;
  const grams = it.grams != null ? it.grams : meta.grams;
  const kcal = it.kcal != null ? it.kcal : meta.kcal;
  const p = it.protein_g != null ? it.protein_g : meta.protein_g;
  const est = Boolean(it.is_estimated ?? meta.is_estimated);
  const bits = [];
  if (grams != null && grams !== '') bits.push(`${Math.round(Number(grams) * 10) / 10}g`);
  if (kcal != null && kcal !== '') bits.push(`${Math.round(Number(kcal))}kcal`);
  if (p != null && p !== '') bits.push(`蛋${Math.round(Number(p) * 10) / 10}g`);
  if (est) bits.push('约估');
  const prefix = mtLabel ? `${mtLabel}·` : '';
  return bits.length ? `${prefix}${name}(${bits.join(' ')})` : `${prefix}${name}`;
}

function formatNutritionCardTotals(card, items) {
  const meta = (card && card.meta && typeof card.meta === 'object') ? card.meta : {};
  let kcal = Number(card.total_kcal ?? meta.total_kcal);
  let p = Number(card.total_protein_g ?? meta.total_protein_g);
  if (!Number.isFinite(kcal) && items.length) {
    let sumK = 0;
    let hasK = false;
    for (const it of items) {
      const k = Number(it.kcal ?? (it.meta && it.meta.kcal));
      if (Number.isFinite(k)) {
        sumK += k;
        hasK = true;
      }
    }
    if (hasK) kcal = sumK;
  }
  if (!Number.isFinite(p) && items.length) {
    let sumP = 0;
    let hasP = false;
    for (const it of items) {
      const v = Number(it.protein_g ?? (it.meta && it.meta.protein_g));
      if (Number.isFinite(v)) {
        sumP += v;
        hasP = true;
      }
    }
    if (hasP) p = sumP;
  }
  const parts = [];
  if (Number.isFinite(kcal)) parts.push(`共${Math.round(kcal)}kcal`);
  if (Number.isFinite(p)) parts.push(`蛋白${Math.round(p * 10) / 10}g`);
  return parts.length ? ` [${parts.join('·')}]` : '';
}

function toResult(data, options = {}) {
  const body = data || {};
  const mode = options.mode || null;
  const searchMode = options.searchMode || 'fixture';
  const intent = body.intent || {};
  const cards = Array.isArray(body.cards) ? body.cards : [];
  const cardSummary = cards
    .map((card) => {
      const ctype = card.card_type || 'training_draft';
      const title = card.title ? `《${card.title}》` : '';
      const items = Array.isArray(card.items) ? card.items : [];
      const rawOffset =
        card.target_date_offset != null
          ? card.target_date_offset
          : card.meta && card.meta.target_date_offset;
      const offset = formatOffsetTag(rawOffset);
      if (ctype === 'exercise_ref') {
        const names = items
          .map((it) => `${it.title}${it.exercise_id ? `(id=${it.exercise_id}${it.has_video ? '·含视频' : ''})` : ''}`)
          .join('、');
        return `[附动作卡] ${names || title}`;
      }
      if (ctype === 'plan_recommend') {
        const names = items.map((it) => it.title).filter(Boolean).join('、');
        return `[附荐计划卡] ${title}${names ? '：' + names : ''}`;
      }
      if (ctype === 'meal_draft' || ctype === 'meal_plan') {
        const tag = ctype === 'meal_draft' ? '[附记餐确认卡]' : '[附餐食搭配卡]';
        const cardMt = String(card.meal_type || (card.meta && card.meta.meal_type) || '').trim();
        const names = items.map((it) => formatNutritionItem(it, cardMt)).filter(Boolean).join('、');
        const cnt = card.item_count || items.length;
        const totals = formatNutritionCardTotals(card, items);
        const logDate = card.log_date || (card.meta && card.meta.log_date);
        const dateTag = offset || (logDate ? ` [date=${logDate}]` : '');
        return `${tag} ${title}${dateTag}${totals}(${cnt}项)${names ? '：' + names : ''}`;
      }
      const withStruct = hasDraftStructFields(items);
      const names = items.map((it) => formatDraftItem(it, withStruct)).filter(Boolean).join('、');
      const cnt = card.item_count || items.length;
      return `[附训练草稿卡] ${title}${offset}(${cnt}项)${names ? '：' + names : ''}`;
    })
    .join('\n');

  const answerText = cardSummary ? `${body.answer || ''}\n${cardSummary}`.trim() : body.answer;
  const output =
    mode === 'intent'
      ? `topic=${intent.topic || '-'}  domain=${intent.domain || '-'}  plan_kind=${intent.plan_kind || '-'}  route=${body.route || '-'}`
      : answerText;

  const usage = body.token_usage || {};
  const tokenUsage =
    usage.total || usage.prompt || usage.completion
      ? {
          prompt: Number(usage.prompt || 0),
          completion: Number(usage.completion || 0),
          total: Number(usage.total || 0),
        }
      : undefined;

  return {
    output,
    ...(tokenUsage ? {tokenUsage} : {}),
    metadata: {
      route: body.route,
      branch: body.branch,
      kb: body.kb,
      search: body.search,
      citations: body.citations,
      intent: body.intent,
      model_called: body.model_called,
      suggestions: body.suggestions,
      cards,
      profile_confirm_card: body.profile_confirm_card || null,
      confirmed_pending_ids: Array.isArray(body.confirmed_pending_ids) ? body.confirmed_pending_ids : [],
      dismissed_pending_ids: Array.isArray(body.dismissed_pending_ids) ? body.dismissed_pending_ids : [],
      clarify_reason: body.clarify_reason || null,
      insight: body.insight || null,
      report: body.report || null,
      stats: body.stats || {queried: false, filter: {}, tool_calls: [], hits: []},
      analysis: body.analysis || {tool_calls: [], context_session_id: null},
      langfuse: body.langfuse || null,
      latency_ms: Number(body.latency_ms || 0),
      token_usage: usage,
      answer_chars: typeof body.answer === 'string' ? body.answer.length : 0,
      search_mode: searchMode,
      question: options.question,
    },
  };
}

module.exports = {toResult, formatDraftItem};
