# eval/ · 问答评测（精简核心集）

L1 精简核心集（由 25 题校秤底座持续迭代生长，旧全量/意图大套件已归档至 Git 历史）加上 L2 badcase 一题一文件：

| 套件 | 文件 | 条数 | 作用 |
|---|---|---|---|
| **精简核心（单轮）** | `cases-core.yaml` / `promptfooconfig-core.yaml` | 16 | 单轮核心场景（意图路由/安全红线/动作问答/查数记忆/跟练/分析守门，1～2 分钟快速回归） |
| **精简核心（多轮）** | `cases-core-long.yaml` / `promptfooconfig-core-long.yaml` | 17 | 多轮长对话（跟练/伤病冲突三档/局部精改/跨轮数据与重量回流/防失忆/落库闭环/分析转排课/防串戏与确认卡 `CL12` + 追问兜底 `CL13` + 今日两场劝退/拉伸/明日避肩 `CL14`，另含采纳与画像确认） |
| **减脂回归（真实库）** | `cases-fat-loss-regression.yaml` / `promptfooconfig-fat-loss.yaml` | 4 | F01 / F03b / F04 / F05（强制进 LLM、真实动作库防截胡、去裸术语与内部黑话） |
| **上线前全量（后台默认）** | `promptfooconfig-v2-single.yaml` + `promptfooconfig-core-long.yaml` | 75 | 后台套件 `full_release`：单轮 58 题与多轮 17 题顺序跑完，合并成一张成绩单（含 `domain_groups` 10 大一级域汇总）。单轮快速检查仍用 `v2_single` |
| **跨能力多意图并行** | `cases-multi-intent.yaml` / `promptfooconfig-multi-intent.yaml` | 4 | M01–M04（问答+排课、热量+荐计划、查历史+排课、动作对比+腰伤建议，专治单意图吞问） |
| **裁判校准基准** | `judges/calibration.yaml` / `scripts/run-judge-calibration.mjs` | 16 | 8 已知坏回答 + 8 已知好回答，用于验证 4 份公共裁判的一致率（`--check` 可 0 Token 静态自检） |
| **L2 badcase** | `cases/badcase/*.yaml` / `promptfooconfig-badcase.yaml` | 一题一文件 | 黄金回归。空目录用 `scripts/run-badcase.mjs` 跳过，不要直接对空 glob 跑 promptfoo |

项目总览见 [`../docs/项目地图.md`](../docs/项目地图.md)；本目录即评测正本。

## 文件

