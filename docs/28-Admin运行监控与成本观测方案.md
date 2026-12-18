# Admin 运行监控与成本观测方案（AgentOps 轻量闭环）

> **状态**：H5 对话主链埋点 + 后端聚合接口已落地（2026-12-18）；Admin **工作台**消费入口待接。  
> **配套台账**：架构现状见 [`docs/项目地图.md`](项目地图.md)；评测体系见 [`docs/26-评测体系v2整体落地方案.md`](26-评测体系v2整体落地方案.md)。

---

## 1. 定位与分工（对标企业，不重造 Langfuse）

企业级 Agent 观测采用 **「离线评测 + 线上监控」双轮驱动**，且前后端工具明确分工：

- **Langfuse Cloud（已有埋点）**：负责**单条对话深度排查**（完整 Prompt、每轮 LLM 原文、工具毫秒级瀑布流、异常堆栈）。不在自有后台重写一套 Langfuse，保留一键跳 `langfuse.trace_url` 即可。
- **自有 Admin 后台（工作台「运行监控」）**：负责 **H5 对话主链**的全局聚合与工程异常雷达（工具健康、耗时分位、分模型费用估算、降级/3A 打回）。**不混入** Admin 后台自身消耗；**不做**草稿采纳率、复盘重写统计、差评转回归题（差评闭环仍走评测中心既有入口）。

---

## 2. 已就绪的后端埋点底座

每次 H5 `run_chat_pipeline()` 落库 `DebugTrace.payload`：

| 字段 | 说明 |
|---|---|
| `elapsed_ms` | `invoke_chat_graph` 前后 `perf_counter` 整轮耗时（ms） |
| `user_id` | `tenancy.current_user_id()`（可空，兼容 APP_TOKEN / 评测） |
| `tool_calls[]` | `tool_name`/`name`、`ok`、`error_kind`、`reject_reason`、`duration_ms`/`ms` |
| `harness_summary` | `verify_reject_count` / `verify_reject_reasons` / `fallback_level` / `corrupted_retry` / … |
| `token_usage_by_model` | `[{ model, role, input_tokens, output_tokens }]` |
| `langfuse` | `trace_id` / `trace_url` |

**过滤口径**：聚合时丢弃 `payload.kind == "session_insight"`（复盘洞察）；离线评测本身不写 `DebugTrace`。缺 `elapsed_ms` 的历史 trace **不计入** P50/P95 分母（不当 0ms）。

---

## 3. 后端接口（管理员鉴权）

独立模块：`api/app/services/runtime_monitor_service.py`（不堆进 `ai_ops_service.py`）。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/admin/ai-ops/runtime-overview?days=7` | KPI + 按日/时趋势 + 模型费用拆分 + 工具健康 |
| GET | `/api/admin/ai-ops/anomalies?days=7&kind=all&limit=50` | 工程异常雷达 |

- `days` 合法值：`1 | 7 | 30`（默认 7；其它值回落 7）。
- **成本估算**：`MODEL_PRICING_CNY_PER_1M` 区分 input/output（元/百万 Token），覆盖 `deepseek-chat` / `deepseek-reasoner` / `qwen-plus` / `qwen-turbo` / `qwen-max` + `default`；精确财务对账仍以官方账单为准。
- **异常 kind**：`all` / `tool_error` / `verify_reject` / `fallback` / `slow`（`elapsed_ms >= 10000`）。**不支持** `user_dislike`。

### 3.1 `runtime-overview` 返回摘要

- `kpi`：`total_requests`、`requests_delta_pct`（环比等长周期）、`estimated_cost_cny`、`total_tokens`、`avg_tokens_per_request`、`p50_ms`/`p95_ms`、`tool_calls_total`、`tool_error_rate`/`tool_error_count`、`verify_reject_count`、`fallback_count`
- `daily_series`：`{ label, date, requests, cost_cny }`（升序，空桶补 0；`days=1` 按小时）
- `model_breakdown`：按费用降序 `{ model, input_tokens, output_tokens, total_tokens, cost_cny, share_pct }`
- `tool_health`：按调用次数降序 `{ tool_name, calls, error_count, reject_count, top_reject_reason, avg_ms }`

### 3.2 `anomalies` 返回摘要

`{ items: [{ trace_id, user_id, created_at, user_text, elapsed_ms, route, tags: [{ kind, label, tone }], detail, langfuse_url }], counts: { all, tool_error, verify_reject, fallback, slow } }`  
`label` 为人话（如 `工具超时`、`3A 伤病打回`、`触发降级 L3`、`慢请求 11.4s`）；`tone` 为 `danger | warn`。

---

## 4. 前端待办（`Gym_coach_Admin`）

1. **工作台**接入上述两个接口（时间窗 `近 24 小时 | 近 7 天 | 近 30 天`）。
2. 渲染 KPI 卡 + 趋势 + 工具健康表 + 异常雷达（可跳 Langfuse）；**不**做采纳率/复盘重写/差评转回归题。

### 可选二期

- Nightly Eval 定时回归：凌晨跑 `smoke`，早上工作台一并巡检「昨晚离线评测 + 昨天线上异常」。
