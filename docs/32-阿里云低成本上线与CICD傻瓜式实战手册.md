# 32 · 阿里云低成本上线与 CI/CD 傻瓜式实战手册

> 日期：2026-12-26  
> 适用范围：个人及少数朋友正式使用，**年成本约 ¥128～¥238**（不含大模型调用费），但完全对标企业级生产标准（自动 HTTPS、反向代理与 SSE 无缓冲、进程物理隔离、对象存储直传、GitHub Actions CI/CD 质量门禁 + 原子发布 + 冒烟自检）。  
> 仓库已配齐基础设施文件：[`docker-compose.prod.yml`](../docker-compose.prod.yml) · [`deploy/Caddyfile`](../deploy/Caddyfile) · [`api/Dockerfile`](../api/Dockerfile) · [`api/Dockerfile.worker`](../api/Dockerfile.worker) · [`api/.env.production.example`](../api/.env.production.example) · [`.github/workflows/deploy.yml`](../.github/workflows/deploy.yml) · [`.github/workflows/build-mobile.yml`](../.github/workflows/build-mobile.yml)

---

## 一、先看懂两张全景图（对标企业常见上线架构）

### 图 1 · 线上运行时架构（用户手机点开你的域名后，流量怎么走？）

```mermaid
flowchart TB
  Phone["用户手机（H5 浏览器 / Android APK / iOS IPA）"]

  Phone -->|"1. 访问 https://你的域名"| DNS["阿里云 DNS 解析（A 记录 → 服务器公网 IP）"]
  DNS --> Caddy["Caddy 反向代理（80/443 端口 · 自动免费 HTTPS）"]

  subgraph ECS["阿里云服务器（¥99 2C2G + 4G Swap / 或 2C4G）"]
    Caddy -->|"静态网页 / 与 /assets/*"| WebDist["H5 静态文件（web/dist · zstd/gzip 压缩）"]
    Caddy -->|"/api/chat/stream（关闭代理缓冲）"| API["FastAPI 容器（uvicorn :8000）"]
    Caddy -->|"/api/* 常规业务接口"| API
    API <-->|"读写业务数据"| DB[("SQLite WAL（¥99 省内存默认）<br/>或 Postgres 16（2C4G+ 可选）")]
    API <-->|"限流 / 进度 / 任务入队"| Redis[("Redis 7（限 64MB 内存）")]
    Redis -->|"ARQ 异步消费 task_id"| Worker["独立 FormCheck Worker 容器<br/>（纯 CPU PyTorch + YOLO + FFmpeg）"]
    Worker <-->|"写回指标与 AI 诊断"| DB
  end

  Phone -->|"2. 大视频直传 Presigned PUT（不经 API 带宽）"| OSS[("阿里云 OSS（40GB ¥9/年）<br/>动作图 / 轨迹成片 / 7天自动删原片")]
  Worker <-->|"下载原片 / 回传成片"| OSS
  API -->|"问答 / 排课 / 复盘 / 识图"| LLM["大模型 API（DeepSeek / 豆包方舟）"]
  API -.->|"Trace / Token 成本观测"| Langfuse["Langfuse Cloud（免费 50k/月）"]
```

### 图 2 · 企业级 CI/CD 自动发布全流程（你的理解对照验证）

```mermaid
flowchart LR
  Dev["你的电脑<br/>改完代码本地验好"] -->|"git tag v1.0.1<br/>git push --tags<br/>（或 GitHub 点 Run）"| GH["GitHub 仓库"]

  subgraph GHA["GitHub Actions 云端免费临时机（CI 门禁 & 编译）"]
    GH --> Build["1. 编译前端 H5<br/>tsc -b + vite build"]
    Build --> Test["2. 跑后端 L0 单测门禁<br/>pytest（0 Token，失败即阻断）"]
  end

  subgraph CD["自动发布到阿里云（CD）"]
    Test -->|"门禁全绿才放行"| SCP["3. SCP 上传前端 web/dist<br/>原子替换目录（零半残页）"]
    SCP --> SSH["4. SSH 登录阿里云<br/>git pull + docker compose up -d --build"]
    SSH --> Check["5. 自动健康检查<br/>curl https://你的域名/api/health"]
    Check --> Live["手机刷新 1 分钟见新版！"]
  end

  GH -.->|"仅发大版本/新插件时<br/>手动触发 build-mobile.yml"| App["云端出 Android APK / iOS IPA<br/>（原生壳按需重打，不随每次提交重打）"]
```

