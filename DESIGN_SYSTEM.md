# Gym Coach 液态玻璃 UI 与动效设计规范（DESIGN_SYSTEM.md · v3.0）

> **定位**：本文件为 H5 / Capacitor App（`web/`）视觉、组件与动效的**唯一权威规范**（对齐当前仓库最新代码，取代已清理的 `gym-ui/DESIGN.md`、`gym-ui/PROMPTS.md` 与 `gym-ui/AGENTS.md`）。  
> **规则摘要**：精简强制规则同步维护于 [`.cursor/rules/gym-ui.mdc`](.cursor/rules/gym-ui.mdc)（Agent 自动挂载）。  
> **底层 CSS 说明**：`gym-ui/` 目录仅保留底层 CSS（`tokens.css` / `base.css` / `components.css`，由 `web/src/main.tsx` 引入作为字号/圆角/间距/底座）；所有主题色彩、四皮肤变量与液态玻璃材质统一由 `web/src/index.css` 桥接覆盖。

---

## 1. 4 套皮肤与语义 Token 体系（强制兼容 3 暗 + 1 浅）

### 1.1 正式皮肤枚举（对齐 `web/src/store/skin.ts` & `web/src/index.css`）

| 皮肤 ID | 中文名 | 明暗 | 画布 `--bg-canvas` | 品牌主色 `--accent-primary` | 文字强调 `--accent-text` | 主色上文字 `--accent-ink` | Hero 立绘（`web/public/skins/`） |
|---|---|---|---|---|---|---|---|
| `shadow`（默认） | 孤行暗影 | 暗黑 | `#09090B` | `#38BDF8`（冰川蓝） | `#38BDF8` | `#09090B` | `shadow-blue.webp` |
| `emerald` | 极道重铁 | 暗黑 | `#09090B` | `#10B981`（翡翠绿） | `#10B981` | `#09090B` | `emerald-musashi.webp` |
| `crimson` | 狂战余烬 | 暗黑 | `#09090B` | `#DC2626`（冷冽赤红） | **`#F87171`**（高对比浅红） | `#FAFAFA` | `crimson-a.webp` |
| `light-violet` | 冰曜紫 | 浅色 | `#F2F3F9` | `#5B3DF5`（皇家电紫） | `#5B3DF5` | `#FFFFFF` | `light-violet.webp` |

### 1.2 核心语义变量对照（`web/src/index.css`）

| 语义用途 | 暗黑三主题（`shadow`/`emerald`/`crimson`） | 浅色主题（`light-violet`） | Tailwind / CSS 用法 |
|---|---|---|---|
| 全局画布 | `#09090B`（`--bg-rgb: 9 9 11`） | `#F2F3F9`（`--bg-rgb: 242 243 249`） | `bg-bg` / `bg-[var(--bg-canvas)]` |
| 主文案 / 次要文案 | `#F4F4F5` / **`#A1A1AA`** | `#11101C` / `#5E6075` | `text-ink` / `text-muted` / `var(--text-primary)` / `var(--text-secondary)` |
| 弱提示文案 | **`#8A8A96`** | `#8E90A6` | `var(--text-3)` |
| 分割线 / 强描边 | **`#2A2A32`** / `#36363E` | `#E2E4F0` / `#C9CDE0` | `border-line` / `var(--border-subtle)` |
| 浅色点缀底槽 | `shadow #182B36` / `emerald #132A25` / `crimson #2F1618` | `#EFEAFE` | `bg-tint` / `var(--accent-soft)` |
| 抽屉/弹窗遮罩 | `rgba(0, 0, 0, 0.65)` | `rgba(17, 16, 32, 0.35)` | **`bg-[var(--mask)]`** |
| 顶部/底部环境光 | `--canvas-top-glow`（`0.24~0.26`）+ `--canvas-bottom-glow`（`0.13~0.14`） | `--canvas-top-glow`（`0.16`）+ `--canvas-bottom-glow`（`0.10`） | 挂于 `AppShell` 的 `.canvas-ambient-top` |

### 1.3 色彩与变量铁律

1. **严禁写死十六进制暗/亮裸色**：非电影海报画布、非照片封面叠层内，禁止硬编码 `bg-[#131316]`、`bg-[#09090B]`、`text-white`、`bg-zinc-*`、`border-white/10`、`bg-ink`（`bg-ink` + `text-accent-ink` 在 `crimson` 下会白底白字不可读）。
2. **强调色文字必须用 `text-accent-text`**：严禁直接拿 `--accent` 当小号文字色（`crimson` 暗红底对比度不足，必须走 `#F87171`）。
3. **遮罩层统一用 `bg-[var(--mask)]`**：严禁使用 `bg-ink/NN` 当遮罩，防止暗色模式下变白雾。
4. **禁止 `color-mix()`**：低版本 Android WebView 整条规则失效；带透明度背景/边框一律使用 `--*-rgb` 三元组（如 `rgb(var(--accent-rgb) / 0.20)` 或 `bg-bg/75`），**禁止**给十六进制 `var(--bg-canvas)` 拼接 `/90` 后缀。
5. **高对比度基线**：深色模式维持 `--text-secondary: #A1A1AA`、`--text-3: #8A8A96`、`--line: #2A2A32`，避免灰底灰字发虚。
6. **原生状态栏**：`web/src/main.tsx` 自动通过 `syncNativeStatusBar(skin)` 在 `light-violet` 切 `Style.Light`、暗黑三套切 `Style.Dark`。

