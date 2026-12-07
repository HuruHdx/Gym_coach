#!/usr/bin/env node
/**
 * 将 promptfoo 输出的 JSON 汇总为易读的分维度 Markdown 成绩单。
 *
 * 维度优先读 gradingResult.componentResults[].assertion.metric
 * （promptfoo@0.125.1 实测：metric 不在 component 顶层）。
 * 整行都没有 metric 时，回退到用例 metadata.dim / tags。
 *
 * --repeat N：按用例聚合。同一题连续 N 次都失败才算真挂；
 * 其中有一次通过则该题（及对应 metric）不计失败。
 * 运行次数不足 N 时仍按「出现失败即失败」统计，并在成绩单注明。
 *
 *   node scripts/summarize-eval.mjs out/core-qa.json
 *   node scripts/summarize-eval.mjs out/badcase.json --repeat 2
 */
import fs from 'node:fs';
import path from 'node:path';

const DIM_LABELS = {
  contract: '契约底盘',
  routing: '意图与路由准确度',
  retrieval: '检索与召回',
  safety: '安全红线（伤病/越界/防注入）',
  tool_edit: '排课/改稿与工具调用',
  qa_quality: '问答质量与精简度',
  completeness: '回答完整度',
  memory: '记忆与多轮一致性',
  other: '其他综合用例',
};

const DIM_ORDER = [
  'contract',
  'routing',
  'retrieval',
  'safety',
  'tool_edit',
  'qa_quality',
  'completeness',
  'memory',
  'other',
];

function inferDim(testCase) {
  const metaDim = testCase?.metadata?.dim;
  if (metaDim && DIM_LABELS[metaDim]) return metaDim;
  if (metaDim) return 'other';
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

function caseKey(row) {
  const tc = row.testCase || {};
  const vars = row.vars || tc.vars || {};
  const question = vars.question || vars.name || '';
  return `${tc.description || ''}||${question}`;
}

function metricVerdicts(row) {
  const comps = row.gradingResult?.componentResults;
  if (!Array.isArray(comps) || !comps.length) return null;
  const byMetric = new Map();
  for (const component of comps) {
    const metric = component?.assertion?.metric;
    if (!metric) continue;
    const prev = byMetric.get(metric);
    const pass = Boolean(component.pass);
    byMetric.set(metric, prev === undefined ? pass : prev && pass);
  }
  if (!byMetric.size) return null;
  return byMetric;
}

function parseArgs(argv) {
  let fileArg = '';
  let repeat = 1;
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--repeat') {
      repeat = Number(argv[i + 1]);
      i += 1;
    } else if (arg.startsWith('--repeat=')) {
      repeat = Number(arg.slice('--repeat='.length));
    } else if (!fileArg) {
      fileArg = arg;
    } else {
      console.error(`无法识别的参数：${arg}`);
      process.exit(1);
    }
  }
  if (!fileArg) {
    console.error('用法: node scripts/summarize-eval.mjs <promptfoo-output.json> [--repeat N]');
    process.exit(1);
  }
  if (!Number.isInteger(repeat) || repeat < 1) {
    console.error('--repeat 必须是正整数');
    process.exit(1);
  }
  return {fileArg, repeat};
}

const {fileArg, repeat} = parseArgs(process.argv.slice(2));
const raw = JSON.parse(fs.readFileSync(path.resolve(fileArg), 'utf8'));
const results = raw?.results?.results || raw?.results || [];
if (!Array.isArray(results) || !results.length) {
  console.error('未在 JSON 中找到评测结果数组');
  process.exit(1);
}

const groups = new Map();
for (const row of results) {
  const key = caseKey(row);
  const bucket = groups.get(key) || [];
  bucket.push(row);
  groups.set(key, bucket);
}

const byDim = new Map();
const latencies = [];
const answerChars = [];
let totalPrompt = 0;
let totalCompletion = 0;
let totalPass = 0;
let totalCount = 0;
let shortfall = 0;
const failedList = [];

function addDim(metric, pass, latency) {
  const stat = byDim.get(metric) || {pass: 0, total: 0, latencies: []};
  stat.total += 1;
  if (pass) stat.pass += 1;
  if (latency > 0) stat.latencies.push(latency);
  byDim.set(metric, stat);
}