> **把 CI/CD 彻底讲透（5 秒核对你的理解）**：
> - **CI（持续集成）**：你 `push` Tag 或点发布按钮后，GitHub 免费借你一台云端 Linux 临时机，自动帮你跑 `tsc + vite build` 和后端单测——**代码编译不过或单测挂了直接拦住，绝不污染线上**（也不占用你 2 核阿里云的 CPU）。
> - **CD（持续部署）**：门禁全绿后，同一台云端临时机用你配置好的 SSH 密钥自动连上你的阿里云 IP，把新打包好的网页推上去原子替换，并让服务器重启新版 Docker 容器 + 跑一次 `/api/health` 确认活着。
> - **为什么是发布到「服务器 IP」，手机却访问「域名」？** 因为 DNS 早就把 `你的域名 → 阿里云公网 IP` 绑好了，Caddy 守在服务器的 `80/443` 端口自动签好 HTTPS 证书，所以发到服务器 = 域名立刻生效！

---

## 二、6 步傻瓜式上线实操清单（照顺序勾选执行即可）

### 第 1 步 · 阿里云采购（总计约 ¥128～¥238 / 年）

1. **买服务器（二选一）**：
   - **¥99/年 极限省钱版**：阿里云搜「**99 计划**」→ **ECS 经济型 e 实例（2 核 2G · 3M 带宽 · 40G 盘，续费同价）**；
   - **¥199～299/年 舒心版**：阿里云 **轻量应用服务器 2 核 4G（200M 峰值带宽）**（有企业认证可抢 ECS u1 2C4G 5M ¥199 续费同价）。
   - **下单选项**：地域选离你最近的大陆节点（如 **华东 1 杭州**），系统镜像选 **Ubuntu 24.04 LTS**，登录凭证设好 root 密码（或 SSH 密钥）。
2. **买对象存储 OSS（¥9/年）**：
   - 阿里云搜 **「OSS 标准存储（本地冗余）40GB 资源包」** 下单；
   - 进 OSS 控制台 → **创建 Bucket**：地域选**和服务器完全一致**（如杭州），读写权限选 **公共读**（便于 H5 展示动作图与回放视频，所有用户视频均用不可猜测 UUID 路径隔离）。
3. **买域名（¥15～35/年）**：
   - 阿里云「域名注册」选个便宜后缀（`.top / .cn / .xyz`）。
4. **立刻提交 ICP 备案（¥0 免费，最耗时最先交！）**：
   - 阿里云后台搜「ICP 备案」→ 按指引手机刷脸填个人备案（服务内容写个人训练记录工具/博客即可），提交后约 **7～15 天**通过。
   - **小贴士**：备案通过前，域名解析的 80/443 端口会被阿里云拦截；但你可以先做完下面第 2～4 步，或者临时用 `http://你的公网IP` 联调！

> **知识点 · 为什么服务器和 OSS 最好选同一地域？**  
> 同地域物理距离近、延迟极低，且阿里云内网互通；后面若进一步拆分内网拉片/公网直传双 Endpoint，同地域内网下行流量完全免费。

> **知识点 · 为什么不用单独买云 Redis 和云 RDS 数据库？**  
> 云厂商托管的 Redis 和 Postgres 动辄几百到上千元/年；个人及少数人使用，全部用 [`docker-compose.prod.yml`](../docker-compose.prod.yml) 跑在同一台阿里云 ECS 的 Docker 内网容器里即可，**全部 ¥0 免费**！
> - **Redis**：同机 `redis:7-alpine` 容器，常驻内存仅 ~20MB（硬限 64MB）；
> - **数据库选型（SQLite vs Postgres）**：买 **¥99 `2C2G`** 默认直接用 **SQLite WAL**（0 额外内存开销，把珍贵内存留给 FormCheck 视觉推理，且备份只需拷一个 `gym.db` 文件）；若买 **`2C4G+`** 或后续用户增多，启动时加 `--profile postgres` 即可零代码改切同机免费 **Postgres 16** 容器。

