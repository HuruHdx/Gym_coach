# Gym Coach 熏黑玻璃设计规范（DESIGN_SYSTEM.md · v2.0）

> **定位**：本文件为 H5（`web/`）当前视觉与交互的**唯一设计规范**（基于 `web/src/` 已落地代码整理，取代旧版 `gym-ui/DESIGN.md` 与已归档的 `REFACTOR_PLAN.md`）。  
> **底层依赖说明**：`gym-ui/` 目录暂保留（`web/src/main.tsx` 仍引用其 `tokens.css` 的字号/圆角/间距/层级 token 与 `base.css`/`components.css` 底座），色彩与材质统一由 `web/src/index.css` 桥接覆盖。

---

## 1. 视觉总则与材质体系（Liquid / Smoked Glass · 3 暗 1 浅）

- **色彩占比（85% 冷中性基底 + 15% 主题色）**：3 套暗黑主题共用冷中性纯黑画布 `#09090B`，第 4 套浅色主题「冰曜紫（`light-violet`）」采用微冷珍珠灰白 `#F2F3F9`；全站禁止整张卡片涂高饱和色，禁止暖褐底或暖金色装饰。
- **分区克制**：
  - **氛围区（允许破框与局部背光）**：仅限「今日」页非训练态顶部 Hero 破框卡、`/recap` 战绩海报（`TrainingPoster`）与登录页（`LoginPage`，纯黑静音循环呼吸视频 `web/public/login/warrior-bg.mp4` + 衬线文案从左向右羽化渐显 + 熏黑玻璃表单轻缓上浮）。
  - **干活区（极简高对比）**：训练中打卡表、身体数据 Bento、AI 教练对话、计划/动作列表，一律去花哨光晕与背景图，靠液态玻璃边缘高光与 `tabular-nums`（`.num`）建立信息层次。
- **统一四主题液态玻璃材质（严格对照 `web/src/index.css`）**：
  - **画布双点极光底光（`.canvas-ambient-top`）**：挂载于 `AppShell` 根节点，用纯 CSS 双层 `radial-gradient` 营造右上角主色极光 + 左下角极淡辅光（暗黑 6%～15%，浅色 10%～16%），让上层半透明玻璃卡自然透出柔和渐变。
  - **常规数据卡片（`.smoked-glass`，无 `backdrop-filter`）**：由 `--glass-bg` / `--glass-border` / `--glass-shadow` 语义变量驱动——暗黑主题为「左上略亮、右下略沉」斜向半透明暗渐变 + `inset 0 1px 0 rgba(255,255,255,0.14)` 镜面顶高光；`light-violet` 为清透斜向白玻璃渐变（`rgba(255,255,255,0.82) → rgba(246,245,255,0.64)`）+ `rgba(17,16,32,0.06)` 细描边 + 顶部纯白高光边与轻柔弥散阴影；虚线卡片叠 `.smoked-glass-dashed`。
  - **悬浮与抽屉层（`.smoked-glass-float`，唯一允许真模糊）**：由 `--glass-float-*` 驱动 + `backdrop-filter: blur(12px)`；浅色主题采用 `rgba(255,255,255,0.76)` 清透白玻璃 + `rgba(255,255,255,0.90)` 亮边。
  - **核心 CTA 按钮（`.cta-primary`）**：同色系细腻渐变（`--cta-bg`）+ 顶部内高光 + 柔和主题色投影（`--cta-shadow`）。
  - **性能红线（安卓 WebView）**：真 `backdrop-blur-md` / `backdrop-filter: blur(...)` **仅允许用于悬浮底栏胶囊、Vaul 抽屉本体及抽屉遮罩（`Drawer.Overlay`）**；普通数据卡片、列表项、页面吸顶条禁止滥用 `backdrop-blur`。

---

## 2. CSS 变量、4 套液态玻璃主题（3 暗 + 1 浅）

### 2.1 主题变量对照（`web/src/index.css` + `web/src/store/skin.ts`）