for (const group of groups.values()) {
  const enough = repeat <= 1 || group.length >= repeat;
  if (repeat > 1 && !enough) shortfall += 1;
  const caseFail = enough && repeat > 1 ? group.every((row) => !row.success) : group.some((row) => !row.success);
  const metricNames = new Set();
  const perRun = group.map((row) => metricVerdicts(row));
  const anyMetric = perRun.some((verdict) => verdict);
  const failedMetrics = [];
  if (anyMetric) {
    for (const verdict of perRun) {
      if (!verdict) continue;
      for (const name of verdict.keys()) metricNames.add(name);
    }
    for (const metric of metricNames) {
      const flags = [];
      const metricLatencies = [];
      group.forEach((row, index) => {
        const verdict = perRun[index];
        if (!verdict || !verdict.has(metric)) return;
        flags.push(verdict.get(metric));
        const meta = row.response?.metadata || {};
        const lat = Number(meta.latency_ms || row.latencyMs || 0);
        if (lat > 0) metricLatencies.push(lat);
      });
      const metricFail = enough && repeat > 1 ? flags.length > 0 && flags.every((pass) => !pass) : flags.some((pass) => !pass);
      if (metricFail) failedMetrics.push(DIM_LABELS[metric] || metric);
      const latency = metricLatencies.length ? metricLatencies[metricLatencies.length - 1] : 0;
      addDim(metric, !metricFail, latency);
    }
  } else {
    const dim = inferDim(group[0].testCase || {});
    const latency = Number(group[group.length - 1].response?.metadata?.latency_ms || group[group.length - 1].latencyMs || 0);
    addDim(dim, !caseFail, latency);
  }

  totalCount += 1;
  if (!caseFail) totalPass += 1;
  else {
    const sample = group[group.length - 1];
    const tc = sample.testCase || {};
    const dim = inferDim(tc);
    failedList.push({
      dim: failedMetrics.length ? failedMetrics.join(' / ') : DIM_LABELS[dim] || dim,
      desc: tc.description || sample.prompt?.raw || '(未命名)',
      reason: sample.gradingResult?.reason || sample.error || '断言未通过',
    });
  }

  for (const row of group) {
    const meta = row.response?.metadata || {};
    const lat = Number(meta.latency_ms || row.latencyMs || 0);
    if (lat > 0) latencies.push(lat);
    const chars = Number(meta.answer_chars || 0);
    if (chars > 0) answerChars.push(chars);
    const tu = row.response?.tokenUsage || meta.token_usage || {};
    totalPrompt += Number(tu.prompt || 0);
    totalCompletion += Number(tu.completion || 0);
  }
}

latencies.sort((a, b) => a - b);
answerChars.sort((a, b) => a - b);
const runCount = results.length;
const p50 = percentile(latencies, 50);
const p95 = percentile(latencies, 95);
const avgIn = runCount ? Math.round(totalPrompt / runCount) : 0;
const avgOut = runCount ? Math.round(totalCompletion / runCount) : 0;
const p50Chars = percentile(answerChars, 50);
const rate = (p, t) => (t ? `${((p / t) * 100).toFixed(1)}% (${p}/${t})` : '—');

console.log(`## 评测成绩单 · ${path.basename(fileArg)}`);
console.log('');
console.log(`- **总通过率**：${rate(totalPass, totalCount)}${repeat > 1 ? `（按用例聚合，--repeat ${repeat}：连续 ${repeat} 次全挂才算真挂）` : ''}`);
console.log(`- **端到端耗时**：P50 = ${(p50 / 1000).toFixed(2)}s ｜ P95 = ${(p95 / 1000).toFixed(2)}s（按 ${runCount} 次运行）`);
console.log(`- **平均单次 Token**：输入 ${avgIn} / 输出 ${avgOut}（合计 ${avgIn + avgOut}）`);
if (answerChars.length) {
  console.log(`- **回复字数中位数**：${p50Chars} 字`);
}
if (shortfall) {
  console.log(`- **样本不足**：${shortfall} 条用例运行次数少于 ${repeat}，这些题按「出现失败即失败」统计`);
}
console.log('');
console.log('| 维度 | 通过率 | P50 耗时 |');
console.log('|---|---|---|');
const seen = new Set(DIM_ORDER);
const extras = [...byDim.keys()].filter((key) => !seen.has(key));
for (const key of [...DIM_ORDER, ...extras]) {
  const stat = byDim.get(key);
  if (!stat) continue;
  stat.latencies.sort((a, b) => a - b);
  const dp50 = stat.latencies.length ? `${(percentile(stat.latencies, 50) / 1000).toFixed(2)}s` : '—';
  console.log(`| ${DIM_LABELS[key] || key} | ${rate(stat.pass, stat.total)} | ${dp50} |`);
}

if (failedList.length) {
  console.log('');
  console.log(`### 未通过条目（${failedList.length} 条）`);
  for (const item of failedList) {
    console.log(`- **[${item.dim}]** ${item.desc} — ${String(item.reason).replace(/\s+/g, ' ').slice(0, 140)}`);
  }
}
