# AI 评测与 Badcase 黄金回归闭环分阶段实施方案（v3.0 最终执行版）

> **文档定位**：专题架构与分阶段施工蓝图（可直接按阶段交给 AI 逐步落地；项目现状总览仍只维护 [`docs/项目地图.md`](项目地图.md)，演进决策与量化结果记入 [`docs/20-AI架构演进与评测台账.md`](20-AI架构演进与评测台账.md)）。  
> **核心节奏原则（与业务功能并行，不阻塞主线）**：本方案拆成 **5 个独立可交付阶段（Stage 0 → Stage 4）**。做完 **Stage 0（约 0.5 小时）** 即可先用上分层 L2 回归集与 `metric` 维度成绩单，一边正常推进业务功能优化与测试，一边穿插把 Stage 1–3 逐步补齐，不需要把评测系统全做完才开始改业务。  
> **涉及仓库**：主仓 `gym-coach`（`api/`、`eval/`、`web/`）与后台仓 `gym-admin`（`src/pages/AiOpsPage.tsx`、`src/lib/api.ts`）。

---

## 0. 开工前 / 并行前置准备（先清基线，再按阶段写码）

在开始 Stage 0 之前，建议先完成 3 件 5 分钟小收尾（与评测代码无关，但能保持工作区干净）：
1. **提交当前已验收代码基线**：先将本仓未提交的 **Agent Harness Step 3–4 + Langfuse Cloud 观测接入** 代码做一次干净 commit，避免后续评测改动与前置架构变更混在同一个 diff 里。
2. **重启本地 `uvicorn` 验证 Langfuse `Sessions`**：让运行中的后端加载 `api/.env` 中的 Langfuse US Key 与多轮 `session_id` / `eval` 标签代码，在 H5 聊 2 句确认云端 `Sessions` 正常点亮。
3. **清理本地未跟踪杂文件**：`eval/out/` 已在 `.gitignore` 中，可按需清理里面早期一次性探针文件（`*_probe.py`、`*.txt`），只留最新 `core-qa.json` / `core-long.json`。

---

## 1. 两轮代码级审稿吸收汇总与核心设计定力

本 v3.0 方案经两轮逐行对照代码审稿后最终定稿，已删除临时审稿文档，所有关键工程取舍沉淀如下：