| 变量 / 工具类 | `shadow`（孤行暗影 · 默认） | `emerald`（极道重铁 · 武藏） | `crimson`（狂战余烬） | `light-violet`（冰曜紫 · 浅色） | 用途 |
|---|---|---|---|---|---|
| `--bg-canvas` / `--bg-rgb` | `#09090B` / `9 9 11` | 同左 | 同左 | `#F2F3F9` / `242 243 249` | 全局画布底色 |
| `--bg-card` / `--surface-rgb` | `#131316` / `19 19 22` | 同左 | 同左 | `#FFFFFF` / `255 255 255` | 纯色卡片基底（**保持纯色**） |
| `--bg-elevated` / `--elevated-rgb` | `#1A1A1F` / `26 26 31` | 同左 | 同左 | `#ECEEF7` / `236 238 247` | 二级胶囊、次级底槽、浮层底 |
| `--border-subtle` | `rgba(255,255,255,0.08)` | 同左 | 同左 | `rgba(17,16,32,0.06)` | 卡片与组件 `1px` 微描边 |
| `--line` / `--line-rgb` | `#222227` / `34 34 39` | 同左 | 同左 | `#E2E4F0` / `226 228 240` | Tailwind `border-line` 桥接 |
| `--text-primary` / `--text-secondary` | `#F4F4F5` / `#8E8E98` | 同左 | 同左 | `#11101C` / `#5E6075` | 主文案 / 次级文案（弱提示 `--text-3`: 暗 `#71717A` / 浅 `#8E90A6`） |
| `--accent-neutral` | `#D4D4D8` | 同左 | 同左 | `#4B4D63` | `PR` / `估算` 等冷静辅助徽章 |
| `--accent-primary` / `--accent-rgb` | `#38BDF8` / `56 189 248` | `#10B981` / `16 185 129` | `#DC2626` / `220 38 38` | `#5B3DF5` / `91 61 245` | 主 CTA、激活导航、蛋白弧、主曲线、勾选完成态 |
| `--accent-ink` | `#09090B` | `#09090B` | `#FAFAFA` | `#FFFFFF` | 压在 `--accent-primary` 填充上的文字色 |
| `--canvas-top-glow`（右上主光） | `rgba(56,189,248,0.14)` | `rgba(16,185,129,0.14)` | `rgba(220,38,38,0.15)` | `rgba(108,77,246,0.16)` | 画布右上角极光主光 |
| `--canvas-bottom-glow`（左下辅光） | `rgba(67,56,202,0.09)` | `rgba(14,116,144,0.09)` | `rgba(109,24,52,0.09)` | `rgba(56,189,248,0.10)` | 画布左下角极淡冷调辅光 |
| `--cta-bg` | `#56CCF9 → #2AA8E8` | `#22C78F → #0CA674` | `#E63939 → #C41E22` | `#6D4AFF → #4F35E8` | `.cta-primary` 135° 同色系微渐变 |
| 立绘素材（`web/public/skins/`） | `shadow-blue.webp` | `emerald-musashi.webp` | `crimson-a.webp` | `light-violet.webp` | `TodayHeroCard` 透明底破框立绘 |

> 完整 Tailwind 颜色别名见 `web/src/tailwind.config.js`。**严禁使用 `color-mix()`**（旧 Android WebView 失效）；Tailwind 带透明度写法（如 `bg-bg/95`）必须走 `--*-rgb` 语义别名，**禁止**对 `var(--bg-canvas)` 这类十六进制变量写 `/92` 透明度后缀（Tailwind v3 会静默丢弃整条类）。

### 2.2 变量红线（浅/深双态通用兼容）

- **组件内禁止硬编码暗/亮裸色**：禁止在新/改组件里写死 `bg-[#131316]`、`bg-[#09090B]`、`text-white`、`border-white/10`、`bg-white/5`、`bg-black/65`、`bg-ink`（`bg-ink` + `text-accent-ink` 在暗黑 `crimson` 主题会直接白底白字不可读）。
- **统一走语义 CSS 变量**：背景走 `--bg-canvas` / `--bg-card` / `--bg-elevated` / `.smoked-glass` / `--surface-subtle` / `--surface-control`；文字走 `--text-primary` / `--text-secondary` / `--accent-primary` / `--accent-ink`；描边走 `--border-subtle` / `--line`；抽屉遮罩/抓手走 `--mask` / `--handle-bg`；Hero 左侧与底部渐隐遮罩走 `--hero-mask` / `--hero-bottom-fade`；原生状态栏由 `syncNativeStatusBar` 自动区分 `Style.Light`（`light-violet`）与 `Style.Dark`（三套暗黑）。

### 2.3 移动端工程底线（与 `.cursor/rules/gym-ui.mdc` 同源）

