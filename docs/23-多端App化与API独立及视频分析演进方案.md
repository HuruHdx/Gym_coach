# 23 · 多端 App 化、API 独立部署与视频分析演进方案

> 日期：2026-12-07（2026-12-21 周一+周二代码收口）
> 状态：Step 2 代码侧全部完成（§2 解耦 + §3 Capacitor v6 壳与 GHA 双端出包已就绪；待 **A + C 闭环**后推进公网 HTTPS API + S3 对象存储部署与真机首装）
> 关联台账：[`项目地图.md`](./项目地图.md) · [`32-阿里云低成本上线与CICD傻瓜式实战手册.md`](./32-阿里云低成本上线与CICD傻瓜式实战手册.md)

---

## 1. 核心结论与 4 步推进节奏

**结论**：不推倒重写原生 UI，基于现有 `web/`（React + Vite）接入 **Capacitor 原生壳** + **API 独立服务化**，一套前端代码同时覆盖 **Web H5 + Android/鸿蒙 4 APK + iOS IPA**；把底座搭好后，再做全站 UI 改版和 1 分钟离线视频分析（FormCheck），避免先改 UI 再套壳的二次返工。

1. **Step 1（当下进行中）**：收口 AI 评测体系与 Badcase 黄金回归闭环，确保评测集易扩展、核心大脑有安全网。
2. **Step 2（底座切换，约 1~2 天）**：API 独立服务化 + 接入 Capacitor 多端空壳（跑通 `VITE_API_BASE`、对象存储/绝对媒体路径、CORS、Android APK、GitHub Actions 云端出 iOS `.ipa` + Windows 数据线安装）。
3. **Step 3（颜值与体验升级）**：在真 App 底座上大改全站 UI 设计与排版，顺手融入 App 原生体验（沉浸式状态栏、打卡震动反馈、锁屏组间倒计时通知）。详见下方 **§1.1** 体验共识备忘。
4. **Step 4（核心差异化）**：启动 **1 分钟离线视频分析 FormCheck**（原生端硬件压缩视频 → 对象存储 → 后端 Pose + VLM 混合分析 → 烧录标注回放）。

### 1.1 Step 3 体验共识（先记后做，本回合不实现）

1. **组间休息倒计时（保留、默认可开关）**  
   做成极轻、无打扰的悬浮胶囊（不弹窗挡打卡）。H5：用时间戳防切后台漂移 + 前台提示音。Capacitor 原生：接 `@capacitor/local-notifications`（锁屏/切后台准时提醒；Android 与 iOS 免费自签均可用）+ `@capacitor/haptics` 轻震。

2. **课中临时加练动作（观察项，暂不开发）**  
   现阶段保持「采纳前改好、采纳后专注打卡」的克制心智。经 1～2 周真机实测若高频遇到补练诉求（如练完顺手加腹肌），再在列表底部补极轻的 `+ 补练一个动作` 口子，不做重型课中编辑器。

---

## 2. API 独立服务化与前后端解耦

> 原则：**部署彻底分离，代码仓保持 Monorepo**（`api/` 与 `web/` 留在同一仓内便于联调、同步地图与 AI 协作，但运行时与发布产物完全独立）。

现有前端已是纯 React SPA + `Authorization: Bearer <jwt>`（见 `web/src/lib/api.ts`），改造成本极低，开工时按以下 5 项收口：

- [x] **接口地址配置化**：`web/src/lib/api.ts` 引入 `VITE_API_BASE`（Web 开发可留空走代理；App 打包注入独立公网 HTTPS API 域名），清理两处裸 `fetch`（`web/src/App.tsx` 登出、`web/src/pages/LoginPage.tsx` 登录/注册）并排除 `FormData` 的 `application/json` 强设（为后续视频上传铺路）。
- [x] **媒体 URL 绝对化（代码侧已完成；S3 切通待周三部署）**：前端封装 `resolveMediaUrl(url)` 统一覆盖全站 `<img>`/`<video>`/`LoopClip`/背景图（补齐 `PlansPage`/`PlanDetailPage` CSS `url("...")` 引号）；周三公网部署时再切通 `STORAGE_BACKEND=s3`（R2 / OSS）输出 CDN 绝对链接。
- [x] **后端 CORS、安全与数据库连接加固**：默认 CORS 白名单放行 `capacitor://localhost`（iOS）、`https://localhost`（Android）及本地开发源（禁止 `*` 配 `allow_credentials=True`）；`db.py` 补 SQLite `timeout=15` + `busy_timeout=15000` 与 PG `pool_pre_ping=True`；`llm.py` 按事件循环复用共享 `httpx.AsyncClient`；已备 `api/Dockerfile` 与 `.env.production.example`（上线前必配强随机 `JWT_SECRET` / `APP_TOKEN` / `ADMIN_PASSWORD`）。
- [x] **版本检查接口**：已新增免鉴权 `GET /api/app/version`（返回 `min_version`/`latest_version`/`release_notes`/`download_url`，读 `Settings.app_*`），供原生壳提示或强制更新。
- [x] **前端分包与兼容清理**：`App.tsx` 对 16 个重型/二级页改 `React.lazy` + `Suspense` 拆瘦首屏主包；已清零全站 8 个文件 12 处 `color-mix()`，回归 `tokens.css` 三元组变量。