> **安全上线前自检（必核 4 项）**：  
> 1. `api/.env` 中 `APP_ENV=prod` 及 `JWT_SECRET`（≥32B）、`APP_TOKEN`、`ADMIN_PASSWORD`、`CORS_ORIGINS` 已全部替换（严禁留默认值上线）；  
> 2. 上线前 `.py` 安全与并发加固（生产密钥拒绝启动、阿里云 OSS `boto3` 签名/CRC32 适配、`submit` 文件大小校验与 `form-check/raw/` 路径对齐、登录防爆破限流等，详单见 [`项目地图.md`](项目地图.md) §11）已于 2026-12-27 全量落地；上线前只需核对关键依赖版本已锁定；  
> 3. 切通阿里云 OSS 后先跑一遍真实冒烟 3 条：`put_object`、浏览器 Presigned `PUT` 上传、Worker 下载；  
> 4. 正式访问一律走 `https://你的域名`（Caddy 自动 TLS），公网安全组严禁放行 `8000 / 6379 / 5432`。

---

### 第 2 步 · 阿里云安全组 + DNS 解析 + OSS 配置（10 分钟）

1. **放行服务器防火墙（安全组）**：
   - 进 ECS 控制台 → 实例 → **安全组 → 配置规则 → 入方向**，确保放行 3 个端口：
     - `22`（SSH 登录 & CI/CD 用）
     - `80`（HTTP 自动跳转 HTTPS & Let's Encrypt 证书验证用）
     - `443`（HTTPS 正式访问）
   - **切记不要对外开放 `8000`、`6379`（Redis）、`5432`（Postgres）！**（全部关在 Docker 内网里，防止公网扫描器扫 Redis 挖矿！）
2. **配置域名 DNS 解析**：
   - 进阿里云「云解析 DNS」→ 选中你的域名 → 添加 1 条 **A 记录**：
     - 主机记录：`gym`（最终访问 `https://gym.你的域名.com`，或填 `@` 直接用主域名）
     - 记录值：填你的**阿里云服务器公网 IP**。
3. **配置 OSS（3 件事，缺一不可）**：
   - **① 创建 RAM 子账号拿 Key（最小权限原则，绝不用主账号 Key！）**：进阿里云 RAM 访问控制 → 新建用户（勾选 OpenAPI 调用）→ 仅授予 `AliyunOSSFullAccess`（或限定该 Bucket 读写权限）→ 记下 `AccessKeyId` 与 `AccessKeySecret`。
   - **② 配置跨域 CORS（否则手机上传 FormCheck 视频会被浏览器拦截！）**：进你的 Bucket → 数据安全 → 跨域设置 → 创建规则：
     - 来源：`*`（或填 `https://你的域名` + `capacitor://localhost` + `https://localhost`）
     - 允许 Methods：勾选 `GET`、`PUT`、`HEAD`、`POST`
     - 允许 Headers：`*`
     - 暴露 Headers：`ETag`
   - **③ 配置 7 天原片自动清理（省钱！）**：进你的 Bucket → 数据管理 → 生命周期 → 创建规则 → 按前缀匹配 `form-check/raw/` → 勾选「过期删除对象：7 天」（*注意：需先在回家落地 `docs/31` P1-1 将原片上传 Key 对齐为 `form-check/raw/{uid}/{task_id}/source.*`，确保不误删成片*）。
   - **④ 消费预警**：进阿里云费用中心 → 预警管理，给 OSS 设个 `¥10/月` 短信预警，彻底安心。

> **知识点 · 为什么绝不能把 Redis `6379` 暴露到公网？**  
> 公网每分钟都有自动化爬虫扫描 6379 端口，无密码 Redis 一旦暴露，几分钟就会被植入挖矿木马。我们用 Docker Compose 内网隔离，宿主机只开 22/80/443，是企业级最小暴露面安全规范。

---

### 第 3 步 · 服务器一次性初始化（SSH 连上去贴 5 条命令，仅首次做！）

在自己电脑终端执行 `ssh root@你的公网IP` 登进 Ubuntu 服务器，按顺序贴：

#### 3.1 开启 4GB Swap（¥99 2C2G 必做！防止 YOLO 推理 OOM 死机）
```bash
fallocate -l 4G /swapfile
chmod 600 /swapfile
mkswap /swapfile
swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab
free -h   # 看到 Swap 4.0Gi 即成功
```

#### 3.2 安装 Docker 与 Docker Compose
```bash
curl -fsSL https://get.docker.com | sh -s -- --mirror Aliyun
systemctl enable --now docker
docker compose version   # 打印出 v2.x 即成功
```

