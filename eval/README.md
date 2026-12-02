# eval/ · 问答评测（精简核心集）

当前只保留两套精简核心集（由 25 题校秤底座持续迭代生长，旧全量/意图大套件已归档至 Git 历史）：

| 套件 | 文件 | 条数 | 作用 |
|---|---|---|---|
| **精简核心（单轮）** | `cases-core.yaml` / `promptfooconfig-core.yaml` | 15 | 单轮核心场景（意图路由/安全红线/动作问答/查数记忆/跟练，1～2 分钟快速回归） |
| **精简核心（多轮）** | `cases-core-long.yaml` / `promptfooconfig-core-long.yaml` | 10 | 多轮长对话（跟练/伤病冲突三档/局部精改/跨轮数据/防失忆/落库闭环） |

项目总览见 [`../docs/项目地图.md`](../docs/项目地图.md)；本目录即评测正本。

## 文件

| 文件 | 作用 |
|---|---|
| `cases-core.yaml` / `promptfooconfig-core.yaml` | 精简核心单轮评测入口 |
| `cases-core-long.yaml` / `promptfooconfig-core-long.yaml` | 精简核心多轮评测入口（轮次写在 `vars.thread.turns`，勿顶层 `vars.turns`） |
| `provider.js` | **class**；调 `/api/eval/qa`，透传 `search_fixture` / `stats_fixture` |
| `provider-long.js` | **class**；调 `/api/eval/thread`，一次跑完整条对话，每轮结果进 metadata |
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
| `probe_route.py` | 阶段 0 探针：不需要接口，内存库直接调图 |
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

| 层级 | 维度（`metadata.dim`） | 打分方式 | 覆盖内容 & 未来扩展 |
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