---

## 3. Capacitor 多端方案与各端分发

### 3.1 一套代码四端覆盖

| 目标设备 / 人群 | 产物与分发方式 | 说明与注意点 |
|---|---|---|
| **Android / 鸿蒙 4.x 及以下** | 本机打 `.apk` 直接发给体验者 | 免费免审核，完整原生插件能力 |
| **自用 & 身边 iOS 朋友** | GitHub Actions `macos-latest` 云端出未签名 `.ipa` → Windows 电脑用 **Sideloadly / SideStore** 插数据线免费安装 | 0 成本；SideStore 首装后可在手机无线续签。**免费自签限制**：7 天有效期（续签不丢数据）、最多 3 个自签 App、不可用远程推送/HealthKit/灵动岛；本地通知、震动、硬件压视频、后台上传均可用 |
| **异地 iOS 内测 / 正式上线（后续可选）** | Apple 个人开发者账号（99 美元/年）+ **TestFlight** | 同一 Capacitor 工程零代码改动，切证书即可自动推 TestFlight（90 天有效、全权限解锁、无需正式上架） |
| **纯血鸿蒙（HarmonyOS NEXT 5.0+）& 轻量尝鲜** | 保留原 **Web H5（PWA）** 链接 | 纯血鸿蒙 5.0+ 不再支持直接装 `.apk`，H5 作为兜底入口无缝可用 |

### 3.2 日常开发、云端打包与真机调试（无需装模拟器）

- **无需安装 Android / iOS 模拟器**：日常 90% 开发在电脑浏览器开 Chrome F12 手机模拟（`390×844`）+ `cd web && npm run dev` 热更新完成；公司机无需安装 Android Studio / SDK。
- **双端云端自动出包（`.github/workflows/build-mobile.yml`）**：
  - `ubuntu-latest`（Java 17 + Gradle）自动构建 Android `.apk` Artifact；
  - `macos-latest` 自动构建未签名 iOS `.ipa` Artifact；
  - 支持 `workflow_dispatch` 手动传入 `VITE_API_BASE` 触发，公司机只推代码，回家或手机直接下载安装。
- **家里局域网真机秒刷**：后端 `--host 0.0.0.0` + 前端 `npx vite --host`，手机连同 Wi-Fi 打开 `http://<PC_IP>:5173`（或 Capacitor Live Reload 指向该地址）秒级热刷；仅深调安卓原生插件日志时才插 USB 用 `chrome://inspect`。
- **构建模式分流**：`vite.config.ts` 区分 `web`（启用 `VitePWA` 且配置 `workbox.navigateFallbackDenylist: [/^\/api/, /^\/static/]`）与 `app`（`--mode app` 关闭 `VitePWA` 防止 WebView 缓存冲突，注入 `VITE_API_BASE`）。
- **平台适配层**：新增薄封装 `web/src/lib/native.ts`（震动、本地通知、状态栏、返回键、原生分享/存相册替代 `<a download>`、视频压缩等），App 内走 Capacitor 插件，Web 端自动静默降级。

### 3.3 壳子上线前 5 项基础兼容清单

