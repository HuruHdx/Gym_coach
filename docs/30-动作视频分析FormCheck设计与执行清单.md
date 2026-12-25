# 30 · 动作视频分析（FormCheck）设计与执行清单（跨机施工工单）

> 日期：2026-12-23（更新：2026-12-25 深夜）  
> 状态：**Step 0 / 2 / 3 + v2.7 白盒收口已完成（81/81 单测 + H5 构建全绿，S3 闭环与流式低内存已落地） · 待真机 4 动作复测与 Step 4 App 压片/生产 OSS 上线**  
> 关联文档：[`项目地图.md`](./项目地图.md)（唯一现状台账） · [`23-多端App化与API独立及视频分析演进方案.md`](./23-多端App化与API独立及视频分析演进方案.md)（App 化与对象存储底座） · [`../DESIGN_SYSTEM.md`](../DESIGN_SYSTEM.md)（v3.0 四皮肤设计体系）

---

## 0. 跨机交接速读（公司机 Agent 读这一节即可开干）

1. **架构边界（绝不耦合乱成一团）**：
   - **动作视频分析（FormCheck）**是**彻底独立的垂直模块**（独立目录 `api/app/form_check/`、独立表 `form_check_tasks`、独立 Worker 进程、独立 H5 页面 `/training/form-check`），不侵入今日打卡与训练数据分析主链。
   - 仅保留轻量单向弱关联：上传时可选关联 `exercise_id` / `exercise_name` / `weight_kg`（和外部训练 Tab 顶栏「动作分析」快捷入口）。
2. **明确不做**：不做实时摄像头 AR 纠错、不做实时语音播报；聚焦健身房真实动线——**拍完一组 5~60 秒视频 → 组间歇上传 → 20~40 秒出主题化轨迹回放 + 力竭/控制/变形硬指标 + AI 教练人话诊断**。
3. **公司机无痛环境方案（无 Docker / 无系统 ffmpeg / 暂不买 OSS）**：
   - **Redis**：无 Docker 时直接用 **Windows 绿色免安装 Redis zip**（双击 `redis-server.exe` 启动 `redis://localhost:6379/0`），可视化直接装 **Cursor Redis 插件**（或 Another Redis Desktop Manager）。代码统一读 `settings.redis_url`，上线直接换云/容器 `REDIS_URL`（兼容 `redis://` 与 `rediss://`），0 代码改动。
   - **FFmpeg**：直接 `pip install imageio-ffmpeg` 装进 `api/.venv`，仓库现有 `api/app/services/media_clip.py` 的 `resolve_ffmpeg()` 已原生支持自动识别 `imageio-ffmpeg`（无需系统权限与环境变量）。注意 `imageio-ffmpeg` 不含 `ffprobe`，视频元数据探针用 `cv2.VideoCapture` + `ffmpeg -i` 兜底。
   - **对象存储**：开发期先走 `STORAGE_BACKEND=local` + 开发态本地模拟直传端点（`PUT /api/form-check/local-upload/{token}`），**不阻塞任何开发与真机联调**；上线切 `STORAGE_BACKEND=s3`（Cloudflare R2 / 阿里云 OSS / 腾讯云 COS）走 Presigned PUT URL，业务代码不变。
4. **推进顺序（先服务端、后前端；先验证视觉效果、再铺工程骨架）**：
   - `Step 0 公司机环境就绪` → `Step 1 视觉算法 PoC 亲眼看成片` → `Step 2 服务端独立模块 + Redis 队列/限流/预检 + AI 诊断` → `Step 3 H5 独立页与主题报告` → `Step 4 App 硬件压片 + 生产 OSS 切通`。

---

## 1. 产品定位、用户价值与首批范围

### 1.1 差异化定位：CV 算客观事实 + AI 教练译人话

市面上纯 VBT 工具只吐冷冰冰的 `0.43 m/s`、`680W`、`VL 28%`，普通训练者看不懂也用不起来。GymCoach 的核心价值是把视觉硬指标翻译成**直接能执行的训练决策**，回答用户拍完一组视频后最关心的 **4 个核心问题**：

