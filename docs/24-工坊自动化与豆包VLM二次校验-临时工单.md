# 24 · 内容工坊自动化与豆包 VLM 二次视觉校验（临时工单）

> 日期：2026-12-09  
> 状态：**临时工单**（回家环境验证并落地完成后**直接删除本文件**；变更同步更新 [`项目地图.md`](./项目地图.md) 与 [`20-AI架构演进与评测台账.md`](./20-AI架构演进与评测台账.md)）  
> 核心目标：把内容工坊从「手工找片/手动拉轴/硬盘爆仓」升级为 **「Whisper + DeepSeek 粗定位 → 豆包 VLM 抽帧网格二次视觉校验 → 一键批量入库并清理源视频」** 的半自动高质量流水线。

---

## 一、背景与设计原则

1. **两阶段流水线（Coarse-to-Fine，既提准又省钱）**：
   - **一阶段（听耳朵 · 保留现有 Whisper + DeepSeek）**：听懂教学视频，拆出计划分化、动作名单、组数次数、发力要点/注意事项，并粗定位每个动作的大致区间（约 20~30 秒窗口）与「错误示范」语音提示。
   - **二阶段（看眼睛 · 新增豆包 VLM 抽帧拼图裁判）**：只截粗定位窗口内的低分辨率抽帧网格拼图（1 张带秒数水印的 Contact Sheet + 该段字幕），喂给豆包视觉模型做二次校验（单动作约 ¥0.01）：
     - 踢掉口播大脸、黑屏转场、博主演示的「错误动作」；
     - 精准输出标准示范起止秒数（`start_sec` ~ `end_sec`，4~5 秒完整周期）；
     - 挑出动作发力最舒展的封面秒数（`cover_sec`，解决截第 1 帧不好看问题）；
     - 输出红/黄/绿置信度（绿灯默认勾选，黄/红灯提醒人工看一眼或不入库）。
2. **媒体心智做减法**：
   - 精品动态示范只存 **1 条 480p 静音循环小 MP4（3~5 秒，约 150~300 KB）** + **自动按 `cover_sec` 截取的高清封面图**；不存大体积 GIF。
3. **源视频用完即焚**：
   - 原始长视频（几十~几百 MB）仅作为切片原料，切片/发布确认后支持一键清理（或自动清理），只保留切出的 200 KB 动作小片段与封面，彻底杜绝硬盘膨胀。

---

## 二、具体实施项（分 4 步，可逐项交给 Cursor）

### Step 1：修复 B 站链接直下 3 处坑（`api/app/services/studio_service.py`）
1. **有 Cookie 时优先带 Cookie 下载**：
   - 当前 `_download_url()`（约 L1432–1458）固定先裸下，遇到 B 站限速/风控卡满 30 秒触发 `stalled=True` 时直接 `break`，根本没走到带 Cookie 的重试。
   - 改为：若已配置对应站点 Cookie，**首轮直接带 Cookie 下载**，失败（非超时或需回退）再试裸下；且第一轮失败（含限速 stall）若还有下一轮方案允许继续尝试。
2. **B 站画质与编码封顶（降体积 5 倍、秒下且防超时）**：
   - `_run_ytdlp_once()`（约 L1335–1344）针对 B 站链接（`bilibili` / `b23.tv`）改用 720P H.264 优先格式：`bv*[height<=720][vcodec^=avc]+ba[ext=m4a]/bv*[height<=720]+ba/b[height<=720]/b`，避免硬拉 4K / HEVC 导致下载慢、合并慢与浏览器兼容差。
3. **Windows Chrome Cookie 友好提示**：
   - `_friendly_download_error()` 针对 Windows 下 `--cookies-from-browser chrome` 常见的 App-Bound Encryption 失败报错，明确提示改用浏览器插件导出 `cookies.txt` 粘贴到工坊 Cookie 框（或后续可选接入 `BBDown` 作为 B 站专用下载器）。
4. **家里环境自检**：确认本机 `yt-dlp -U` 升级至最新，且 `ffmpeg` / `ffprobe` 在 PATH 或工坊配置的 `resolve_ffmpeg()` 路径可用。

---

### Step 2：接入豆包 VLM 抽帧网格二次校验（`api/app/config.py` + `api/app/services/studio_vlm.py` + `studio_service.py`）
1. **独立 VLM 配置项（`api/app/config.py` & `.env.example`）**：
   - 新增可选环境变量（未配置时自动静默跳过 VLM 校验，不影响现有纯字幕流程）：
     - `VLM_API_KEY`（火山引擎方舟 API Key）
     - `VLM_BASE_URL`（如 `https://ark.cn-beijing.volces.com/api/v3`）
     - `VLM_MODEL`（豆包视觉推理接入点/模型名，如 `doubao-seed-2.1-turbo` / `doubao-1-5-vision-pro-32k` 等）
     - `VLM_ENABLED: bool = False`（显式开关，默认关闭避免无 key 报错）
2. **抽帧网格拼图生成（`studio_vlm.py`）**：
   - 输入：源视频路径 + DeepSeek 粗定位区间 `[win_start, win_end]`（若窗口过窄自动向前后各扩 5 秒，上限约 30 秒，步长 1~1.5 秒控制总帧数在 12~20 帧内）。
   - 用 `ffmpeg` 生成 1 张横向 4 列低分拼图（单格宽 ~320px，JPEG q=6，总图 < 150 KB），**每格左上角用 `drawtext` 打上精确秒数水印（如 `84s`）**。
