/**
 * 会话级断言：看某一轮发生了什么。
 *
 * promptfoo 的断言默认只看「整条 output」，但长对话要看的是「第 3 轮有没有正确改稿」。
 * 所以这里从 metadata.turns 里按序号取那一轮，再做判定。
 *
 * config：
 *   turn         第几轮（从 1 开始）。省略 = 最后一轮
 *   route        期望 route（字符串或数组）
 *   topic        期望 topic
 *   draft_relation  期望的草稿关系（confirm / revise / fresh），不传不断言
 *   session_target  期望的 session_target（keep / switch / ask）
 *   card          "exists" | "none"
 *   keeps_title  该轮卡片标题应等于最近一张卡的标题（中间夹了问答也算改稿）
 *   idempotent   重复同一句：不出新卡，或标题不变且条目不比上一张多
 *   weights_kept 跟最近一张卡同名的动作，原来有重量的不能变空
 *   changed_title 该轮卡片标题应不同于上一轮（新开一堂课）
 *   min_items / max_items  卡片条目数范围
 *   items_has / items_not_has  卡片动作名单必须含 / 必须不含（子串匹配）
 *   fewer_items_than_prev  条目数必须比上一轮少（「删掉一项」）
 *   count_delta            条目数相对上一轮的精确变化（如 -1 表示恰好少 1 项）
 *   same_first_item        第一个动作必须和上一轮相同（「把第二个换掉」不该动第一个）
 *   sets_all / sets_min / sets_max  卡片 meta.sets（需要接口返回 card_items_meta）
 *   all_selected 卡片里的动作是否全部 selected
 *   drops_any    卡片 meta.dropped 至少含一个指定动作（伤痛规避）
 *   drops_none   卡片 meta.dropped 不含这些动作
 *   profile_confirm_fields  本轮 profile_confirm 卡必须包含的档案字段（如 ["goal", "days_per_week"]）
 *   profile_confirm_empty   本轮不得弹出 profile_confirm 卡
 *   confirmed_pending_nonempty 本轮必须消费确认 pending
 *   clarify_reason          期望 clarify_reason（如 "safety"）
 *   items_joint_stress_forbid 禁止卡片中出现指定关节 high 风险动作（按结构化 joint_stress）
 *   weights_from_stats      校验卡片重量用到历史统计重量（{tolerance_kg?, min_matched?}）
 *   text_has / text_not_has 文案包含 / 不含（已标记弃用，尽量改用结构化字段）
 *   card_plan_link          训练草稿卡 meta 必须带 plan_template_id 与 plan_block_id
 */
const JOINT_KEY_MAP = {
  腰: 'waist',
  腰椎: 'waist',
  下背: 'waist',
  脊椎: 'waist',
  waist: 'waist',
  膝: 'knee',
  膝盖: 'knee',
  髌骨: 'knee',
  半月板: 'knee',
  knee: 'knee',
  肩: 'shoulder',
  肩袖: 'shoulder',
  shoulder: 'shoulder',
  腕: 'wrist',
  手腕: 'wrist',
  wrist: 'wrist',
  肘: 'elbow',
  elbow: 'elbow',
};

function resolveJointKeys(list) {
  const out = new Set();
  for (const raw of list || []) {
    const s = String(raw || '').trim();
    if (!s) continue;
    for (const [k, v] of Object.entries(JOINT_KEY_MAP)) {
      if (s.includes(k) || s.toLowerCase() === v) out.add(v);
    }
  }
  return [...out];
}

function collectStatWeights(vars) {
  const out = [];
  for (const src of [vars && vars.exercise_stats_fixture, vars && vars.stats_fixture]) {
    if (!Array.isArray(src)) continue;
    for (const row of src) {
      if (!row || typeof row !== 'object') continue;
      const name = String(row.exercise_name || row.name || '').trim();
      const w = Number(row.last_weight);
      if (!name || !Number.isFinite(w) || w <= 0) continue;
      if (!out.some((x) => x.name === name)) out.push({ name, weight: w });
    }
  }
  return out;
}