| 核心问题 | 最终拍板方案 | 为什么这么选（避坑点） |
|---|---|---|
| **假绿与偶发波动** | 必须先在实时试跑中**亲眼见过红灯（`reproduced`）**，修完代码后**连续试跑 2~3 次全绿**才进 `fixed`；首次试跑即绿标为 `not_reproducible` 并展示夹具覆盖度 | 仅靠旧快照静态 FAIL 不能证明回放链路真的复现了 Bug；防缺上下文导致“从未复现就进 L2”的假绿毒化 |
| **线上现场与回放缺口** | 在 `run_chat_pipeline()` 写入 `DebugTrace` 时直接固化 **`replay_fixture`**（8 项全对齐：含 `input_draft`、完整画像、`ExerciseStats` 夹具、原始工具行、时序校准等）+ `replay_fidelity` 自检 | 点踩时现查画像/会话会漂移；旧快照混淆输入草稿与输出卡片；排课查重量读的是 `ExerciseStats` 表而非 `stats_fixture` |
| **后台试跑 vs Promptfoo 口径分裂** | 抽取 **`eval/lib/to-result.js`** 供 `provider.js` 与 `verify-case-static.mjs` 共用；Python 只传原始 `_eval_body` JSON（含 `payload_to_eval_body` 一致性单测） | 防止 Python/JS 两套拼接逻辑导致“后台试跑绿、Promptfoo 跑红” |
| **Windows 子进程死锁** | 后台试跑**不启 `npx promptfoo` 子进程**，改为进程内直调 `eval_runner.py` + `asyncio.to_thread(subprocess.run, ["node", "verify-case-static.mjs"], timeout=10)` | 单 worker `uvicorn --reload` 下同步回调 `localhost:8000` 会死锁，且 Windows `SelectorEventLoop` 不支持 `asyncio.create_subprocess_exec`、`.pf` SQLite 会锁冲突 |
| **单轮优先 · 控制工期** | **Stage 1–3 先只支持单轮格式（`/api/eval/qa`）**；因补齐了 `input_draft` + `history`，单轮改稿也 100% 可回放；多轮整段 `thread` 自动生题放 Stage 4 | 多轮回放中间助手回复与线上不同，静态验证收益有限；聚焦单轮可把核心闭环压在 ~2 天内高质量落地 |
| **黄金集含金量与成本** | ① 保留用户原话（仅 PII 正则脱敏），**绝不生成参考答案**；② **永不自动静默入集**，人工在最后拍板「新增 / 替换旧 L2 题 / 忽略」；③ 生题严格单次 `complete_json`（0 工具调用，约 2k tokens），人话纠正再调 1 次小 Token，手改参数 0 Token | 防同类问题打爆黄金集与拉偏权重；防生题跑成重型 ReAct 烧 Token |
| **主观题卡死与反过拟合** | ① 主观排版/漏答类走 **`judge_only` 路径**（跳过 JS 必须 FAIL 闸门，不无意义重写）；② 双向反过拟合：`contains/not_contains` 限制短词（≤6 字或动作库标准名/白名单），鼓励用 `text.js` 现有 `any_of` | 防止 AI 抄旧坏回答长原句作弊，也防止主观题被硬断言门禁误杀 |
| **Promptfoo 原生能力与一题一文件** | 公共裁判用原生 `rubricPrompt` + `value`；多维统计用单条断言原生 `metric`（由 `schema.json` 固定映射）；L2 落盘为一题一文件 `eval/cases/badcase/BC-YYYYMMDD-<id>.yaml`；**`promote` 去掉 `l1_core`**（L1 只走 Git 手工晋级） | 免维护自定义变量与追加写锁，消除跨维度污染与多人/多机合并冲突 |

---

## 2. 完整目标架构与状态机

### 2.1 数据流与职责边界

```mermaid
flowchart TB
  subgraph Capture [1. 写入时固化现场 · 单一数据源]
    PIPE["run_chat_pipeline() 写 DebugTrace<br/>写入 replay_fixture（input_draft/完整画像/history/工具原始行/langfuse）"]
    H5["H5 气泡 👎（轻标签 + 选填文字，C 端零改动）"] --> FB["FeedbackEvent"]
    PIPE --> FB
  end

  subgraph Authoring [2. 人工初筛 → 单次生题 → 本地三道安检]
    FB --> TRIAGE["Admin /ai-ops 列表<br/>垃圾/明显重复直接点忽略（0 Token）"]
    TRIAGE -- "有价值 → 点击生成标准" --> GEN["合并版诊断+生题（单次 complete_json，0 工具）<br/>权重：人工意见 > 标签+现场轨迹 > 通用规则"]
    GEN --> G1["安检① 白名单校验（eval/assertions/schema.json）"]
    G1 --> G2["安检② 双向反过拟合（≤6字/动作名）+ 相似老题提示"]
    G2 --> G3["安检③ 静态验证（to-result.js + verify-case-static.mjs）<br/>客观题须 JS 判 FAIL（限重写 1 次）；主观题走 judge_only"]
    G3 --> DB["eval_case_candidates 表"]
  end

  subgraph Lifecycle [3. 进程内试跑 → 待修 Bug 池 → 人工拍板入 L2]
    DB --> UI["Admin 审核台<br/>拟真现场 / Langfuse ↗ / 夹具完整度 / 相似题 / 双层微调"]
    UI --> TRIAL["进程内试跑（eval_runner + to-result.js + verify-case-static）<br/>set_current_user_id(None) · 并发=1 · tag=trial"]
    TRIAL -- "首跑即绿" --> NR["not_reproducible（查夹具覆盖报告）"]
    TRIAL -- "试跑见红（N 次至少 1 红）" --> REP["reproduced 待修 Bug 池"]
    REP -- "修代码后连绿 2~3 次" --> FIX["fixed（绑定 case_hash）"]
    FIX -- "人工拍板：新增 / 替换旧 L2 文件" --> L2["eval/cases/badcase/BC-YYYYMMDD-id.yaml<br/>（L2 黄金回归集永远保持全绿）"]
  end
```

