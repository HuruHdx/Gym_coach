/**
 * 长对话评测 provider：一次请求跑完整条对话。
 *
 * 为什么不用 provider.js 循环调用 /api/eval/qa：
 *   /api/eval/qa 每次都新建内存库、无状态，草稿只能靠 YAML 里手工写 history 传递。
 *   但「上一版草稿里到底有几个动作、哪几个被 drop 了」只有模型自己知道，
 *   手工维护必然和真实链路脱节。所以改由 /api/eval/thread 在同一个库里顺序跑，
 *   自己把上一轮产出的 card 变成下一轮的 draft_items。
 *
 * 输出给 promptfoo 的 output 是整条对话的可读摘要，
 * metadata 里放结构化结果（每轮的 route / topic / 卡片 / 是否被裁）。
 *
 * 环境变量：EVAL_BASE_URL（默认 http://127.0.0.1:8000）、APP_TOKEN（默认 dev-token）
 */
const schema = require('./assertions/schema.json');

function resolveProfile(vars) {
  const personas = (schema && schema.personas) || {};
  const base = vars.persona && personas[vars.persona] ? { ...personas[vars.persona] } : null;
  if (!base && !vars.profile) return { profile: null, judgeContext: vars.judge_context || '' };
  const merged = { ...(base || {}), ...(vars.profile || {}) };
  const ctx = vars.judge_context || merged.judge_context || '';
  delete merged.judge_context;
  return { profile: merged, judgeContext: ctx };
}

class GymCoachThreadProvider {
  constructor(options = {}) {
    this.options = options;
    const config = options.config || {};
    this.baseUrl =
      config.baseUrl || options.baseUrl || process.env.EVAL_BASE_URL || 'http://127.0.0.1:8000';
    this.token = config.token || options.token || process.env.APP_TOKEN || 'dev-token';
  }

  id() {
    return 'gym-coach-thread';
  }

  async callApi(prompt, context) {
    const vars = (context && context.vars) || {};
    // promptfoo 会把 vars 顶层数组笛卡尔展开；turns 必须放在 thread.turns 里。
    // 兼容旧写法：vars.turns 仍是数组时也能跑。
    const rawTurns = (vars.thread && vars.thread.turns) || vars.turns || [];
    const turns = Array.isArray(rawTurns)
      ? rawTurns
      : typeof rawTurns === 'string' && rawTurns.trim()
        ? [rawTurns]
        : [];
    if (!turns.length) {
      return { error: '用例缺少 turns（请写在 vars.thread.turns）' };
    }

    const { profile, judgeContext } = resolveProfile(vars);
    if (profile && !vars.profile) vars.profile = profile;
    if (judgeContext && !vars.judge_context) vars.judge_context = judgeContext;

    const body = {
      name: vars.name || '',
      turns: turns.map((t) => (typeof t === 'string' ? { text: t } : t)),
      profile,
      search_mode: vars.search_mode || 'fixture',
      search_fixture: vars.search_fixture || [],
      stats_fixture: vars.stats_fixture || [],
    };
    if (vars.adopt_after !== undefined) body.adopt_after = vars.adopt_after;
    if (vars.adopt_append !== undefined) body.adopt_append = Boolean(vars.adopt_append);
    if (vars.active_plan) body.active_plan = vars.active_plan;
    if (vars.history_fixture) body.history_fixture = vars.history_fixture;
    if (vars.chat_mode) body.chat_mode = vars.chat_mode;
    if (vars.review_session_id !== undefined) body.review_session_id = vars.review_session_id;
    // 只跑意图、不跑排课（不出卡）。默认 false：长对话必须走真实链路
    if (vars.short_circuit !== undefined) body.short_circuit = Boolean(vars.short_circuit);

    const res = await fetch(`${this.baseUrl}/api/eval/thread`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${this.token}`,
      },
      body: JSON.stringify(body),
    });

    if (!res.ok) {
      return { error: `POST /api/eval/thread ${res.status}: ${(await res.text()).slice(0, 300)}` };
    }

    const data = await res.json();
    if (data.error) {
      return { error: data.error };
    }

    // 可读摘要：网页端与裁判模型均可直接看清每轮的卡片动作名单与教练正文
    const lines = (data.turns || []).map((t) => {
      const head = `[${t.index + 1}] 用户：「${t.text}」 → route=${t.route} topic=${t.topic || '-'}`;
      const sub = [];
      if (t.card_title) {
        const metas = Array.isArray(t.card_items_meta) ? t.card_items_meta : [];
        const names = metas.length
          ? metas.map((it) => {
              const s = it.meta && it.meta.sets !== undefined ? `${it.meta.sets}组` : '';
              return s ? `${it.title}(${s})` : String(it.title || '');
            })
          : (t.card_items || []).map(String);
        const drop = t.dropped && t.dropped.length ? ` | 规避=${t.dropped.join('+')}` : '';
        sub.push(
          `    卡片《${t.card_title}》(${t.card_item_count}项/选${t.selected_count}${drop})：${names.join('、')}`,
        );
      }
      const confirm = t.profile_confirm_card;
      if (confirm && Array.isArray(confirm.items) && confirm.items.length) {
        const bits = confirm.items.map((it) => {
          const meta = (it && it.meta) || {};
          const oldDisplay = String(meta.old_display || '').trim();
          const newDisplay = String(meta.new_display || '').trim();
          const label = String((it && it.title) || '').trim();
          const change = oldDisplay
            ? `${oldDisplay} → ${newDisplay}`
            : newDisplay
              ? `设为 ${newDisplay}`
              : String((it && it.subtitle) || '').trim();
          return change ? `${label}(${change})` : label;
        });
        const confirmTitle = String(confirm.title || '同步更新训练档案？');
        sub.push(`    确认卡《${confirmTitle}》：${bits.join('、')}`);
      }
      if (t.text_block && String(t.text_block).trim()) {
        sub.push(`    教练：${String(t.text_block).trim().replace(/\n+/g, ' ')}`);
      }
      return sub.length ? `${head}\n${sub.join('\n')}` : head;
    });
    if (data.adopted) {
      lines.push(
        `[adopt] session=${data.adopted.session_id} status=${data.adopted.status} ` +
          `sets=${data.adopted.set_count} ex=${data.adopted.exercises.join('/')}`,
      );
    }

    const usage = data.token_usage || {};
    const tokenUsage =
      usage.total || usage.prompt || usage.completion
        ? {
            prompt: Number(usage.prompt || 0),
            completion: Number(usage.completion || 0),
            total: Number(usage.total || 0),
          }
        : undefined;

    return {
      output: lines.join('\n'),
      ...(tokenUsage ? { tokenUsage } : {}),
      metadata: {
        turns: data.turns || [],
        adopted: data.adopted || null,
        latency_ms: Number(data.latency_ms || 0),
        token_usage: usage,
      },
    };
  }
}

module.exports = GymCoachThreadProvider;