#### 3.3 配置 Docker 国内镜像加速（防拉 `caddy` / `redis` / `python` 镜像超时）
```bash
mkdir -p /etc/docker
cat <<'EOF' > /etc/docker/daemon.json
{
  "registry-mirrors": [
    "https://docker.m.daocloud.io",
    "https://docker.1ms.run"
  ]
}
EOF
systemctl daemon-reload && systemctl restart docker
```

#### 3.4 拉代码并准备生产 `.env`
```bash
mkdir -p /opt && cd /opt
git clone https://github.com/你的用户名/Gym_coach.git gym-coach
cd /opt/gym-coach

# 复制生产环境变量模板并填写真实密钥
cp api/.env.production.example api/.env
# 生成强随机密钥（复制输出填进 api/.env 的 JWT_SECRET / APP_TOKEN）
openssl rand -hex 32
openssl rand -hex 24

nano api/.env   # 填入你的密钥、OSS Key、DeepSeek/豆包 Key、CORS_ORIGINS 域名，Ctrl+O 保存，Ctrl+X 退出
```

#### 3.5 为 GitHub Actions 生成专用 SSH 免密登录密钥
```bash
ssh-keygen -t ed25519 -C "github-actions-deploy" -f ~/.ssh/gha_deploy -N ""
cat ~/.ssh/gha_deploy.pub >> ~/.ssh/authorized_keys
chmod 600 ~/.ssh/authorized_keys
cat ~/.ssh/gha_deploy   # ← 把打印出来的完整私钥复制下来，马上贴到 GitHub Secrets！
```

> **知识点 · 什么是 Swap & 为什么容器都要配 `max-size: 10m` 日志轮转？**  
> - **Swap** 用高速 SSD 借 4GB 给内存做安全垫，平时不占速度，视频分析内存瞬间冲高时宁可慢几秒也绝不触发 Linux OOM Killer 把进程强杀；
> - **日志轮转**：Docker 默认日志无限增长，跑半年能把 40GB 系统盘写爆导致数据库损坏；我们在 [`docker-compose.prod.yml`](../docker-compose.prod.yml) 里对每个容器统一锁死 `max-size: 10m × max-file: 3`，彻底根治满盘事故。

---

### 第 4 步 · 同步本地动作库数据与静态素材（仅首次开服做）

1. **同步本地动作库与计划模板数据（走你已有的整库快照脚本！）**：
   - 在你本机 `api/` 目录导出快照：`.\.venv\Scripts\python.exe scripts/export_db_snapshot.py`（生成 `api/assets/snapshot/db_snapshot.json`），或直接把本机 `api/data/gym.db` 用 `scp` 传到服务器的 `/opt/gym-coach/api/data/gym.db`（最简单粗暴，几秒搞定！）：
     ```powershell
     scp e:\项目文件\gym-coach\Gym_coach\api\data\gym.db root@你的公网IP:/opt/gym-coach/api/data/gym.db
     ```
2. **同步本地动作示范图/视频到阿里云 OSS**：
   - 下载阿里云官方图形化工具 **ossbrowser**（登录你刚建的 RAM 子账号 Key），把本机 `api/static/exercises/` 和 `api/static/plans/` 整个文件夹拖进 OSS Bucket 根目录（保持 `exercises/...`、`plans/...` 路径结构不变）。

---

### 第 5 步 · 配置 GitHub Secrets 并触发第一次全自动 CI/CD 上线！

1. 打开你的 GitHub 仓库 → **Settings → Secrets and variables → Actions → New repository secret**，只需配 **4 个 Secret**：
   | Secret 名 | 填什么 |
   |---|---|
   | `ALIYUN_HOST` | 你的阿里云服务器公网 IP（如 `47.99.x.x`） |
   | `ALIYUN_USER` | `root` |
   | `ALIYUN_SSH_KEY` | 第 3.5 步 `cat ~/.ssh/gha_deploy` 复制的完整私钥（含 `-----BEGIN...` 与 `-----END...`） |
   | `APP_DOMAIN` | 你的正式域名（如 `gym.example.com`；**若备案还没下来想先用 IP 试跑，就先填 `:80`**） |

2. **亲手体验第一次 CI/CD 自动上线！**
   - 方式 A（推荐 · 发版仪式感）：在本地提交代码后打个版本标签推送：
     ```bash
     git tag v1.0.0
     git push origin v1.0.0
     ```
   - 方式 B（随时一键点）：打开 GitHub 仓库 → **Actions** → 左侧选 **Deploy Production (Aliyun)** → 点右上角 **Run workflow**（首次部署会自动一起构建 `api + worker + redis + caddy`，大概 5～8 分钟；之后日常更新仅重打 `api` 和推送前端，**1～2 分钟搞定**！）。