### 2.2 状态机（`status` 与 `gate_status` 职责彻底分离）
- **`gate_status`**（仅记录本地安检结果）：`pending | gate_passed | gate_failed | needs_review | judge_only`
- **`status`**（仅记录候选生命周期）：

```mermaid
stateDiagram-v2
  [*] --> draft: 生成标准草案（from-feedback upsert）
  draft --> reproduced: 实时试跑至少 1 次 FAIL（记录失败率）
  draft --> not_reproducible: 首次实时试跑即全 PASS（附夹具覆盖报告）
  not_reproducible --> reproduced: 补全夹具或重跑复现红灯
  not_reproducible --> fixed: 人工填原因强制确认「已被其他提交修复」
  reproduced --> fixed: 修代码后试跑连续 2~3 次全 PASS（写 case_hash）
  fixed --> reproduced: 复查试跑再次变红
  fixed --> promoted: 人工拍板入 L2（校验 case_hash 一致）
  reproduced --> draft: 修改断言或重生成（强制清退试跑结论）
  fixed --> draft: 修改断言或重生成（强制清退试跑结论）
  draft --> rejected: 同类已覆盖 / 无价值
  not_reproducible --> rejected
  reproduced --> rejected
```

- **`FeedbackEvent.export_status` 同步规则**：候选 `promoted` → 同步写 `exported`；候选 `rejected` → 同步写 `discarded`；其他状态保持 `pending`。

---

## 3. 核心工程规范（各阶段实现共同遵守）

### 3.1 `replay_fixture` 完整字段规范（补齐线上 8 处缺口）
写入位置：`api/app/brain/pipeline.py` 的 `run_chat_pipeline()`，在 `apply_user_memory()` 之后、`DebugTrace` 落库前拼装写入 `payload["replay_fixture"]`：

| 字段 | 来源与截断 | 解决的缺口 |
|---|---|---|
| `profile` | `apply_user_memory` **之后**的 `Profile`：含 `goal / experience / weight_kg / days_per_week / injuries / avoid_exercises / preferences / session_minutes / gender / birth_date` | 复现“又排了我说不做的动作 / 无器械 / 时长 / 性别过滤”及记忆写入后时序 |
| `input_draft` | 请求传入 `invoke_chat_graph` 的 `{title: draft_title, items: draft_items}` | 与本轮产出的 `output_card` 严格分开，支持单轮带草稿改稿 100% 精准回放 |
| `output_card` | 本轮助手输出的卡片（如存在） | 供后台拟真回放与静态校验 |
| `history` | 直接存请求传给 `invoke_chat_graph` 的 `history`（最多 24 条，含 `role / text / card_title / card_items`） | 与模型真实看到的短期上下文一致；不从 DB 倒推长记忆 |
| `chat_mode` & `context_session_id` & `conversation_id` | `get_active_chat_meta(session)` | 复现 `review_session` 单场深聊模式与会话上下文 |
| `active_plan` | 若有 `active_plan_id`，存 `{title, days_per_week, next_block_title, next_block_muscles}` | 对齐 `_seed_eval_active_plan` |
| `stats_fixture` | `collect_training_stats` 执行时命中的 `StatsFixtureItem`（最多 10 条） | 对齐问答查数路径 |
| `exercise_stats_fixture` | `tool_history_get_exercise_stats` / `catalog_search` 实际读到的 `ExerciseStats` 行（最多 15 条，含 `exercise_name / muscle / last_weight / last_reps / best_weight / estimate_1rm / last_feeling / trend`） | 排课链路查重量直接读 `ExerciseStats` 表，回放时须写入内存库 |
| `history_fixture` | `history_get_recent_sets` / `history_get_session_detail` / `review_session` 实际读到的 `TrainingSession` + `TrainingSetLog`（最多 5 场 × 20 组；复盘模式必含 `context_session_id` 并**保留原 `id`**） | 对齐 `_seed_eval_history` |
| `search_fixture` | 联网搜索触发时的 `[{title, url, snippet}]`（最多 5 条） | 对齐 `search_mode="fixture"` |
| `tool_calls` | 本轮真实调用的只读/写工具列表（工具名、入参摘要、ok） | 供 `replay_fidelity` 自检与生题参考 |
| `memory_note_appended` | `effect.note`（若 `pipeline.py` 追加了记忆提示语） | 静态验证时从 `observed_answer` 中剥离，保持与 `invoke_chat_graph` 输出口径一致 |

