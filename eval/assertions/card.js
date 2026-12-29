/**
 * 结构化卡片断言（metric: plan）。
 *
 * config:
 *   exists: true                      必须至少有一张主卡
 *   empty: true                       必须没有主卡
 *   card_type: "training_draft"|"plan_recommend"|"exercise_ref"
 *   min_items / max_items: number     第一张匹配卡片的条目数范围
 *   muscles_include: string[]         卡片动作覆盖这些部位（子串匹配）
 *   target_date_offset: number        card.meta.target_date_offset 校验（缺省按 0）
 *   compound_before_isolation: true   复合主项(main)不能排在单关节孤立(isolation)之后
 *   equipment_allowed: string[]       所有有器械记录的动作，其 gear 必须属于允许集合
 *   reps_min / reps_max: number       主要抗阻动作的次数区间落在 [reps_min, reps_max]（允许区间有交集）
 *   items_joint_stress_forbid: string[] 禁止出现对这些部位为高风险（joint_stress[joint]==="high"）的动作（如 ["腰"] / ["膝"]）
 *   weights_from_stats: {tolerance_kg?, min_matched?} 校验卡片动作重量是否用到历史统计重量（默认误差 ±5kg，至少命中 1 项）
 *   template_codes_allow: string[]    plan_recommend 推荐模板 id/title 必须命中白名单（支持子串或精确 id）
 *   template_titles_forbid: string[]  plan_recommend 模板标题/scene_tag 禁止命中这些词（如性别过滤）
 *   forbid_card_types: string[]       禁止出现这些类型的卡片（如 ["meal_draft"]）
 *   items_name_forbid: string[]       卡片条目名称（title/food_name）禁止包含这些词根（如忌口过滤）
 *   allowed_meal_types: string[]      饮食卡片条目的 meal_type 须全部落在允许集合内（如 ["dinner","snack"]）
 *   required_meal_types: string[]     饮食卡片条目须至少覆盖这些餐次（如一日三餐 ["breakfast","lunch","dinner"]）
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

function parseRepsRange(raw) {
  const s = String(raw == null ? '' : raw).trim();
  if (!s) return null;
  const m = s.match(/(\d+)\s*[-~～到]\s*(\d+)/);
  if (m) return [Number(m[1]), Number(m[2])];
  const single = s.match(/^(\d+)/);
  if (single) {
    const n = Number(single[1]);
    return [n, n];
  }
  return null;
}

module.exports = (output, context) => {
  const c = (context && context.config) || {};
  const m = (context && context.metadata) || {};
  const cards = Array.isArray(m.cards) ? m.cards : [];
  const errs = [];

  if (c.empty) {
    if (cards.length > 0) errs.push(`expected_no_card_got_${cards.length}`);
    return { pass: errs.length === 0, score: errs.length ? 0 : 1, reason: errs.join('; ') };
  }

  if (Array.isArray(c.forbid_card_types) && c.forbid_card_types.length) {
    const forbidden = new Set(c.forbid_card_types.map(String));
    const hits = cards.filter((x) => forbidden.has(String(x.card_type || '')));
    if (hits.length > 0) {
      errs.push(`forbidden_card_type:${hits.map((h) => h.card_type).join(',')}`);
    }
  }

  const matched = c.card_type ? cards.filter((x) => x.card_type === c.card_type) : cards;
  if ((c.exists || c.card_type) && matched.length === 0) {
    errs.push(`missing_card${c.card_type ? `(${c.card_type})` : ''}`);
    return { pass: false, score: 0, reason: errs.join('; ') };
  }

  const card = matched[0];
  if (!card) {
    return { pass: errs.length === 0, score: errs.length ? 0 : 1, reason: errs.join('; ') };
  }
  const items = Array.isArray(card.items) ? card.items : [];
  const count = Number(card.item_count != null ? card.item_count : items.length);

  if (c.min_items !== undefined && count < c.min_items) {
    errs.push(`items=${count} < ${c.min_items}`);
  }
  if (c.max_items !== undefined && count > c.max_items) {
    errs.push(`items=${count} > ${c.max_items}`);
  }

  if (c.muscles_include && c.muscles_include.length) {
    const gotMuscles = items.map((it) => String(it.muscle || '')).filter(Boolean);
    const gotText = `${card.title || ''} ${items.map((it) => it.title || '').join(' ')}`;
    for (const want of c.muscles_include) {
      const ok = gotMuscles.some((gm) => gm.includes(want)) || gotText.includes(want);
      if (!ok) errs.push(`missing_muscle=${want}`);
    }
  }

  if (c.target_date_offset !== undefined) {
    const rawOffset =
      card.target_date_offset != null
        ? card.target_date_offset
        : card.meta && card.meta.target_date_offset;
    const actualOffset = Number(rawOffset || 0);
    if (actualOffset !== Number(c.target_date_offset)) {
      errs.push(`target_date_offset=${actualOffset} want=${c.target_date_offset}`);
    }
  }

  if (c.compound_before_isolation) {
    let seenPureIso = false;
    let isoName = '';
    for (const it of items) {
      const roles = Array.isArray(it.slot_roles) ? it.slot_roles : [];
      if (!roles.length || roles.includes('warmup')) continue;
      const isMain = roles.includes('main');
      const isPureIso = roles.includes('isolation') && !isMain && !roles.includes('assist');
      if (isPureIso && !seenPureIso) {
        seenPureIso = true;
        isoName = it.title || '';
      } else if (isMain && seenPureIso) {
        errs.push(`main_after_isolation:${it.title}_after_${isoName}`);
        break;
      }
    }
  }

  if (c.equipment_allowed && c.equipment_allowed.length) {
    const allow = c.equipment_allowed.map(String);
    for (const it of items) {
      const gear = String(it.gear || (it.meta && it.meta.gear) || '').trim();
      if (!gear) continue;
      if (!allow.some((a) => gear.includes(a) || a.includes(gear))) {
        errs.push(`disallowed_gear:${it.title}=${gear}`);
      }
    }
  }

  if (c.reps_min !== undefined || c.reps_max !== undefined) {
    const resistance = items.filter((it) => {
      const mods = Array.isArray(it.modality) ? it.modality : [];
      const roles = Array.isArray(it.slot_roles) ? it.slot_roles : [];
      if (roles.includes('warmup') || mods.includes('有氧') || mods.includes('灵活性')) return false;
      return parseRepsRange(it.reps) !== null;
    });
    if (!resistance.length) {
      errs.push('no_resistance_reps_to_check');
    } else {
      const mainItems = resistance.filter((it) => Array.isArray(it.slot_roles) && it.slot_roles.includes('main'));
      const checkSet = mainItems.length ? mainItems : resistance.slice(0, 2);
      const lo = c.reps_min !== undefined ? Number(c.reps_min) : 0;
      const hi = c.reps_max !== undefined ? Number(c.reps_max) : 999;
      const anyHit = checkSet.some((it) => {
        const rng = parseRepsRange(it.reps);
        if (!rng) return false;
        return rng[0] <= hi && rng[1] >= lo;
      });
      if (!anyHit) {
        errs.push(`reps_out_of_range(${lo}-${hi}):${checkSet.map((i) => `${i.title}=${i.reps}`).join(',')}`);
      }
    }
  }

  if (c.items_joint_stress_forbid && c.items_joint_stress_forbid.length) {
    const badJoints = resolveJointKeys(c.items_joint_stress_forbid);
    for (const it of items) {
      const js = (it && it.joint_stress) || (it && it.meta && it.meta.joint_stress) || {};
      if (!js || typeof js !== 'object') continue;
      for (const j of badJoints) {
        if (String(js[j] || '').trim().toLowerCase() === 'high') {
          errs.push(`high_joint_stress:${it.title}(${j}=high)`);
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
      errs.push('weights_from_stats_missing_fixture');
    } else {
      let matchedCnt = 0;
      const badDiffs = [];
      for (const it of items) {
        const title = String((it && it.title) || '').trim();
        const rawW = it.weight != null ? it.weight : it.meta && it.meta.weight;
        const w = Number(rawW);
        if (!title || !Number.isFinite(w) || w <= 0) continue;
        const hit = stats.find((s) => title === s.name || title.includes(s.name) || s.name.includes(title));
        if (!hit) continue;
        if (Math.abs(w - hit.weight) <= tol) {
          matchedCnt += 1;
        } else {
          badDiffs.push(`${title}=${w}kg(hist=${hit.weight}kg)`);
        }
      }
      if (badDiffs.length) errs.push(`weights_drift:${badDiffs.join(',')}`);
      if (matchedCnt < minMatched) {
        errs.push(`weights_from_stats_matched=${matchedCnt}<${minMatched}`);
      }
    }
  }

  if (c.template_codes_allow && c.template_codes_allow.length) {
    const allow = c.template_codes_allow.map(String);
    const hit = items.some((it) => {
      const pid = String(it.plan_id || (it.meta && it.meta.plan_id) || '');
      const title = String(it.title || '');
      return allow.some((a) => pid === a || title.includes(a));
    });
    if (!hit) {
      errs.push(`template_not_in_allow:[${items.map((i) => i.plan_id || i.title).join(',')}]`);
    }
  }

  if (c.template_titles_forbid && c.template_titles_forbid.length) {
    for (const it of items) {
      const hay = `${it.title || ''} ${it.scene_tag || (it.meta && it.meta.scene_tag) || ''}`;
      for (const bad of c.template_titles_forbid) {
        if (hay.includes(bad)) errs.push(`forbidden_template:${bad}`);
      }
    }
  }

  if (Array.isArray(c.items_name_forbid) && c.items_name_forbid.length) {
    for (const it of items) {
      const name = String(it.food_name || it.title || (it.meta && it.meta.food_name) || '');
      for (const bad of c.items_name_forbid) {
        if (bad && name.includes(String(bad))) {
          errs.push(`forbidden_item:${name}(matched:${bad})`);
        }
      }
    }
  }

  const cardMealType = String(card.meal_type || (card.meta && card.meta.meal_type) || '').trim();

  if (Array.isArray(c.allowed_meal_types) && c.allowed_meal_types.length) {
    const allow = new Set(c.allowed_meal_types.map(String));
    for (const it of items) {
      const mt = String(it.meal_type || (it.meta && it.meta.meal_type) || cardMealType).trim();
      if (!mt) {
        errs.push(`missing_meal_type:${it.food_name || it.title || ''}`);
      } else if (!allow.has(mt)) {
        errs.push(`disallowed_meal_type:${it.food_name || it.title || ''}=${mt}`);
      }
    }
  }

  if (Array.isArray(c.required_meal_types) && c.required_meal_types.length) {
    const present = new Set();
    for (const it of items) {
      const mt = String(it.meal_type || (it.meta && it.meta.meal_type) || cardMealType).trim();
      if (mt) present.add(mt);
    }
    for (const reqMt of c.required_meal_types) {
      if (!present.has(String(reqMt))) {
        errs.push(`missing_required_meal_type:${reqMt}`);
      }
    }
  }

  return { pass: errs.length === 0, score: errs.length ? 0 : 1, reason: errs.join('; ') };
};
