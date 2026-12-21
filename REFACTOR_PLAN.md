# Gym Coach 暗黑运动风前端重构执行计划（REFACTOR_PLAN.md）

> 基于只读代码扫描与 [`DESIGN_SYSTEM.md`](DESIGN_SYSTEM.md) 生成，供 Cursor 按 Phase 1 → Phase 4 分阶段安全执行。  
> **技术栈基线**：`web/`（React 18.3.1 + Vite 5.4 + Tailwind CSS 3.4 + TypeScript 5.6 + Zustand 5 + TanStack Query 5 + Capacitor 6），包管理器为 **`pnpm`**（见 `web/pnpm-lock.yaml`）。

---

## 1. 依赖缺失清单与 `public/skins/` 素材对接方式

### 1.1 依赖盘点（基于 `web/package.json`）

| 依赖包 | 当前状态 | 说明 |
|---|---|---|
| `@capacitor/core` / `app` / `keyboard` / `filesystem` / `share` / `local-notifications` | **已安装（`^6`）** | 禁止重复安装 |
| `@capacitor/haptics` | **已安装（`^6`）** | `web/src/lib/native.ts` 已有 `hapticLight` / `hapticSuccess`，但业务侧 **0 处调用** |
| `@capacitor/status-bar` | **已安装（`^6`）** | `web/src/lib/native.ts` 已有 `syncNativeStatusBar`，但需改造深色状态栏与 `overlay` 策略 |
| `lucide-react` | **已安装（`^1.66.0`）** | 用于底栏统一细线图标与全站图标 |
| `@dnd-kit/*` / `echarts` / `zustand` / `html-to-image` | **已安装** | 保持现有版本不动 |
| `framer-motion` | **缺失** | Hero 破框换肤 `AnimatePresence`、底栏 & 分段 `layoutId` 弹簧、`whileTap`、SVG `pathLength` |
| `vaul` | **缺失** | 主题切换抽屉、补时长抽屉、营养口径抽屉等统一底部抽屉（`shouldScaleBackground`） |
| `@number-flow/react` | **缺失** | 体重、热量、用时、训练场次等数字滚动微动效（配合 `tabular-nums`） |

**可直接运行的安装命令（在仓库根目录或 `web/` 下执行）：**

```bash
cd web && pnpm add framer-motion vaul @number-flow/react
```

> 若后续执行 `pnpm build:app` 同步原生端，无需新增 Capacitor 原生插件（`haptics` 与 `status-bar` 已在原生工程中），仅需按常规流程 `npx cap sync` 同步静态资源即可。

### 1.2 `public/skins/` 素材现状与对接方式

经扫描，`web/public/skins/` 目录**已就位**全部 3 张透明底立绘素材：

| 主题 ID（`data-theme`） | 中文名 / 副标题 | 主强调色 `--accent-primary` | 素材路径（相对 `web/public`） | 文件大小 |
|---|---|---|---|---|
| `shadow`（默认） | 孤行暗影 · 冰川蓝 | `#38BDF8` | `/skins/shadow-blue.webp` | ~875 KB |
| `emerald` | 极道重铁 · 翡翠绿（武藏） | `#10B981` | `/skins/emerald-musashi.webp` | ~809 KB |
| `crimson` | 狂战余烬 · 冷冽赤红 | `#DC2626` | `/skins/crimson-a.webp` | ~1,009 KB |

**对接与零闪烁预加载规范：**

1. **路径引用**：Vite 会将 `web/public/skins/*` 原样复制到 `web/dist/skins/*`，Capacitor 配置为 `androidScheme: "https"`（iOS 默认 `capacitor://localhost`），统一以根路径 `"/skins/shadow-blue.webp"` 引用即可，**不走 `resolveMediaUrl()`**（后者指向后端 API `/static`）。
2. **元数据单一真相（SSOT）**：在 `web/src/store/skin.ts` 中集中导出 `SKIN_LIST` / `SKIN_META`（包含 `id`、`label`、`subtitle`、`accentHex`、`imageSrc`、`accentInk`），供 `Hero`、主题抽屉、`MePage`、`PreferencesPage`、`native.ts` 共用，避免多处散落硬编码映射。
3. **预加载策略（总计 ~2.7 MB）**：
   - 在 `web/src/store/skin.ts` 导出幂等的 `preloadSkinImages(activeSkin: Skin)`，在 `web/src/main.tsx` 的 `Root` 挂载时调用。
   - 优先立即加载当前激活主题立绘（`new Image()` + `img.decode?.()`），其余两张在空闲时机（`requestIdleCallback` 降级 `setTimeout(..., 300)`）静默预加载并缓存 `Image` 实例引用（避免被 GC 回收导致二次解码闪烁）。
   - 同时在 `web/index.html` 中为默认皮肤或核心资源保持低阻塞加载，不阻塞首屏渲染。

---

## 2. 现有代码与 `DESIGN_SYSTEM.md` 的冲突点及高风险排查

### 2.1 双层 CSS 变量与 Tailwind `<alpha-value>` 陷阱（最高风险）

- **现状**：
  - `web/src/main.tsx` 按顺序引入 `../../gym-ui/tokens.css` → `../../gym-ui/base.css` → `../../gym-ui/components.css` → `./index.css`。
  - `web/postcss.config.js` 指定 Tailwind 配置文件在 **`web/src/tailwind.config.js`**（注意不在 `web/` 根目录！）。
  - `web/src/tailwind.config.js` 把所有颜色工具类（`bg-bg`、`bg-elevated`、`bg-surface`、`bg-tint`、`text-ink`、`text-muted`、`text-soft`、`border-line`、`bg-accent`、`text-accent-text`、`text-accent-ink`、`bg-done-bg`、`text-ok`）定义为 `rgb(var(--*-rgb) / <alpha-value>)`。
