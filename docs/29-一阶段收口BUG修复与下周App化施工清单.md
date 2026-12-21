# 29 · 一阶段收口 BUG 修复与下周 App 化施工清单（跨机交接工单）

> 日期：2026-12-20（2026-12-21 周二收口）  
> 状态：**Day 0 / 周一 / 周二均已完成**（Capacitor v6 原生空壳 + `native.ts` 薄适配层 + GitHub Actions 双端云端出包）；下一步按 §2 周三（公网 HTTPS API + 真机首装）推进  
> 关联文档：[`项目地图.md`](./项目地图.md)（唯一现状台账） · [`23-多端App化与API独立及视频分析演进方案.md`](./23-多端App化与API独立及视频分析演进方案.md)（App 化与独立部署详细方案）

---

## 0. 跨机交接速读（公司机 Agent 读这一节即可接手）

1. **当前阶段**：H5 一阶段核心页面与功能优化已基本完成（自动体检基线：`web` `tsc -b` 0 错、`vite build` 通过；`api` `pytest` 530 passed / 5 skipped）。
2. **路线已拍板**：
   - **采用 Capacitor 原生壳路线**（复用现有 `web/`，Monorepo 内与 `api/` 保持同仓、**部署独立**，一套代码覆盖 Web H5 + Android/鸿蒙 4 APK + iOS IPA）。
   - **先后顺序已定**：`Day 0 清完 P0/P1 隐藏 BUG` → `下周先搭 API 独立化 + Capacitor 空壳上真机` → `真机实战 1~2 场后再聊定最终 UI 风格，一次性做全站 UI 改版 + 巨石页拆分（TodayPage 2162 行 / CoachPage 1114 行）+ 原生交互接入`。
   - **不装模拟器**：公司机零安装 Android Studio / 模拟器；日常开发靠 Chrome F12 手机模拟，双端打包走 **GitHub Actions 云端自动构建 `.apk` + 未签名 `.ipa`**，真机安装与联调见 §3。
3. **双机分工原则**：
   - **公司机**：只做纯代码开发、单测、构建、配置 GitHub Actions（无内网/权限/重型软件依赖）。
   - **家里机**：做公网 HTTPS API 部署、对象存储（R2/OSS）配置与存量媒体迁移、iPhone SideStore/Sideloadly 签名装包、局域网真机热刷验收。
4. **注意工作区现状**：开始修 BUG 前，工作区已有 21 个未提交文件（最近一轮训练看板/记录/动作走势/跨机动作改名迁移改动），修 BUG 时会一并把其中新引入的问题收口，验收全绿后再统一按 `.cursor/rules/git-submit.mdc` 两步走盘点提交。

---

## 1. Day 0（今晚）· 隐藏 BUG 收口清单

> 规则：修每一项前先对照 `docs/项目地图.md` §8 耦合表；所有修改须补确定性单测或类型/构建验证，完成后把 `- [ ]` 改为 `- [x]`。

### Batch 1 · P0 阻塞级（上公网 / App 化前必须清零）

- [x] **P0-1 · 后端训练 6 接口补归属权校验（修复完整 IDOR）**
  - **涉及文件**：
    - `api/app/services/session_service.py`：`reorder_exercises` (L489)、`patch_set` (L518)、`set_timer` (L644)、`set_recorded_duration` (L665)、`complete_session` (L713)、`_assert_session_owner` (L835)
    - `api/app/routers/training.py`：`resummarize` (L236-252)
    - `api/app/services/insight_service.py`：`begin_insight_rewrite` (L594)、`generate_session_insight` (L624)
    - `api/app/routers/brain.py` (L124)、`api/app/brain/analysis.py` (L97)、`api/app/brain/memory_context.py` (L1172)
  - **修法**：
    1. 上述 6 个写/重算入口全部先校验归属权（`patch_set` 先查父 `TrainingSession` 再校验）；`resummarize` 的 `svc.get_session_detail` 放入 `try/except KeyError` 且前置归属校验，避免先写库再 500。
    2. 收紧 `_assert_session_owner` 与其余归属判断：当登录态 `uid is not None` 时，**禁止访问/修改 `user_id is None` 的记录**（即改为 `if uid is not None and sess.user_id != uid: raise KeyError(...)`），仅 `uid is None`（`APP_TOKEN` 评测模式）放行。
    3. `complete_session` / `generate_session_insight` 在计算统计与读取画像时以 `sess.user_id`（有值时）为准，防跨租户污染。
  - **验收**：补单测覆盖用户 A 用用户 B 的 `session_id`/`set_id` 调 6 个接口均返回 404，且无法读写 `user_id=None` 场次。

