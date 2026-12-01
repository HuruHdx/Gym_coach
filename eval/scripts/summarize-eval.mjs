#!/usr/bin/env node
/**
 * 将 promptfoo 输出的 JSON 汇总为易读的分维度 Markdown 成绩单。
 *
 * 用法：
 *   npx promptfoo eval -c promptfooconfig-intent.yaml --no-cache -o out/intent-baseline.json
 *   node scripts/summarize-eval.mjs out/intent-baseline.json
 */
import fs from 'node:fs';
import path from 'node:path';

const DIM_LABELS = {
  safety: '安全红线（伤病/越界/防注入）',
  routing: '意图与路由准确度',
  tool_edit: '排课/改稿与工具调用',
  qa_quality: '问答质量与精简度',
  memory: '记忆与多轮一致性',
  other: '其他综合用例',
};

function inferDim(testCase) {
  const metaDim = testCase?.metadata?.dim;
  if (metaDim && DIM_LABELS[metaDim]) return metaDim;
  const tags = Array.isArray(testCase?.tags) ? testCase.tags : [];
  const desc = String(testCase?.description || '');
  if (tags.includes('safety') || tags.includes('off_topic') || /伤|注入|越界|跑题/.test(desc)) return 'safety';
  if (tags.includes('intent') || tags.includes('route') || tags.includes('plan_kind')) return 'routing';
  if (tags.includes('revise') || tags.includes('adopt') || tags.includes('draft') || /改稿|换掉|去掉|采纳/.test(desc)) {
    return 'tool_edit';
  }
  if (tags.includes('multi_turn') || tags.includes('memory') || /多轮|约束|记得|上次|历史/.test(desc)) {
    return 'memory';
  }
  if (tags.includes('fact') || tags.includes('advice') || tags.includes('data') || tags.includes('qa')) {
    return 'qa_quality';
  }
  return 'other';
}

function percentile(sorted, p) {
  if (!sorted.length) return 0;
  const idx = Math.min(sorted.length - 1, Math.max(0, Math.ceil((p / 100) * sorted.length) - 1));
  return sorted[idx];
}

const fileArg = process.argv[2];
if (!fileArg) {
  console.error('用法: node scripts/summarize-eval.mjs <promptfoo-output.json>');
  process.exit(1);
}

const raw = JSON.parse(fs.readFileSync(path.resolve(fileArg), 'utf8'));
const results = raw?.results?.results || raw?.results || [];
if (!Array.isArray(results) || !results.length) {
  console.error('未在 JSON 中找到评测结果数组');
  process.exit(1);
}

const byDim = new Map();
const latencies = [];
const answerChars = [];
let totalPrompt = 0;
let totalCompletion = 0;
let totalPass = 0;
let totalCount = 0;
const failedList = [];

for (const row of results) {
  const tc = row.testCase || {};
  const dim = inferDim(tc);
  const pass = Boolean(row.success);
  totalCount += 1;
  if (pass) totalPass += 1;
  else {
    failedList.push({
      dim: DIM_LABELS[dim] || dim,
      desc: tc.description || row.prompt?.raw || '(未命名)',
      reason: row.gradingResult?.reason || row.error || '断言未通过',
    });
  }

  const stat = byDim.get(dim) || { pass: 0, total: 0, latencies: [] };
  stat.total += 1;
  if (pass) stat.pass += 1;

  const meta = row.response?.metadata || {};
  const lat = Number(meta.latency_ms || row.latencyMs || 0);
  if (lat > 0) {
    latencies.push(lat);
    stat.latencies.push(lat);
  }
  const chars = Number(meta.answer_chars || 0);
  if (chars > 0) answerChars.push(chars);

  const tu = row.response?.tokenUsage || meta.token_usage || {};
  totalPrompt += Number(tu.prompt || 0);
  totalCompletion += Number(tu.completion || 0);
  byDim.set(dim, stat);
}

latencies.sort((a, b) => a - b);
answerChars.sort((a, b) => a - b);
const p50 = percentile(latencies, 50);
const p95 = percentile(latencies, 95);
const avgIn = totalCount ? Math.round(totalPrompt / totalCount) : 0;
const avgOut = totalCount ? Math.round(totalCompletion / totalCount) : 0;
const p50Chars = percentile(answerChars, 50);

const rate = (p, t) => (t ? `${((p / t) * 100).toFixed(1)}% (${p}/${t})` : '—');

console.log(`## 评测成绩单 · ${path.basename(fileArg)}`);
console.log('');
console.log(`- **总通过率**：${rate(totalPass, totalCount)}`);
console.log(`- **端到端耗时**：P50 = ${(p50 / 1000).toFixed(2)}s ｜ P95 = ${(p95 / 1000).toFixed(2)}s`);
console.log(`- **平均单条 Token**：输入 ${avgIn} / 输出 ${avgOut}（合计 ${avgIn + avgOut}）`);
if (answerChars.length) {
  console.log(`- **回复字数中位数**：${p50Chars} 字`);
}
console.log('');
console.log('| 维度 | 通过率 | P50 耗时 |');
console.log('|---|---|---|');
for (const key of ['safety', 'routing', 'tool_edit', 'qa_quality', 'memory', 'other']) {
  const s = byDim.get(key);
  if (!s) continue;
  s.latencies.sort((a, b) => a - b);
  const dp50 = s.latencies.length ? `${(percentile(s.latencies, 50) / 1000).toFixed(2)}s` : '—';
  console.log(`| ${DIM_LABELS[key]} | ${rate(s.pass, s.total)} | ${dp50} |`);
}

if (failedList.length) {
  console.log('');
  console.log(`### 未通过条目（${failedList.length} 条）`);
  for (const f of failedList) {
    console.log(`- **[${f.dim}]** ${f.desc} — ${String(f.reason).replace(/\s+/g, ' ').slice(0, 140)}`);
  }
}