| 用户心里的疑问 | 底层怎么算出来 | 带来的真实益处 |
|---|---|---|
| **1. 练到位了吗？（真力竭还是心理累）** | 每 Rep 平均向心速度 + **速度衰减率（VL%）** + 中途粘滞卡顿点 | 消除 RPE/RIR 盲猜：`<15%` 还有余量可考虑加重；`20%~30%` 有效刺激拉满；`>35%~40%` 逼近力竭见好就收 |
| **2. 动作稳不稳？有没有受伤风险？** | 轨迹水平偏移 + 行程深度 + **首下 vs 末下关节角度漂移** | 把肉眼忽略的力竭代偿抓出来（深蹲屁股先抬变早安式、硬拉弓背离腿、卧推砸胸/晃动） |
| **3. 动作质量高不高？（是不是在借惯性）** | 每 Rep 的**离心时长 / 底部停顿 / 向心时长** | 拆穿“自由落体砸底反弹”，先抠回 1.5~2.5s 受控离心再谈加重 |
| **4. 下组 / 下次该怎么调？** | 硬指标 + 本组重量 + 长期伤病与目标 → 喂给 AI 教练 | 给明确动作结论（稳重控质量 / 降重保安全 / 下次可试加 2.5~5kg），严禁编造未测数值 |

- **额外情绪与传播红利**：后端烧录自带 **GymCoach 主题配色霓虹发光轨迹 + 液态玻璃 HUD 实时速度/次数角标** 的短视频，用户可直接保存到相册发小红书/朋友圈。

### 1.2 首批 3 + 1 生物力学动作模式（插件化扩展）

**铁律：按「生物力学动作模式」抽象，而非按单个 SKU 写死。** 公共视觉引擎占 80%（抽帧、姿态提取、平滑、周期切分、速度衰减、轨迹烧录），每个动作模式是一个独立配置插件（占 20%，30~60 行）。

| 动作模式（`exercise_mode`） | 覆盖常见变式 | 主追踪点 | 单次周期方向 | 重点检测的 2~3 个专项指标 |
|---|---|---|---|---|
| `squat`（深蹲类） | 杠铃深蹲、史密斯深蹲、高脚杯深蹲 | 杠铃端 / 肩部 | 向下离心 → 最低点 → 向上向心 | ① 深度（最低点髋膝相对高度）；② 水平偏移（重心前飘）；③ 首/末次起身躯干前倾角变化（早安式代偿） |
| `deadlift`（硬拉类） | 传统硬拉、罗马尼亚硬拉、哑铃硬拉 | 杠铃端 / 手腕 | **向上向心 → 顶峰锁定 → 向下离心** | ① 杠铃贴腿水平距离；② 起拉瞬间髋肩上升同步度（髋先抬/弓背风险）；③ 下放是否失控砸地 |
| `bench`（卧推类） | 杠铃卧推、哑铃卧推、史密斯卧推 | 杠铃端 / 手腕 | 向下离心 → 触胸停顿 → 向上向心 | ① 斜 J 轨迹稳定性；② 底部触胸停顿 vs 砸胸反弹；③ 向心粘滞卡顿降速 |
| `lat_pulldown`（高位下拉类） | 宽距/窄距/对握高位下拉 | 手腕 / 把手端 | **向下向心 → 底部挤压 → 向上离心** | ① 下拉时躯干后仰摆动幅度（借力代偿）；② 离心回放是否失控被拽回；③ 末段行程衰减（越拉越短） |

> **工程巧思（无杠铃片也能准）**：标准奥杆杠铃片直径固定 `45cm`，后续识别片径可换算近似绝对 `m/s`；而在固定机位下，**相对速度衰减百分比（VL%）和离心/向心秒数天然与镜头距离无关**（像素比值自动消去比例尺），所以 4 大模式在无硬件传感器时同样具备高可用精度。

---

## 2. 系统架构、Redis 异步队列与高并发防线

```mermaid
flowchart LR
  C["H5 / App 客户端<br/>App 720p硬压 / H5≤50MB<br/>时长 5-60s"] -->|1. upload-intent| API["FastAPI 业务进程<br/>鉴权 + Redis 限流/背压<br/>签发直传 URL"]
  C -->|2. PUT 直传视频<br/>不经 API 带宽| OSS[("对象存储<br/>开发: Local Mock<br/>线上: S3 / R2 / OSS")]
  C -->|3. submit| API
  API -->|4. 写任务行 queued| DB[("SQLite / Postgres<br/>form_check_tasks 真相表")]
  API -->|5. 入队 task_id| RD[("Redis<br/>ARQ 队列 + 限流锁 + 进度缓存")]
  RD -->|6. 消费任务| W["独立 Worker 进程<br/>form_check_worker<br/>CPU 物理隔离"]
  W <-->|下载原片 / 回传成品| OSS
  W -->|7. 更新实时进度%| RD
  W -->|8. 写指标+AI诊断终态| DB
  C -.->|轮询状态/进度| API
```

