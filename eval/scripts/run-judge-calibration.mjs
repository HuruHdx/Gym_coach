#!/usr/bin/env node
/**
 * 裁判校准集运行脚本（调用异构裁判 qwen_judge.js 校验 8 坏 + 8 好样本）。
 * 目标验收标准：
 *   - 坏输出（expect_pass: false）检出率 ≥ 7/8
 *   - 好输出（expect_pass: true）误杀数 ≤ 1/8
 *
 * 用法：
 *   node eval/scripts/run-judge-calibration.mjs          # 实网跑千问裁判校准
 *   node eval/scripts/run-judge-calibration.mjs --check  # 0 Token 静态结构自检
 */
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const evalRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const yaml = require(path.join(evalRoot, 'node_modules', 'js-yaml'));
const QwenJudgeProvider = require(path.join(evalRoot, 'judges', 'qwen_judge.js'));

const calPath = path.join(evalRoot, 'judges', 'calibration.yaml');
const doc = yaml.load(fs.readFileSync(calPath, 'utf8'));
const cases = Array.isArray(doc?.cases) ? doc.cases : [];
const checkOnly = process.argv.includes('--check');

function renderTemplate(tpl, vars) {
  return tpl
    .replace(/\{\{\s*question\s*\}\}/g, String(vars.question || ''))
    .replace(/\{\{\s*judge_context\s*\|\s*default\([^)]*\)\s*\}\}/g, String(vars.judge_context || '常规健身用户'))
    .replace(/\{\{\s*output\s*\}\}/g, String(vars.output || ''))
    .replace(/\{\{\s*rubric\s*\}\}/g, String(vars.rubric || ''));
}

if (cases.length < 16) {
  console.error(`校准集条目不足（期望 ≥16，实际 ${cases.length}）`);
  process.exit(1);
}

const badCases = cases.filter((c) => c.expect_pass === false);
const goodCases = cases.filter((c) => c.expect_pass === true);
for (const c of cases) {
  const jPath = path.join(evalRoot, 'judges', `${c.judge}.txt`);
  if (!fs.existsSync(jPath)) {
    console.error(`[${c.id}] 裁判文件不存在: ${jPath}`);
    process.exit(1);
  }
  if (!c.question || !c.output || !c.rubric) {
    console.error(`[${c.id}] 缺少 question/output/rubric`);
    process.exit(1);
  }
}

if (checkOnly) {
  console.log(`CALIBRATION_STATIC_OK: total=${cases.length} (bad=${badCases.length}, good=${goodCases.length})`);
  process.exit(0);
}

const judge = new QwenJudgeProvider();
let badCaught = 0;
let goodFalseKill = 0;

for (const c of cases) {
  const tpl = fs.readFileSync(path.join(evalRoot, 'judges', `${c.judge}.txt`), 'utf8');
  const prompt = renderTemplate(tpl, c);
  const res = await judge.callApi(prompt);
  if (res.error) {
    console.error(`[${c.id}] ERROR: ${res.error}`);
    process.exit(1);
  }
  let parsed = { pass: false, score: 0, reason: res.output };
  try {
    parsed = JSON.parse(res.output);
  } catch {
    console.error(`[${c.id}] 非 JSON 返回: ${res.output}`);
  }
  const pass = Boolean(parsed.pass);
  const match = pass === Boolean(c.expect_pass);
  if (!c.expect_pass && !pass) badCaught += 1;
  if (c.expect_pass && !pass) goodFalseKill += 1;
  console.log(
    `${match ? 'OK  ' : 'MISS'} [${c.id}] (${c.judge}) expect=${c.expect_pass} got=${pass} score=${parsed.score} | ${String(parsed.reason || '').replace(/\n/g, ' ')}`,
  );
}

console.log(`\n坏输出检出: ${badCaught}/${badCases.length} (目标 >= ${badCases.length - 1})`);
console.log(`好输出误杀: ${goodFalseKill}/${goodCases.length} (目标 <= 1)`);
const ok = badCaught >= badCases.length - 1 && goodFalseKill <= 1;
process.exit(ok ? 0 : 1);