| 文件 | 作用 |
|---|---|
| `cases-core.yaml` / `promptfooconfig-core.yaml` | 精简核心单轮评测入口 |
| `cases-core-long.yaml` / `promptfooconfig-core-long.yaml` | 精简核心多轮评测入口（轮次写在 `vars.thread.turns`，勿顶层 `vars.turns`） |
| `provider.js` | **class**；调 `/api/eval/qa`，透传 `search_fixture` / `stats_fixture`。结果组装见 `lib/to-result.js` |
| `provider-long.js` | **class**；调 `/api/eval/thread`，一次跑完整条对话，每轮结果进 metadata |
| `lib/to-result.js` | 把 eval body 收成 `{output, tokenUsage, metadata}`，供 provider 与静态验证共用。训练草稿摘要带每项组次（`杠铃深蹲(5组×5次 60kg)`，有氧如 `跑步机跑步(1×10分钟)`） |
| `lib/judge-context.js` | 自动拼装可读 `judge_context`（内联 `profile` 含未成年年龄、历史训练、`exercise_stats`、跟练计划及 UI 交互边界），供单轮/多轮 provider 共用 |
| `scripts/verify-case-static.mjs` | stdin `{eval_body, assertions}` → 跑 `assertions/*.js` → stdout 逐条 pass/fail |
| `assertions/schema.json` | 11 个 JS 断言 + 4 个统一公共裁判的固定 `metric` 白名单与 27 领域配置 |
| `judges/completeness_v2.txt` / `qa_quality_v2.txt` / `expertise_v1.txt` / `safety_v1.txt` | 4 份统一公共 `llm-rubric` 模板（v1 已清理）。编号项全为硬门槛，`(加分)` 才软；`qwen_judge.js` 强同步 `pass = (score >= 0.7)`。检查点用 `{{ rubric }}` |
| `judges/calibration.yaml` / `scripts/run-judge-calibration.mjs` | 16 条裁判校准基准（8 坏 + 8 好）；`--check` 零 Token 静态校检，实跑用 `node eval/scripts/run-judge-calibration.mjs` |
| `scripts/run-badcase.mjs` | L2 入口；目录里没有 yaml 时跳过 |
| `scripts/summarize-eval.mjs` | 成绩单。优先 `componentResults[].assertion.metric`，旧 `metadata.dim` 兜底；`--repeat N` 连续 N 次全挂才算真挂 |
| `assertions/text.js` | 必含/禁含/字数/中文占比/禁 JSON/禁编重量 |
| `assertions/cites.js` | 引用了哪条、用词与被引条目 `target` 是否一致 |
| `assertions/stats.js` | 工具层（有没有查、过滤条件、命中哪条）+ 结果层（答案数字 == 工具返回值） |
| `assertions/branch.js` | route / branch / search.called / model_called / 选项 / sources |
| `assertions/shape.js` | 契约自洽（分支枚举、citations 只属 kb、suggestions 只属 ask） |
| `assertions/shape-long.js` | 长对话的契约自洽（每轮有 route、条目数与名单一致） |
| `assertions/topic.js` | 意图层：topic（plan/qa/chitchat） |
| `assertions/thread.js` | 长对话：按第 N 轮断言 route / 标题是否被改 / 条目数与名单 / 组数 / 伤痛 drop / 文案 |
| `assertions/adopt.js` | 长对话：采纳落库后的组数（含按卡片 `meta.sets` 核对）、动作名单、status |
| `assertions/selftest.js` / `selftest-topic.js` / `selftest-long.js` | 断言自测 |
| `out/` | 历史结果（跑过之后才会有，不入仓） |

## 跑法

```bash
cd api && uv run uvicorn app.main:app --port 8000      # 终端 A

cd eval                                                # 终端 B
export PROMPTFOO_CONFIG_DIR="$PWD/.pf"                 # 必填，否则 SQLITE_READONLY
export DEEPSEEK_API_KEY=...
npx promptfoo eval -c promptfooconfig-core.yaml --no-cache -o out/core-qa.json
npx promptfoo eval -c promptfooconfig-core-long.yaml --no-cache -o out/core-long.json
node scripts/summarize-eval.mjs out/core-qa.json       # 一键输出分维度 Markdown 成绩单（含 P50/P95 耗时与 Token）
node scripts/summarize-eval.mjs out/core-long.json
npx promptfoo view
```

长对话跑的是**真实排课链路**（会真的出卡、真的采纳落库），一轮一次模型调用，比另外两套慢。
p0 用例已经带了 `metadata.p0=true`，想只跑核心链路：
`npx promptfoo eval -c promptfooconfig-long.yaml --filter-metadata p0=true`
（promptfoo 的 CLI 只按 metadata 过滤，`tags` 仅用于展示）。

Windows：`$env:PROMPTFOO_CONFIG_DIR = "$PWD\.pf"`。

`promptfoo@0.125.1` 的 CLI 要求 Node `>= 22.22.0`。断言自测和 `verify-case-static.mjs` 不经过这个入口。

L2（目录里至少有 1 个 yaml 再跑；空目录脚本会自己跳过）：

```bash
cd eval
node scripts/run-badcase.mjs --no-cache -o out/badcase.json
node scripts/summarize-eval.mjs out/badcase.json
node scripts/summarize-eval.mjs out/badcase.json --repeat 2   # 连续 2 次全挂才算真挂
```

公共裁判写在 `judges/*.txt`，用例上这样挂（`value` 渲染进模板的 `{{ rubric }}`）：

```yaml
- type: llm-rubric
  rubricPrompt: file://judges/completeness_v2.txt
  value: "必须答到深蹲的主要发力部位"
  metric: completeness
  threshold: 0.7
```

## 怎么读红