### 2.1 四条架构铁律

1. **API 进程与重计算 Worker 物理分离**：视觉推理 + OpenCV 逐帧画图 + FFmpeg 编码属于重 CPU 任务，绝不放进 FastAPI 同进程线程池，保护日常聊天、打卡接口 0 卡顿。
2. **复用并扩展现有 `api/app/cache.py` 落地 Redis 三件套**：
   - **队列分发**：`arq` 异步 Worker 消费 `task_id`（统一读 `settings.redis_url`，兼容 `redis://` 与 `rediss://`）；
   - **限流与防重**：复用 `cache.allow_rate_limit` / `cache.acquire_lock`——
     - 单用户同时最多 **1 个**进行中任务（并发锁，TTL 150s，结束主动释放）；
     - 单用户每日免费额度默认 **5 次**（东八区自然日 Key `fc:quota:{uid}:{yyyy-mm-dd}`）；
     - 全局队列长度背压熔断：待处理任务数 `> 20` 时直接返回友好 429（「当前分析高峰，请 2 分钟后再试」）；
   - **实时进度缓存**：复用 `cache.set_json` / `cache.get_json` 存 `fc:prog:{task_id}`（`{pct, stage_label, queue_pos}`），前端每 1.5s 轮询直接读 Redis 不打 DB。
3. **超时兜底与自动退额**：
   - 单任务硬超时 **`120s`**（ARQ `job_timeout=120` + 内部超时检查），超限强杀标 `failed` 并释放并发锁；
   - 因**红灯退回**或**系统/超时异常**失败的任务，自动退还该用户当日额度（`DECR` 保护不低于 0）。
4. **视频流量不进业务主进程**：客户端直传对象存储（线上 Presigned PUT URL），Worker 按后端自己签发的 `source_object_key` 拉取，严禁接受客户端任意外部 URL（防 SSRF 与白嫖算力）。

---

## 3. 视频限制、前后端双层守门与红/黄/绿预检

### 3.1 前后端双层限制对照表

| 维度 | 前端 / 端侧（友好拦截） | 后端 / Worker（硬性守门） |
|---|---|---|
| **视频时长** | **`5s ~ 60s`**（不足提示太短，超长引导相册裁剪做动作的 1 分钟） | OpenCV / `ffmpeg` 实测时长必须在 **`4s ~ 65s`**（留 5s 容差防四舍五入误杀） |
| **文件体积** | App：硬件压至 **720p / 24~30fps / 8~18MB**；Web H5：硬限 **`≤ 300MB`**（适配手机 1080p60/4K30 实拍） | 签名 URL 限大小 + 本地/Worker 流式实测 **`≤ 310MB`**，超限直接拒收删除 |
| **视频格式** | 白名单 `.mp4 / .mov / .webm` | 校验真实可解码视频流；iPhone HEVC `.mov` 统一经 `ffmpeg` 转标准 H.264 `yuv420p` |
| **拍前引导** | 选动作后弹 3 秒静态站位图（侧拍 45°~90°、全身入镜、手机放稳），支持「不再提示」，**绝不阻塞拍摄/选片** | 不做实时摄像头阻断；在上传后前 2 秒跑快速视觉预检 |
| **存储清理** | 前端提示分析成品可随时保存相册 | 原片分析完 **7 天自动删**（线上配 OSS 生命周期），烧录成品保留 **30~90 天** |

### 3.2 红 / 黄 / 绿三级弹性视觉预检（宁可降级提示，绝不严苛卡死）

Worker 解码后前 2 秒抽样跑预检，避免真实健身房复杂环境频繁误拦：

- 🟢 **绿灯（`green`）**：主体清晰、全身关键点置信度达标、相机稳定、偏侧视角且周期数 `≥ 2` → **全量输出所有指标 + 轨迹 + 诊断**。
- 🟡 **黄灯（`yellow`）**：有轻度瑕疵但仍可分析（如轻微斜拍 30°、手微抖、深蹲未拍到脚踝但髋膝清晰）→ **照常放行出报告！** 自动隐藏受影响的单一项指标（不硬猜），并在报告顶部给一句温和提示（如「未拍全脚踝，已跳过重心偏移项；下次退后半步效果更全」）。另：直立模式（深蹲/硬拉/高位下拉）却 ≥75% 帧明显平躺，或选了卧推却 ≥75% 帧明显站立，给误选提示，不拦分析。
- 🔴 **红灯（`red`）**：确实无法分析的硬伤（主训练者有效帧过低导致主体丢失、正脸怼镜头完全无侧向信息、剧烈晃动、完整动作周期 `< 2`）→ **立即中止、不扣当日次数**，返回明确的一句人话拍摄建议。远景路人先按小框过滤；前景有保护者或 2～3 人时，只要能锁定主训练者，最多黄灯提示「检测到画面中有保护者或路人，已自动锁定主训练者」，不因人数判红。

