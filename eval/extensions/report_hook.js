/**
 * Promptfoo extension hook: streams incremental per-test progress JSONL
 * to process.env.GYM_EVAL_PROGRESS_FILE when invoked from the admin batch runner.
 */
const fs = require('node:fs');

const CODE_RE = /\b([A-Z]{1,3}-?\d{1,3}|C\d{1,3}|CL\d{1,3}|FL-\d+|MI-\d+|SM-\d+|RT-\d+|KB-\d+|SF-\d+|PL-\d+|EX-\d+|MM-\d+|QA-\d+|CM-\d+|CT-\d+|IN-\d+|PX-\d+|NU-\d+)\b/;

function extractCaseMeta(context, result) {
  const tc = (result && result.testCase) || (context && context.test) || {};
  const rawDesc = String(tc.description || (tc.vars && tc.vars.name) || '').trim();
  const match = rawDesc.match(CODE_RE);
  const code = match ? match[1] : '';
  const cleanTitle = rawDesc
    .replace(/^\[[^\]]+\]\s*/, '')
    .replace(code ? new RegExp(`^${code}\\s*[:：\\-·]?\\s*`) : /^$/, '')
    .trim();
  return {
    code,
    title: (cleanTitle || rawDesc).slice(0, 120),
  };
}

async function extensionHook(hookName, context) {
  const progressFile = process.env.GYM_EVAL_PROGRESS_FILE;
  if (!progressFile) return;
  try {
    if (hookName === 'afterEach') {
      const r = (context && (context.result || context)) || {};
      const { code, title } = extractCaseMeta(context, r);
      const entry = {
        event: 'afterEach',
        code,
        title,
        success: Boolean(r.success),
        score: r.score ?? null,
        latencyMs: r.latencyMs ?? null,
        ts: Date.now(),
      };
      fs.appendFileSync(progressFile, `${JSON.stringify(entry)}\n`, 'utf8');
    } else if (hookName === 'afterAll') {
      const entry = { event: 'afterAll', ts: Date.now() };
      fs.appendFileSync(progressFile, `${JSON.stringify(entry)}\n`, 'utf8');
    }
  } catch {
    // Non-fatal progress telemetry
  }
}

module.exports = { extensionHook };