---

## 2. 液态玻璃 4 级材质与 Android WebView 60fps 性能红线

全站严格分为 4 级材质，**按层级选用，严禁越级加模糊**：

| 层级 | CSS 类 / 样式 | 视觉特征 | 允许 `backdrop-filter`？ | 适用场景 |
|---|---|---|---|---|
| **L1 普通容器** | `.smoked-glass rounded-2xl` | 半透明斜向液态渐变 + 顶部 `1px` 镜面高光 + 轻投影；虚线态叠 `.smoked-glass-dashed` | **严禁** | 分组卡片、表单卡、列表卡、图表外框、手风琴板块；**不再新增旧版实心 `bg-elevated` 卡片** |
| **L2 核心主卡** | `.hero-glass rounded-2xl` | 主题色流光玻璃渐变 + 主题色细描边 + 顶部亮高光 | **严禁** | 今日 Hero 卡、训练总览主卡、周/月报头部主卡、计划详情无封面 Hero、引导提交仪式卡 |
| **L3 悬浮顶层** | `.smoked-glass-float` | 高不透明度磨砂浮层 + `backdrop-filter: blur(12px)` | **唯一允许** | 底部 `3+1` 悬浮导航胶囊、`vaul` 抽屉本体（`Drawer.Content`）、`BackButton variant="glass"`、吸底操作浮条 |
| **L4 按钮层级** | 主：`.cta-primary pressable rounded-full`<br>次：`.smoked-glass pressable rounded-full` | 主按钮用同色系 135° 渐变 `--cta-bg` + 投影 `--cta-shadow`；次按钮用常规液态玻璃 | 无 | 全站主/次操作按钮统一圆角胶囊 |

> **60fps 性能红线（Android WebView）**：普通可滚动卡片、列表项、页面吸顶条**严禁**滥用 `backdrop-blur-*`；实景模糊严格收口在底部胶囊、浮层抽屉本体与抽屉遮罩（`Drawer.Overlay`）。

---

## 3. 排版、数字、表单与移动端交互防坑规范

1. **数字等宽对齐**：所有重量、次数、组数、容量、计时、日期、百分比必须加 `.num` 或 `.font-num`（`font-variant-numeric: tabular-nums`），避免数字刷新或跳秒时左右抖动。
2. **iOS 输入框防自动放大**：所有 `<input>`、`<textarea>`、`<select>` 字号强制 `>= 16px`（统一写 `text-[16px]` 或 `text-base`），防止 iPhone Safari / WebView 聚焦时强行缩放整页。
3. **触控反馈与 `:hover` 隔离**：
   - 可点击元素统一加 `.pressable`（或 Framer Motion `whileTap={{ scale: 0.97 }}`）+ 轻触觉 `hapticLight()`；
   - **严禁**写无媒体查询保护的全局 `:hover` 样式（必须包裹在 `@media (hover: hover) and (pointer: fine)` 内），防止移动端点击后悬停态粘连。
4. **视口高度与安全区**：
   - 全屏根容器使用 `h-dvh`（`100dvh`），严禁 `100vh` / `h-screen`；
   - 任何脱离 `AppShell` 的全屏 `createPortal(..., document.body)` 覆盖层（如 `PlansPage` 计划详情弹出层）必须**自行补齐顶部安全区**：Android 原生壳 `pt-[max(24px,env(safe-area-inset-top))]`，其余 `pt-[env(safe-area-inset-top)]`，底部留 `env(safe-area-inset-bottom)`。
5. **空状态与占位文案**：避免负面或系统化文案（如「暂无示范」「待补全」），优先保留干净比例占位框（如 `aspect-[4/3]`）或温和引导文案。

---

## 4. 核心公共组件与已验证页面范式

### 4.1 公共壳与基础件
- **全局 `3+1` 悬浮底栏（`AppShell.tsx`）**：
  - 左侧 3 格 `.smoked-glass-float` 胶囊：`今日` / `训练` / `我的`（`layoutId="nav-active-pill"` 滑块 + 底部 3px 主题点）；
  - 右侧独立 `.smoked-glass-float` 胶囊：`教练`（独立激活态 `.coach-tab-active`，**严禁**与左侧共用 `layoutId`）；
  - 常规一级页 `<main>` 底部留白 `pb-[calc(92px+env(safe-area-inset-bottom))]`；二级沉浸页（`/recap`、`/plans/:id`、`/exercises/:id`、`/training/exercise/*`、`/coach/review/:id`）自动隐藏底栏。