- **回放完整度自检（`replay_fidelity`）**：对照 `tool_calls` 与 `history` 检查——若本轮调用了某读取工具但缺对应夹具，或问题依赖更早跨天 DB `ChatTurn` 记忆，标为 `replay_fidelity: "partial"`（否则 `"full"`）。**`partial` 候选禁止自动转 `fixed`**，并在 UI 高亮提示缺口。
- **体积与保留期**：每轮约 10~30KB；`DebugTrace` 原先已存 `prompt_user / raw`，隐私面无实质扩大；Stage 4 补定时清理任务：对未被反馈引用的 trace，30 天后置空 `payload["replay_fixture"]`。

### 3.2 单一输出组装源（`eval/lib/to-result.js`）与 Python 对齐
- 将 `eval/provider.js` 中“将 `/api/eval/qa` 返回 JSON 组装为 `{output, tokenUsage, metadata}`（含 `[附训练草稿卡]` 等摘要行）”的逻辑抽离至 **`eval/lib/to-result.js`**。
- `eval/provider.js` 与 `eval/scripts/verify-case-static.mjs` **共同 `require('../lib/to-result.js')`**。
- Python 侧：
  - 将 `routers/brain.py` 中 `_eval_body(state)` 与新增 `payload_to_eval_body(trace_payload)` 共享同一核心构造逻辑（并剥离 `memory_note_appended`）；
  - 写一条 `pytest` 单测验证同一轮执行下 `_eval_body(state)` 与 `payload_to_eval_body(trace.payload)` 输出结构一致；
  - 无论是历史快照静态验证，还是进程内实时试跑，Python 都只把原始 eval body JSON 喂给 Node（`verify-case-static.mjs`），由 Node 统一调 `to-result.js` 再执行 `eval/assertions/*.js`。

### 3.3 断言白名单、公共裁判与 `metric` 映射（`eval/assertions/schema.json`）
- `eval/assertions/` 现有 10 个断言模块职责划分：
  - **全局底盘（`defaultTest`，单题不重复生成）**：`shape.js`（`metric: contract`）、`shape-long.js`（`metric: contract`）；
  - **单题业务断言（8 个，全部登记在 `eval/assertions/schema.json`）**：
    - `topic.js`、`branch.js`、`intent.js` → 固定默认 `metric: routing`
    - `stats.js`、`cites.js` → 固定默认 `metric: retrieval`
    - `text.js` → 按配置细分（`forbid_weight`/`forbid_json` → `safety`，其余 → `qa_quality`）
    - `thread.js`、`adopt.js` → 留给多轮（Stage 4）
  - **公共裁判（由 `schema.json` 固定映射 `metric`，不让 LLM 乱填）**：
    - `eval/judges/completeness_v1.txt` → 固定 `metric: completeness`
    - `eval/judges/qa_quality_v1.txt` → 固定 `metric: qa_quality`
    - 模板要求 Promptfoo 输出 `{reason, pass, score}`，且不合格时 `reason` 首行保持既有归因标签（`数据缺漏|内容遗漏|内容错误|长度|格式|其它`）。
  - 注：`metric: memory` 依赖跨天 DB 长记忆，P0/Stage 1–3 暂不承诺，等 Stage 4 支持 `ChatTurn` 夹具后再启用。