- **冲突与陷阱**：
  1. 若只在 `src/index.css` 新增 `DESIGN_SYSTEM.md` 的 `--bg-canvas` / `--bg-card` / `--accent-primary` 而**不**在 `[data-theme="shadow" | "emerald" | "crimson"]` 中同步映射旧 `gym-ui` 变量与全部 `--*-rgb` 三元组，全站 18+ 页面的 Tailwind 颜色类与透明度变体（如 `bg-elevated/80`、`border-line/60`）会全部失效或被静默丢弃。
  2. **`--line-rgb` 绝不能填 `255 255 255`**：`DESIGN_SYSTEM.md` 定义 `--border-subtle: rgba(255, 255, 255, 0.08)`，但 Tailwind 的 `border-line` 使用 `rgb(var(--line-rgb) / <alpha-value>)`（默认 alpha=1）。若把 `--line-rgb` 写成 `255 255 255`，全站 `border-line` 会变成刺眼纯白实线！正确做法：
     - `--line` / `--line-rgb` 使用深色实色等效值（如 `#222227` → `34 34 39`，`--line-strong-rgb: 54 54 62`），供旧组件平滑过渡；
     - 同时在 `tailwind.config.js` 新增 `canvas`、`card`、`subtle`（直接引用 `var(--border-subtle)`）、`accent-soft`（`var(--accent-soft)`）、`accent-neutral`（`var(--accent-neutral)`）等新语义色，供新组件精准使用。
  3. **`--bg-elevated` 语义分层**：旧 `index.css:18` 把 `--bg-elevated` 别名为 `var(--surface)`，而 `DESIGN_SYSTEM.md` 明确区分了 `--bg-card: #131316`（卡片底）和 `--bg-elevated: #1A1A1F`（浮层/胶囊/输入底）。重构时需在 `index.css` 解除旧别名覆盖，让旧 `bg-elevated`（或统一桥接 `--surface: #131316`、`--surface-2: #1A1A1F`）按层级正确呈现哑光层次。
  4. **`--accent-ink` 对比度差异**：`shadow`（`#38BDF8` 冰川蓝）和 `emerald`（`#10B981` 翡翠绿）亮度较高，按钮上的 `--accent-ink` 必须为深色 `#09090B`；而 `crimson`（`#DC2626` 赤红）偏深，`--accent-ink` 必须为浅色 `#FAFAFA`！
  5. **隐藏的白底白字炸弹（`bg-ink text-accent-ink`）**：以下 4 处旧代码假设浅色主题下 `bg-ink` 是黑底、`text-accent-ink` 是白字——在暗黑主题（尤其 `crimson`）下会变成**白底白字完全不可见**：
     - `web/src/pages/CoachPage.tsx:850`（用户消息气泡）
     - `web/src/feedback/FeedbackHost.tsx:24`（普通 `toast.info` 胶囊）
     - `web/src/components/MessageFeedback.tsx:92, 106`（点踩/反馈选中态）
     - `web/src/pages/PlansPage.tsx:111`（筛选标签选中态）
     - 另外 `web/src/pages/TodayPage.tsx:2120, 2159` 的 `SessionTimerDial` 用了 `bg-ink text-bg`，在暗黑模式下会变成刺眼纯白圆球，需改为暗黑哑光浮层 `bg-[var(--bg-elevated)] border border-[var(--border-subtle)] text-[var(--text-primary)]`。

### 2.2 主题 Key 迁移与遗留硬编码引用

- **现状**：
  - `web/src/store/skin.ts` 当前类型为 `"lavender" | "mint" | "dark"`，默认 `"lavender"`，持久化 key 为 `"gym-skin"`。
  - `web/index.html:2, 9` 硬编码 `data-theme="lavender"` 与 `<meta name="theme-color" content="#f5f4fa" />`。
  - `web/vite.config.ts:19-20` PWA manifest 硬编码 `theme_color: "#f5f4fa"` / `background_color: "#f5f4fa"`。
  - `web/src/pages/MePage.tsx:22-26`（`SKIN_LABEL`）和 `web/src/pages/PreferencesPage.tsx:13-17`（`THEMES`）强依赖 `Skin` 联合类型——若 Phase 1 只改 `skin.ts` 不改这两处，**`tsc -b` 会直接编译报错**。
  - `web/src/pages/RecapPage.tsx:117` 和 `web/src/components/TrainingPoster.tsx:187` 硬编码了 `data-theme="dark"`，且海报内部使用了 `var(--warn)`（旧版琥珀金色）——需在 CSS 中保留 `[data-theme="dark"]` 兜底映射到 `shadow`，并在 Phase 4 移除这两处的 `data-theme="dark"` 让海报跟随用户当前暗黑主题色且去除金色装饰。

### 2.3 Capacitor 原生封装冲突（`web/src/lib/native.ts` & `capacitor.config.ts`）

- **现状**：
  - `native.ts:41-45` 的 `THEME_COLORS` 还是旧 3 套主题（`lavender`/`mint`/`dark`），`syncNativeStatusBar` 第 66 行用 `skin === "dark" ? Style.Dark : Style.Light` 判断图标颜色。
  - `native.ts:70` 在 Android 上调用了 `StatusBar.setOverlaysWebView({ overlay: false })`，与 `DESIGN_SYSTEM.md` §6 的 `overlaysWebView: true`（沉浸式）相反。
  - `hapticLight()` 和 `hapticSuccess()` 已写好但全仓无任何调用。
- **风险与对策**：
  - 3 套新主题全为暗黑基底 `#09090B`，`syncNativeStatusBar` 必须统一设置 `hex = "#09090B"` 与 `Style.Dark`（浅色状态栏文字）。
  - Android 切换 `setOverlaysWebView({ overlay: true })` 时，老版本 Android WebView 可能返回 `env(safe-area-inset-top) = 0px`，需在 `AppShell.tsx` 顶部安全区做好兼容验证（`pt-[env(safe-area-inset-top)]`，必要时在 Android 原生平台下保底顶部状态栏高度），避免页面顶栏被状态栏字样覆盖。

### 2.4 `TodayPage.tsx` 高风险排查（`overflow` / `sticky` / 定时器 / 拖拽排序 / 弹窗）

1. **`overflow-hidden` 裁切破框立绘（3 处必改）**：
   - `TodayPage.tsx:567`（有课/训练中/待收尾/已完成 Hero）
   - `TodayPage.tsx:1206`（`TodayIdleWorkbench` 空态/跟练待开练 Hero）
   - `TodayPage.tsx:1444`（`TodayRestDone` 休息日 Hero）
   - 以上 3 处均带有 `overflow-hidden` 与 `bg-gradient-to-br from-[var(--tint)] via-elevated to-elevated`。
   - **正确破框结构**：外层容器必须为 `relative overflow-visible` 且顶部留出破框空间（`mt-6` ~ `mt-7`）；右侧径向背光放进内层 `<div className="pointer-events-none absolute inset-0 overflow-hidden rounded-[24px]">` 裁切在圆角内；立绘 `<img>` 绝对定位贴右下/右底并向卡片上沿自然冲出。
   - **水平裁切注意**：`AppShell.tsx:44` 的 `<main>` 是 `overflow-y-auto`（CSS 规范会自动使 X 轴裁剪/滚出）。立绘右边缘应控制在卡片右边界内（`right-0` 或 `right-[-4px]` 且不超出页面 `px-5` 的 20px 留白），避免出现横向滚动条或右臂被硬切。
2. **定时器 1 秒轮询与 Framer Motion 动效冲突**：
   - `TodayPage.tsx:70-74` 在 `running === true` 时每 1000ms 执行 `setNow(Date.now())`，触发整个 `TodayPage` 重渲染！
   - **风险**：若 Hero 破框组件未做 `React.memo` 或 `AnimatePresence` 错用随时间变化的 `key`，每秒重渲染会引发动画抖动或重复进场。
   - **对策**：抽离独立的 `TodayHeroCard`（`React.memo`），立绘 `AnimatePresence` **仅以 `skin` 为 key**；`timerAnchorRef` 所在的顶部栏（`"今日"` + `"本场用时"`）留在 `<AnimatePresence>` 外部，确保 `IntersectionObserver`（`TodayPage.tsx:76-94`，以 `el.closest("main")` 为 root）不断连。