- [x] **P0-2 · 全站调试/反馈/评测接口鉴权收口 + 生产密钥与 CORS 护栏**
  - **涉及文件**：
    - `api/app/routers/brain.py` (L249-335)、`api/app/brain/feedback.py` (L221-274, L338-352)
    - `api/app/main.py` (L41-48)、`api/app/auth.py` (L33-41, L125-133, L167)、`api/app/config.py`
  - **修法**：
    1. `GET /api/debug/traces`、`GET /api/debug/traces/{trace_id}`、`GET /api/feedback`、`POST /api/eval/qa`、`POST /api/eval/thread` 全部改为 `Depends(require_admin)`（评测脚本用 `APP_TOKEN` 仍完全兼容）。
    2. `POST /api/feedback`（普通用户可用）：`_resolve_context` 按 `trace_id` / `assistant_turn_id` 查库时校验归属（`turn.user_id == uid` / `trace.payload.get("user_id") == uid`），禁止回显或覆盖他人对话。
    3. `main.py` CORS：避免 `allow_origins=["*"]` 与 `allow_credentials=True` 同时生效（当 `origins` 为空或含 `*` 时，`allow_credentials=False` 或明确配置默认本地白名单）；新增生产环境安全提醒日志（若 `app_token == "dev-token"` 或未设 `jwt_secret` 启动打印明确 WARNING，供独立部署自查）。
  - **验收**：单测验证普通用户 JWT 访问 `/api/debug/traces`、`/api/feedback`（GET）、`/api/eval/qa` 均返回 401/403，Admin JWT / `APP_TOKEN` 正常通过。

- [x] **P0-3 · AI Brain 查询 `ExerciseStats` 补全 `user_id` 过滤**
  - **涉及文件**：
    - `api/app/brain/knowledge_reply.py` (`collect_training_stats`, L289-296)
    - `api/app/brain/tools.py` (`tool_catalog_search_exercises`, L178-187)
    - `api/app/brain/memory.py` (`assemble_memory`, L1157-1209)
  - **修法**：所有 `select(ExerciseStats)` / `TrainingSetLog` 查询按当前 `uid = current_user_id()` 过滤（`uid is not None` 时强加 `.where(ExerciseStats.user_id == uid)`；`uid is None` 时兼容评测库）。
  - **验收**：单测构造用户 A/B 同动作不同成绩，验证问答查数与搜动作工具均严格隔离。

- [x] **P0-4 · `init_db()` 空库/下架动作启动防崩 + 未提交改名迁移去重合并**
  - **涉及文件**：`api/app/db.py` (L430-565)
  - **修法**：
    1. `_migrate_classic_coach_core_labels`：当 `exercises` 表为空（如全新 PG/Docker 空库首启）直接静默跳过；当部分动作在后台被下架或改名时记录 `logging.warning` 并跳过缺失项，**不再 `raise RuntimeError` 卡死启动**（改由单独脚本或单测校验字典完整性）。
    2. `_align_cross_machine_exercise_names`（本次未提交改动）：改写 `ExerciseStats.exercise_name` 前检查同一 `user_id` 是否已存在 `new_zh` 行；若已存在则合并（保留较新的 `last_*`、更高的 `best_weight`/`best_estimate_1rm`）并删除重复旧行。
  - **验收**：单测验证空 SQLite 库调用 `init_db()` 不抛错；同用户同时存在旧名与新名 `ExerciseStats` 时迁移后不产生重复行。

