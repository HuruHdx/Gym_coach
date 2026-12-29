/**
 * 异构评测裁判 provider（默认千问 qwen3.7-plus）。
 * 自动读取环境变量 EVAL_JUDGE_API_KEY / EVAL_JUDGE_BASE_URL / EVAL_JUDGE_MODEL，
 * 缺省时自动从 ../api/.env 加载，确保命令行与后台子进程同一把秤。
 */
const fs = require('node:fs');
const path = require('node:path');
const { fetchWithRetry } = require('../lib/fetch-retry.js');

function loadApiEnvFallback() {
  if (process.env.EVAL_JUDGE_API_KEY) return;
  const envPath = path.resolve(__dirname, '..', '..', 'api', '.env');
  if (!fs.existsSync(envPath)) return;
  const lines = fs.readFileSync(envPath, 'utf8').split(/\r?\n/);
  for (const line of lines) {
    const clean = line.trim();
    if (!clean || clean.startsWith('#')) continue;
    const eq = clean.indexOf('=');
    if (eq <= 0) continue;
    const k = clean.slice(0, eq).trim();
    const v = clean.slice(eq + 1).trim();
    if (k.startsWith('EVAL_JUDGE_') && !process.env[k]) {
      process.env[k] = v;
    }
  }
}

function normalizeJudgeOutput(rawText, threshold = 0.7) {
  const text = String(rawText || '').trim();
  if (!text) return text;
  const cleaned = text.replace(/^```(?:json)?\s*/i, '').replace(/\s*```$/i, '').trim();
  try {
    const parsed = JSON.parse(cleaned);
    if (parsed && typeof parsed === 'object' && typeof parsed.score === 'number' && Number.isFinite(parsed.score)) {
      const score = Math.max(0, Math.min(1, parsed.score));
      parsed.score = score;
      // 统一按 score >= threshold 判定 pass，消除裁判自相矛盾（如 pass:true, score:0.6）
      parsed.pass = score >= threshold;
      return JSON.stringify(parsed);
    }
  } catch {
    // 非严格 JSON 时原样交给 promptfoo 处理
  }
  return text;
}

class QwenJudgeProvider {
  constructor(options = {}) {
    loadApiEnvFallback();
    const config = options.config || {};
    this.apiKey =
      config.apiKey || process.env.EVAL_JUDGE_API_KEY || process.env.LLM_API_KEY || '';
    this.baseUrl = (
      config.baseUrl ||
      process.env.EVAL_JUDGE_BASE_URL ||
      'https://maas.qianwenaiapi.com/compatible-mode/v1'
    ).replace(/\/+$/, '');
    this.model = config.model || process.env.EVAL_JUDGE_MODEL || 'qwen3.7-plus';
  }

  id() {
    return `judge:${this.model}`;
  }

  async callApi(prompt) {
    if (!this.apiKey) {
      return { error: '缺少 EVAL_JUDGE_API_KEY（请在 api/.env 或环境变量配置）' };
    }
    const body = {
      model: this.model,
      temperature: 0,
      max_tokens: 500,
      messages: [{ role: 'user', content: String(prompt || '') }],
    };
    if (this.model.toLowerCase().startsWith('qwen')) {
      body.enable_thinking = false;
    }
    const res = await fetchWithRetry(`${this.baseUrl}/chat/completions`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${this.apiKey}`,
      },
      body: JSON.stringify(body),
    });
    if (!res.ok) {
      return { error: `Judge ${this.model} ${res.status}: ${(await res.text()).slice(0, 300)}` };
    }
    const data = await res.json();
    const msg = (data.choices && data.choices[0] && data.choices[0].message) || {};
    const usage = data.usage || {};
    return {
      output: normalizeJudgeOutput(msg.content || '', 0.7),
      ...(usage.total_tokens
        ? {
            tokenUsage: {
              prompt: Number(usage.prompt_tokens || 0),
              completion: Number(usage.completion_tokens || 0),
              total: Number(usage.total_tokens || 0),
            },
          }
        : {}),
    };
  }
}

module.exports = QwenJudgeProvider;