- 新增 `pytest` 守门测试：自动扫描 `eval/assertions/*.js`（排除 `selftest*` 与 `shape*`），校验每个模块均已在 `schema.json` 登记，杜绝手写遗漏。

### 3.4 安全、脱敏与并发底线
1. **PII 脱敏**：落盘 YAML 前剥离 `user_id`，并用正则将 `question / answer / note / history[].text` 中的手机号、邮箱、18 位身份证号替换为脱敏占位符。
2. **进程内试跑隔离**：在 `set_current_user_id(None)` 上下文中执行（防止 tenancy 过滤 `user_id=None` 夹具）；进程内加 `asyncio.Semaphore(1)` 全局并发 = 1；传 `trace_tags=["gym-coach", "eval", "trial", chat_mode]` 隔离 Langfuse；受 `EVAL_LIVE_TRIAL_ENABLED`（默认本地 `True`，生产 `False`）门控。
3. **落盘路径安全**：
   - `promote` 接口仅允许写入 L2（`eval/cases/badcase/BC-YYYYMMDD-<id>.yaml`），**移除 `l1_core` 参数**（L1 仅手工 Git 晋级）；
   - `replace_file` 先 `Path.resolve()` 并断言其严格位于 `eval/cases/badcase/` 目录内且文件已存在，拒绝 `..` 和绝对路径；
   - 落盘永远以通过白名单校验的 `case_payload` 经 `yaml.safe_dump` 写 `.tmp` 后 `os.replace()`；只读/无盘环境自动降级 `write_mode="db_only"` 返回标准 YAML。
4. **防过拟合双向校验**：`text.js` 中 `contains` / `not_contains` 单个词条须满足 **≤ 6 字** 或命中动作库标准名/白名单，超长词条或整句标为可疑降级 `needs_review`；生题提示词引导同义表达优先使用 `text.js` 原生 `any_of`。

---

## 4. 分阶段实施路线（可随时与业务功能穿插并行）

> **如何使用本节**：每个 Stage 都是独立闭环，做完即验收、即提交、即可用。你可以在做完 Stage 0 后立刻回到业务功能迭代，按需再花半天推进 Stage 1 / Stage 2 / Stage 3。

---

### Stage 0：评测地基升级与清理（约 0.5 小时 · 做完立刻可用）

**目标**：验证 Promptfoo `0.125.1` 原生能力，搭好 L2 目录、2 个公共裁判、统一 `to-result.js` 与 `metric` / `--repeat 2` 汇总；清理仓库冗余杂物。做完后无需后台即可开始向 L2 沉淀黄金题并看精准多维成绩单。

**具体任务**：
1. **前置验针（10 分钟）**：在本地 `eval/`（`promptfoo@0.125.1`）用最小配置实测 3 件事并记录结论：
   - ① `llm-rubric` 使用 `rubricPrompt: file://judges/completeness_v1.txt` + `value` 是否正常渲染；
   - ② `tests: file://cases/badcase/*.yaml`（glob）在有 1 文件 / 空目录时的行为（若空目录报错，在运行脚本里加空目录跳过保护）；
   - ③ `assertion.metric` 在输出 JSON `componentResults` 中的实际字段路径。
2. **抽公共组装模块与断言执行器**：
   - 新增 `eval/lib/to-result.js`，改造 `eval/provider.js` 复用之（跑现有断言自测确认无回归）；
   - 新增 `eval/scripts/verify-case-static.mjs`（stdin 读 `{eval_body, assertions}` → 调 `to-result.js` → 跑 `assertions/*.js` → stdout 吐逐条 JSON）；
   - 新增 `eval/assertions/schema.json`（登记 8 个业务断言 + 2 个公共裁判及固定 `metric` 映射）。