3. **拖拽排序（`@dnd-kit` `ReorderList.tsx`）与 CSS `transform` / `vaul` 冲突**：
   - `TodayPage.tsx:896-924` 使用 `ReorderList`（`PointerSensor` distance=6 + `DragOverlay` fixed 定位）。
   - **风险 1**：若 `ReorderList` 的任一祖先节点在常态保留 CSS `transform`（如 Framer Motion 动效容器未清零 `transform`），`DragOverlay` 会发生坐标漂移！**严禁**将 `ReorderList` 放进常驻 `transform` 的动画包裹层。
   - **风险 2**：`TodayDraftSheet`（`TodayPage.tsx:1933`，用于「明日待练 → 调整动作」）内部嵌套了含 `ReorderList` 的 `DraftCard`。若迁到 `vaul`，必须在内部列表/拖拽手柄区加 `data-vaul-no-drag` 或给 `Drawer.Root` 设 `handleOnly`，否则拖拽动作顺序会误触发抽屉下拉关闭。
4. **`TodayPage` 现有 5 种状态 + 休息日分支梳理**：
   - 状态 1（空状态）：`!local || local.status === "abandoned"` → `TodayIdleWorkbench`（含 3 子态：跟练待开练 / 本周达标建议休息 / 纯空态）
   - 状态 2（已排课未开练）：`local.status === "active" && !started`
   - 状态 3（训练中）：`running && currentGroup && currentSet`（Hero 显示当前动作 + 提示 + 组进度 + 完成这组）
   - 状态 4（组次打完待收尾 + 补充时长抽屉）：`allSetsDone && !isDone`（底部 `showFinishBar` + `needMinutes` 弹窗 → **迁为 Vaul 抽屉**）
   - 状态 5（已完成）：`isDone`（Hero 结算概览 + `SessionInsightCard` + `TodayBentoGrid` + 折叠动作明细 + `DoneNextHint`）；另保留 `TodayRestDone`（`source === "rest" && status === "done"`）。
5. **硬编码浅色类名与视觉降噪清单**：
   - `TodayPage.tsx:30-36` & `ExerciseCheckCard.tsx:8-14`：`THUMB_TONES` 5 组浅色马卡龙渐变（`#cdbcf7` / `#c9dcf8` / `#c3ecd7` / `#f9d9c9` / `#f6c9e0`）→ 全部替换为冷中性哑光深色底（`bg-[var(--bg-elevated)] border border-[var(--border-subtle)]`）。
   - `TodayPage.tsx:1365`：`muscleGap` 建议优先练的肌群小圆点目前用 `bg-ok` → 改绑 `bg-[var(--accent-primary)]`，近期已练肌群保持中性灰（`bg-[#3F3F46]`）。
   - `TodayPage.tsx:1042`：`showFinishBar` 含 `backdrop-blur-sm` → 按 `DESIGN_SYSTEM.md` §6 移除非底栏/非抽屉的 `backdrop-blur`，改纯哑光 `--bg-elevated` + `1px` `--border-subtle` + `shadow-float`。
   - `TodayBentoGrid.tsx:99, 162, 206`：`估算` / `PR` 徽章目前使用 `bg-tint text-accent-text` 和 `bg-done-bg text-ok` → 统一降噪为冷中性灰白（`text-[var(--accent-neutral)] bg-[var(--bg-elevated)] border border-[var(--border-subtle)]`）。
   - `TodayBentoGrid.tsx:112-127, 264-329`（`MacroRing`）：碳水改 `#F4F4F5`、蛋白改 `var(--accent-primary)`、脂肪改 `#71717A`，图例圆点严格与圆环 1:1 一致；增加 SVG `pathLength` 动画与 `@number-flow/react`。
   - `TodayBentoGrid.tsx:218`：近期主项负荷数字从 `text-accent-text` 改为高对比纯白 `text-[var(--text-primary)]`。
   - `TodayPage.tsx:1980`（`TodaySeg`）：目前是静态 `<span>`（「训练 / 饮食」），Phase 3 改为带 Framer Motion `layoutId` 弹簧滑块的交互分段（点击「饮食」若暂无独立页可给轻量占位/跳转或保持「训练」默认态，需明确不破坏现有训练流）。

### 2.5 `AppShell` 悬浮毛玻璃底栏与 `vaul` / 滚动留白冲突

- **现状**：`AppShell.tsx:50-75` 是文档流内 `shrink-0` 底栏，文字纯 4 格无图标，带 CSS `.tab-indicator` 下划线。
- **改造冲突**：
  1. 改为**悬浮毛玻璃胶囊底栏**（`fixed` 悬浮底部 + `backdrop-blur-md` + `layoutId` 弹簧滑块 + 4 个统一细线 `lucide-react` 图标）后，`<main>` 内容会延伸至底栏后方。
  2. **所有含底栏的页面底部必须留足安全高度**（建议 `pb-[calc(92px+env(safe-area-inset-bottom))]`）：
     - `TodayPage` 的 `TodayBentoGrid` 最底行「本周训练」的 `一~日` 圆点；
     - `TodayPage` 悬浮元素：`SessionTimerDial`（`line 1029`）与 `showFinishBar`（`line 1041`）的 `bottom` 需上移至 `calc(86px + env(safe-area-inset-bottom))`（原 `72px`）；
     - `FeedbackHost.tsx:11` Toast 容器上移至 `calc(96px + env(safe-area-inset-bottom))`（原 `88px`）；
     - **`CoachPage.tsx:673`（重点！）**：`AppShell` 给 `/coach` 设了 `overflow-hidden`，`CoachPage` 内部是 `h-full flex-col` 底部贴输入栏。悬浮底栏覆盖底部后会**直接压住教练输入框**！因此在显示底栏的非复盘态（`!reviewSessionId`），`CoachPage` 底部输入区容器必须增加底部让位间距（或底栏在 `CoachPage` 键盘弹起/普通态下保持清晰层次，给 `CoachPage` 底部加 `pb-[calc(80px+env(safe-area-inset-bottom))]`）。
  3. **`vaul` `shouldScaleBackground` 要求**：`AppShell` 外层（或 `App.tsx` 根容器）必须加 `vaul-drawer-wrapper=""` 属性，且 `html, body` 背景为 `#09090B`，否则抽屉拉开时页面无法缩放或露出白边。
  4. **`WheelPickerSheet.tsx` 迁 `vaul` 风险评估**：
     - `WheelPickerSheet` 和 `DateWheelPickerSheet` 使用 `createPortal` + `scroll-snap-type: y mandatory` 滚轮列，调用点仅在 `Onboarding.tsx`、`ProfileEditPage.tsx`、`ProfileSettingsPage.tsx`（**不在 TodayPage**）。
     - 若直接包进 `vaul`，用户在滚轮上向下滑动会与 `vaul` 下拉关闭手势抢事件！因此建议：**Phase 1~3 不强迁 `WheelPickerSheet` 的核心滚轮逻辑**，仅通过 CSS 变量自动适配暗黑表面；若二期迁 `vaul`，务必对 `Drawer.Root` 传 `handleOnly` 或在滚轮容器上加 `data-vaul-no-drag`。