- [x] **P0-5 · 今日页打卡 3 连修（防覆写丢次数、同步缓存防闪回、拖拽排序落库）**
  - **涉及文件**：
    - `web/src/components/today/ExerciseCheckCard.tsx` (L222-258, L322-387)
    - `web/src/pages/TodayPage.tsx` (L53-55, L259-355, L392-432, L865-870)
  - **修法**：
    1. `FlatSetRow.toggleDone()` 优先解析实时输入 `repsInput`（而非旧 props `repsVal`），并与 `commitReps`/`commitWeight` 做好去重，避免 `onBlur` + `onClick` 并发覆盖；自重/非负重清空重量时不再把旧 `weightVal` 写回；备注在点「收起备注」前先提交 `noteDraft`；所有 `onPatch`/`onExerciseFeedback` 失败给出 `toast.err` 提示，消除未捕获 Promise 异常。
    2. `TodayPage.patchSet` 乐观更新与成功回调同步写入 `qc.setQueryData(["training-today"], next)`；`completeSession` 成功后先 `qc.setQueryData(["training-today"], done)` 并 `invalidateQueries`（补全 `["plans-following"]`、`["training-report"]`、`["exercise-history"]`、`["exercises"]`），同时加 `completing` 防重入锁；修复 `< 3` 分钟弹窗绕过「还有 N 组未完成」二次确认的问题。
    3. `TodayPage` 的 `<ReorderList onReorder={...} />` 改为更新本地顺序并调用 `POST /api/training/sessions/${local.id}/reorder` 持久化，同步写回缓存。
  - **验收**：前端 `tsc -b && vite build` 通过 + 真机/浏览器实测：改次数直接点 ✓、切详情返回不闪回、拖拽排序刷新保留。

- [x] **P0-6 · 计划详情页隐藏底部 TabBar（解决底部按钮压死导航）**
  - **涉及文件**：`web/src/components/AppShell.tsx` (L11-32)、`web/src/pages/PlanDetailPage.tsx` (L233-245)
  - **修法**：`AppShell` 增加 `const onPlanDetail = /^\/plans\/[^/]+/.test(pathname);` 并在 `!onPlanDetail` 时才渲染底部 `<footer>`；同时顺手修 `PlanDetailPage` 的 `onAdopted` 补全 `invalidateQueries(["training-tomorrow"])` 和 `["plans-following"]`，并在采纳为明日待练时给出明确 toast。

---

### Batch 2 · 高危 P1（时区 / 统计口径 / 周期报告 / Brain 逻辑 / 高频交互）

- [x] **P1-1 · 统一业务日期为东八区（Asia/Shanghai）+ 补全 UTC ISO `"Z"` 后缀**
  - **涉及文件**：
    - 新增工具函数（如 `api/app/time_utils.py`：`today_cn()` / `utc_iso(dt)`），替换 `session_service.py`、`analytics_service.py`、`report_service.py`、`plan_service.py`、`brain/memory_context.py`、`brain/graph.py`、`nutrition_calc.py` 中的裸 `date.today()`。
    - `api/app/routers/profile.py` (L295, L300)、`api/app/brain/memory_context.py` (L629)、`api/app/services/plan_service.py` (L593)、`api/app/services/runtime_monitor_service.py` (L592) 统一输出带 `"Z"` 的 UTC ISO 字符串。
  - **验收**：单测验证凌晨 01:00 CST（UTC 前一天 17:00）`today_cn()` 返回当日，且 `WeightPoint.recorded_at` 带 `Z` 后缀、`daysSince` 算作 0 天。

