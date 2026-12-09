---
name: project-docs-sync
description: >-
  Initializes and maintains a project's living Project Map (current architecture,
  contracts, coupling table, in-progress items) and chronological Evolution Log
  (dated milestones, pitfalls, architectural reasoning, and before/after metrics).
  Use this skill when the user asks to bootstrap project documentation for a new
  repo, update the project map after feature/schema/prompt/API changes, record a
  debugging pitfall or architectural decision, or log evaluation before/after
  results.
  Do NOT use this skill to write general cross-project tutorials or modify the
  standalone personal Agent-playbook repository (use playbook-distill there).
---

# Project Docs Sync · 项目地图与演进日志管家

为任意全栈或 AI 项目维护清晰、无歧义的双文档体系，让项目开发“改前有图可查、改后有账可复盘”。

## 双文档严守分工（零歧义）

| 文档 | 定位 | 更新方式 | 记录什么 |
|---|---|---|---|
| **项目地图**（`docs/项目地图.md`） | **现状施工图**（当下快照） | **原地覆盖**，永不堆历史流水账 | 当前能力一览、架构/路由/工具表、核心数据口径、**改 A 伤 B 耦合表**、进行中清单 |
| **演进与复盘日志**（新项目：`docs/演进与复盘日志.md`；若已有兼容旧名如 `docs/20-AI架构演进与评测台账.md` 则沿用之） | **编年史手账**（复盘/简历素材） | **按日期倒序只追加** | 为什么改、踩了什么坑、架构取舍思考、方案概要、**Before → After 量化指标** |

> 若当前仓库已存在既有命名的地图或演进台账，**一律沿用现有文件名**，禁止擅自改名或新建平行重复文档。

---

## 场景 A：为全新项目一键建账（Bootstrap）

当用户说“给新项目初始化项目地图和演进日志 / 搭建项目文档体系”时：
1. 检查项目根目录是否已有 `AGENTS.md` 以及 `docs/` 下的地图/演进日志；若已有则只补齐缺失项，不覆盖用户原有内容。
2. 按需读取 [resources/AGENTS.template.md](./resources/AGENTS.template.md)、[resources/项目地图.template.md](./resources/项目地图.template.md) 和 [resources/演进与复盘日志.template.md](./resources/演进与复盘日志.template.md)。
3. 结合当前项目的真实技术栈、目录结构与核心业务闭环，生成落地后的：
   - 根目录 `AGENTS.md`（常驻规则：改代码前先读项目地图 + 耦合表，变更同步维护两份文档）
   - `docs/项目地图.md`
   - `docs/演进与复盘日志.md`

---

## 场景 B：开发过程中的同步更新（Sync）

当项目发生**新增/变更能力、数据表字段、模型工具、Prompt、接口契约、踩出关键坑点、做出架构决策或评测跑分变化**时：

### 1. 更新「项目地图」（原地覆盖，保持精简）
- 先读项目地图对应小节与 **耦合 / 爆炸半径表**；
- 原地更新变动的能力状态、工具/接口、数据口径或进行中勾选；
- 若本次改动引入了新的跨模块强依赖，必须在 **耦合表** 追加一行（写明「动这里 → 必连带检查 → 为什么易踩坑」）。

### 2. 追加「演进与复盘日志」（按日期倒序，讲人话）
- 仅在涉及**架构决策、关键踩坑复盘、高杠杆小改动或评测/性能指标变化**时追加（日常琐碎改字不记）；
- 每条记录使用清晰易读的人话结构：
  - **日期 + 标题**：`### YYYY-MM-DD · 一句话概括本次演进`
  - **背景与坑点**：真实遇到了什么痛点或隐蔽 Bug（写清根因，不堆冗长代码）；
  - **架构思考与方案**：为什么选这个方案而不是另一个（留下阶段思考）；
  - **Before → After 量化指标**：用真实数据对比（通过率、P50/P95 延迟、Token、单测数等；若尚无实测数字，标明验证状态，绝不编造数字）。
- 如有全局量化成绩单总表，同步在总表追加或更新对应版本行。

---

## 验收自检清单（Validation）
- [ ] 是否未新建平行「总览」文档或擅自重命名既有文档？
- [ ] 「项目地图」是否仍保持精简现状视角（未塞入按日期堆积的历史流水账）？
- [ ] 跨模块改动是否已在耦合表中登记？
- [ ] 「演进日志」中的量化指标是否均为实测观测值（无臆测数据）？
- [ ] 新增 Mermaid 图是否仅使用基础图型且特殊字符标签已加双引号？