- [x] **安全区与状态栏**：`AppShell.tsx`、`LoginPage.tsx`、`Onboarding.tsx` 已补齐 `pt-[env(safe-area-inset-top)]`（底部已配 `safe-area-inset-bottom`）+ `capacitor.config.ts` 设 `ios.contentInset: "never"` + `native.ts` `syncNativeStatusBar()` 跟随主题联动 `@capacitor/status-bar` 与 `<meta name="theme-color">`。
- [x] **iOS 键盘弹起**：已接入 `@capacitor/keyboard` 并在 `capacitor.config.ts` 配置 `KeyboardResize.Body` + `resizeOnFullScreen: true`（聊天页实机微调留待真机验收）。
- [x] **Android 物理返回键**：`native.ts` `initNativeShell()` 已监听 `@capacitor/app` `backButton`，`AppShell` 一级主 Tab 双击提示「再按一次退出」、二级页 `navigate(-1)`。
- [x] **海报/长图保存原生化**：`RecapPage` 与 `TrainingReportPage` 已统一改走 `saveOrShareDataUrl()`，App 端通过 `@capacitor/filesystem` 写 Cache + `@capacitor/share` 呼起系统保存/分享，Web 端保留 `<a download>`。
- [x] **老旧安卓 WebView 兼容**：`vite.config.ts` 已设 `build.target: ["es2020", "chrome87", "safari14"]`，全站 8 文件 12 处 `color-mix()` 已清零。

### 3.4 已知能力边界（客观预期）

- **足够支撑**：0 → 1 万用户阶段（打卡、数据看板、AI 对话、离线视频分析、锁屏本地倒计时、震动手感）。
- **相对纯原生短板**：冷启动慢约 0.3~0.6s；极复杂手势/120Hz 超长瀑布流弱于纯原生；灵动岛/Widget/Watch 需在 `ios/` 原生工程里单独补 Swift 代码（Capacitor 底层即标准 Xcode 工程，无需重写全站）。未来若规模化需重写纯原生，独立 API 与 AI 底座可 100% 复用。

---

## 4. 1 分钟离线视频分析（FormCheck）技术定调

> 明确**不做实时 AR 摄像头纠错、不做实时语音播报**；聚焦「拍完一组（最长约 1 分钟）→ 组间歇上传分析 → 看回放与点评」的真实健身房动线。

### 4.1 核心链路（App + 后端混合架构）

1. **端侧预处理（App 原生核心价值）**：1 分钟 iPhone 原片约 150~400MB，通过 Capacitor 原生视频压缩插件调用手机硬件编解码（`AVAssetExportSession` / `MediaCodec`），3~5 秒本地压缩为 **720p 24fps、约 10~15MB MP4** 后上传对象存储（大幅降带宽与上传失败率）。
2. **后端硬指标提取与标注烧录（复用工坊 FFmpeg + 异步任务底座）**：
   - FFmpeg 规范转码与抽帧；
   - 轻量姿态/目标模型（MediaPipe / YOLO-Pose）只算客观硬指标：次数、每一下向心/离心耗时（节奏与力竭速度衰减）、杠铃/关键点轨迹；
   - **兼容解法**：不在前端 Canvas 做实时帧同步叠加，由后端直接将骨架与轨迹线**烧录成标注 MP4**（+ 截取最高点/最低点/最大变形 3 张关键帧），全端播放器 100% 兼容。
3. **多模态大模型（VLM）私教点评**：
   - 将关键帧 + 客观运动学指标 + 用户该组重量/伤病史/历史基线喂给 VLM 输出自然语言建议，复用 `brain/harness.py` 规范（防纯大模型数错次数产生幻觉，也省去为海量动作手写几百条几何规则）。

### 4.2 首批收敛范围

- 延续 `docs/19` §6 口径，先收敛 4 个侧拍结构清晰的核心动作：**深蹲、硬拉、卧推、高位下拉**，建立「标准片 + 问题片」样片评测基线后再外扩。

---

## 5. Step 2 开工前置确认项

准备启动 Step 2（周三晚家里机部署阶段）前，确认以下 3 项环境条件；周一、周二的纯代码解耦与 Capacitor/CI 搭建**不受这 3 项阻塞**：

1. **公网 HTTPS API 域名**：iOS App（ATS 策略）强制要求正式请求走 HTTPS。
2. **对象存储（R2 / OSS）**：配置 `STORAGE_BACKEND=s3` 与对应 Bucket/CDN 域名，统一承接动作示范图、视频与后续 FormCheck 素材。
3. **打包环境（零本机重型依赖）**：启用 GitHub Actions（`ubuntu-latest` 自动出 Android `.apk`、`macos-latest` 自动出未签名 iOS `.ipa`）；本机无需安装 Android Studio 或模拟器，iPhone 装包在 Windows 准备 SideStore 或 Sideloadly 即可。