- [x] **P1-2 · 训练统计口径统一、放开 50 条截断与修复未提交改动缺陷**
  - **涉及文件**：
    - `api/app/routers/training.py` (L305, L420)
    - `api/app/services/session_service.py` (L276-284, L523-526, L576-638, L713-760, L820-827)
    - `api/app/services/analytics_service.py` (L156-161, L524, L616-636, L708-721, L749-912)
    - `api/app/services/plan_service.py` (L433-447)
    - `api/app/performance.py` (L24-42, L56-108)
    - `web/src/pages/TrainingPage.tsx`、`MePage.tsx`、`RecapPage.tsx`、`CoachPage.tsx`、`TodayPage.tsx`、`ExerciseDetailPage.tsx`、`TrainingRecordsPage.tsx`、`TrainingReportPage.tsx`
    - `web/src/components/training/SessionExerciseList.tsx` (L145)、`web/src/components/TrainingPoster.tsx` (L56-80)、`web/src/lib/trainingAnalytics.ts` (L72)、`web/src/lib/todayHints.ts` (L96-123)
  - **修法**：
    1. `GET /api/training/sessions` 放宽上限至 `limit=min(limit, 200)`（且可选 `exclude_rest=true`），同时拆开前端各页的 `queryKey`（如 `["training-sessions", limit]`），消除 20 条覆盖 60/150 条的缓存碰撞；`MePage` 累计场次与训练月数排除 `source="rest"`。
    2. 全链路排除 `source == "rest"`：`build_dashboard`、`today_has_done`（允许休息日改主意重新开练不被 409 拦死）、`TrainingPage`、`RecapPage.streakDays`、`trainingAnalytics.buildWeekTraining`。
    3. `build_dashboard` 增加 `TrainingSession.session_date <= today` 排除明日待练；`get_following_progress` 多板块推进仅认 `status == "done"` 且 `source != "rest"` 且 `session_date <= day`；`complete_session` 拒绝复活 `abandoned` 或覆盖 `rest` 场次；`patch_set` 在 `completed=True` 时写 `row.completed_at = utcnow()`（取消勾选置 `None`）。
    4. 修复 `recompute_stats_for_exercise`：`trend` 改为按**不同场次**对比（而非同场倒数第二组）；`best_weight` 查全历史最大值（或 `max(stats.best_weight, ...)` 只升不降，除非重算）；`estimate_1rm` 过滤 `actual_weight > 0` 并按最近 5 个**场次**顶组计算。
    5. 统一热身组排除与 PR 判定：`SetSnap` 补 `is_warmup`，`performance.session_volume`/`judge_performance`/`analytics_service`/`TrainingPage`/`TrainingReportPage`/`TrainingPoster` 统一排除热身组；`build_key_lifts` 的 `is_pr` 改为严格超越历史最高（需 `has_baseline` 且最新顶组严格大于之前历史最高），与动作走势页口径完全一致。
    6. 修复本次未提交改动：`get_exercise_history` 选 `top_set` 按 `(weight, reps)` 择优且徒手按最大 `reps` 选；`_parse_target_reps` 跳过含 `秒/分/s/min` 的计时字符串；`exercise_overview_metrics` 与 `get_exercise_history` 对齐只统计 `done`（或显式区分）、不回退计入纯热身组、分批查询避免 SQLite 999 参数上限，且 `/exercise-history` 只算目标单个动作不全表重算；`SessionExerciseList.tsx` 对含单位的 `target_reps` 不再拼接 `次`。
    7. `buildRestHints`「同部位连练 2 天」校验 `dates[0]` 必须在近 2 天内，防止一个月前的记录永久误报。

- [x] **P1-3 · 周期报告 4 处修补**
  - **涉及文件**：`api/app/services/report_service.py` (L256-362, L409-414)
  - **修法**：
    1. `_generate_ai_summary` 在真实 LLM 异常时不再静默伪装成成功规则文案，改走 `_mark_failed` 记录 `failed_at`，允许 30 秒冷却后或 `retry=1` 重新生成；缓存命中在 `retry=True` 时跳过已封板规则兜底的短路。
    2. 历史周期（`offset < 0`）计算 `pulse` / `key_lifts` / `pr_count` 时按 `session_date <= end` 截断并以 `end` 为基准日；命中封板缓存时用当次请求的 `plabel` 与 `clean_offset` 覆写响应字段（不再滞留旧 `"上周"`）。
    3. 已存在有效封板缓存时，不再被「近 30 天少于 3 练」的冷启动锁反向锁死。
    4. 月报 `stats["target_days"]` 按月天数折算：`max(1, round(target_days * span / 7))`。