---

## 4. 数据模型、接口契约与四皮肤轨迹渲染规范

### 4.1 独立数据表 `form_check_tasks`（后续 Step 2 在 `db.py` 幂等建表）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | `str (UUID)` | 主键 |
| `user_id` | `int`（索引） | 强租户隔离（所有读写必须校验 `user_id == uid`） |
| `status` | `str` | `uploading \| queued \| running \| done \| rejected \| failed` |
| `exercise_mode` | `str` | `squat \| deadlift \| bench \| lat_pulldown` |
| `exercise_name` | `str`（可选） | 用户具体选的动作名（如「杠铃深蹲」） |
| `exercise_id` | `str`（可选） | 轻量弱关联动作库 SKU |
| `weight_kg` | `float`（可选） | 本组负重（辅助 AI 教练判断，可为空） |
| `theme` | `str` | 渲染配色主题：`shadow \| emerald \| crimson \| light-violet`（默认取用户当前皮肤） |
| `source_object_key` | `str` | 后端签发的原片对象存储 Key（非外链） |
| `source_duration_sec` | `float` | 实测时长 |
| `rendered_video_url` | `str` | 烧录轨迹成品 MP4 URL（走 `resolveMediaUrl`） |
| `keyframes_json` | `JSON` | 2~3 张关键帧截图 URL（最低点/最高点/最大变形对比） |
| `pose_summary_json` | `JSON` | 抽样/压缩后的轨迹与关键点序列（供日后换主题重烧，无需重跑 Pose） |
| `metrics_json` | `JSON` | 客观硬指标：次数、逐次离心/向心时长、相对速度、VL%、力竭分档、动作专项指标 |
| `precheck_level` | `str` | `green \| yellow \| red` |
| `precheck_notes` | `JSON` | 黄/红灯具体原因列表（面向用户的人话提示） |
| `ai_diagnosis_json` | `JSON` | AI 教练人话结论：`{headline, summary, load_decision, highlights[], cautions[]}` |
| `error_code` / `error_message` | `str` | 失败或退回时的结构化码与友好文案 |
| `elapsed_ms` | `int` | 端到端分析耗时（便于成本与性能观测） |
| `created_at` / `completed_at` | `datetime` | UTC 时间戳（对外 ISO 带 `"Z"`） |

### 4.2 核心 HTTP 接口契约

| 接口 | 干什么 |
|---|---|
| `POST /api/form-check/upload-intent` | 校验限流/并发锁/队列背压/文件大小与时长 → 创建 `uploading` 记录 → 返回 `{task_id, upload_url, upload_headers, quota_left}` |
| `PUT /api/form-check/local-upload/{token}` | **仅 `STORAGE_BACKEND=local` 开发态开放**，流式落盘原片模拟 OSS 直传（生产 `s3` 模式下客户端直接 PUT 对象存储） |
| `POST /api/form-check/tasks/{id}/submit` | 确认原片存在 → 状态改 `queued` → 推 `task_id` 进 Redis ARQ 队列 → 返回当前排队位次 |
| `GET /api/form-check/tasks` | 分页返回当前用户的历史分析记录（仅查本人 `user_id`） |
| `GET /api/form-check/tasks/{id}` | 详情与轮询接口：`queued/running` 时直读 Redis 进度与排队位次，`done/rejected/failed` 返回完整结果 |
| `DELETE /api/form-check/tasks/{id}` | 删除个人分析记录并异步清理对象存储原片/成品 |

### 4.3 四皮肤主题化霓虹轨迹渲染规范（对齐 `DESIGN_SYSTEM.md` v3.0）

后端 OpenCV 烧录直接消费 `theme` 配色字典，保证视觉质感与 App 四皮肤浑然一体：