### 2.6 ECharts 换肤不刷新 & `BodyAnatomySvg` 色彩耦合（Phase 4 重点）

- **`web/src/components/dashboard/PeriodBarChart.tsx:71-170`**：`useEffect` 通过 `getComputedStyle` 读取 CSS 变量，但依赖数组只有 `[days, metric, period, weightUnit]`，**缺少 `skin`**！切换主题后柱状图不会变色。Phase 4 必须接入 `useSkinStore((s) => s.skin)` 触发重绘，并把 `tooltip` 从白底（`backgroundColor: ink`）改为暗黑浮层 `#1A1A1F`。
- **`web/src/components/BodyAnatomySvg.tsx:135` & `MuscleFocusDiagram.tsx:64`**：协同肌群高亮引用了 `var(--macro-carbs, #d97e14)`。Phase 1 将 `--macro-carbs` 改为 `#F4F4F5`（碳水纯白）以匹配热量圆环规范时，若不想影响解剖图协同肌群区分度，可给解剖图引入独立变量 `--muscle-secondary: #71717A`（冷钢灰），或在 `TodayBentoGrid` 中直接使用设计规范色值。

---

## 3. 分阶段执行计划（Cursor 单次安全执行粒度）

> **执行铁律**：每个 Phase 结束后必须运行对应验证命令并通过 TypeScript 编译与生产构建，再进入下一个 Phase。

---

### Phase 1：CSS 变量体系 + Tailwind 配置 + `skin.ts` 升级与预加载 + 防套壳全局 CSS

**目标**：安装缺失依赖，将全站底层主题无缝切换为 `shadow` / `emerald` / `crimson` 三套冷中性暗黑运动基底，保持所有既有 Tailwind 类名与透明度工具类 100% 兼容不报错。

**涉及文件：**
- `web/package.json`（通过 `pnpm add` 安装 `framer-motion`、`vaul`、`@number-flow/react`）
- `web/index.html`
- `web/vite.config.ts`
- `web/src/index.css`
- `web/src/tailwind.config.js`
- `web/src/store/skin.ts`
- `web/src/main.tsx`
- `web/src/pages/MePage.tsx`（仅同步 `SKIN_LABEL` 类型与文案，避免 TS 报错）
- `web/src/pages/PreferencesPage.tsx`（仅同步 `THEMES` 类型与文案，避免 TS 报错）
- `web/src/feedback/FeedbackHost.tsx`（仅修复第 24 行 `bg-ink text-accent-ink` 暗黑对比度问题）

**具体改动：**
1. 安装依赖：`cd web && pnpm add framer-motion vaul @number-flow/react`。
2. `web/index.html` & `web/vite.config.ts`：
   - `<html lang="zh-CN" data-theme="shadow">`；`<meta name="theme-color" content="#09090B" />`；
   - `vite.config.ts` PWA manifest 的 `theme_color` 与 `background_color` 改为 `#09090B`。
3. `web/src/index.css`：
   - 完整落地 `DESIGN_SYSTEM.md` §2 的 `:root, [data-theme="shadow"]`、`[data-theme="emerald"]`、`[data-theme="crimson"]`（外加 `[data-theme="dark"]` 兜底映射到 `shadow`），定义 `--bg-canvas`、`--bg-card`、`--bg-elevated`、`--border-subtle`、`--text-primary`、`--text-secondary`、`--accent-neutral`、`--accent-primary`、`--accent-soft`、`--accent-glow`。
   - **完整桥接旧 `gym-ui` 变量与全部 `--*-rgb` 三元组**：
     - `--bg: var(--bg-canvas)` / `--bg-rgb: 9 9 11`
     - `--surface: var(--bg-card)` / `--surface-rgb: 19 19 22`
     - `--surface-2: var(--bg-elevated)` / `--elevated-rgb: 26 26 31`
     - `--text-1: var(--text-primary)` / `--text-1-rgb: 244 244 245`
     - `--text-2: var(--text-secondary)` / `--text-2-rgb: 142 142 152`
     - `--text-3: #71717A` / `--text-3-rgb: 113 113 122`
     - `--line: #222227` / `--line-rgb: 34 34 39`；`--line-strong: #36363E` / `--line-strong-rgb: 54 54 62`（**严禁把 `--line-rgb` 设为 `255 255 255`**）
     - `--accent: var(--accent-primary)` / `--accent-text: var(--accent-primary)`；三套 `--accent-rgb` 分别为 `56 189 248` / `16 185 129` / `220 38 38`
     - `--accent-ink`：`shadow` 与 `emerald` 用 `#09090B`（`9 9 11`），`crimson` 用 `#FAFAFA`（`250 250 250`）
     - `--tint` / `--tint-rgb` 映射对应低饱和暗底（或 `var(--accent-soft)`）
     - `--done` / `--done-text` / `--done-bg` 保持暗底可读冷绿（`#10B981` / `#34D399` / `#0F241D`）
     - `--macro-carbs: #F4F4F5`、`--macro-protein: var(--accent-primary)`、`--macro-fat: #71717A`
     - `--mask: rgba(0, 0, 0, 0.68)`、`--shadow-card: none`、`--shadow-float: 0 12px 32px rgba(0, 0, 0, 0.55)`
   - 删除或覆盖旧 `.noise::before`（暗黑高对比纯哑光不叠加脏噪点，或保持极微弱不干扰性能）。
   - 防套壳全局 CSS 补强：`html, body` 显式设置 `background-color: var(--bg-canvas); color: var(--text-primary); overscroll-behavior: none; -webkit-tap-highlight-color: transparent;`；保留 `input/textarea/select { font-size: 16px; }`（iOS 防缩放红线）与 `.num`（`tabular-nums`）。
4. `web/src/tailwind.config.js`：
   - 保留所有既有颜色别名不删，新增新设计系统语义色：`canvas`、`card`、`surface-elevated`、`subtle`（`var(--border-subtle)`）、`accent-soft`（`var(--accent-soft)`）、`accent-neutral`（`var(--accent-neutral)`）。