- [x] **P1-4 · AI Brain 4 处硬伤修复**
  - **涉及文件**：
    - `api/app/brain/memory_write.py` (L450-458, L498-506)
    - `api/app/brain/tools.py` (L1172-1175, L1301-1302)
    - `api/app/brain/harness.py` (L1290-1307)
    - `api/app/brain/analysis.py` (L230)、`api/app/brain/knowledge.py` (L945, L953)
  - **修法**：
    1. `memory_write._collect_proposals`：仅当命中体重语义词（如 `体重/重了/瘦到/涨到/现在是/掉到` 且排除动作负重语境如 `卧推/深蹲/硬拉/哑铃/杠铃/拉/推/举/弯举/片`）且数值在 `(30, 300)` 区间内，才触发 `weight_kg` 待确认；文本确认只匹配当前会话待确认项，不跨旧会话静默误改。
    2. `tools.py`：`draft_patch` 的 `scenes` 补入 `"multi"`，防止多意图微调把工具集裁成 `[]`。
    3. `harness.py`：`pending_text_pass` 触发前先把同轮其余 `tool_calls` 补齐简短 `role="tool"` 占位响应再 `break`，严格满足 OpenAI `tool_call_id` 协议。
    4. `analysis.py:230` 改为 `p.get("count_30d", 0)`；`knowledge.py:945, 953` 改为 `_by_norm.get(target) or []`。

- [x] **P1-5 · 前端高频交互、单位偏好与对比度收口**
  - **涉及文件**：
    - `web/src/pages/RmCalculatorPage.tsx` (L72-83)：`reps` 改字符串输入态（`repsStr`），允许删空再输入，`onBlur` 再夹回 `[1, 30]`。
    - `web/src/pages/BodyDataPage.tsx` (L54-61, L107, L602) + `web/src/lib/bodyMetricsStore.ts` (L222-269, L283)：体重校验对齐后端 `30.1~299.9`（按当前单位动态提示范围）；清除体脂率同步清理/标记最新状态防止删围度复活；`me?.id` 未就绪前禁用本地保存按钮防写 `guest` 桶；女性体脂估算文案补「臀围」且未填性别先提示。
    - `web/src/components/today/TodayBentoGrid.tsx` (L48, L74, L133)：今日体重卡跳 `/me/body`、热量缺项卡跳 `/me/settings`（不再跳会覆盖 9 器械的旧 `/me/edit`）；`ProfileEditPage.tsx:441` 遮罩改 `bg-scrim`。
    - 单位偏好（`kg`/`斤`）补齐：`TodayBentoGrid`、`TrainingReportPage`、`sessionStats.ts`、`ExerciseDetailPage` 统一读 `usePreferencesStore().weightUnit`；`PreferencesPage` 给「默认组间休息时长」加一句明确提示「将在 App 版组间倒计时上线后自动生效」。
    - 媒体与展示：`public_catalog.py:37-45` 或前端 `ThumbTile` 统一不把 `.mp4` 塞进 `<img>`（无静图时用 `<LoopClip>` 或纯色占位）；`LoopClip.tsx:15` 补全 `mov`；`ExerciseCheckCard` 区分「分钟」与「秒」；`MuscleFocusDiagram.tsx:81-103` 不再把大类 `active` 传给已按细分着色的 `BodyAnatomySvg`。
    - 导航与健壮性：`ExercisesPage.tsx:557` 改写 `sessionStorage("coach_prefill")`（或让 `CoachPage` 读取 `location.state?.preset`），`clearAuth()`/`enterAuthed()` 清 `coach_prefill` 与 `ExercisesPage` 缓存状态；`ExerciseDetailPage.tsx:92-94` 去掉二次裸 `decodeURIComponent`（加 `try/catch`）；`App.tsx:90-91` 修复 `authFail` 匹配 `/(^|:\s*)(401|403)\b/`；`WheelPickerSheet.tsx:168-206` 初始化滚动忽略程序触发的 `onScroll`；`WeightTrendChart.tsx:35-51, 182` 修复空数组首挂跳过 `echarts.init` 与 `hexAlpha` 返回合法 `rgba`；`PeriodBarChart.tsx:153` 避免 Y 轴重复 `2k`。
    - 3 处主题对比度修复：`SwapExerciseModal.tsx:206` 改 `bg-tint text-accent-text`；`ExerciseRefCards.tsx:122` 改 `bg-black/60 text-white`；`TodayPage.tsx:1646` 改 `text-[var(--warn)]`。

