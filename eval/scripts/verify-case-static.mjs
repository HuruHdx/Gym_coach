#!/usr/bin/env node
/**
 * 静态断言执行器。stdin 读入：
 *   { "eval_body": < /api/eval/qa JSON >, "assertions": [ {type, value, config, metric} ], "mode"?, "search_mode"?, "question"? }
 * 用 lib/to-result.js 组装 output / metadata，再逐条调用 assertions/*.js。
 *
 * stdout 一个 JSON：{ pass, output, results: [{index, type, value, metric, pass, score, reason}] }
 * 断言未全过时退出码 1（JSON 仍在 stdout）。入参错误退出码 2。
 *
 *   node scripts/verify-case-static.mjs < sample.json
 */
import fs from 'node:fs';
import path from 'node:path';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';

const require = createRequire(import.meta.url);
const evalRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const {toResult} = require(path.join(evalRoot, 'lib', 'to-result.js'));
const assertionsDir = path.resolve(evalRoot, 'assertions');

function failInput(message) {
  process.stderr.write(`${message}\n`);
  process.exit(2);
}

function resolveAssertion(value) {
  if (typeof value !== 'string' || !value.startsWith('file://')) {
    throw new Error(`assertion.value 必须是 file://assertions/*.js，收到 ${JSON.stringify(value)}`);
  }
  const fileRef = value.slice('file://'.length).split(':')[0];
  const abs = path.resolve(evalRoot, fileRef);
  const rel = path.relative(assertionsDir, abs);
  if (rel.startsWith('..') || path.isAbsolute(rel) || !abs.endsWith('.js')) {
    throw new Error(`断言必须位于 assertions/：${value}`);
  }
  const fn = require(abs);
  if (typeof fn !== 'function') throw new Error(`${value} 没有导出函数`);
  return fn;
}

function normalize(result) {
  if (typeof result === 'boolean') {
    return {pass: result, score: result ? 1 : 0, reason: result ? 'Assertion passed' : 'Assertion failed'};
  }
  if (typeof result === 'number' && Number.isFinite(result)) {
    return {pass: result > 0, score: result, reason: result > 0 ? 'Assertion passed' : 'Assertion failed'};
  }
  if (!result || typeof result !== 'object') {
    return {pass: false, score: 0, reason: '断言返回值无法识别'};
  }
  const pass = Boolean(result.pass);
  const score = Number.isFinite(Number(result.score)) ? Number(result.score) : pass ? 1 : 0;
  return {pass, score, reason: String(result.reason || '')};
}

const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const text = Buffer.concat(chunks).toString('utf8').trim();
if (!text) failInput('用法: stdin 传入 JSON {eval_body, assertions}');

let input;
try {
  input = JSON.parse(text);
} catch (err) {
  failInput(`stdin 不是 JSON：${err.message}`);
}

const body = input.eval_body;
const threadResult = input.thread_result;
if ((!body || typeof body !== 'object' || Array.isArray(body)) && (!threadResult || typeof threadResult !== 'object')) {
  failInput('eval_body 或 thread_result 必须是对象');
}
if (!Array.isArray(input.assertions) || !input.assertions.length) failInput('assertions 必须是非空数组');

let judgeViewFn = null;
try {
  judgeViewFn = require(path.join(evalRoot, 'transforms', 'judge_view.js'));
} catch {
  judgeViewFn = null;
}

let assembled;
if (threadResult && typeof threadResult === 'object') {
  const turns = Array.isArray(threadResult.turns) ? threadResult.turns : [];
  const lastTurn = turns[turns.length - 1] || {};
  const lines = turns.map((t, idx) => `第${idx + 1}轮 用户：${t.user || ''}\n教练：${t.answer || ''}`);
  assembled = {
    output: lines.join('\n\n') || String(lastTurn.answer || ''),
    metadata: {
      turns,
      adopted: threadResult.adopted || null,
      profile: (input.vars && input.vars.profile) || null,
    },
  };
} else {
  assembled = toResult(body, {
    mode: input.mode || body.mode || null,
    searchMode: input.search_mode || body.search_mode || 'fixture',
    question: input.question || body.question || '',
  });
}

let judgeOutput = assembled.output;
if (typeof judgeViewFn === 'function') {
  try {
    judgeOutput = String(judgeViewFn(assembled.output, {
      vars: input.vars || {},
      metadata: assembled.metadata,
    }) || assembled.output);
  } catch {
    judgeOutput = assembled.output;
  }
}

const results = [];
for (let index = 0; index < input.assertions.length; index += 1) {
  const assertion = input.assertions[index] || {};
  try {
    const fn = resolveAssertion(assertion.value);
    const context = {
      config: assertion.config || {},
      metadata: assembled.metadata,
      vars: input.vars || {},
      prompt: input.question || (body && body.question) || '',
    };
    const graded = normalize(await fn(assembled.output, context));
    results.push({
      index,
      type: assertion.type || 'javascript',
      value: assertion.value,
      metric: assertion.metric ?? null,
      pass: graded.pass,
      score: graded.score,
      reason: graded.reason,
    });
  } catch (err) {
    results.push({
      index,
      type: assertion.type || 'javascript',
      value: assertion.value,
      metric: assertion.metric ?? null,
      pass: false,
      score: 0,
      reason: err.message,
    });
  }
}

const payload = {
  pass: results.every((row) => row.pass),
  output: assembled.output,
  judge_output: judgeOutput,
  results,
};
process.stdout.write(`${JSON.stringify(payload, null, 2)}\n`);
process.exit(payload.pass ? 0 : 1);