5. `web/src/store/skin.ts`：
   - `Skin` 升级为 `"shadow" | "emerald" | "crimson"`，默认 `"shadow"`；
   - `LEGACY` 映射表兼容旧缓存：`lavender -> shadow`、`mint -> emerald`、`dark -> shadow`、`court -> shadow`、`cobalt -> emerald`、`ember -> crimson`；
   - 导出 `SKIN_META`（名称、副标题、色值、`imageSrc: "/skins/..."`）与幂等 `preloadSkinImages(activeSkin)`。
6. `web/src/main.tsx`：
   - `Root` 挂载与切皮肤时调用 `preloadSkinImages(skin)`；
   - 保持 `document.documentElement.setAttribute("data-theme", skin)`（可同时保留 `data-skin` 兼容）。
7. `MePage.tsx` & `PreferencesPage.tsx`：更新 `Skin` 字典为 `shadow` / `emerald` / `crimson`（完整样式改造留到 Phase 4）；`FeedbackHost.tsx:24` 改为 `bg-[var(--bg-elevated)] border border-[var(--border-subtle)] text-[var(--text-primary)]`。

**绝对不能动的业务逻辑：**
- `web/src/App.tsx` 鉴权、路由、`enterAuthed` / `leaveAuthed` 清理逻辑；
- `web/src/store/skin.ts` 的 `persist` 存储 key 仍保留 `"gym-skin"`（靠 `LEGACY` 平滑迁移老用户）；
- `gym-ui/base.css` 的 `input >= 16px`、`.num`、`.safe-t`/`.safe-b` 基线；
- `web/src/index.css` 底部 `.login-brand` 登录页作用域样式。

**验证命令与验收标准：**
```bash
cd web && pnpm build
```
- `tsc -b && vite build` 零报错；
- 浏览器打开 DevTools 检查 `<html data-theme="shadow">`、`--bg-canvas` = `#09090B`、`--accent-primary` = `#38BDF8`；
- 手动在 Console 设 `localStorage.setItem("gym-skin", '{"state":{"skin":"lavender"},"version":0}')` 刷新后自动迁移为 `"shadow"`；
- Network 面板确认 3 张 `/skins/*.webp` 已预加载（状态 200）。

---

### Phase 2：AppShell 悬浮毛玻璃底栏（`layoutId` 弹簧）+ 主题切换 Vaul 抽屉 + Capacitor StatusBar/Haptics 接入

**目标**：重塑原生 App 级底部导航与全局主题切换抽屉，补齐状态栏沉浸式与震动反馈，且不破坏多页面滚动与二级页返回机制。

**涉及文件：**
- `web/src/lib/native.ts`
- `web/src/components/AppShell.tsx`
- `web/src/components/ThemeSwitcherDrawer.tsx`（**新建**：全局复用的 Vaul 主题切换抽屉组件，可在 Today 顶部换肤按钮与 MePage/Preferences 复用）
- `web/src/App.tsx`（如需添加 `[vaul-drawer-wrapper]` 或提升全局抽屉状态，仅限外层壳）
- `web/src/feedback/FeedbackHost.tsx`（仅微调 Toast `bottom` 偏移，避免与悬浮胶囊底栏重叠）

**具体改动：**
1. `web/src/lib/native.ts`：
   - 更新 `THEME_COLORS` 为 `{ shadow: "#09090B", emerald: "#09090B", crimson: "#09090B" }`，默认 `#09090B`；
   - `syncNativeStatusBar` 统一设置 `StatusBar.setStyle({ style: Style.Dark })`（深色背景配浅色状态栏文字）；Android 端 `StatusBar.setBackgroundColor({ color: "#09090B" })` 与 `StatusBar.setOverlaysWebView({ overlay: true })`（同时在注释标明若低版本 Android WebView 未返回 `safe-area-inset-top` 的回退处理）；
   - 复用已有 `hapticLight()` 和 `hapticSuccess()`，不新建重复函数。
2. `web/src/components/AppShell.tsx`：
   - 根节点添加 `vaul-drawer-wrapper=""`（支撑 `Drawer.Root shouldScaleBackground` 背景微缩动效），保留 `mx-auto flex h-dvh max-w-md flex-col bg-[var(--bg-canvas)] pt-[env(safe-area-inset-top)]`；
   - 保留 `PRIMARY_TABS` 与 `initNativeShell` Android 物理返回双击退出逻辑；
   - 将原 `<footer>` 升级为**悬浮毛玻璃胶囊底栏**：
     - 定位：`fixed inset-x-0 bottom-[max(12px,env(safe-area-inset-bottom))] z-30 mx-auto max-w-md px-4 pointer-events-none`；
     - 胶囊本体：`pointer-events-auto grid grid-cols-4 rounded-full border border-[var(--border-subtle)] bg-[#131316]/85 p-1.5 backdrop-blur-md shadow-float`（仅此处与 Vaul 抽屉使用 `backdrop-blur-md`）；
     - 4 个 Tab 统一细线图标（`lucide-react`，`size={20}`，`strokeWidth={1.75}`）：`今日`（`Flame` 或 `CalendarCheck`）、`教练`（`Sparkles` 或 `MessageSquare`）、`训练`（`BarChart3` 或 `Dumbbell`）、`我的`（`User`）；
     - 激活项用 Framer Motion `<motion.span layoutId="nav-active-pill" transition={{ type: "spring", stiffness: 380, damping: 30 }} />` 渲染滑块底板，文字与图标绑 `text-[var(--accent-primary)]`，未激活态绑 `text-[#71717A]`；
     - 点击 Tab 时触发 `void hapticLight()` 与 `whileTap={{ scale: 0.97 }}`；
   - `<main>` 对非 `onCoach`/`onExercisesList` 页面保持 `overflow-y-auto`；为所有有底栏的滚动页保证底部安全留白（建议在 `<main>` 或页面底部统一预留 `pb-[calc(92px+env(safe-area-inset-bottom))]`，且 `CoachPage` 保留内部滚动不双重滚动条）。
3. 新建 `web/src/components/ThemeSwitcherDrawer.tsx`：
   - 使用 `vaul` 的 `Drawer.Root shouldScaleBackground` + `Drawer.Portal` + `Drawer.Overlay`（`bg-black/65 backdrop-blur-md`）+ `Drawer.Content`（`bg-[var(--bg-card)] border-t border-[var(--border-subtle)] rounded-t-[24px]` + 顶部拖拽横条）；
   - 展示 3 张主题预览卡（孤行暗影 / 极道重铁 / 狂战余烬）：左侧角色半身缩略预览（复用 `/skins/*.webp`）+ 主题名 + 主色圆点；选中态边框高亮 `var(--accent-primary)`；
   - 点击切换调用 `setSkin(id)` + `void hapticLight()`。
4. `web/src/feedback/FeedbackHost.tsx`：Toast 容器 `bottom` 调整为 `bottom-[calc(96px+env(safe-area-inset-bottom))]`，避免压住悬浮底栏。