3. 看着 GitHub Actions 一步步变绿，完成后在手机浏览器输入 `https://你的域名`（未备案临时用 `http://你的公网IP`）——**你的个人 AI 健身教练正式上线了！**

---

### 第 6 步 · 打第一版 Android APK / iOS IPA 装进手机（随时可做）

1. 打开 GitHub → **Actions** → 左侧选 **`Build Mobile`**（[`build-mobile.yml`](../.github/workflows/build-mobile.yml)）；
2. 点 **Run workflow** → `api_base` 填入 `https://你的域名`（末尾不加 `/`）→ 等 ~6 分钟下载构建产物：
   - **安卓手机**：直接下载 `GymCoach-android-debug` 里的 `.apk` 发微信/传手机安装即可！
   - **iPhone**：下载 `GymCoach-ios-unsigned.ipa`，在 Windows 电脑用免费工具 **Sideloadly** 或 **SideStore** 插数据线签进手机（免费自签 7 天无线续签，本地组间倒计时通知、震动、相册分享全可用）。

---

## 三、这套上线方案里藏着哪些「企业级运维 & 面试加分点」？

以后写简历或面试被问到「**你是怎么把项目上线的？遇到或预防了哪些生产问题？**」，直接按下面 6 条讲，含金量拉满：

1. **反向代理与 SSE 流式禁缓冲（[`deploy/Caddyfile`](../deploy/Caddyfile)）**：普通 Nginx/Caddy 默认缓冲上游响应，会把 AI 对话的 SSE 逐字流式憋成 10 秒后整包吐出；专门对 `/api/chat/stream` 配 `flush_interval -1` 透传实时流，并对 `/assets/*` 设一年不可变长缓存、对 `/index.html` 与 `sw.js` 禁缓存防 PWA 旧版锁死。
2. **重计算进程与 Web 服务物理镜像分离（[`Dockerfile`](../api/Dockerfile) vs [`Dockerfile.worker`](../api/Dockerfile.worker)）**：主 API 镜像不装 PyTorch/OpenCV（秒级构建、低内存）；视觉推理拆成独立 ARQ Worker 容器并锁定 `OMP_NUM_THREADS=2` 与 `mem_limit`，发版 API 时默认不重打 1GB+ CV 镜像，发布耗时从 8 分钟压到 1～2 分钟。
3. **小内存低成本抗 OOM 治理（[`docker-compose.prod.yml`](../docker-compose.prod.yml)）**：2C2G 机器用 `4GB Swap + SQLite WAL + Redis 64MB LRU + 容器 mem_limit + 日志 10m×3 轮转 + CI 自动 prune 悬空镜像`，把个人全栈月运维成本压到 **¥10/月** 且稳跑视频 CV 推理。
4. **对象存储 Presigned PUT 直传 + 生命周期治理**：手机百兆视频不经业务服务器带宽，直接签名直传阿里云 OSS，并配 `form-check/raw/` 7 天自动过期清理与 RAM 最小权限子账号隔离。
5. **CI/CD 质量门禁 + 原子切流 + 冒烟健康检查（[`deploy.yml`](../.github/workflows/deploy.yml)）**：发版前先跑前端 `tsc + vite build` 与后端 0 Token `pytest` L0 门禁；前端采用 `web-dist-next → mv 原子替换` 避免发布瞬间用户读到半残文件；容器重启后自动轮询 `/api/health` + 公网 HTTPS 冒烟确认。
6. **多端双轨发布策略**：Web H5 / 服务端走高频自动化 CI/CD，原生壳（Capacitor APK/IPA）走独立按需云端构建，既保证热迭代效率又省去 macOS Runner 昂贵构建成本。

---

## 四、常见排障 3 条急救命令（留着备用）

登进服务器 `/opt/gym-coach` 目录后：
```bash
# 1. 看所有容器是否都在 healthy/running 状态
docker compose -f docker-compose.prod.yml ps

# 2. 实时看后端或 FormCheck Worker 报错日志
docker compose -f docker-compose.prod.yml logs -f --tail=100 api
docker compose -f docker-compose.prod.yml logs -f --tail=100 worker

# 3. 看服务器内存、Swap 和硬盘剩余空间
free -h && df -h
```