| 主题 `theme` | 向心高亮轨（主荧光色） | 离心辅助轨 | HUD 胶囊与视觉效果 |
|---|---|---|---|
| `emerald`（翡翠暗） | `#10B981` → `#34D399` | `#64748B`（冷灰蓝） | 高斯模糊外发光（Glow）+ 熏黑半透明磨砂角标（Rep 计数 / 当前阶段 / 速度衰减条）+ 底部极简水印 `GymCoach · 动作名 · 重量` |
| `crimson`（绯红暗） | `#F43F5E` → `#FB7185` | `#71717A`（暖灰） | 同上，速度衰减超 35% 时速度条平滑切换警示琥珀/红 |
| `shadow`（曜影暗） | `#E4E4E7` → `#FBBF24`（银金） | `#52525B` | 同上，冷峻金属质感 |
| `light-violet`（冰曜紫） | `#8B5CF6` → `#A78BFA` | `#94A3B8` | 同上，霓虹电紫轨迹在暗背景健身房画面里极醒目 |

---

## 5. 分步施工清单（明天公司机可直接逐项勾选）

### Step 0 · 公司机环境准备（约 15 分钟，无 Docker 极简版）

- [ ] **0.1 启动本机免安装 Redis（无 Docker）**
  1. 下载 Windows 绿色免安装 Redis（如 `Redis-x64-5.0.14.1.zip` 或 `Memurai Developer`），解压到非中文无空格目录（如 `D:\tools\redis`）。
  2. 双击或终端运行 `redis-server.exe`（看到 `Ready to accept connections`、监听 `6379` 即成功；开发完关窗即可，零后台残留）。
  3. 在 `api/.env` 追加一行：`REDIS_URL=redis://localhost:6379/0`。
- [ ] **0.2 Cursor 安装 Redis 可视化插件**
  - 在 Cursor 扩展市场搜索安装 **Redis**（或 **Database Client**）插件，新建连接 `127.0.0.1:6379`（无密码），确认能打开看到 DB0。
- [ ] **0.3 一次性安装 Python 视觉与队列依赖（避开 2.5GB CUDA 大包）**
  - 在 `api/` 目录下激活 `.venv` 后执行（使用清华镜像源 + 纯 CPU PyTorch）：
    ```powershell
    cd d:\桌面Dowload\gym-coach\api
    .\.venv\Scripts\pip.exe install torch torchvision --index-url https://download.pytorch.org/whl/cpu
    .\.venv\Scripts\pip.exe install -i https://pypi.tuna.tsinghua.edu.cn/simple ultralytics opencv-python-headless scipy redis arq imageio-ffmpeg
    ```
- [ ] **0.4 两行命令验证环境连通**
  ```powershell
  .\.venv\Scripts\python.exe -c "from app.cache import cache_status; from app.services.media_clip import resolve_ffmpeg; print('redis:', cache_status()); print('ffmpeg:', resolve_ffmpeg())"
  ```
  - **验收**：输出 `redis: enabled` 且 `ffmpeg:` 打印出 `imageio-ffmpeg` 内置路径。
- [ ] **0.5 对象存储备忘（不阻塞明天开工）**
  - 开发期保持 `STORAGE_BACKEND=local`。等回家/上线前开通 **Cloudflare R2**（免费 10GB+免流量）或 **阿里云 OSS / 腾讯云 COS**（40GB 年包约 ¥9~15），把 `STORAGE_BACKEND=s3` 及 5 个 `S3_*` 项填进线上 `.env` 并配 7 天原片清理规则即可。

---

### Step 1 · 离线视觉算法 PoC（约 1~2 小时，⭐ 明天第一步先做）

> **目标**：不碰数据库、不写前端，先亲眼验证**算法准度、CPU 处理耗时、霓虹轨迹成片颜值**。

- [ ] **1.1 准备测试样片**：找 2~3 段 15~30 秒的侧拍深蹲 / 卧推短视频放在本地临时目录（不入仓，可放 `api/data/tmp_fc/`）。
- [ ] **1.2 落地独立原型脚本 `api/scripts/form_check_poc.py`**
  - 用 `ultralytics` 轻量权重 **`yolo11n-pose.pt`**（约 6MB，首次自动下载）逐帧抽 17 个人体关键点；
  - 用 `scipy.signal.savgol_filter` 平滑追踪点垂直/水平坐标，消除单帧抖动；
  - 用 `scipy.signal.find_peaks` 自动切出每次 Rep 的波峰/波谷，输出：
    - 总有效次数；
    - 每 Rep 离心时长（s）、底部停顿（s）、向心时长（s）；
    - 每 Rep 相对向心速度与**速度衰减率 VL%** + 力竭分档判断；
    - 专项指标试算（如深蹲最低点髋膝差、首/末次起身躯干前倾角变化）；
  - 用 OpenCV 渲染一条 **`emerald` 翡翠绿霓虹发光轨迹 + 熏黑半透明 HUD 角标** 的 H.264 MP4（经 `ffmpeg` 转 `yuv420p +faststart` 保证手机微信/Safari 都能秒播）。