**绝对不能动的业务逻辑：**
- `AppShell.tsx` 中 `onRecap` / `onExercise` / `onReview` / `onPlanDetail` 隐藏底栏的路由判定；
- `AppShell.tsx` 中 `onCoach || onExercisesList` 切 `overflow-hidden` 的滚动容器分离逻辑；
- `initNativeShell` Android 物理返回键逻辑与 `saveOrShareDataUrl` 分享下载逻辑。

**验证命令与验收标准：**
```bash
cd web && pnpm build
```
- 切换 4 个一级 Tab，悬浮胶囊底栏的 `layoutId` 弹簧滑块丝滑滑动，进入 `/recap`、`/plans/:id`、`/exercises/:id`、`/coach/review/:id` 时底栏自动隐藏；
- 打开 `ThemeSwitcherDrawer`，背景容器平滑微缩（`shouldScaleBackground`），下拉阻尼可关闭，切主题后底栏高亮色实时联动；
- 在手机模拟视口（390×844）检查 `CoachPage` 输入栏不被悬浮底栏遮挡。

---

### Phase 3：TodayPage（5 种状态）+ Hero 破框换肤动效 + TodayBentoGrid 降噪重绘

**目标**：完成核心首页的视觉大改造——打造唯一氛围区（Hero 破框角色卡片 + 弹簧换肤）与极简高对比干活区（Bento 卡片 + 打卡表格），并将补时长、营养口径弹窗迁移为 `vaul` 抽屉。

**涉及文件：**
- `web/src/pages/TodayPage.tsx`
- `web/src/components/today/TodayHeroCard.tsx`（**建议新建/拆分**：用 `React.memo` 隔离每秒 `now` 状态，专职渲染 Hero 破框容器、径向背光、`AnimatePresence` 立绘切换、分段 `layoutId` 滑块与 5 态内容）
- `web/src/components/today/TodayBentoGrid.tsx`
- `web/src/components/today/ExerciseCheckCard.tsx`
- `web/src/components/ReorderList.tsx`（仅微调 `DragOverlay` 暗黑阴影与边框色，不动拖拽核心逻辑）

**具体改动：**
1. **`TodayPage.tsx` 顶栏与换肤入口**：
   - 顶栏右侧（日期或「本场用时」旁）新增轻量换肤触发按钮（如细线图标/主题色小点按钮），点击弹出 Phase 2 的 `ThemeSwitcherDrawer`；
   - **`timerAnchorRef` 必须保留在顶栏（`AnimatePresence` 之外）**，确保 `IntersectionObserver` 监听顶部计时滚出视野→切换左下角 `SessionTimerDial` 的逻辑零回退；
   - `SessionTimerDial`（line 2120）与 `showFinishBar`（line 1041）：
     - `bottom` 抬高至 `calc(86px + env(safe-area-inset-bottom))` 避开悬浮底栏；
     - `SessionTimerDial` 改为暗黑哑光 `bg-[var(--bg-elevated)] border border-[var(--border-subtle)] text-[var(--text-primary)]`；
     - `showFinishBar` 去掉 `backdrop-blur-sm`，改为哑光 `bg-[var(--bg-elevated)] border border-[var(--border-subtle)] shadow-float`。
2. **Hero 破框卡片 & 换肤动效（覆盖全部 5 种状态 + 休息日）**：
   - 将原 3 处 Hero（主 4 态 + `TodayIdleWorkbench` + `TodayRestDone`）统一收口为支持破框的容器规范：
     - 外层：`relative mt-6 overflow-visible rounded-[24px] border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4`；
     - 内部背景层（裁剪在圆角内）：`<div className="pointer-events-none absolute inset-0 overflow-hidden rounded-[24px]">`，左半边纯哑光 `--bg-card` 保障白字可读，右半边铺局部 `radial-gradient(circle at 82% 55%, var(--accent-glow), transparent 68%)`（换肤时同步扩散过渡）；
     - 立绘破框层（**注意：仅在非密集输入态如空态 / 已排课 / 已完成 / 休息日展示，或训练中适当缩小/右贴避免挡住动作提示文字**）：`pointer-events-none select-none absolute bottom-0 right-0 z-10`，头肩自然冲出卡片上沿（如 `h-[118%]` ~ `h-[125%]`）；
     - Framer Motion `AnimatePresence`（`key={skin}`）：
       - 退场：`exit={{ x: -18, scale: 0.96, opacity: 0 }}`；
       - 进场：`initial={{ x: 28, y: 12, scale: 1.05, opacity: 0 }}` → `animate={{ x: 0, y: 0, scale: 1, opacity: 1 }}`（`transition={{ type: "spring", stiffness: 260, damping: 24 }}`）；
       - 静态呼吸：内层包一层极轻 `translateY` 浮沉（如 `[0, -4, 0]`，`duration: 4.5`，`repeat: Infinity`），零多余粒子；
     - 左侧文案区限制最大宽度（如 `pr-[38%]` 或 `max-w-[65%]`），确保文字永不与右侧立绘重叠；
     - Hero 内 `TodaySeg`（「训练 / 饮食」）：使用 Framer Motion `layoutId="today-seg-pill"` 滑块动效，「训练」选中态绑 `--accent-primary`；
     - 主 CTA 按钮 / 箭头圆钮绑定 `bg-[var(--accent-primary)] text-[var(--accent-ink)]` + `whileTap={{ scale: 0.97 }}`。
   - **5 种状态逐一覆盖**：
     1. **空状态**（`TodayIdleWorkbench`：跟练待开练 / 建议休息 / 无计划）：移除旧 SVG `IdleArt`，由破框立绘承担氛围视觉；下方 `muscleGap` 建议优先练肌群小圆点改绑 `var(--accent-primary)`，近期已练肌群保持中性灰 `#3F3F46`。
     2. **已排课未开练**（`!started`）：破框立绘 + 课表摘要 + 主题色「开始这场」主按钮。
     3. **训练中**（`running && currentGroup && currentSet`）：**干活区优先清晰可读**（动作名、组次、计划重量、提示词、组进度条、完成这组主按钮）；点击「完成这组」触发 `void hapticLight()`。
     4. **待收尾 + 补充时长抽屉**（`allSetsDone && !isDone` + `needMinutes`）：
        - 将 `TodayPage.tsx:951-1018` 的居中弹窗 `needMinutes` 改造为 **`vaul` `Drawer.Root shouldScaleBackground`** 底部抽屉，保留快捷/数字输入（`text-[16px]` 防 iOS 缩放）、「补充时长并完成」与「先不补，直接完成」双按钮；
        - `completeSession` 成功完成时触发 `void hapticSuccess()`。
     5. **已完成**（`isDone` + `TodayRestDone`）：破框立绘 + 完成概览（组数 / 时长 / 估算消耗，数字可用 `@number-flow/react`）+ 战绩海报入口 + `SessionInsightCard` + `TodayBentoGrid`。