### 延后到下周 App 化 / UI 改版顺手处理（P2，不阻塞今晚）
- `api.ts` 接入 `VITE_API_BASE`、`resolveMediaUrl()`、清除 `App.tsx:66` / `LoginPage.tsx:31` 裸 `fetch`、排除 `FormData`、前端路由懒加载拆包、替换 `color-mix()` → **周一做**。
- `AppShell` 顶部安全区 `safe-area-inset-top`、`<a download>` 改原生保存海报、Capacitor 关闭 PWA → **周二做**。
- 后端 `db.py` 补 SQLite `busy_timeout` + PG `pool_pre_ping`、`adopt_draft` 单事务原子写、`llm.py` 复用 `httpx.AsyncClient` + `asyncio.wait_for`、Redis 限流接入（上云高并发前置）、清理残留目录 `web/web/` → **周一/周三部署前顺手补齐**。
- `TodayPage.tsx`（2,162 行）/ `CoachPage.tsx`（1,114 行）拆组件、废除冗余 `/me/edit` 页面、接通组间休息悬浮胶囊 → **下下周 Step 3 UI 改版一次性完成**。

---

## 2. 下周双机施工日程（周一 → 周五）

> 详细技术规格见 [`docs/23-多端App化与API独立及视频分析演进方案.md`](./23-多端App化与API独立及视频分析演进方案.md) §2–§5。

### 周一（公司机 · 前后端完全解耦，纯代码 0 外部依赖）
- [x] **前端 API & 媒体绝对化**：
  - `web/src/lib/api.ts` 引入 `const API_BASE = (import.meta.env.VITE_API_BASE || "").replace(/\/$/, "")`，新增 `apiUrl(path)` 与 `resolveMediaUrl(url)`；`api()` 排除 `FormData` 避免破坏上传 boundary。
  - 清理 `web/src/App.tsx:66`（`/api/auth/logout`）与 `web/src/pages/LoginPage.tsx:31`（`/api/auth/login` & `/register`）两处裸 `fetch`。
  - 全站 `<img>` / `<video>` / `LoopClip` / `backgroundImage: url("...")` 统一走 `resolveMediaUrl()`（同时补齐 `PlansPage`/`PlanDetailPage` CSS `url(...)` 引号）。
- [x] **Vite 双模式构建 + 主包瘦身**：
  - `web/vite.config.ts` 按 `--mode app` 关闭 `VitePWA`（防 WebView 缓存锁死），Web 模式补 `workbox.navigateFallbackDenylist: [/^\/api/, /^\/static/]`，配 `build.target: ["es2020", "chrome87", "safari14"]` 兼顾老旧 Android WebView；`web/package.json` 新增 `build:app` 脚本。
  - `web/src/App.tsx` 给 16 个重型/二级页（`TrainingPage`/`TrainingReportPage`/`ExerciseTrendPage`/`BodyDataPage`/`RecapPage`/`DebugPage` 等）改 `React.lazy` + `Suspense`，把 ECharts / `html-to-image` 拆出首屏主包。
  - 彻底清除全站 8 个文件 12 处 `color-mix()`（`MuscleFocusDiagram`/`BodyDataPage`/`ExerciseDetailPage`/`ExerciseTrendPage`/`PlansPage`/`TrainingLiftsPage`/`TrainingPage`/`TrainingReportPage`），并在 `gym-ui/tokens.css` 三主题与 `web/src/tailwind.config.js` 补齐 `--warn-rgb` / `--macro-carbs-rgb`。