3. **立公共裁判与 L2 入口**：
   - 新增 `eval/judges/completeness_v1.txt`、`eval/judges/qa_quality_v1.txt`（保留不合格首行归因标签）；
   - 新建目录 `eval/cases/badcase/` 与 `eval/promptfooconfig-badcase.yaml`（`defaultTest` 的 `shape.js` 标 `metric: contract`，支持 `EVAL_JUDGE_PROVIDER` 覆写）；
   - 升级 `eval/scripts/summarize-eval.mjs`：优先按 `componentResults[].assertion.metric` 分维度计分（旧 `metadata.dim` 兜底），并支持 `--repeat N` 按用例聚合判定「连续 N 次全挂才算真挂」；
   - 修正 `cases-core.yaml`（18 题）和 `cases-core-long.yaml`（11 题）的文件头注释与 `eval/README.md`。
4. **清理历史冗余**：
   - 全局核查引用后删除 `eval/probe_route.py`、`eval/scripts/nest-turns.mjs`（`eval/inbox/` 等 Stage 2 替换完成后再删，避免期间旧后台报错）。

**Stage 0 验收（DoD）**：
- `node eval/assertions/selftest.js`（46/46）、`selftest-topic.js`（12/12）、`selftest-long.js`（48/48）全过；
- `node eval/scripts/verify-case-static.mjs` 传入构造样本能正确返回 pass/fail；
- 用 1 条临时样例题跑通 `promptfooconfig-badcase.yaml` + `summarize-eval.mjs` 验证 `rubricPrompt` 与 `metric` 汇总输出无误（测完删除临时样例）。

---

### Stage 1：高保真现场固化与进程内试跑底座（约 0.5 天 · 边测新功能即同步受益）

**目标**：让每一轮真实 H5 对话在写 `DebugTrace` 时自动留存高保真 `replay_fixture`，并把 `/api/eval/qa` 核心逻辑抽成进程内可复用函数。做完这步后，你随时可以在手机上测试新功能、点踩收集现场，数据已经 100% 不漂移、可复现。

**具体任务**：
1. **扩展评测画像与内存库夹具**（`api/app/schemas.py`、`api/app/routers/brain.py`、`api/app/brain/eval_runner.py`）：
   - 抽离 `api/app/brain/eval_runner.py`：`run_eval_qa_inprocess(payload: dict)`（及后续复用的 `run_eval_thread_inprocess`），`/api/eval/qa` 改为薄封装；
   - 扩展 `_eval_profile` 支持 `avoid_exercises / preferences / session_minutes / gender / birth_date`（向后兼容旧用例）；
   - 新增 `_seed_eval_exercise_stats()`，把 `exercise_stats_fixture` 写入内存库 `ExerciseStats` 表；
   - 保留 `history_fixture` 中显式 `id` 并确保 `review_session` 准确绑定 `context_session_id`。
2. **写入时固化 `replay_fixture`**（`api/app/brain/pipeline.py`、`graph.py`、`tools.py`、`knowledge_reply.py`、`analysis.py`）：
   - 在 `ToolContext` / `grounding` 轻量收集本轮工具读取的原始 `ExerciseStats` 行、`TrainingSession/SetLog` 行、`search_results` 与 `tool_calls`（带截断上限）；
   - `run_chat_pipeline()` 在 `apply_user_memory()` 之后组装 `payload["replay_fixture"]`（含 `input_draft`、`output_card`、完整 `profile`、`history`、`active_plan`、`memory_note_appended`、`langfuse`）；
   - 提供 `payload_to_eval_body(trace_payload)`，与 `_eval_body(state)` 共用核心构造逻辑；
   - `feedback.py` 的 `build_snapshot()` 优先复用 `trace.payload["replay_fixture"]`（老 trace 保留原逻辑兜底）。
3. **补齐单测与台账**：
   - `api/tests/test_eval_replay.py`：验证 `_eval_body(state)` 与 `payload_to_eval_body(trace.payload)` 字段一致、验证 `avoid_exercises` 与 `ExerciseStats` 夹具在进程内回放生效、验证 `memory_note_appended` 剥离正确；
   - 更新 [`docs/项目地图.md`](项目地图.md) §6/§8 耦合表（`trace payload ↔ feedback ↔ eval 夹具`）。