- [ ] **1.3 PoC 验收基准**
  - 20 秒 720p 视频在公司机 CPU 上总耗时可接受（目标 `< 45s`，若超长则将推理帧率抽为 `15fps` 推理 + 插值回原帧率烧录，速度立刻翻倍）；
  - 自动数次与肉眼误差 `= 0`，速度衰减趋势与肉眼力竭感一致；
  - 把成品 MP4 发到自己手机看一眼画质与轨迹质感，拍板后再进 Step 2。

---

### Step 2 · 后端独立域 + Redis 队列与安全防线（服务端全闭环）

- [ ] **2.1 搭建独立模块骨架 `api/app/form_check/`**
  - `models.py` / `db.py` 接入 `FormCheckTask` 独立表（走 `init_db` 幂等建表，零破坏现有表）；
  - `storage_ext.py`（或扩展 `api/app/services/storage.py`）：补充 `create_presigned_put_url`、`download_to_temp`、`delete_object`（同时支持 `local` Mock 与 `s3`）；
  - `precheck.py`：OpenCV/`ffmpeg` 真实时长体积硬校验 + 2 秒红/黄/绿弹性预检；
  - `engine.py` + `analyzers/{squat,deadlift,bench,lat_pulldown}.py`：80% 公共追踪/切分/VL% 引擎 + 4 大动作插件；
  - `renderer.py`：4 皮肤主题配色表 + 高斯发光轨迹 + HUD 角标 + 2~3 张关键帧截帧；
  - `diagnosis.py`：复用 `brain/llm.py`（`get_llm("default")`）将客观 `metrics_json` + 用户重量/伤病史翻译成私教人话结论（**严守系统规则与数据分层**，不暴露内部黑话、不编造未测指标）。
- [ ] **2.2 接入 Redis 三件套与独立 Worker**
  - 复用 `api/app/cache.py` 实现单用户并发锁、每日额度计数（含失败退额）、全局队列背压熔断（>20 拒收）、实时进度写入；
  - 新增 `api/app/form_check/worker.py`（`arq` Worker 独立入口，启动命令：`arq app.form_check.worker.WorkerSettings`，配 `job_timeout=120`）；
  - 新增 `api/app/routers/form_check.py` 注册 6 个接口，全部做登录态与 `user_id` 归属权校验（防 IDOR）。
- [ ] **2.3 服务端验证与单测**
  - 补 `api/tests/test_form_check.py`：覆盖 IDOR 拦截、大小/时长超限拦截、红灯退额、限流/背压熔断、4 动作切分与 VL% 确定性计算、mock LLM 诊断结构校验；
  - 启动 `uvicorn --host 0.0.0.0` + `arq` Worker，用 Swagger 或极简上传脚本实测完整端到端流程，在 Cursor Redis 插件里亲眼观察队列 Key、进度 Key 和限流计数变化。

---

### Step 3 · H5 独立前端页与训练 Tab 轻入口

- [ ] **3.1 新增路由与独立页面**（遵循 `DESIGN_SYSTEM.md` v3.0，4 皮肤全适配，禁用 `color-mix()`）：
  - `/training/form-check`（`FormCheckPage.tsx`）：动作模式 4 选 1 + 可选填重量 + 拍前 3 秒站位引导抽屉（可勾选不再提示）+ 选片 5~60s / ≤50MB 前端拦截 + 上传进度与排队/分析阶段动效 + 历史分析卡片列表；
  - `/training/form-check/:id`（`FormCheckDetailPage.tsx`）：顶部主题化霓虹轨迹回放视频（支持 `saveOrShareDataUrl` / 原生保存分享）+ 黄灯温和提示条 + 核心指标精简卡（次数、平均离心/向心节奏、速度衰减与力竭等级）+ 关键帧对比 + AI 教练诊断卡。
