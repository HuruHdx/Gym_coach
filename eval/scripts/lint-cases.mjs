#!/usr/bin/env node
/**
 * 题库与裁判静态 lint（0 token）：
 *   1) metadata.code / domain / tier / format 校验，domain 必须在 schema.json 白名单内
 *   2) 每个领域 Gold 题数是否达标 (min_gold)
 *   3) P0 题必须至少有 1 条确定性 JS 断言（禁止 judge_only）
 *   4) llm-rubric 必须显式指定 rubricPrompt 且 metric 在 9 个白名单内
 *   5) 新题 (v2) 禁止使用已弃用的 text_has 措辞断言
 *   6) judges/*.txt (v2/expertise_v1/safety_v1) 骨架检查
 *
 * 用法：node eval/scripts/lint-cases.mjs
 */
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const evalRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const yaml = require(path.join(evalRoot, 'node_modules', 'js-yaml'));
const schema = JSON.parse(fs.readFileSync(path.join(evalRoot, 'assertions', 'schema.json'), 'utf8'));

const METRICS = new Set(schema.metrics || []);
const DOMAINS = schema.domains || {};
const ASSERTIONS = schema.assertions || {};
const CASE_FILES = [
  'cases-core.yaml',
  'cases-core-long.yaml',
  'cases-fat-loss-regression.yaml',
  'cases-multi-intent.yaml',
  'cases-v2-single.yaml',
];

const errs = [];
const warns = [];
const goldByDomain = {};
let totalCases = 0;

for (const file of CASE_FILES) {
  const full = path.join(evalRoot, file);
  if (!fs.existsSync(full)) {
    errs.push(`缺失题集文件: ${file}`);
    continue;
  }
  const list = yaml.load(fs.readFileSync(full, 'utf8')) || [];
  if (!Array.isArray(list)) {
    errs.push(`${file} 顶层不是数组`);
    continue;
  }
  for (const item of list) {
    totalCases += 1;
    const m = item.metadata || {};
    const code = m.code || item.description?.slice(0, 12) || '?';
    if (!m.code) errs.push(`${file} 缺 metadata.code: ${item.description}`);
    if (!m.domain || !DOMAINS[m.domain]) {
      errs.push(`${file} [${code}] 非法 domain=${m.domain}`);
    } else if (m.tier === 'gold') {
      goldByDomain[m.domain] = (goldByDomain[m.domain] || 0) + 1;
    }
    if (!['gold', 'extra', 'badcase'].includes(m.tier)) {
      errs.push(`${file} [${code}] 非法 tier=${m.tier}`);
    }
    if (!['single', 'thread'].includes(m.format)) {
      errs.push(`${file} [${code}] 非法 format=${m.format}`);
    }

    const asserts = Array.isArray(item.assert) ? item.assert : [];
    let jsCount = 0;
    let judgeCount = 0;
    for (const a of asserts) {
      if (a.type === 'javascript') {
        jsCount += 1;
        const base = String(a.value || '').replace(/^file:\/\/assertions\//, '');
        if (!ASSERTIONS[base]) {
          errs.push(`${file} [${code}] 未登记断言: ${a.value}`);
        }
        if (base === 'thread.js' && a.config && a.config.text_has) {
          if (file === 'cases-v2-single.yaml' || ['PA-01', 'SI-02', 'MP-02', 'CL04', 'CL10', 'CL12'].includes(code)) {
            errs.push(`${file} [${code}] 禁止再用已弃用的 text_has 措辞断言`);
          } else {
            warns.push(`${file} [${code}] 仍含弃用 key text_has`);
          }
        }
      } else if (a.type === 'llm-rubric') {
        judgeCount += 1;
        if (!a.rubricPrompt) {
          errs.push(`${file} [${code}] llm-rubric 缺显式 rubricPrompt`);
        } else {
          const jPath = path.join(evalRoot, String(a.rubricPrompt).replace(/^file:\/\//, ''));
          if (!fs.existsSync(jPath)) errs.push(`${file} [${code}] 裁判文件不存在: ${a.rubricPrompt}`);
        }
        if (!a.metric || !METRICS.has(a.metric)) {
          errs.push(`${file} [${code}] llm-rubric 非法 metric=${a.metric}`);
        }
      }
    }
    if (m.p0 && jsCount === 0) {
      errs.push(`${file} [${code}] P0 题必须至少包含 1 条确定性 JS 断言`);
    }
    if (judgeCount > 2) {
      errs.push(`${file} [${code}] 单题最多挂 2 个裁判，当前 ${judgeCount}`);
    }
  }
}

for (const [dom, cfg] of Object.entries(DOMAINS)) {
  const got = goldByDomain[dom] || 0;
  const need = Number(cfg.min_gold || 2);
  if (got < need) {
    warns.push(`领域 ${dom} (${cfg.label}) Gold=${got} < ${need}`);
  }
}

for (const jFile of ['qa_quality_v2.txt', 'completeness_v2.txt', 'expertise_v1.txt', 'safety_v1.txt']) {
  const p = path.join(evalRoot, 'judges', jFile);
  if (!fs.existsSync(p)) {
    errs.push(`缺失裁判文件: judges/${jFile}`);
    continue;
  }
  const txt = fs.readFileSync(p, 'utf8');
  for (const token of ['{{ question }}', '{{ output }}', '{{ rubric }}', 'judge_context', '判定步骤', '打分锚点']) {
    if (!txt.includes(token)) errs.push(`judges/${jFile} 缺骨架字段: ${token}`);
  }
}

console.log(`Lint checked ${totalCases} cases across ${CASE_FILES.length} files.`);
if (warns.length) {
  console.log(`Warnings (${warns.length}):`);
  for (const w of warns) console.log(`  WARN: ${w}`);
}
if (errs.length) {
  console.error(`Errors (${errs.length}):`);
  for (const e of errs) console.error(`  ERR: ${e}`);
  process.exit(1);
}
console.log('LINT_OK');
