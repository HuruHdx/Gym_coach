/**
 * Promptfoo extension hook: streams incremental per-test progress JSONL
 * to process.env.GYM_EVAL_PROGRESS_FILE when invoked from the admin batch runner.
 */
const fs = require('node:fs');

async function extensionHook(hookName, context) {
  const progressFile = process.env.GYM_EVAL_PROGRESS_FILE;
  if (!progressFile) return;
  try {
    if (hookName === 'afterEach') {
      const r = (context && (context.result || context)) || {};
      const entry = {
        event: 'afterEach',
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