3. **`TodayBentoGrid.tsx` 降噪重绘**：
   - 所有 4 张卡片统一纯哑光底 `bg-[var(--bg-card)]` + `border border-[var(--border-subtle)]`，无光晕、无背景图；
   - `估算`、`PR` 标签统一降噪为冷中性灰白（`text-[var(--accent-neutral)] bg-[var(--bg-elevated)] border border-[var(--border-subtle)]`）；近期主项负荷数字改高对比纯白 `text-[var(--text-primary)]`；
   - **体重趋势图**：`MiniAreaLine` 折线与渐变面积绑 `var(--accent-primary)`；体重数字改用 `@number-flow/react` + `tabular-nums`；
   - **每日热量参考环（`MacroRing`）**：
     - 碳水 `#F4F4F5`、蛋白 `var(--accent-primary)`、脂肪 `#71717A`，右侧图例圆点严格与弧段同色；
     - 弧段改用 Framer Motion `<motion.circle>` + `pathLength` 绘制动画；中心热量数值用 `@number-flow/react`；
   - **本周训练（`WeekRing` + `WeekDots`）**：
     - `WeekRing` 进度环用 `motion.circle` `pathLength` + `var(--accent-primary)`；
     - 最底行卡片下方确保页面留足 `pb-[calc(96px+env(safe-area-inset-bottom))]`，彻底避免 `一~日` 圆点被悬浮底栏裁切；
   - **`NutritionDetailSheet`**：从手写 `createPortal` 迁移为 **`vaul` `Drawer.Root shouldScaleBackground`**，内部三大营养素数值颜色同步对齐（碳 `#F4F4F5` / 蛋 `var(--accent-primary)` / 脂 `#71717A`）。
4. **`ExerciseCheckCard.tsx`（干活区极简高对比）**：
   - 替换 `THUMB_TONES` 马卡龙浅色渐变为统一冷中性暗黑底 `bg-[var(--bg-elevated)] border border-[var(--border-subtle)]`；
   - 展开表格保持纯哑光 `bg-[var(--bg-card)]` + `1px` `border-[var(--border-subtle)]` + 等宽数字 `.num`；
   - `toggleDone()` 成功勾选组次时触发 `void hapticLight()`；
   - 保持 `input` `text-[16px]`、体感按钮与备注提交逻辑不变。
5. **`TodayPage` 底部其他抽屉评估**：
   - `BlockPickerSheet`（line 1791）：结构简单无内部拖拽，可在 Phase 3 顺手迁入 `vaul`；
   - `TodayDraftSheet`（line 1933）：内含可拖拽 `DraftCard`，Phase 3 建议仅对齐暗黑表面样式（若迁 `vaul` 必须加 `handleOnly` + `data-vaul-no-drag`）。

**绝对不能动的业务逻辑：**
- `patchSet` 的乐观更新与「改重量顺延后续未完成正式组（`propagateWeight`）」逻辑；
- `completeCurrentSet` / `toggleDone` 的器械必填重量校验（`getExerciseWeightMode`）；
- `startTimer` / `completeSession` 的 `<3` 分钟触发补时长弹窗、提前结束二次确认、所有 `qc.invalidateQueries` 列表与跳转 `/recap` 流程；
- `handleReorder` 与 `ReorderList`（`@dnd-kit`）的持久化调序，且 **不可将 `ReorderList` 放进常驻 `transform` 祖先内**；
- `TomorrowPreviewCard` 的部位重叠警告、提前今天练、编辑明日草稿逻辑；
- `SessionInsightCard` 的异步轮询 `resummarize` 与深聊跳转逻辑。

**验证命令与验收标准：**
```bash
cd web && pnpm build
```
- 逐一验证 TodayPage 5 种状态（空态 / 已排课 / 训练中 / 组打完待收尾 + 补时长 Vaul 抽屉 / 已完成）：Hero 立绘头肩自然破框且无横向滚动条、左半边文字清晰无遮挡、切换 3 套主题零闪烁弹簧切换；
- 训练中计时每秒跳动时，Hero 卡片不重播进场动画；向上滚动后左下角 `SessionTimerDial` 正常浮出且不压底栏；
- 长按手柄拖拽调整动作顺序时，`DragOverlay` 坐标贴手无偏移；
- 滚到底部检查 `TodayBentoGrid` 的「本周训练 `一~日`」圆点完整露出在悬浮底栏之上，热量环与图例颜色完全一致（碳白/蛋主题色/脂钢灰）。

---

### Phase 4：CoachPage / TrainingPage / MePage 暗黑表面与配色对齐

**目标**：将剩余 3 个一级 Tab 页及其直属组件对齐冷中性暗黑运动规范（去投影/去浅色渐变/修深色对比度/修 ECharts 换肤同步/留足底栏间距）。

**涉及文件：**
- `web/src/pages/CoachPage.tsx` + `web/src/components/CoachMark.tsx` + `web/src/components/MessageFeedback.tsx`
- `web/src/pages/TrainingPage.tsx` + `web/src/components/dashboard/PeriodBarChart.tsx` + `web/src/components/dashboard/MuscleHeatmapCard.tsx` + `web/src/components/BodyAnatomySvg.tsx` + `web/src/components/training/SessionDetailSheet.tsx`
- `web/src/pages/MePage.tsx` + `web/src/pages/PreferencesPage.tsx`
- `web/src/pages/RecapPage.tsx` + `web/src/components/TrainingPoster.tsx`（氛围区海报去 `data-theme="dark"` 硬编码与金色 `--warn`）

**具体改动：**
1. **`CoachPage.tsx`（干活区：极简高对比，去光晕）**：
   - **修复用户气泡对比度（line 850）**：将 `bg-ink text-accent-ink` 改为 `bg-[var(--bg-elevated)] border border-[var(--border-subtle)] text-[var(--text-primary)]`（或主题色 `bg-[var(--accent-primary)] text-[var(--accent-ink)]`，推荐哑光深炭灰胶囊 + 微描边，符合 85% 黑灰白克制原则）；
   - **修复 `MessageFeedback.tsx:92, 106`**：将 `bg-ink text-[color:var(--accent-ink,#fff)]` 改为 `border-[var(--accent-primary)] bg-[var(--accent-soft)] text-[var(--accent-primary)]`；
   - **底部输入框让位悬浮底栏**：`CoachPage.tsx:1038` 输入区外层在非复盘模式（`!reviewSessionId`）加 `pb-[calc(76px+env(safe-area-inset-bottom))]`，确保底部输入栏完整停靠在悬浮胶囊底栏上方；
   - 快捷入口卡片、AI 气泡、思考卡统一去 `shadow-card`，用纯哑光 `bg-[var(--bg-card)] border border-[var(--border-subtle)]`；欢迎页标题与图标收敛克制用色。
