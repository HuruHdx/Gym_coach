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
     - `VLM_MODEL`（豆包视觉推理接入点/模型名，默认 `doubao-seed-2-1-lite-260915`）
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
   - `media_clip.py`（`poster_offset()` + `make_demo_pair()`）截封面时优先用 `cover_sec`（无 `cover_sec` 时默认取切片 **45% 中间位置**，不再傻傻截第 0 帧！）。

---

### Step 3：源视频“用完即焚”清理机制（`api/app/services/studio_service.py` + `admin_studio.py` + `gym-coach-admin`）
- 新增接口 `POST /api/admin/studio/tasks/{task_id}/purge-source`：
  - 仅删除 `api/static/studio/{task_id}/source.*` 原始大视频文件并清空 `task.stored_path`（**绝不删除**已切出的动作小片段、封面图和已发布计划/动作库媒体），返回释放的 MB 数。
- 在 `confirm_plan()`（及后台工坊“发布/批量确认入库”弹窗）提供一个默认勾选选项 **`发布后自动清理原始大视频（保留已切小片段与封面）`**，彻底杜绝硬盘占用。

---

### Step 4：手机同 Wi-Fi 应急直传口（兜底手段，极简实现）
- 若遇到抖音/小红书等实在无法链接直下的视频，在后台独立轻路由 `/studio/mobile-upload` 提供极简移动适配上传页（调现有 `POST /api/admin/studio/ingest-batch`，带管理员登录态；单条补传仍走工坊 `upload-fallback`）：
  - 手机浏览器同 Wi-Fi 打开 → 相册多选视频提交 → 直接进工坊排队，省去“传电脑再上传”的倒腾。

---

## 三、验收与收尾清单（回家完成后）

- [x] Step 1~4 核心代码 + 单测（13/13）+ `gym-admin` 构建全绿；本机 `ffmpeg 9.0.2` + `yt-dlp 2026.12.6` + 豆包 `doubao-seed-2-1-lite-260915`（`thinking: disabled` ~1.3s/条）配置到位。
- [x] 手机同 Wi-Fi 打开 `/studio/mobile-upload` 直传 23 分钟 `.mov` 验通；豆包 VLM 实测热身 7/7 绿灯精准定位起止秒与 `cover_sec`。
- [ ] 实测 1 条 B 站分部位/减脂合集视频：粘贴链接直下成功（720P H.264，无 30s 假死）+ 勾选「发布后清理源视频」验证磁盘释放。
- [x] 同步更新 [`docs/项目地图.md`](./项目地图.md)（内容工坊能力与配置项）和 [`docs/20-AI架构演进与评测台账.md`](./20-AI架构演进与评测台账.md)（已记录首轮实测与成本）。
- [ ] **全部验收完毕后删除本临时工单文件**（`docs/24-工坊自动化与豆包VLM二次校验-临时工单.md`）。

---

## 四、二期收口实施清单（2026-12-10 全部代码与构建已验收完成）

> **核心收口决策（防过度设计）**：
> - **砍掉/冻住「单动作长视频 AI 精讲模式（`exercise_only` 扩建）」**：工坊定位钉死 **「只做计划拆解（单日 / 多日合成）+ 切片三分流顺手补库」**；偶发单动作补料直接走动作详情页上传（旧 `exercise_only` 仅修补了 `confirm_plan` 提前 `return` 绕过 `purge_source` 的 Bug）。
> - **后台定位**：重心转向「结构化数据精细化质检」；侧栏隐藏「媒体池」只留 5 个高频页，保留教练聊天多模态动作卡片。

### 第一波 · 后台精简与补素材零摩擦（Batch 1–3 ✅）
- [x] **Batch 1 后端基建与运维小修**：`config.py` 补 `ffmpeg_bin` + `resolve_ffprobe`；`admin_editor` + `media_clip` 实现 GIF 上传 `demo` 自动转 480p 静音 H.264 MP4（偶宽高护栏）+ 45% 静态封面回填空 `image_start`（仅 `publish=true`，失败静默降级原 GIF）；`admin_plans` 补「合并板块」（同步迁移 `TrainingSession.plan_block_id`）与动作全量重排接口；统一 `studio_deps()["vlm"]` 调 `vlm_available()` 并修复 `exercise_only` 漏清理源视频。
- [x] **Batch 2 后台侧栏 / 动作库 / 动作详情页瘦身**：侧栏隐藏「媒体池」留 5 页；动作库加「仅看无图（`media_state=none`）」chip（与「缺循环示范」互斥）及工作台直达入口；动作详情左栏收口为唯一拖拽主示范框（无 demo 自动轮播起止静图）+ 独立有声教学视频横条（带弹窗预览）+ 折叠静图兜底；右栏低频项收进《高级属性》并去掉动作步骤 4 步截断。
- [x] **Batch 3 后台计划详情页瘦身与纠偏**：顶部主信息精简、封面外链与低频设置折叠；成品计划隐藏旧框架列并按「热身激活 / 正式训练」两段展示；补齐 `↑/↓` 调序、热身⇄正式一键切换、缩略图/徽章弹窗预览视频、合并板块到另一板块、修复 `warmup_sets` `onChange` 狂发请求。

