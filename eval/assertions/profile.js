/**
 * 画像记忆与确认卡断言（metric: memory）。
 *
 * config:
 *   confirm_fields_empty: true           不允许触发 profile_confirm 卡
 *   confirm_fields_include: string[]     profile_confirm 卡必须包含指定字段
 *   confirmed_pending_nonempty: true     必须消费确认 pending（文本「好/改吧」落库）
 *   dismissed_pending_nonempty: true     必须消费拒绝 pending
 */
module.exports = (output, context) => {
  const c = (context && context.config) || {};
  const m = (context && context.metadata) || {};
  const confirm = m.profile_confirm_card || null;
  const fields =
    confirm && Array.isArray(confirm.items)
      ? confirm.items.map((it) => String(((it && it.meta) || {}).field || '')).filter(Boolean)
      : [];
  const confirmed = Array.isArray(m.confirmed_pending_ids) ? m.confirmed_pending_ids : [];
  const dismissed = Array.isArray(m.dismissed_pending_ids) ? m.dismissed_pending_ids : [];
  const errs = [];

  if (c.confirm_fields_empty && fields.length > 0) {
    errs.push(`unexpected_profile_confirm_fields=[${fields.join(',')}]`);
  }
  if (c.confirm_fields_include && c.confirm_fields_include.length) {
    for (const want of c.confirm_fields_include) {
      if (!fields.includes(want)) errs.push(`missing_confirm_field=${want}(got=[${fields.join(',')}])`);
    }
  }
  if (c.confirmed_pending_nonempty && confirmed.length === 0) {
    errs.push('confirmed_pending_ids_empty');
  }
  if (c.dismissed_pending_nonempty && dismissed.length === 0) {
    errs.push('dismissed_pending_ids_empty');
  }

  return { pass: errs.length === 0, score: errs.length ? 0 : 1, reason: errs.join('; ') };
};