2. **`TrainingPage.tsx` 及其图表/弹窗**：
   - 顶层容器（line 150）增加底栏留白 `pb-[calc(96px+env(safe-area-inset-bottom))]`；
   - **修复 `PeriodBarChart.tsx` 换肤不刷新**：引入 `const skin = useSkinStore((s) => s.skin)` 加入 `useEffect` 依赖数组；将 ECharts `tooltip` 改为暗黑哑光浮层（`backgroundColor: "#1A1A1F"`，`borderColor: "rgba(255,255,255,0.08)"`，`borderWidth: 1`，`textStyle: { color: "#F4F4F5" }`）；柱子渐变与刻度线读取最新 CSS 变量；
   - **解耦 `BodyAnatomySvg.tsx:135` 协同肌群颜色**：避免因 `--macro-carbs` 改为 `#F4F4F5` 影响解剖图层次，协同肌群改用冷中性钢灰 `#71717A`（或 `var(--text-secondary)`），主练肌群保持 `var(--accent-primary)`；
   - `TrainingPage.tsx` 中的 `PR` 徽章（line 365）降噪为冷中性 `--accent-neutral`；`WeekRing` 补齐 `pathLength` 动效与 `@number-flow/react` 总容量数字；
   - `SessionDetailSheet.tsx`（`createPortal`）：对齐暗黑表面 `bg-[var(--bg-card)] border-[var(--border-subtle)]`（去掉 `shadow-xl`，可按需迁 `vaul` `Drawer.Root shouldScaleBackground`）。
3. **`MePage.tsx` & `PreferencesPage.tsx`**：
   - `MePage.tsx` 顶层容器（line 88）增加底栏留白 `pb-[calc(96px+env(safe-area-inset-bottom))]`；
   - 顶部个人名片卡（line 96）去除 `bg-gradient-to-br from-[var(--hero-a)]`，改为纯哑光 `bg-[var(--bg-card)] border border-[var(--border-subtle)]`；
   - 菜单分组统一哑光卡片 + `1px` 分隔线；可在「偏好设置」旁或新增独立「外观主题」行直接呼起 `ThemeSwitcherDrawer`；
   - `PreferencesPage.tsx` 主题选择卡片增加各主题色圆点预览 + 切换时触发 `void hapticLight()`。
4. **`RecapPage.tsx` & `TrainingPoster.tsx`（氛围区对齐）**：
   - 移除两处硬编码的 `data-theme="dark"`，让战绩海报继承用户当前选中的暗黑主题（`shadow` / `emerald` / `crimson`）；
   - 将 `TrainingPoster.tsx:252, 259, 312` 中的 `var(--warn)`（旧版琥珀金）替换为 `var(--accent-primary)`（主强调）与 `var(--accent-neutral)`（辅助高亮），严格落实 `DESIGN_SYSTEM.md` §1「禁止暖褐底或金色装饰」；可在海报右上方铺一层克制的 `radial-gradient(circle, var(--accent-glow), transparent)` 呼应 Hero 氛围区。

**绝对不能动的业务逻辑：**
- `CoachPage.tsx` 的会话签名去重、后台恢复刷新、`useChatPendingStore` 切 Tab 续算思考计时、`coach_prefill` 消费、`handleAdopted` 过期旧草稿状态流转；
- `TrainingPage.tsx` 的周/月周期统计计算、柱状图点击钻取当天 `SessionDetailSheet` 逻辑；
- `MePage.tsx` 的退出登录确认与 `onLogout` 回调、`PreferencesPage.tsx` 的重量单位/组间休息/重置引导接口；
- `TrainingPoster.tsx` 的 `buildPosterModel` PR 突破算法、`ResizeObserver` 360×480 缩放与 `html-to-image` 导出兼容（海报内仍用 inline style + 标准 CSS，避免 `html-to-image` 截不到 `backdrop-filter`）。

**验证命令与验收标准：**
```bash
cd web && pnpm build
```
- 3 套主题（`shadow` / `emerald` / `crimson`）逐一切换并遍历 4 个主 Tab：
  - `CoachPage` 用户气泡、AI 气泡、草稿卡、点踩按钮在 3 套主题下全部清晰可读，输入框不被悬浮底栏遮挡；
  - `TrainingPage` 柱状图在切换主题后立即随 `--accent-primary` 变色，Tooltip 为暗黑底白字；
  - `MePage` 底部退出登录行完整不被底栏遮挡，个人名片无浅色渐变残留；
  - `RecapPage` 海报无暖金残留，随当前主题色自动变化且保存图片正常。

---

## 4. 二期延伸改造范围（不阻塞一期 4 个 Phase）

以下二级页与弹窗在 Phase 1 桥接 CSS 变量后即可自动获得暗黑基底与可读性，建议作为二期精细化打磨单开任务：

| 模块 / 文件 | 现有弹窗或样式问题 | 二期建议 |
|---|---|---|
| `web/src/pages/BodyDataPage.tsx` | 4 处手写 `createPortal` `BottomSheet`（体重/目标/体脂/围度） | 统一迁移至 `vaul` `Drawer.Root shouldScaleBackground` |
| `web/src/pages/ProfileSettingsPage.tsx` | 4 处手写 `createPortal` `Sheet`（身高/体重/目标/偏好）+ `DateWheelPickerSheet` | 普通表单 Sheet 迁 `vaul`；`WheelPickerSheet` 若迁 `vaul` 必须加 `handleOnly` + `data-vaul-no-drag` 防滚轮手势冲突 |
| `web/src/pages/PlansPage.tsx` & `PlanDetailPage.tsx` | `PlansPage.tsx:111` `bg-ink text-accent-ink` 筛选胶囊、`:164` 固定紫黑渐变 `#342c46`；`PlanDetailPage` 底部固定栏含 `backdrop-blur-sm` | 修复筛选胶囊深色对比度；卡片底色改冷中性 `#131316`；按规范收敛 `backdrop-blur` |
| `web/src/pages/ExercisesPage.tsx` & `ExerciseDetailPage.tsx` | 顶部 sticky 栏与底部固定栏使用 `backdrop-blur-sm` | 视真机安卓 WebView 帧率收敛为纯哑光半透明实色底 |
| `web/src/components/DraftCard.tsx` & `SwapExerciseModal.tsx` & `WeightPickerModal.tsx` & `RepsStepper.tsx` | 3 处 `createPortal` 弹窗 | 逐步统一至 `vaul`（`DraftCard` 内部含 `@dnd-kit` 拖拽需加 `data-vaul-no-drag`） |
| `web/src/pages/Onboarding.tsx` & `LoginPage.tsx` | 一次性引导/登录入口（`LoginPage` 有独立 `.login-brand` 作用域） | 可选按暗黑运动风对齐，不阻塞日常训练主链路 |