- 输入控件（`input` / `textarea` / `select`）字号 `>= 16px`（防 iOS Safari 聚焦缩放）；
- 计时、重量、组次、统计数字一律加 `.num`（`tabular-nums`）；
- 全屏容器使用 `100dvh`（`h-dvh`），适配 `env(safe-area-inset-top / bottom)`；Android 原生壳 `overlaysWebView: true` 时 `AppShell` 保底 `24px` 顶部安全区；
- 全局 `overscroll-behavior: none`、`-webkit-tap-highlight-color: transparent`；触控反馈走 `whileTap={{ scale: 0.97 }}` / `.pressable` 与 `hapticLight` / `hapticSuccess`。

---

## 3. 全局导航壳与 `3 + 1` 分离式悬浮底栏（`AppShell.tsx`）

- **结构**：底部悬浮容器 `fixed inset-x-0 bottom-[max(12px,env(safe-area-inset-bottom))] z-30 mx-auto flex max-w-md items-center gap-2.5 px-4`：
  - **左侧 3 格熏黑玻璃胶囊**（`.smoked-glass-float h-[54px] flex-1 grid grid-cols-3 rounded-full p-1`）：依次为 `今日`（`CalendarCheck`）、`训练`（`Dumbbell`）、`我的`（`User`），统一细线图标（`size={19}`，`strokeWidth={1.75}`）+ `10.5px` 中文标签；激活态使用 `layoutId="nav-active-pill"` 滑块 + 主题色图标/文字 + 底部 `3px` 主题色圆点。
  - **右侧独立熏黑玻璃圆角胶囊**（`.smoked-glass-float h-[54px] shrink-0 rounded-full px-4`）：`教练`（`Sparkles` + 中文水平并排，`whitespace-nowrap`），放最右侧方便右手单手大拇指操作；**严禁与左侧共用 `layoutId`**（防止跨胶囊缝隙飞跃），激活态改用 `.coach-tab-active` 主题色微描边 + `--accent-soft` 叠加。
- **底部留白与滚动隔离**：
  - `AppShell` 根节点挂 `vaul-drawer-wrapper=""`（驱动 `Drawer.Root shouldScaleBackground`）；
  - 常规滚动一级页 `<main>` 统一留白 `pb-[calc(92px+env(safe-area-inset-bottom))]`；
  - 内部自管滚动的一级页（`/coach`、`/exercises`）切 `overflow-hidden`：`CoachPage` 非复盘输入区留 `pb-[calc(84px+env(safe-area-inset-bottom))]`，`ExercisesPage` 左右双栏各自留 `pb-[calc(92px+env(safe-area-inset-bottom))]`；
  - 二级沉浸页（`/recap`、`/plans/:id`、`/exercises/:id`、`/training/exercise/*`、`/coach/review/:id`）自动隐藏底栏；Toast（`FeedbackHost`）与吸底收尾条位于 `bottom: calc(86px~96px + env(safe-area-inset-bottom))`。

---

## 4. 全站弹窗规范：熏黑玻璃 Vaul 底部抽屉

- **统一样式**：所有标准底部弹窗均采用 `vaul` 的 `<Drawer.Root shouldScaleBackground>`：
  - 遮罩：`Drawer.Overlay` 使用 `bg-black/65 backdrop-blur-md`；
  - 抽屉本体：`Drawer.Content` 套 `.smoked-glass-float` + `rounded-t-[28px]` + 顶部居中小抓手条（`Drawer.Handle`，`h-1 w-10 rounded-full`）+ 底部 `pb-[max(20px,env(safe-area-inset-bottom))]`；
  - 含文本/数字输入的抽屉（如 `WeightPickerModal`、`RepsPickerDrawer`、`SwapExerciseModal`）必须配置 `repositionInputs={false}`，防 iOS 软键盘顶飞抽屉。
- **已落地标准抽屉**：
  - `WeightPickerModal`（选重）：`subtitle` + 大号 `− / +` 步进框（点击数字切入编辑，禁止 `<button>` 套 `<input>`，确认时同步解析手输值防丢数）+ 2×4 共 8 颗稳定预设胶囊（按打开初始值锚定，点 `±` 不跳动）+ `propagateWeight` 同步顺延开关 + 全宽主题色确认钮；
  - `RepsPickerDrawer`（选次/秒/分）：支持 `reps(1..100)` / `seconds(5..600)` / `minutes(1..180)`，复用同款熏黑玻璃步进布局；
  - `ThemeSwitcherDrawer`、`NutritionDetailSheet`、`BlockPickerSheet`、补时长抽屉、计时结束操作抽屉、`SwapExerciseModal`、`SessionDetailSheet`。