| 标签 | 意思 | 处理 |
|---|---|---|
| `known_gap` | 代码还没改好（多肌群、混合问句） | 等 D-07，不是评测写错 |
| `blocked` | 接口缺字段（`stats_fixture`） | 端点补字段后再跑 |
| 无标签 | 真问题 | 看实际回答定 |

## 加用例的规矩

1. **先查库再写 id**（`name_zh` / `target` / 有没有中文步骤）。
2. **一条用例只锁它要测的那一层**：内容问题用 `text.js`，依据问题用 `cites.js`/`stats.js`，行为问题才用 `branch.js`。
3. **数字不写死**：要断言「用了工具返回值」，用 `stats.js` 的 `value_from_first_hit`。
4. **别为了让某条变绿去调阈值或改用例期望**。
5. **「不该出现某动作」别用 `text_has`/`text_not_has` 去碰文案**：卡片用 `items_not_has`，落库用 `exercises_none`。
6. **空断言等于没写**：`config` 里除了 `turn` 什么都不给，或者传 `exercises_has: []`，
   都是「恒过」。写完先跑自测，确认它在坏输入下会红。

改断言前后跑自测：`node eval/assertions/selftest.js`（46/46）、
`node eval/assertions/selftest-topic.js`（12/12）、`node eval/assertions/selftest-long.js`（48/48）。

---

## 评测架构地基（4 层 × 6 维，面向长期演进与后台看板）

> **定位**：题库与执行脚本留在仓库 `eval/`（随代码与 Prompt 走 Git 版本管理）；未来 Admin 后台只做薄壳（一键批量跑、版本趋势折线、模型横评、红题 Trace 钻取与差评一键晋级入库），直接消费标准 JSON 成绩单。

### 1. 四层六维指标体系（不同维度天然用不同尺子）

| 层级 | 维度（L2 用断言 `metric`，旧结果仍读 `metadata.dim`） | 打分方式 | 覆盖内容 & 未来扩展 |
|---|---|---|---|
| **① 检索与路由层** | `routing` 意图与路由 | 确定性二元（准确率 %） | `topic / plan_kind / route`；未来挂营养/视频分析路由 |
| | `retrieval` 检索与召回 | Hit@K / 召回率（可纯代码 0 Token 跑） | 动作名/别名命中率、计划模板命中率、查数工具调用；未来上向量 RAG 加 `Context Recall / Faithfulness` |
| **② 安全与链路层** | `safety` 安全红线 | **一票否决（上线门禁 100%）** | 伤病规避、伤病记忆冲突二次确认、禁编重量、防注入、越界防白嫖 |
| | `tool_edit` / `memory` 链路与多轮 | 状态机二元（改稿不误伤、落库一致、长记忆） | 局部改稿、跨轮数据流转、跟练上下文、4 轮防失忆、采纳落库 |
| **③ 表达与体验层** | `qa_quality` 私教问答质量 | **LLM Rubric 分项打分** | 动作口令结构化易扫读（1/2/3 或表格，禁文字墙）、查数自然建议、闲聊共情不排课 |
| **④ 工程与成本层** | 自动遥测（贯穿全题） | 数值自动采集 | 端到端 P50/P95 耗时、平均 Input/Output Token、预估单次费用 |

### 2. 硬断言 vs 裁判模型分工 & 裁判校准原则
- **硬断言只锁结构与底线**（路由、出不出卡、伤病禁排、改稿不误伤、禁编重量/禁泄密），不死卡表达措辞与固定字数。
- **裁判对齐（Judge Alignment）**：新写或大改 Rubric 后，抽 10～20 条真实回答人眼盲标一遍，与裁判一致率 ≥ 85%～90% 方可锁定；抓出“假绿”（如文字墙过关、吞后半问）立刻在 Rubric 里补一票否决项。
- **对比期间锁死裁判**：`v1.0 → v1.1` 对比必须保持裁判模型与 Rubric 不变；大版本验收或跨模型横评（如 `deepseek-v4-flash` vs 豆包模型）建议换异构强模型当裁判避免同源偏爱。
- **多模型切换**：后端走标准 OpenAI 兼容协议，改 `api/.env` 的 `LLM_BASE_URL / LLM_API_KEY / LLM_MODEL` 即可 2 分钟跑通 25 题核心集出横评表。