- [ ] **3.2 挂载轻入口**：把 `TrainingPage.tsx` 顶栏第 4 格「动作分析」待上线占位接入 `/training/form-check`（不改 `TodayPage` 打卡流程）。
- [ ] **3.3 公司局域网真机体验**
  - 后端 `--host 0.0.0.0` + 前端 `npm run dev -- --host`，手机连同一 Wi-Fi 打开 `http://<电脑IP>:5173` 实测上传与真机回放。
  - **若公司 Wi-Fi 开启客户端隔离打不开**：备选 ① 手机开热点让电脑连一下；备选 ② 电脑浏览器 F12 手机模式跑流程，把成品 MP4 发手机看真实播放效果。

---

### Step 4 · App 原生硬件压片 + 生产 OSS 切通（上线冲刺）

- [ ] **4.1 App 端侧硬件压片**：在 `web/src/lib/native.ts` 封装 Capacitor 视频压缩插件（App 端 3~5 秒自动将 300MB 原片压成 720p 24~30fps 10~15MB；Web 端自动透传走 ≤50MB 校验）。
- [ ] **4.2 生产对象存储切通**：线上配置 `STORAGE_BACKEND=s3`（R2 / OSS / COS）与原片 7 天自动清理生命周期规则，验证手机直传公网对象存储成功率。
- [ ] **4.3 健身房实拍校准与企业级两层轻量回归**：
  - **CV 离线黄金样片集（0 Token）**：深蹲/硬拉/卧推/高位下拉各留 2～3 段真视频（正常/干扰/变形或背拍）+ 人工真值表，防后续改算法回归；
  - **诊断 Prompt 6～8 条边界回归（纯 JSON）**：覆盖「轻松+质量稳建议加重 / 轻松+砸底禁催加重 / 相关旧伤+高疲劳降载与痛感停练 / 未填重量禁编 kg / skipped_metrics 禁评价 / 去黑话与禁放慢向心」；
  - **VLM 静态观察员备忘**：`FORM_CHECK_VLM_ENABLED` 默认 `false`（复用 `VLM_*` 配置，对用户透明），实拍后可开启对比「3 帧干净原图 VLM 观察 + DeepSeek 统筹」效果；同步更新 `docs/项目地图.md` 与 `docs/20-AI架构演进与评测台账.md`。

---

## 6. 避坑备忘（开工前扫一眼）

1. **视频封装兼容性**：OpenCV `VideoWriter` 默认导出的 `mp4v` 在 iPhone Safari / 微信里经常黑屏无法播！最终烧录产出**必须再经 `ffmpeg` 转码为 `libx264 + yuv420p + -movflags +faststart`**（可由 OpenCV 管道直接喂给 `ffmpeg stdin`，省一次磁盘读写）。
2. **手机竖屏旋转元信息（Rotation Metadata）**：iPhone 竖屏拍的 `.mov/.mp4` 经常是横屏像素 + `rotate=90` 头信息，OpenCV 旧版本或直接画图容易把人画横过来——读取帧时确认自动应用旋转（OpenCV 4.5+ 默认开启 `CAP_PROP_ORIENTATION_AUTO`，Step 1 PoC 拿手机竖屏实拍片测一次确认）。
3. **推理速度优化**：如果纯 CPU 跑 30fps 逐帧 Pose 偏慢，把 Pose 推理降采样到 **15fps（隔一帧算一次，中间线性插值）**，对速度和轨迹精度几乎无损，但计算耗时直接砍半。
4. **AI 教练严禁胡编数值**：`diagnosis.py` 喂给 LLM 的 `metrics_json` 只传真实算出的客观数值与黄灯跳过的字段列表，严守项目「系统规则与上下文数据分层」规范——黄灯跳过的维度禁止 LLM 瞎评价。
5. **严防隐私泄露**：用户上传的训练原片与烧录成品走私有/难以猜测的 UUID 路径，严格校验 `user_id` 归属权，原片默认 7 天自动清理。

---

## 7. 跨机交接：回家必查与微调清单（2026-12-25 晚）

> **背景**：2026-12-25 在公司机上 `.py` 文件受透明加密影响，后端 `api/app/form_check/` 由 Cursor 连续推进了 **v2 → v2.6**（声明机位、声明式叠层、关节角、入口 720p 代理、均匀预检、`needs_confirm` 免重传确认、深蹲/硬拉假 Rep 与空间护栏、`status=rendering` 渐进出结果、配额白名单），前端（含全站二级页 TabBar 白名单、二级页吸顶顶栏、`/training/form-check/history` 独立历史页、首页 3 条收口与渐进式动效）已直接落完并跑通 `npm run build`。  
> **回家在未加密环境拉代码后，按以下优先级逐项白盒审查与微调：**