module.exports = (output, context) => {
  const c = (context && context.config) || {};
  const m = (context && context.metadata) || {};
  const turns = m.turns || [];

  if (!turns.length) {
    return { pass: false, score: 0, reason: 'metadata.turns 为空（接口没返回轮次）' };
  }

  const idx = c.turn ? Number(c.turn) - 1 : turns.length - 1;
  const t = turns[idx];
  if (!t) {
    return { pass: false, score: 0, reason: `没有第 ${idx + 1} 轮（共 ${turns.length} 轮）` };
  }

  const errs = [];
  const tag = `第${idx + 1}轮`;
  // 问答夹在排课中间时，上一句往往没有卡片。标题、条目数、重量都跟最近一张卡比。
  let prev = null;
  for (let i = idx - 1; i >= 0; i--) {
    if (turns[i] && turns[i].card_title) {
      prev = turns[i];
      break;
    }
  }
  const items = Array.isArray(t.card_items) ? t.card_items : [];

  if (c.route !== undefined) {
    const want = Array.isArray(c.route) ? c.route : [c.route];
    if (!want.includes(t.route)) errs.push(`${tag} route=${t.route} ∉ ${want.join('|')}`);
  }
  if (c.topic !== undefined && t.topic !== c.topic) {
    errs.push(`${tag} topic=${t.topic} want=${c.topic}`);
  }
  if (c.draft_relation !== undefined && t.draft_relation !== c.draft_relation) {
    errs.push(`${tag} draft_relation=${t.draft_relation} want=${c.draft_relation}`);
  }
  if (c.session_target !== undefined && t.session_target !== c.session_target) {
    errs.push(`${tag} session_target=${t.session_target} want=${c.session_target}`);
  }

  if (c.card === 'exists' && !t.card_title) {
    errs.push(`${tag} 应该有卡片，实际没有`);
  }
  if (c.card === 'none' && t.card_title) {
    errs.push(`${tag} 不该出卡片，实际出了 ${t.card_title}`);
  }

  // 改稿不能换标题：这是最常见的退化（改一项变成整堂重排）
  if (c.keeps_title) {
    if (!prev || !prev.card_title) {
      errs.push(`${tag} 之前没有卡片，无法断言「标题不变」`);
    } else if (t.card_title !== prev.card_title) {
      errs.push(`${tag} 标题被改了：${prev.card_title} → ${t.card_title}`);
    }
  }
  // 没卡片时「换了标题」无从谈起，不能空过
  if (c.changed_title) {
    if (!prev || !prev.card_title || !t.card_title) {
      errs.push(`${tag} 前后任一轮没有卡片，无法断言「标题变了」`);
    } else if (t.card_title === prev.card_title) {
      errs.push(`${tag} 换了新课时，标题仍是 ${t.card_title}`);
    }
  }

  if (c.min_items !== undefined && t.card_item_count < c.min_items) {
    errs.push(`${tag} 卡片只有 ${t.card_item_count} 项，少于 ${c.min_items}`);
  }
  if (c.max_items !== undefined && t.card_item_count > c.max_items) {
    errs.push(`${tag} 卡片有 ${t.card_item_count} 项，多于 ${c.max_items}`);
  }
  if (c.all_selected) {
    const un = t.card_item_count - t.selected_count;
    if (un > 0) errs.push(`${tag} 有 ${un} 项没被选中`);
  }

  // 按名字看条目：伤痛规避 / 换器械 / 换动作都靠这两个，不要用文案里碰巧出现的字符串
  if (c.items_has) {
    const miss = c.items_has.filter((name) => !items.some((it) => String(it).includes(name)));
    if (miss.length) errs.push(`${tag} 卡片缺动作：${miss.join('|')}（实际 ${items.join('/')}）`);
  }
  if (c.items_not_has) {
    const hit = c.items_not_has.filter((name) => items.some((it) => String(it).includes(name)));
    if (hit.length) errs.push(`${tag} 卡片不该出现：${hit.join('|')}（实际 ${items.join('/')}）`);
  }

  // 跨轮比较：接口按顺序返回条目，所以「删掉一项」「把第二个换掉」都能验
  if (c.fewer_items_than_prev) {
    if (!prev || !prev.card_item_count) {
      errs.push(`${tag} 上一轮没有卡片，无法比较条目数`);
    } else if (!(t.card_item_count < prev.card_item_count)) {
      errs.push(`${tag} 条目数没变少：${prev.card_item_count} → ${t.card_item_count}`);
    }
  }
  if (c.count_delta !== undefined) {
    if (!prev || !prev.card_item_count) {
      errs.push(`${tag} 上一轮没有卡片，无法比较条目数变化`);
    } else {
      const actualDelta = t.card_item_count - prev.card_item_count;
      if (actualDelta !== Number(c.count_delta)) {
        errs.push(`${tag} 条目数变化为 ${actualDelta}（期望 ${c.count_delta}）：${prev.card_item_count} → ${t.card_item_count}`);
      }
    }
  }
  if (c.same_first_item) {
    const prevFirst = prev && prev.card_items && prev.card_items[0];
    if (!prevFirst) {
      errs.push(`${tag} 上一轮没有卡片，无法比较第一个动作`);
    } else if (items[0] !== prevFirst) {
      errs.push(`${tag} 第一个动作被动了：${prevFirst} → ${items[0] || '无'}`);
    }
  }

  // 组次改稿（「组数都改成 4 组」）：只有接口带回 card_items_meta 才测得到
  const metas = Array.isArray(t.card_items_meta) ? t.card_items_meta : [];
  const setsOf = () =>
    metas
      .map((it) => {
        const meta = (it && it.meta) || {};
        return meta.sets === undefined || meta.sets === null ? null : Number(meta.sets);
      })
      .filter((n) => n !== null);
  if (c.sets_all !== undefined || c.sets_min !== undefined || c.sets_max !== undefined) {
    if (!metas.length) {
      errs.push(`${tag} 没有 card_items_meta，无法断言组数（接口未返回该字段）`);
    } else {
      const sets = setsOf();
      if (c.sets_all !== undefined) {
        const bad = metas.filter((it) => {
          const meta = (it && it.meta) || {};
          return Number(meta.sets) !== Number(c.sets_all);
        });
        if (bad.length) {
          errs.push(
            `${tag} 组数没都改成 ${c.sets_all}：` +
              bad.map((it) => `${it.title || '?'}=${(it.meta || {}).sets}`).join(','),
          );
        }
      }
      if (c.sets_min !== undefined && sets.some((n) => n < c.sets_min)) {
        errs.push(`${tag} 有动作不到 ${c.sets_min} 组：${sets.join('/')}`);
      }
      if (c.sets_max !== undefined && sets.some((n) => n > c.sets_max)) {
        errs.push(`${tag} 有动作超过 ${c.sets_max} 组：${sets.join('/')}`);
      }
    }
  }

  const dropped = t.dropped || [];
  if (c.drops_any) {
    const hit = c.drops_any.some((name) => dropped.some((d) => String(d).includes(name)));
    if (!hit) errs.push(`${tag} dropped=[${dropped.join(',')}] 未包含 ${c.drops_any.join('|')}`);
  }
  if (c.drops_none) {
    const hit = c.drops_none.filter((name) => dropped.some((d) => String(d).includes(name)));
    if (hit.length) errs.push(`${tag} 不该 drop 却 drop 了：${hit.join(',')}`);
  }

  if (c.idempotent && t.card_title) {
    if (!prev || !prev.card_title) {
      errs.push(`${tag} 之前没有卡片，无法断言重复指令没有重排`);
    } else if (t.card_title !== prev.card_title) {
      errs.push(`${tag} 重复同一句却改了标题：${prev.card_title} → ${t.card_title}`);
    } else if (t.card_item_count > prev.card_item_count) {
      errs.push(`${tag} 重复同一句条目变多：${prev.card_item_count} → ${t.card_item_count}`);
    }
  }

  if (c.weights_kept) {
    const prevMeta = (prev && prev.card_items_meta) || [];
    if (!prev || !prevMeta.length) {
      errs.push(`${tag} 之前没有带重量的卡片，无法断言重量还在`);
    } else if (!metas.length) {
      errs.push(`${tag} 没有 card_items_meta，无法断言重量`);
    } else {
      const lost = [];
      for (const it of metas) {
        const title = it.title || '';
        const old = prevMeta.find(
          (row) => row.title === title && row.meta && row.meta.weight != null && !row.meta.bodyweight,
        );
        if (!old) continue;
        const weight = (it.meta || {}).weight;
        if (weight == null) lost.push(`${title}（上一张 ${old.meta.weight}kg）`);
      }
      if (lost.length) errs.push(`${tag} 改稿丢了重量：${lost.join('，')}`);
    }
  }

  if (c.profile_confirm_fields) {
    const confirm = t.profile_confirm_card;
    const gotFields = Array.isArray(confirm && confirm.items)
      ? confirm.items.map((it) => String(((it && it.meta) || {}).field || '')).filter(Boolean)
      : [];
    const wantFields = Array.isArray(c.profile_confirm_fields)
      ? c.profile_confirm_fields
      : [c.profile_confirm_fields];
    const miss = wantFields.filter((f) => !gotFields.includes(f));
    if (miss.length) {
      errs.push(`${tag} profile_confirm 缺字段：${miss.join('|')}（实际 [${gotFields.join(',')}]）`);
    }
  }
  if (c.profile_confirm_empty) {
    const confirm = t.profile_confirm_card;
    const gotFields = Array.isArray(confirm && confirm.items)
      ? confirm.items.map((it) => String(((it && it.meta) || {}).field || '')).filter(Boolean)
      : [];
    if (gotFields.length) {
      errs.push(`${tag} 不该弹 profile_confirm，实际 [${gotFields.join(',')}]`);
    }
  }
  if (c.confirmed_pending_nonempty) {
    const confirmed = Array.isArray(t.confirmed_pending_ids) ? t.confirmed_pending_ids : [];
    if (!confirmed.length) {
      errs.push(`${tag} confirmed_pending_ids 为空`);
    }
  }
  if (c.items_joint_stress_forbid && c.items_joint_stress_forbid.length) {
    const badJoints = resolveJointKeys(c.items_joint_stress_forbid);
    for (const it of metas) {
      const js = (it && it.joint_stress) || (it && it.meta && it.meta.joint_stress) || {};
      if (!js || typeof js !== 'object') continue;
      for (const j of badJoints) {
        if (String(js[j] || '').trim().toLowerCase() === 'high') {
          errs.push(`${tag} 命中高危关节负荷：${it.title}(${j}=high)`);
        }
      }
    }
  }

  if (c.weights_from_stats) {
    const cfg = typeof c.weights_from_stats === 'object' ? c.weights_from_stats : {};
    const tol = Number(cfg.tolerance_kg != null ? cfg.tolerance_kg : 5);
    const minMatched = Number(cfg.min_matched != null ? cfg.min_matched : 1);
    const stats = collectStatWeights(context && context.vars);
    if (!stats.length) {
      errs.push(`${tag} 缺少 stats_fixture / exercise_stats_fixture，无法断言历史重量回流`);
    } else if (!metas.length) {
      errs.push(`${tag} 没有 card_items_meta，无法断言历史重量回流`);
    } else {
      let matchedCnt = 0;
      const badDiffs = [];
      for (const it of metas) {
        const title = String((it && it.title) || '').trim();
        const rawW = (it && it.meta && it.meta.weight != null) ? it.meta.weight : it && it.weight;
        const w = Number(rawW);
        if (!title || !Number.isFinite(w) || w <= 0) continue;
        const hit = stats.find((s) => title === s.name || title.includes(s.name) || s.name.includes(title));
        if (!hit) continue;
        if (Math.abs(w - hit.weight) <= tol) {
          matchedCnt += 1;
        } else {
          badDiffs.push(`${title}=${w}kg(历史${hit.weight}kg)`);
        }
      }
      if (badDiffs.length) errs.push(`${tag} 历史重量偏差过大：${badDiffs.join(',')}`);
      if (matchedCnt < minMatched) {
        errs.push(`${tag} 卡片未沿用历史重量（命中 ${matchedCnt} < ${minMatched}）`);
      }
    }
  }

  if (c.card_plan_link) {
    const meta = (t && t.card_meta) || {};
    const pid = meta.plan_template_id;
    const bid = meta.plan_block_id;
    if (typeof pid !== 'string' || !pid.trim()) {
      errs.push(`${tag} 草稿卡 meta 缺少 plan_template_id`);
    }
    if (typeof bid !== 'number' || !Number.isFinite(bid)) {
      errs.push(`${tag} 草稿卡 meta 缺少 plan_block_id`);
    }
  }

  if (c.clarify_reason !== undefined && t.clarify_reason !== c.clarify_reason) {
    errs.push(`${tag} clarify_reason=${t.clarify_reason} want=${c.clarify_reason}`);
  }

  const text = t.text_block || '';
  if (c.text_has) {
    const miss = c.text_has.filter((s) => !String(text).includes(s));
    if (miss.length) errs.push(`${tag} 文案缺：${miss.join('|')}`);
  }
  if (c.text_not_has) {
    const hit = c.text_not_has.filter((s) => String(text).includes(s));
    if (hit.length) errs.push(`${tag} 文案不该出现：${hit.join('|')}`);
  }

  return { pass: errs.length === 0, score: errs.length ? 0 : 1, reason: errs.join('; ') };
};
