/**
 * promptfoo 自定义 provider（v0.2）：把 /api/eval/qa 的整份 JSON 拆成
 *   output   = answer（contains / llm-rubric 只看这段）
 *   metadata = route / branch / kb / search / citations / intent / model_called / suggestions
 *
 * promptfoo 的 file:// provider 必须是 class（不是函数导出）。
 * 环境变量：EVAL_BASE_URL（默认 http://127.0.0.1:8000）、APP_TOKEN（默认 dev-token）
 *
 * 回答与卡片摘要的组装在 lib/to-result.js，静态验证走同一份。
 */
const {toResult} = require('./lib/to-result.js');

class GymCoachEvalProvider {
  constructor(options = {}) {
    this.options = options;
    const config = options.config || {};
    this.baseUrl = config.baseUrl || options.baseUrl || process.env.EVAL_BASE_URL || 'http://127.0.0.1:8000';
    this.token = config.token || options.token || process.env.APP_TOKEN || 'dev-token';
    this.mode = config.mode || options.mode || null;
  }

  id() {
    return 'gym-coach-eval';
  }

  async callApi(prompt, context) {
    const vars = (context && context.vars) || {};
    const searchMode = vars.search_mode || 'fixture';

    const body = {
      question: vars.question,
      history: vars.history || [],
      profile: vars.profile || null,
      draft_title: vars.draft_title || null,
      draft_items: vars.draft_items || [],
      search_mode: searchMode,
      search_fixture: vars.search_fixture || [],
      stats_fixture: vars.stats_fixture || [],
    };
    if (vars.thresholds) body.thresholds = vars.thresholds;
    if (vars.active_plan) body.active_plan = vars.active_plan;
    if (vars.history_fixture) body.history_fixture = vars.history_fixture;
    if (vars.exercise_stats_fixture) body.exercise_stats_fixture = vars.exercise_stats_fixture;
    if (vars.chat_mode) body.chat_mode = vars.chat_mode;
    if (vars.review_session_id !== undefined) body.review_session_id = vars.review_session_id;
    else if (vars.context_session_id !== undefined && vars.context_session_id !== null) {
      body.context_session_id = vars.context_session_id;
    }
    const mode = vars.mode || this.mode;
    if (mode) body.mode = mode;

    const res = await fetch(`${this.baseUrl}/api/eval/qa`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json', Authorization: `Bearer ${this.token}`},
      body: JSON.stringify(body),
    });

    if (!res.ok) {
      // 让 promptfoo 记成 provider error，而不是「回答不合格」
      return {error: `POST /api/eval/qa ${res.status}: ${(await res.text()).slice(0, 300)}`};
    }
    const data = await res.json();
    return toResult(data, {mode, searchMode, question: vars.question});
  }
}

module.exports = GymCoachEvalProvider;