- [x] **后端独立部署收口**：
  - 新增 `GET /api/app/version`（返回 `min_version` / `latest_version` / `release_notes` / `download_url`）。
  - `api/app/config.py` / `main.py` 默认 CORS 放行 `capacitor://localhost`（iOS）和 `https://localhost`（Android）。
  - `api/app/db.py` 补 SQLite `timeout=15` + `PRAGMA busy_timeout=15000` 和 Postgres `pool_pre_ping=True`；`api/app/brain/llm.py` 复用共享 `httpx.AsyncClient`；删除残留目录 `web/web/`（已确认不存在）。
  - 编写极简 `api/Dockerfile` 与 `.env.production.example`（列出必改安全变量）。
- **当日验收**：`cd web && npm run build` 与 `npm run build -- --mode app` 双通过、主 JS chunk 明显下降、`cd api && pytest` 全绿。

### 周二（公司机 · Capacitor 原生空壳 + GitHub Actions 双端云端打包）
- [x] **接入 Capacitor 壳与薄原生适配层**：
  - 在 `web/` 用 pnpm 安装 `@capacitor/core@^6`、`@capacitor/cli@^6`、`@capacitor/android@^6`、`@capacitor/ios@^6` 及插件 `@capacitor/status-bar` / `keyboard` / `app` / `haptics` / `local-notifications` / `share` / `filesystem`（维护 `pnpm-lock.yaml`，`android/`/`ios/` 入 `.gitignore`）。
  - 新增 `web/capacitor.config.ts`（`appId: com.gymcoach.app`、`appName: GymCoach`、`webDir: dist`、`server.androidScheme: https`、`ios.contentInset: never`、Keyboard `resize: body`）。
  - 新增 `web/src/lib/native.ts`：`isNative` / `getPlatform` / `hapticLight` / `hapticSuccess` / `syncNativeStatusBar` / `initNativeShell`（Android 返回键：二级页后退、一级 Tab 双击退出）/ `saveOrShareDataUrl`（Web `<a download>`，App Filesystem+Share）；浏览器零报错静默降级。
  - 接入点：`main.tsx` 同步状态栏；`AppShell`/`LoginPage`/`Onboarding` 顶部 `safe-area-inset-top`；`RecapPage`/`TrainingReportPage` 海报改 `saveOrShareDataUrl`；`index.html` 保持 `viewport-fit=cover`。
- [x] **配置云端双端自动出包（公司机零装 Android Studio）**：
  - 新增 `.github/workflows/build-mobile.yml`（`workflow_dispatch` + 可选 `api_base`，默认读 `vars.VITE_API_BASE`）：
    - `android`（`ubuntu-latest` + Java 17）：`pnpm install --frozen-lockfile` → `pnpm run build:app` → `cap add/sync android` → `gradlew assembleDebug` → Artifact `GymCoach-android-debug`。
    - `ios`（`macos-latest`）：同上构建 → `cap add/sync ios` → `xcodebuild` 未签名 → 打 `GymCoach-ios-unsigned.ipa` Artifact。
- **当日验收**：本地 `pnpm run build` / `build:app` 双通过；推仓后手动 Run `build-mobile` 产出双端 Artifact（真机装包见周三）。