**Stage 1 验收（DoD）**：
- `pytest tests/test_eval_replay.py` 及既有脑图定向单测全绿；
- 实发一条带草稿改稿或有禁忌动作的真实 H5 对话，查 `DebugTrace.payload["replay_fixture"]` 完整落盘且无遗漏。

---

### Stage 2：后端合并生题、三道安检与一题一文件入 L2（约 0.5 ~ 1 天 · `gym-coach`）

**目标**：打通后端完整 API 闭环（单轮 + 带草稿单轮改稿），可直接通过 API 或单测验证「从差评生成标准 → 安检 → 试跑复现 → 修绿入 L2（支持替换旧题）」。

**具体任务**：
1. **模型与配置**：
   - `api/app/models.py` 新增 `EvalCaseCandidate` 表（见 §2.2 & §4.5 字段定义，由 `create_all` 自动建表，SQLite/Postgres 通用）；
   - `api/app/config.py` 新增 `eval_live_trial_enabled: bool = True`、`eval_trial_repro_runs: int = 1`、`eval_trial_fix_runs: int = 2`（均可在 `.env` 覆写）。
2. **合并生题与三道安检服务**（`api/app/brain/eval_case_prompts.py` + `api/app/services/eval_case_service.py`）：
   - **合并 `diagnose_feedback()`**：同一次 `complete_json`（0 工具调用）按 3 级权重（人工意见 > 标签+现场 > 通用自查）输出诊断 + 结构化断言草案；识别纯主观类差评打 `judge_only` 标；同一 `feedback_id` 重复调用走 upsert 并把旧版记入 `gate_report.history`；
   - **安检① 白名单校验**：读取 `eval/assertions/schema.json` 严格校验断言名、参数键、裁判路径，并按注册表自动填充 `metric` 与去重 `dims`；
   - **安检② 双向反过拟合 + 相似老题提示 + PII 正则脱敏**：拦截 >6 字且非动作标准名的 `contains/not_contains`；扫描 L1 + L2 列出 Top-3 相似题；正则清洗正文手机号/邮箱/身份证；
   - **安检③ 静态反向验证**：`asyncio.to_thread(subprocess.run, ["node", "eval/scripts/verify-case-static.mjs"], timeout=10)` 跑历史快照；客观题全 PASS 则带报错自动重试最多 1 次；`judge_only` 与缺夹具项不触发无效重写，标明 `replay_fidelity`。
3. **进程内试跑与安全落盘**：
   - `run_candidate_trial(id, runs=...)`：`set_current_user_id(None)` + 全局 `Semaphore(1)` + `trace_tags=["gym-coach", "eval", "trial", chat_mode]`；严格按 §2.2 状态机流转（`draft` 首跑即绿 → `not_reproducible`；见红 → `reproduced`；`reproduced` 连绿 N 次 → `fixed` 并写入 `case_hash`；`fixed` 复红 → `reproduced`）；
   - `promote_candidate(id, replace_file=None)`：校验 `status == "fixed"`、`trial.case_hash == hash(case_payload)`、白名单校验、`replace_file` 经 `Path.resolve()` 锁死在 `eval/cases/badcase/`；原子写 `BC-YYYYMMDD-<id>.yaml`（可选删旧文件实现替换）并同步 `FeedbackEvent.export_status="exported"`；无盘环境自动回落 `write_mode="db_only"`。
4. **接口与收尾清理**：
   - 在 `api/app/routers/admin_ai_ops.py` 暴露 `/candidates`、`POST /candidates/from-feedback/{id}`、`PATCH /candidates/{id}`、`POST /candidates/{id}/trial`、`POST /candidates/{id}/force-fixed`（人工填原因确认已被他处修复）、`POST /candidates/{id}/promote`、`POST /candidates/{id}/reject`；
   - 删除被取代的 `eval/inbox/` 目录（及 `.gitignore` 过期行）与旧独立脚本 `api/scripts/export_feedback_inbox.py`；
   - 补齐 `api/tests/test_eval_cases.py`（覆盖 `schema.json` 全覆盖守门、脱敏、白名单拦截、≤6 字反过拟合、静态反验证与重试上限、`not_reproducible` 防假绿、`case_hash` 篡改拦截、路径穿越防护、一题一文件落盘与替换）；
   - 同步更新 [`docs/项目地图.md`](项目地图.md) §5/§7/§8/§11 与 [`docs/20-AI架构演进与评测台账.md`](20-AI架构演进与评测台账.md)。