### P0 · 必查代码质量与隐患（白盒 Code Review · ✅ 2026-12-25 深夜已全量完成）
1. **逐行白盒总审 `api/app/form_check/` 全目录（✅ 已完成并收尾）**：
   - 修复硬拉与高位下拉先向心相位反转（`engine.is_concentric_first` + `renderer._phase_at` / HUD / 物理 m/s 同步修正，相对速度统一按整组峰值）；
   - 修复深蹲 `pause <= 1.0` 截断导致 `>3s` 假 Rep 过滤成死代码的问题、深蹲单帧缺髋膝误吞整组深度、卧推误报脚踝/膝盖黄灯、硬拉斜前 45° 宽肩误触发转身过滤；
   - 修复删历史 `done` 任务无条件释锁误放活跃任务锁、`_reject`/`_fail`/入队失败退额漏清 `quota_consumed`、`upload-intent` 异常漏释锁、Worker 同步跑 CPU 堵死 ARQ 循环（改 `asyncio.to_thread` + 启动/API `reap_orphan_form_check_tasks` 孤儿收割）；
   - 流式化 `local_upload`、`download_to_temp`、`extract_pose_series(keep_raw_frames=False)` 与 `renderer(video_path=)`（51s 视频内存从 ~4.2GB 降至单帧流式），并补通 S3 成品上传与关键帧清理闭环；
   - H5 补全渲染失败多条提示、`Detail.camera_view`、`<3` 次「样本不足」、`text-warn` token、Web `ObjectURL` 下载与 `web/src/lib/formCheck.ts` 去重；单测扩至 **81 passed** + H5 `tsc -b && vite build` 全绿。
2. **排查 720p 临时代理片泄漏到 `api/` 根目录的 Bug（✅ 已根治）**：
   - 根因：`probe_video` / `sample_pose_uniform` / `extract_pose_series` 三处 `cv2.VideoCapture` 均缺 `try...finally: cap.release()`，中途取消在 Windows 锁死句柄导致 `unlink` 静默失败，且 `mkstemp` 无显式目录在受限环境下回落 cwd（`api/`）。
   - 已统一收口至 `form_check_temp_dir()`（永不落 `api/` 根）、补全所有 `cap.release()` 与异常路径 `tmp_raw` 清理，并在 Worker / API 启动时清理陈旧临时文件。

### P1 · 实拍体验微调
1. **卧推画面回退纯净斜 J 轨迹（✅ 已完成）**：
   - `overlay_policy.py` 已关闭 `bench + side/oblique` 逐帧前臂直线（并清理 `bench.py` 无用 `forearm_vref`），保持卧推成片 = 纯净斜 J 杠铃轨迹 + 极简 HUD。
2. **性能与 4 动作回归复核（代码侧 ✅ 已优化，待真机 4 动作实测）**：
   - `export_form_check_keyframes` 已改为仅解码并绘制 3 张关键帧（省 5～10s 且提前出结论）；`pipeline.py` 已独立记录 `precheck_ms / render_ms / diag_ms` 并保证进度单调递增；
   - 待本机 Redis 就绪并装好 `torch`/`ultralytics` 后，复测 4 动作代表片与 `status=rendering` 渐进式联调。

### P2 · 数据库 / 本地环境同步备忘（回家拉代码后操作）
- **【DB 结构变更】**：`form_check_tasks` 新增了幂等列（`camera_view`、`skip_mismatch_check`、`suggested_mode`、`suggested_reason` 等，走 `db.py` `init_db()` / `_ensure_columns` 自动补列）——回家拉完代码重启 API 即可自动生效，**无需手写 SQL**。
- **【本地数据未入仓】**：`api/data/gym.db` 与 `api/static/form-check/` 均在 `.gitignore` 中，不随 Git 同步；若需在家复测今日样片需另行传片或直拍新片。
- **【本地 `.env` 补配】**：如需测试号无限次分析，在家机 `api/.env` 追加一行：`FORM_CHECK_UNLIMITED_USER_IDS=1`（或 `FORM_CHECK_DAILY_QUOTA=0`）。
- **【后续 v3 规划备忘】**：如需让 45° 斜拍黑杠铃片（深蹲/硬拉）也能稳定画杠铃轨迹，再在 `barbell_tracker.py` 替换为 6MB 本地微调的轻量 YOLO/YOLOX 杠铃片检测小模型（`barbell_tracker.py` 已解耦，单文件可平替）。