3. **豆包视觉裁判调用与结构化输出**：
   - 将拼图（base64 data URL）+ 该窗口的动作名称 + 对应字幕文本发给豆包 OpenAI-compatible `/chat/completions` 接口，要求严格输出 JSON：
     ```json
     {
       "verdict": "green | yellow | red",
       "reason": "不超过20字，例如标准示范清晰 / 仅口播无示范 / 画面为错误示范",
       "start_sec": 86.0,
       "end_sec": 91.0,
       "cover_sec": 88.5
     }
     ```
   - 裁判规则：避开口播大脸、纯字幕转场、博主提示为「错误示范」的秒段；挑动作发力最舒展的一秒作 `cover_sec`；时长尽量收在 3~6 秒。
4. **回填工坊草稿 & 封面截取升级**：
   - `_build_draft()` 或新增接口 `POST /api/admin/studio/tasks/{task_id}/vlm-verify` 自动为任务内各动作跑一遍 VLM 二次校验，把 `vlm_verdict`、`vlm_reason`、`snippet.start/end`、`cover_sec` 写入草稿行；
   - `_render_plan_demo_clip()` 截封面时优先用 `cover_sec`（无 `cover_sec` 时默认取切片 **45% 中间位置**，不再傻傻截第 1 帧！）。

---

### Step 3：源视频“用完即焚”清理机制（`api/app/services/studio_service.py` + `admin_studio.py` + `gym-coach-admin`）
- 新增接口 `POST /api/admin/studio/tasks/{task_id}/purge-source`：
  - 仅删除 `api/static/studio/{task_id}/source.*` 原始大视频文件并清空 `task.stored_path`（**绝不删除**已切出的动作小片段、封面图和已发布计划/动作库媒体），返回释放的 MB 数。
- 在 `confirm_plan()`（及后台工坊“发布/批量确认入库”弹窗）提供一个默认勾选选项 **`发布后自动清理原始大视频（保留已切小片段与封面）`**，彻底杜绝硬盘占用。

---

### Step 4：手机同 Wi-Fi 应急直传口（兜底手段，极简实现）
- 若遇到抖音/小红书等实在无法链接直下的视频，在后台或独立轻路由提供极简移动适配上传页（调现有 `POST /api/admin/studio/ingest-batch` + `upload-fallback`，带管理员登录态）：
  - 手机浏览器同 Wi-Fi 打开 → 相册多选视频提交 → 直接进工坊排队，省去“传电脑再上传”的倒腾。

---

## 三、验收与收尾清单（回家完成后）

- [x] Step 1~4 核心代码 + 单测（13/13）+ `gym-admin` 构建全绿；本机 `ffmpeg 9.0.2` + `yt-dlp 2026.12.6` + 豆包 `doubao-seed-2-1-lite-260915`（`thinking: disabled` ~1.3s/条）配置到位。
- [x] 手机同 Wi-Fi 打开 `/studio/mobile-upload` 直传 23 分钟 `.mov` 验通；豆包 VLM 实测热身 7/7 绿灯精准定位起止秒与 `cover_sec`。
- [ ] 实测 1 条 B 站分部位/减脂合集视频：粘贴链接直下成功（720P H.264，无 30s 假死）+ 勾选「发布后清理源视频」验证磁盘释放。
- [x] 同步更新 [`docs/项目地图.md`](./项目地图.md)（内容工坊能力与配置项）和 [`docs/20-AI架构演进与评测台账.md`](./20-AI架构演进与评测台账.md)（已记录首轮实测与成本）。
- [ ] **全部验收完毕后删除本临时工单文件**（`docs/24-工坊自动化与豆包VLM二次校验-临时工单.md`）。

---

## 四、明日待讨论与二期体验收口（2026-12-10 实测反馈）

### A. 计划模式「3 刀全自动」收口（把 15 分钟苦力压成 30 秒审批）
1. **同锚点重复动作自动合并**：拆课产出草稿时，±10s 内动作名互相包含（如「史密斯上斜」vs「史密斯上斜推胸」）或绑到同一 SKU 的，自动合并保留更完整的一条，减少人工点 `×`。
2. **长间隔放宽 VLM 窗口（覆盖「先讲 1 分钟再上器械」）**：按 `[本动作 spoken_at, 下一个动作 spoken_at]`（上限放宽至 **120s**）抽 1 张 16 帧拼图，1 张图同样成本覆盖 90%+ 长教学视频。
3. **「一键切全部绿灯」三分流策略**：
   - 未绑库动作（热身/一次性）→ 只挂本计划；
   - 已绑库且总库缺动态 `demo` → 一箭双雕挂本计划 + 顺手补进动作库（默认勾选开关）；
   - 已绑库且总库已有动态 `demo` → 只挂本计划，绝不自动覆盖总库。

### B. 单动作精讲模式（`mode=exercise_only`，如《高位下拉保姆级教学》）
1. **入队与手机直传 3 选 1**：`/studio/mobile-upload` 与电脑工坊均支持「单日计划 / 多日合成 / 单动作精讲入库」。
2. **单主角收敛拆课 Prompt**：`exercise_only` 下聚焦 1 个主角动作，博主对比/反例动作收进 `common_mistakes` 不拆多余行。
3. **SKU 完整三件套一键入库 + 清理源视频**：VLM 全片（上限 ~180s）避开错误示范挑 4~5s 标准 `demo` + `cover_sec`，整段精华切进有声 `highlight_video`（直通教练聊天内联视频卡），连同提炼要点一并写入目标 SKU，并支持写库后自动清理原始大视频。

### C. 运维小修
- `api/app/config.py` 补 `ffmpeg_bin: str = ""` 供 `media_clip.resolve_ffmpeg()` 读取 `.env`，彻底免疫 IDE 旧终端缓存老 `Path` 的问题。