**Stage 2 验收（DoD）**：
- `pytest tests/test_eval_cases.py` 全绿；
- 本地真实跑通 1 条点踩完整生命周期：`draft → trial(FAIL) → reproduced → 修复后 trial(2x PASS) → fixed → promote → 产出 BC-*.yaml → npx promptfoo eval -c promptfooconfig-badcase.yaml` 全绿。

---

### Stage 3：Admin `/ai-ops` 极简审核台 UI（约 0.5 天 · `gym-admin`）

**目标**：让日常审核变成 15 秒扫一眼点按钮的顺手体验，无需手工操作 API 或 YAML。

**具体任务**（改动集中在 `gym-admin/src/pages/AiOpsPage.tsx`、`AiOpsPage.css`、`src/lib/api.ts`）：
1. 差评 Tab 顶部新增视图切换：**「待审差评」** / **「待修 Bug 池（`reproduced`）」** / **「待入集（`fixed`）」** / **「已入 L2（`promoted`）」**。
2. 右侧上半区（一眼看懂现场）：
   - 拟真气泡渲染 `history` + 当前轮问答 + 紧凑训练卡（显示 `input_draft` 与 `output_card` 差异及 `🛡️ 规避`）；
   - 顶部信息条：`route / branch / 完整画像摘要 / 跟练计划` + **`去 Langfuse 看瀑布 ↗`** 外链。
3. 右侧下半区（15 秒把关黄金集）：
   - 展示 `gate_status` 安检徽章、`replay_fidelity`（完整/局部）徽章、相似老题折叠对照卡；
   - 展示拆解后的人话检查点与多维 `metric` 标签（原始 YAML 默认折叠，展开可手改保存 0 Token 重校验）；
   - 提供「补充一句意见重新生成」输入框（消耗 1 次小 Token）；
   - 底部操作条：**「进程内试跑」**（展示每次真实输出与断言结果）→ 红灯留入待修池（提供「复制排查摘要」方便贴给 Coding Agent 修代码）→ 绿灯解锁 **「确认入 L2（新增 / 替换指定相似旧题）」** 与 **「忽略」**（`not_reproducible` 提供「填原因人工放行」次级出口）。

**Stage 3 验收（DoD）**：
- 真机/浏览器在 H5 点踩 1 次 → 在 `gym-admin` `/ai-ops` 30 秒内完成看现场、跳 Langfuse、生标准、试跑及转绿后一键入 L2。

---

### Stage 4：延后演进项（等 L2 攒够 20~30 题后再按需启用）

以下能力已在数据模型与 `replay_fixture` 中预留扩展位，现阶段不做，避免过度建设：
1. **多轮整段 `thread` 自动生题与回放**（`eval/cases/badcase-long/` + `promptfooconfig-badcase-long.yaml` + `ChatTurn` 长记忆夹具解锁 `metric: memory`）；
2. **👍 点赞精选筛选与按 `trace_id` 事后拉取**：用于少数场景将正向好对话或未点踩现场固化为回归题；
3. **补充公共裁判**：按真实需要再增 `plan_rationality_v1.txt` / `safety_boundary_v1.txt`（上线前均做 ≥20 条样本 Judge Alignment 盲标校准并记入台账 20）；
4. **后台阅卷与版本对比战报（原 `docs/21` Phase 2）**：`eval_runs` / `eval_run_items`、4 态人工校秤、两轮对比涨跌卡、红绿 Diff 榜；
5. **运维自动化**：`DebugTrace.replay_fixture` 30 天未引用自动清理；CLI/CI 定时跑 L2（`--repeat 2`）；在验证人工驳回率 < 10% 后按需开启「点踩自动生草稿」（入集仍永远保持人工确认）。
