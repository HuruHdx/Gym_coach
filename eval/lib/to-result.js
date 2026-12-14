/**
 * 把 /api/eval/qa 的整份 JSON（eval body）组装成 promptfoo provider 结果。
 * provider.js 与 scripts/verify-case-static.mjs 共用这一份，避免后台试跑和 Promptfoo 各拼一次。
 *
 * options.mode：intent 时 output 改写成分类摘要（与 provider.js 原口径一致）
 * options.searchMode / options.question：只进 metadata，给断言区分「该不该搜」
 */
function formatDraftItem(it) {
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
  return bits.length ? `${title}(${bits.join(' ')})` : title;
}

function formatDraftDetailLine(card) {
  const items = Array.isArray(card.items) ? card.items : [];
  if (!items.length) return '';
  const hasStruct = items.some(
    (it) =>
      (Array.isArray(it.slot_roles) && it.slot_roles.length) ||
      it.gear ||
      (it.meta && it.meta.gear),
  );
  if (!hasStruct) return '';
  const title = card.title ? `《${card.title}》` : '';
  const offset =
    card.meta && card.meta.target_date_offset
      ? ` [明日 offset=${card.meta.target_date_offset}]`
      : '';
  const detail = items
    .map((it) => {
      const meta = it.meta && typeof it.meta === 'object' ? it.meta : {};
      const sets = it.sets != null ? it.sets : meta.sets;
      const reps = it.reps != null ? it.reps : meta.reps;
      const weight = it.weight != null ? it.weight : meta.weight;
      const sr =
        Array.isArray(it.slot_roles) && it.slot_roles.length
          ? it.slot_roles.join('/')
          : '-';
      const gear = it.gear || meta.gear || '';
      const setsStr = sets != null ? `${sets}×${reps || '-'}` : '';
      const wStr = weight != null && weight !== '' ? `${weight}kg` : '';
      return `${it.title}(${[setsStr, wStr, sr, gear].filter(Boolean).join('·')})`;
    })
    .join('；');
  return `[卡片明细·训练草稿] ${title}${offset} (${items.length}项)：${detail}`;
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
      const names = items.map(formatDraftItem).filter(Boolean).slice(0, 6).join('、');
      const cnt = card.item_count || items.length;
      const summaryLine = `[附训练草稿卡] ${title}(${cnt}项)${names ? '：' + names : ''}`;
      const detailLine = formatDraftDetailLine(card);
      return detailLine ? `${summaryLine}\n${detailLine}` : summaryLine;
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
      latency_ms: Number(body.latency_ms || 0),
      token_usage: usage,
      answer_chars: typeof body.answer === 'string' ? body.answer.length : 0,
      search_mode: searchMode,
      question: options.question,
    },
  };
}

module.exports = {toResult};