- **防手势与嵌套冲突红线**：
  - 内部含可滚动列表或横向 `chipbar` 的抽屉（`SwapExerciseModal`、`SessionDetailSheet`）必须在滚动区标 `data-vaul-no-drag`；
  - 内部含 `@dnd-kit` 拖拽或滚轮（`WheelPickerSheet`）时，用 `handleOnly` + `data-vaul-no-drag`；
  - 含嵌套 `DraftCard`（内嵌拖拽 + 子抽屉）的 `TodayDraftSheet` 保持手写 Portal（仅对齐 `.smoked-glass-float rounded-t-[28px]`），避免双层 Vaul 锁死页面滚动。

---

## 5. 首页（`TodayPage.tsx`）核心规范

- **顶栏极简**：首页换肤入口已收敛至「我的 / 偏好设置」（`MePage` / `PreferencesPage` 唤起 `ThemeSwitcherDrawer`），首页各状态顶栏不放换肤按钮。
- **破框立绘 Hero（`TodayHeroCard.tsx`）**：
  - 仅用于 4 个静态氛围态：**空态（含跟练待开练/建议休息）/ 已排课未开练 / 今日已完成 / 休息日**；
  - 3 套透明底立绘（`web/public/skins/shadow-blue.webp`、`emerald-musashi.webp`、`crimson-a.webp`）启动时由 `preloadSkinImages` 幂等预加载；外层 `overflow-visible` + `.smoked-glass`，内层 `clipPath` 允许头肩自然破顶框，`AnimatePresence` 仅以 `skin` 为 key；
  - 左侧渐变遮罩（`0%→46%` 实遮、`62%` `0.78`、`78%` 透明）配文案 `max-w-[54%~56%]`，确保翡翠绿武藏刀柄绝不压字；
  - `TodayBentoGrid`（4 格：体重曲线 / 每日热量环碳白 `#F4F4F5`·蛋主题色·脂钢灰 `#71717A` / 本周训练 / 近期主项）、`SessionInsightCard`、`TomorrowPreviewCard`、已完成动作明细卡统一套 `.smoked-glass`。
- **训练进行中（`workoutLive` 专注干活态）**：
  - **隐藏破框立绘与大 Hero**，改为 `sticky top-0 z-20 bg-bg/95` 吸顶顶栏：左侧 `今日 · {部位}` + 副标短日期 + 动作进度小圆点（已完成动作点亮主题色，动作数 `>8` 时收起圆点仅显示数字）+ `doneMoves/totalMoves`；右侧安静正计时胶囊 `HeaderTimerPill`（`.smoked-glass rounded-full`，静态主题色小圆点 + 等宽用时，不闪烁、独立 `useSessionNow` 防整页每秒重渲染；点击弹出结束本场抽屉，同时清单最底保留「提前结束本场」弱按钮）；
  - **动作卡片手风琴（`ExerciseCheckCard.tsx`）**：每项为独立 `.smoked-glass rounded-[20px]` 卡片，默认自动展开当前未完成动作、打完最后一组自动切下一个；左侧 `44×44px` 圆角 `12px` 示例图（缺图或 `onError` 裂图兜底哑铃图标，后续可扩展 `BodyAnatomySvg`）；展开态保留 1 行发力要点（优先计划要点，缺项按 `openName` 懒查）+ `done/total 组` 药丸；
  - **打卡交互**：去掉重复的大完成按钮，统一使用行内**圆形勾选钮**（视觉 `28×28px`，外层点击热区 `44×44px`；热身组标「热」且已完成用冷灰实心圆，正式组已完成用主题色实心圆）；已完成行仅对文字数据做 `opacity-60` 降噪，**保持 100% 可点取消/改数，绝不 `disabled`**；点击重量/次数呼起 `WeightPickerModal` / `RepsPickerDrawer`；体感保持后端 3 档真值（`轻松 / 合适 / 力竭`），完整保留 `hideWeight` / `isTimed` / `isMinutes` 分支；
  - **拖拽调序（`ReorderList.tsx`）**：`canReorder = !isDone && groups.length > 1`（开练前与训练中均可拖，`locked = isDone || !started` 仍锁未开练打卡）；侧边使用极淡冷灰 `GripVertical`（`⋮⋮`）手柄，`touch-none` 只绑手柄；严禁将 `ReorderList` 包进常驻 `transform` 祖先（如外层 `.rise-in`）；
  - **全组打完待收尾态**：进度圆点全亮，吸底 `.smoked-glass-float` 收尾条接管结束，不足 3 分钟弹出补时长 Vaul 抽屉；
  - **组间休息倒计时预留位（未接业务逻辑）**：预留右下角 `56×56px` 纯圆 `.smoked-glass-float` 球（细 SVG 进度环 + 等宽倒计时数字，无多余文字，定位 `right-4 bottom-[calc(86px+env(safe-area-inset-bottom))]`，点击再展开 `+15s / 重置 / 跳过`）。