- **统一返回键（`web/src/components/BackButton.tsx`）**：
  - 全站二级页统一使用无框紧凑顶栏 + `<BackButton variant="glass" />`（`h-9 w-9 rounded-full` 液态玻璃圆形左箭头）；
  - 顶部并排胶囊切换场景（如 `PlansPage`）使用 `<BackButton variant="ghost" />`（保留 `36×36px` 触控热区）。
  - 禁止再新增旧版 `ArrowLeft + 返回` 或方形 `rounded-md` 返回按钮。
- **弹窗与抽屉（`vaul` Drawer）**：
  - 高频交互面板统一采用 `<Drawer.Root shouldScaleBackground>`：遮罩 `bg-[var(--mask)] backdrop-blur-md`，本体 `.smoked-glass-float rounded-t-[28px]` + `<Drawer.Handle />` + 底部安全区留白；
  - 含输入控件的抽屉必须传 `repositionInputs={false}`；内部滚动列表与横向 `chipbar` 必须标 `data-vaul-no-drag`；
  - 原生滚轮日期/数值选择沿用 `WheelPickerSheet`（`handleOnly` + `data-vaul-no-drag`）；
  - 含嵌套拖拽 + 二级抽屉的 `TodayDraftSheet` 保持手写 Portal 对齐 `.smoked-glass-float rounded-t-[28px]`，避免双层 Vaul 锁死滚动。

### 4.2 高频页面结构范式（后续页面直接复用）
- **首页（`TodayPage.tsx`）**：
  - 4 个静态氛围态用破框立绘 `.smoked-glass` Hero（`TodayHeroCard`）+ 4 格 Bento（`TodayBentoGrid`）；
  - 训练进行中（`workoutLive`）自动隐藏立绘进入专注干活态：`sticky` 顶栏 + 独立计时胶囊 `HeaderTimerPill` + 手风琴动作卡 `ExerciseCheckCard` + 行内圆形勾选（已完成仅 `opacity-60` 降噪、始终可点改）+ `ReorderList` 拖拽调序（不可套入常驻 `transform` 祖先）。
- **教练页（`CoachPage.tsx` & `DraftCard.tsx`）**：
  - 欢迎态 2×2 核心入口卡 + 单行 4 格工具卡；AI 回复纯文字去外框贴画布；底部羽化遮罩 + 药丸输入栏 + `32×32px` 圆形发送钮；草稿卡动作走 `DraftTuneDrawer` / `SwapExerciseModal`。
- **沉浸详情页（`PlanDetailView.tsx`、`ExerciseDetailPage.tsx`）**：
  - 顶部无框全宽媒体/流光舞台 + 左上角悬浮 `<BackButton variant="glass" />`；
  - 核心操作按钮前置在 Hero 信息区下方（不再强占底部固定通栏）；
  - 长区块（训练板块、动作要领等）采用手风琴默认收起/按需展开；计划库列表点击卡片支持底部上推预取浮层（`/plans/:id` 仍保持深链独立可用）。
- **日历记录页（`TrainingRecordsPage.tsx`）**：
  - 训记风月历（日期 + 部位短标合入发光圆圈）+ 下方紧凑当日摘要卡（默认最多 2 条，超出折叠），点击打开 `vaul` `SessionDetailSheet`。
- **数据可视化页（`TrainingPage.tsx`、`BodyDataPage.tsx`、`ExerciseTrendPage.tsx`）**：
  - 保留项目自定义 SVG 与图表组件（`BodySilhouette`、`BodyAnatomySvg`、`MuscleFocusDiagram`、`WeightTrendChart`、`PeriodBarChart`），统一外框为 `.smoked-glass` / `.hero-glass`，顶部或卡片内用 `layoutId` 滑动胶囊切换周期/维度。

---

## 5. Framer Motion 60fps 克制动效规范

1. **分段切换胶囊（Tab / 周月 / 指标 / 正背面）**：
   - 统一使用 `framer-motion` 的 `<motion.span layoutId="..." className="smoked-glass absolute inset-0 ..." />`，标准弹簧参数：
     ```ts
     { type: "spring", stiffness: 420, damping: 32 }
     ```
2. **局部内容 / 周期数据切换**：
   - 使用 `<AnimatePresence mode="wait">` 轻量淡入位移（`y: 6 -> 0, opacity: 0 -> 1`，`duration: 0.18 ~ 0.22`）。
