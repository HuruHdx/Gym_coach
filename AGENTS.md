# AGENTS.md

跨工具通用入口（Cursor / Codex / 其他 agent）。细则以代码与台账为准，本文只指路。

## 项目

个人训练计划工具。手机 H5（装主屏幕）+ FastAPI。  
核心闭环：对话/模板出今日计划 → 采纳 → 按组打卡 → 记录回流下次生成。

后台 UI 在独立仓 `gym-coach-admin`；本仓仍含 `/api/admin`。

## 唯一台账

**先读再改：** [`docs/项目地图.md`](docs/项目地图.md)

| 要了解 | 看地图 |
|---|---|
| 有什么能力 / 暂不做 | §1–§2 |
| 意图路由、模型工具、prompt 位置 | §3–§5 |
| 字段口径、配课原则 | §6 |
| 主要 HTTP / 卡片契约 | §7 |
| **改 A 会伤 B** | **§8 耦合表** |
| 评测、目录 | §9–§10 |
| 进行中大功能 | §11 |

H5 完整 UI 与动效规范见仓库根 [`DESIGN_SYSTEM.md`](DESIGN_SYSTEM.md)（v3.0），自动规则摘要见 `.cursor/rules/gym-ui.mdc`；`gym-ui/` 仅保留底层 CSS（`tokens.css` / `base.css` / `components.css`）。

## 技术栈（极简）

- H5：`web/`（React + Vite）
- API：`api/`（FastAPI + SQLite 默认可跑）
- Agent：`api/app/brain/`
- 评测：仓库根 `eval/`（不写进地图正文）

## 改代码时

1. 动到相关模块 → 先读地图对应节 + **§8 耦合表**。  
2. 新增/变更能力、工具、表字段、prompt、HTTP/卡片契约 → **同一回合更新** `docs/项目地图.md`。  
3. 不确定产品意图 → 先问，不要猜。  
4. 不要新建平行「总览」md；长工单可留在 `docs/13-…` 等专题，但现状只维护地图一页。  
5. 涉及 AI 教练架构决策、核心踩坑复盘、高杠杆小改动或评测跑分变化 → **同一回合追加记入** [`docs/20-AI架构演进与评测台账.md`](docs/20-AI架构演进与评测台账.md)（人话易读格式：日期 / 背景与坑点 / 方案 / Before-After 量化指标）。
6. 涉及 **AI 架构分层、Harness 引擎/护栏、模型工具增删改、多端/营养等大模块落地或状态变更** → **同一回合同步演进** [`docs/design/27-GymCoach-AI整体架构与Harness蓝图.html`](docs/design/27-GymCoach-AI整体架构与Harness蓝图.html)（更新状态徽章、工具/模块卡片与版本号；该图将持续生长并作为 GitHub README 架构展示源码）。
7. **反硬编码规则（解决一类问题；细则见 `.cursor/rules/anti-hardcode.mdc`）**：
   - **语义与话术归 LLM**：路由分类、意图判断、安全确认反问、替代动作建议，**严禁**在 Python 堆砌关键词/正则白名单或写死跨部位台词；交由意图模型结构化枚举或主 LLM 结合上下文生成。
   - **业务属性以 DB 字段为唯一真相（SSOT）**：推荐梯队/部位/器械/关节压力/是否核心等，必须读 `coach_core` / `joint_stress` / `slot_roles` / `modality` 等库字段；**严禁**在 `exercises_catalog.py` 等业务代码另起静态中文动作白名单（如 `frozenset`），避免与后台配置打架。
   - **迁移/种子写 `name_zh` 必先查实库**：`db.py` 迁移与单测引用动作名，须先查 `api/data/gym.db` 确认精确存在且有效；严禁凭记忆盲写。凡确需写死的例外，必须先向用户确认。
8. **评测后先自查再汇报**：每次跑完评测后，Agent 必须先逐题排查代码漏拼、断言脚本误杀、测试夹具或日历跨期等工程问题并给出修法，不能直接把低级工程问题丢给用户肉眼筛查。
9. **系统规则与上下文数据严格分层（防上下文污染）**：恒定行为规则、安全边界与“看到某类数据状态时该怎么做”统一写在 System Prompt；User Context / 档案摘要 / 动作明细 / 入口状态只传**纯粹的客观事实与简短枚举标签（2～4 字）**，**严禁**在数据字段括号里夹带「严禁/禁止/勿提/请给予/不要…」等行为指令（既重复占 token、稀释注意力，又易诱导模型复读反例词）。仅单次异常自愈打回反馈例外。

## 提交与跨机同步（双仓）

完整细则见 [`.cursor/rules/git-submit.mdc`](.cursor/rules/git-submit.mdc)。当用户说「提交下 / 推一下 / 收工」时必须两步走：

1. **先盘点汇报，不直接提交**：同时检查 `Gym_coach` 与 `Gym_coach_Admin` 双仓的 `git status -sb`（含已 commit 未 push 的 `ahead N`），列出改动清单，并专项核对 **DB 结构变更**、**本地 DB 数据未入仓（`api/data/`）** 及 **跨机交接 `.md`**。
2. **用户确认后 commit + push 一步到位**：严禁只停在本地 commit；完成后回报双仓的分支、commit hash 及 `ahead 0` 同步状态。

## 常用命令

```bash
# API（在 api/ 下，视本机 venv）
# uvicorn / 项目既有启动方式

# H5
cd web && npm run dev
```