---

## 6. 教练页（`CoachPage.tsx` & `DraftCard.tsx`）核心规范

- **欢迎态（空对话）**：顶栏保持教练标识 + 档案简述 + 圆形 `.smoked-glass` 新对话钮；中部采用 **2×2 核心入口卡** + **单行 4 格工具卡**（统一 `.smoked-glass rounded-xl` + 主题色细线图标），空对话时隐藏底部重复快捷胶囊（`showBottomChips` 仅在进入对话或复盘态展示）。
- **对话区排版**：
  - 用户气泡：右侧 `.smoked-glass rounded-[20px] rounded-tr-[6px]`，纯语义文字色；
  - AI 回复区：**纯文字去外框**（直接贴画布排布，搭配左侧 `CoachMark` 与轻量 `ChatRichText` 排版，大幅降低阅读噪点），复盘顶条与卡片仍走 `.smoked-glass`。
- **底部输入栏**：顶部加平滑渐变羽化遮罩（`from-[var(--bg-canvas)] to-transparent`），主体为 `rounded-full` `.smoked-glass` 药丸容器 + 自适应多行 `textarea`（`16px` 防缩放）+ 右侧圆形 `32×32px` `ArrowUp`（`↑`）发送钮（有内容切主题色 `--accent-primary` + `--accent-ink`）。
- **训练草稿卡（`DraftCard.tsx`）**：外层 `.smoked-glass`，每项缩略图统一经 `DraftThumb` 做 `onError` 裂图兜底，右侧精简为圆形图标按钮（换动作 `RotateCw` + 删除 `X`），点击组次胶囊展开微调（接 `WeightStepper` → `WeightPickerModal`、`SwapExerciseModal`）；拖拽排序复用 `ReorderList`。

---

## 7. 待办对齐清单（原 `REFACTOR_PLAN.md` 实查剩余项）

以下为当前 `web/src/` 中尚未完全对齐 v2.0 规范的模块，后续按页面迭代逐步收口：

- [ ] **训练看板与图表（`TrainingPage` / `PeriodBarChart` / `BodyAnatomySvg`）**：`PeriodBarChart.tsx` 接入 `useSkinStore` 解决换肤不重绘、将 ECharts `tooltip` 改为暗黑浮层；`BodyAnatomySvg.tsx:135` 协同肌群脱离 `--macro-carbs` 暖橙改冷中性钢灰；`TrainingPage.tsx` 卡片与 `PR` 徽章切 `.smoked-glass` 与 `--accent-neutral`。
- [x] **战绩海报重塑（`RecapPage.tsx` & `TrainingPoster.tsx`）**：移除两处硬编码 `data-theme="dark"` 与旧版 `--warn` 色位，`RecapPage` 外壳跟随当前主题；海报本体采用固定招牌「奥赛聚光灯胜利战报」样式（底图 `web/public/poster/olympia-victory.jpg` + 左侧巨型标题/斜红突破印章 + 底部微网格熏黑玻璃 3 格数据卡/微金教练总结框/跨边连胜胶囊），全程不依赖 `backdrop-filter`，导出 100% 兼容 `html-to-image`。
- [ ] **我的页精修（`MePage.tsx`）**：个人名片卡去除旧 `--hero-a` 渐变，分组卡片统一 `.smoked-glass`。
- [ ] **二级页遗留收口**：
  - 修复 2 处 `bg-ink text-accent-ink` 暗黑对比度问题（`ExercisesPage.tsx:144` 主力角标、`ProfileEditPage.tsx:143` 头像方框）；
  - `PlansPage.tsx:164` 无封面默认底去除固定 `#342c46` 紫黑渐变；
  - `BodyDataPage.tsx` / `ProfileSettingsPage.tsx` 手写 `createPortal` 抽屉择机迁 `vaul`；
  - 视真机帧率收敛二级页非底栏/非抽屉的 `backdrop-blur-sm`（`ExercisesPage.tsx:491`、`ExerciseDetailPage.tsx`、`PlanDetailPage.tsx`）；
  - 为纯白极简浅色主题准备时，将 `.smoked-glass` 与组件内少量 `bg-white/[0.03]` / `bg-white/5` 收口为语义 CSS 变量。
