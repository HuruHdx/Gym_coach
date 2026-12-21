# Gym Coach 暗黑运动风设计规范（DESIGN_SYSTEM.md）

## 1. 视觉总则（85% 黑灰白 + 15% 主题色）
- 所有主题共用冷中性暗黑表面，禁止把整张卡片涂成高饱和红/蓝/绿，禁止使用暖褐底或金色装饰。
- **氛围区（可炫酷）**：仅限「今日」顶部 Hero 破框卡片、战绩海报（`TrainingPoster`）。
- **干活区（极简高对比）**：训练中打卡表格、身体数据 Bento、AI 教练对话、计划/动作列表，一律去光晕、去背景图，保持干净哑光卡片 + `1px` 微描边 + 高对比数字（`tabular-nums`）。

## 2. CSS 变量与 3 套主题（`src/index.css`）
```css
:root,
[data-theme="shadow"] {
  /* 共用冷中性基底 */
  --bg-canvas: #09090B;
  --bg-card: #131316;
  --bg-elevated: #1A1A1F;
  --border-subtle: rgba(255, 255, 255, 0.08);
  --text-primary: #F4F4F5;
  --text-secondary: #8E8E98;
  --accent-neutral: #D4D4D8;   /* PRO / PR / 估算 等辅助标签 */

  /* 主题 1：孤行暗影（默认 · 冰川蓝） */
  --accent-primary: #38BDF8;
  --accent-soft: rgba(56, 189, 248, 0.14);
  --accent-glow: rgba(56, 189, 248, 0.24);
}

[data-theme="emerald"] {
  /* 主题 2：极道重铁（翡翠绿 · 武藏） */
  --accent-primary: #10B981;
  --accent-soft: rgba(16, 185, 129, 0.14);
  --accent-glow: rgba(16, 185, 129, 0.24);
}

[data-theme="crimson"] {
  /* 主题 3：狂战余烬（冷冽赤红 · 方案 A） */
  --accent-primary: #DC2626;
  --accent-soft: rgba(220, 38, 38, 0.14);
  --accent-glow: rgba(220, 38, 38, 0.24);
}
```

## 3. 配色落点约束
- **绑定 `--accent-primary`**：Hero 右侧局部径向背光、Hero 主按钮/箭头圆钮、Hero「训练」选中态、体重趋势曲线、热量圆环的「蛋白」弧段与图例点、建议练的优先肌群小圆点（近期已练肌群保持中性灰）、底部激活导航项。
- **保持冷中性灰白（`--accent-neutral` / `#71717A`）**：`PRO`、`PR`、`估算 ›`、水印图标、未激活态文字与图标。
- **每日热量圆环**：碳水 `#F4F4F5`（骨/纯白）、蛋白 `var(--accent-primary)`、脂肪 `#71717A`（钢灰），右侧图例圆点颜色严格与圆环一致。

## 4. Hero 破框卡片与立绘皮肤（`src/store/skin.ts`）
- 资源路径：`public/skins/shadow-blue.webp`、`public/skins/emerald-musashi.webp`、`public/skins/crimson-a.webp`，App 启动时预加载，保证切换零闪烁。
- 外层容器 `overflow: visible`；左半边永远保持哑光深炭灰（`--bg-card`）确保白字清晰；右半边铺局部 `radial-gradient`（基于 `--accent-glow`）；透明立绘用 `pointer-events-none select-none` 绝对定位贴右底，头部/肩部自然冲出卡片上边缘。
- **换肤切换动效（Framer Motion `AnimatePresence`）**：旧立绘 `x: -18, scale: 0.96, opacity: 0` 退场；新立绘 `x: 28, y: 12, scale: 1.05` 弹簧切入（`stiffness: 260, damping: 24`）；背光同步扩散；平时保持极轻微呼吸浮沉（`translateY`）即可，不堆多余粒子。

## 5. 交互动效与组件库
- **底部抽屉（`vaul`）**：主题皮肤切换、补充本场训练时长、身体数据编辑/热量口径详情等弹窗统一迁移为 `Drawer.Root shouldScaleBackground`，带下拉阻尼关闭。
- **弹簧导航与切卡（`framer-motion`）**：
  - 底部悬浮胶囊导航栏（`今日 / 教练 / 训练 / 我的`）与 Hero 内「训练 / 饮食」切换使用 `layoutId` 滑块动画。
  - 内容切换包在 `<AnimatePresence mode="wait">` 里；点击反馈统一 `whileTap={{ scale: 0.97 }}`。
- **数据微动效**：圆环/进度环用 SVG `pathLength` 绘制动画；体重、热量、用时等数字用 `@number-flow/react` + `tabular-nums`。
- **底部留白**：`TodayBentoGrid` 最底行卡片（如「本周训练」的 `一~日` 标记）必须留足 `padding-bottom`，避免被悬浮底栏裁切；底栏 4 个图标统一细线风格与尺寸。

## 6. Capacitor 套壳手感与性能约束
- **性能**：`backdrop-blur-md` 仅用于悬浮底栏胶囊与 `vaul` 抽屉层；数据卡片一律纯哑光底 + `1px` 描边，保障安卓 WebView 帧率。
- **防套壳感**：全局 CSS 加 `overscroll-behavior: none`、`-webkit-tap-highlight-color: transparent`，并适配 `env(safe-area-inset-top / bottom)`。
- **原生能力**：先检查 `src/lib/native.ts` 已有封装，再补齐 `@capacitor/status-bar`（深色背景配浅色字、`overlaysWebView`）与 `@capacitor/haptics`（切主题、切 Tab、组数打卡轻震动，完成整场成功震动）。