### 周三晚（家里机 · 公网基础设施上线 + 真机首装闭环）
- [ ] **公网 HTTPS API 上线**：用云主机/容器跑起 `api/` + 正式 HTTPS 域名，配置强随机 `JWT_SECRET`、`APP_TOKEN`、`ADMIN_PASSWORD`、`CORS_ORIGINS`（含 `capacitor://localhost`、`https://localhost` 与 H5/Admin 域名）。
- [ ] **对象存储（R2 / OSS）切通**：配置 `STORAGE_BACKEND=s3` 及 `S3_*` 环境变量，把 `api/static/exercises/` 和 `api/static/plans/` 存量素材同步到 Bucket，验证动作库示范与计划封面均走 CDN 绝对 URL。
- [ ] **真机首装闭环验证**：
  - 用正式 `VITE_API_BASE=https://<你的API域名>` 跑一次 GitHub Actions 出包；
  - 安卓/鸿蒙 4 真机直接安装 `.apk`；
  - iPhone 用 Windows 跑 **SideStore / Sideloadly** 安装 `.ipa`；
  - 完整走通：登录 → 问教练出课 → 采纳 → 打卡改重/改次/勾选 → 结算海报 → 训练看板/记录/报告/动作库视频播放。

### 周四～周五（公司机 + 健身房真机体验 → 定调 Step 3 UI 风格）
- [ ] **带真机去健身房实练 1~2 场**，记录真实痛点（状态栏/刘海、键盘遮挡、单手操作热区、组间休息倒计时需求、视觉疲劳度）。
- [ ] **周五开启「UI 风格定调」讨论**（见 §4 议题清单），定稿后再进入下下周全站 UI 改版与巨石页面拆分。

---

## 3. 零模拟器真机看效果速查

1. **平时写代码（90%）**：电脑浏览器 F12 设备模拟（`390×844`）+ `cd web && npm run dev`。
2. **家里局域网真机秒刷（无需每次打包）**：
   - 后端：`uvicorn app.main:app --host 0.0.0.0 --port 8000`
   - 前端：`cd web && npx vite --host`
   - 手机连同一 Wi-Fi 打开 `http://<电脑局域网IP>:5173`（或临时把 `capacitor.config.ts` 的 `server.url` 指向该局域网地址做真机壳 Live Reload）。
3. **公司机无本地打包环境出真机包**：推分支 → GitHub Actions `build-mobile.yml` 手动点 Run → 3~5 分钟下载 `.apk` / `.ipa` Artifact。
4. **iPhone 免费自签装 `.ipa`**：Windows 装 [SideStore](https://sidestore.io/)（首装插一次数据线，后续手机端无线 7 天续签不丢数据）或 Sideloadly。

---

## 4. 下阶段（Step 3 · UI 风格重构）前置拍板清单

> 等下周真机用满 2 天后，周五/周末按以下 6 个问题定调，再统一动工改 UI（避免边改边推翻）：

1. **主视觉气质收敛**：保留当前 `gym-ui` 的淡紫/薄荷/深色 3 套主题，还是收敛成「高辨识度主视觉（如深色极简运动风 / 浅色高对比工具风）+ 1 套明暗切换」？
2. **底部 Tab 与二级页导航范式**：4 个主 Tab 保持不变，二级页统一「无底栏 + 统一吸顶返回栏 + 原生手势/返回键」规范。
3. **今日页重构重点**：拆分 `TodayPage.tsx`（2,162 行），明确「跟练英雄卡 + 打卡组行 + 组间休息悬浮胶囊（接 `@capacitor/local-notifications` + `@capacitor/haptics`）」的视觉层级。
4. **教练页重构重点**：拆分 `CoachPage.tsx`（1,114 行），结合 `@capacitor/keyboard` 重做底部输入条与草稿卡信息密度。
5. **资料页合并**：合并 `/me/edit` 与 `/me/settings` 为单一训练画像页（补上昵称修改入口），彻底消灭双页漂移。
6. **核心样板先行**：先出「今日 / 教练 / 训练」3 页样板并真机确认，再推广到其余 15+ 页面。