### 第二波 · 工坊计划模式全自动 + 状态与交互大减负（Batch 4A–4B ✅）
- [x] **Batch 4A 后端自动化**：VLM 窗口按下一严格更晚动作锚点放宽至上限 **120s** 且拼图控在 **12～16 帧**；`_build_draft` 在 SKU 匹配与 `suspect` 判定后执行同板块 **±10s** 同锚点去重合并（无时间戳行返回 `None` 防误并）；`attach-demo` 新增后端原子三分流参数 `fill_library_if_missing` 与返回值 `wrote_to_library`（总库已有 published `demo` 绝不覆盖）。
- [x] **Batch 4B 前端大瘦身与一键切**：动作清单改为对齐顶部进度条风格的 **4 档互斥状态**（`✓ 已切片 / 待切片 / ! 需确认 / 无示范` + 灰态 `未校验`）+ 顶栏可点计数筛选；单行清爽 2 行（去掉未绑库红点、锚点时间戳、行内长理由，保留组次/秒数）；顶栏「一键切待切片 (N)」按方案 A 串行逐条切片并实时展示进度与补库数，维护按钮收进 `···`；中栏删重复锚点 chips、试播/暂停二合一、`切出示范` 直切当前行（砍双栏拷问弹窗）；详情抽屉砍双 Tab 与库要点对照表，只留基础信息 / 关联动作库（含新建入库与已切覆盖总库）/ 本场口播要点。

---

## 五、计划封面统一视觉底图思路（Gemini 试水备忘）

- **H5 适配事实**：`/plans` 列表卡为 **偏方略竖（`156×176`）**，`/plans/:id` 详情顶图为 **横幅（全宽 × `240px`）**，均采用 `background-size: cover; background-position: center` + 深色暗角渐变，**计划名称、右上角角标、部位/每周 N 练均由 H5 动态 HTML 叠加**。
- **核心原则**：
  - 不上 VLM 挑杂乱视频帧，也**严禁在图片内印任何文字/角标**（避免双比例裁切截字或与 H5 标题重影）；
  - 用桌面端 Gemini 生成 **10 张左右「4:3 比例、统一暗调棚拍、无文字、主体居中偏上、底部 1/3 自然压暗留白」** 的通用健身氛围底图，按 **「部位 5 张 + 场景 5 张」** 组合：
    - 部位类（5 张）：胸（卧推）/ 背（下拉或引体）/ 腿（深蹲）/ 肩臂（推举或弯举）/ 核心腹肌；
    - 场景类（5 张）：女性臀腿塑形 / 居家哑铃 / 减脂燃脂 HIIT / 综合三分化·力量 / 新手入门全身。
  - 其余「博主同款」如需认脸，继续用工坊随手截一帧作补充。
- **先试 1～2 张实机看 H5 效果的通用 Prompt 模板**（同画风只替换主体描述）：
  - **试水 A · 力量增肌 / 胸背三分化**：
    > `High-end editorial fitness photography for a modern workout app cover, 4:3 aspect ratio. An athletic person performing barbell bench press in a minimalist dark moody gym, dramatic soft rim lighting highlighting shoulder and chest silhouette, shallow depth of field. Place the main subject centered in the upper-middle 50% safe zone, with clean dark negative space in the bottom third and top-right corner for UI overlay. Color palette: charcoal black, cool slate gray, subtle warm tungsten rim light. Ultra-clean, photorealistic, Nike Training Club aesthetic. STRICTLY NO text, NO letters, NO numbers, NO logos, NO watermarks, NO UI elements.`
  - **试水 B · 减脂塑形 / HIIT**：
    > `High-end editorial fitness photography for a modern workout app cover, 4:3 aspect ratio. A fit athlete in sleek matte black sportswear doing dynamic battle ropes or kettlebell swing in a dark minimalist studio gym, subtle motion energy, crisp rim lighting, shallow depth of field. Place the main subject centered in the upper-middle 50% safe zone, leaving clean dark negative space in the bottom third and top-right corner for UI overlay. Color palette: deep obsidian dark gray with subtle crisp lime-white studio rim light. Photorealistic, Nike Training Club / Keep premium aesthetic. STRICTLY NO text, NO letters, NO numbers, NO logos, NO watermarks.`
