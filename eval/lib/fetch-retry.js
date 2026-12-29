/**
 * 评测 HTTP 请求指数退避重试（仅针对 429 / 502 / 503 / 504 及瞬时网络抖动）。
 * 并发提高（-j 4~6 或双任务并行）时防止上游偶发限流误杀正常用例。
 */
const RETRYABLE_STATUS = new Set([429, 502, 503, 504]);

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function parseRetryAfterMs(res) {
  const raw = res && res.headers && typeof res.headers.get === 'function' ? res.headers.get('retry-after') : null;
  if (!raw) return null;
  const sec = Number(raw);
  if (Number.isFinite(sec) && sec > 0) {
    return Math.min(10000, Math.round(sec * 1000));
  }
  return null;
}

async function fetchWithRetry(url, init, opts = {}) {
  const maxRetries = Number.isInteger(opts.maxRetries) ? opts.maxRetries : 2;
  const baseDelayMs = Number.isFinite(opts.baseDelayMs) ? opts.baseDelayMs : 900;
  let lastErr = null;
  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    try {
      const res = await fetch(url, init);
      if (!RETRYABLE_STATUS.has(res.status) || attempt === maxRetries) {
        return res;
      }
      const headerWait = parseRetryAfterMs(res);
      try {
        await res.arrayBuffer();
      } catch {
        // drain body so keepalive socket can be reused
      }
      const jitter = Math.floor(Math.random() * 400);
      const waitMs = headerWait ?? baseDelayMs * Math.pow(2, attempt) + jitter;
      await sleep(waitMs);
    } catch (err) {
      lastErr = err;
      if (attempt === maxRetries) {
        throw err;
      }
      const jitter = Math.floor(Math.random() * 400);
      await sleep(baseDelayMs * Math.pow(2, attempt) + jitter);
    }
  }
  throw lastErr || new Error('fetchWithRetry exhausted');
}

module.exports = { fetchWithRetry };