3. **卡片列表级联入场**：
   - 轻浮现 `y: 8~10 -> 0, opacity: 0 -> 1`，子项间隔 `staggerChildren <= 0.045`，整组入场总时长控制在 `<= 0.35s`，避免拖沓。
4. **多步引导 / 流程页（参考 `Onboarding.tsx`）**：
   - 按前进/后退方向做左右轻滑切换 + 选项微错峰浮现 + 提交态居中 `.hero-glass` 仪式感进度卡。
5. **性能底线**：
   - 优先仅动画 `transform` 和 `opacity`，避免动画 `width` / `box-shadow` / `filter` 触发高频重排重绘；手风琴折展需严格控制子内容层级轻量。

---

## 6. 电影感分享海报规范（`TrainingPoster` & `ReportPoster`）

- **统一架构**：
  - 中性暗黑纯底图（存于 `web/public/poster/`，不烤死特定主题彩色霓虹；单日用 `olympia-victory.jpg`，周/月报用 `weekly-report-bg.webp`，严禁把未引用的原图 `.jpg` 冗余留在 `public/`）；
  - 固定 `360×480`（3:4）逻辑画布 + `ResizeObserver` 等比缩放实时 HTML 数据层；
  - 导出统一走 `html-to-image`（`toPng`, `pixelRatio: 2`，导出前确保 `img.decode()` 就绪）+ `saveOrShareDataUrl`（兼容 Web 下载与 Capacitor 原生分享）；
  - 画布内全程**不使用 `backdrop-filter`**（防导出黑块/失效），关键数据区使用纵向 flex 流式布局防止多标签/PR 叠加重叠。
- **主题适配策略**：
  - 海报本体固定暗黑电影底色 `#09090B`，保证社交晒图高级感与跨皮肤辨识度；
  - 仅局部顶光晕、激活节奏胶囊、肌群分段色带、`NEW PR` 徽标与 AI 星芒图标动态跟随主题色（`light-violet` 浅色皮肤下自动回落紫罗兰高对比色 `#8B5CF6` / `#A78BFA`）。
- **交互原则**：
  - 周期战报海报不平铺堆叠在正文底部，统一由「生成战报海报」按钮唤起 `vaul` 抽屉按需预览与保存/分享，正文区保持轻量清晰的数据诊断与动作下钻。

---

## 7. 后续新模块落位指引（面向未来迭代）

### 7.1 动作视频分析（FormCheck · `/training/form-check`）
- **媒体舞台**：沿用 `ExerciseDetailPage` 顶部无框全宽媒体舞台播放用户上传/压缩后的训练视频，左上角悬浮 `<BackButton variant="glass" />`。
- **分析呈现**：视频下方为时间轴关键帧打点条（`.smoked-glass rounded-2xl`，等宽时间戳 `.num`）+ AI 姿势纠错总评诊断卡（`.hero-glass rounded-2xl`）。
- **细项交互**：点击单个纠错项或关节指标唤起 `vaul` 抽屉（`.smoked-glass-float`）查看分点建议、标准动作对照与一键提问教练。

### 7.2 二期营养模块（Nutrition）
- **顶部总览**：`.hero-glass rounded-2xl` 展示当日/周期热量与蛋白/碳水/脂肪三大宏量营养素环/条形进度（数字全加 `.num`）。
- **维度切换**：采用标准 `layoutId` 滑动玻璃胶囊（`stiffness: 420, damping: 32`）切换日期/周月或早中晚加餐。
- **记录与录入**：餐次记录列表采用 `.smoked-glass rounded-2xl`；底部「记一餐」主 CTA（`.cta-primary rounded-full`）唤起 `vaul` 底部抽屉（`repositionInputs={false}`、输入框 `text-[16px]`）完成快速搜食物/拍图估算，风格延续现有 `NutritionDetailSheet.tsx`。

---

## 8. 每次改动后的验收清单

- [ ] **四皮肤全检**：在 `shadow` / `emerald` / `crimson` / `light-violet` 四套皮肤下核对文字对比度、卡片描边、遮罩 `bg-[var(--mask)]` 与强调字 `text-accent-text` 均清晰无穿帮。
- [ ] **材质与性能红线**：无新增旧版实心 `bg-elevated` 卡片，普通滚动卡片无 `backdrop-filter`，无 `color-mix()`，无无保护全局 `:hover`。
- [ ] **移动端防坑**：所有 `<input>` / `<textarea>` 字号 `>= 16px`，数字均带 `.num` / `.font-num`，全屏容器用 `h-dvh`，脱离 `AppShell` 的 Portal 浮层具备顶部/底部安全区留白。
- [ ] **静态与构建验证**：在 `web/` 下运行 `npm run build`（即 `tsc -b && vite build`），确认 TypeScript 与生产构建零报错，且 `web/public/` 无未引用冗余素材。
