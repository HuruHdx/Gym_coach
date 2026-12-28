from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Gym Coach"
    app_env: str = "dev"  # dev | prod（prod 启动强校验密钥与 CORS）
    app_token: str = "dev-token"
    # 用户登录 JWT（HS256）。空则回落到 app_token 派生，生产务必单独配置
    jwt_secret: str = ""
    jwt_expire_days: int = 30
    admin_jwt_expire_hours: int = 12
    database_url: str = "sqlite:///./data/gym.db"
    llm_provider: str = "mock"  # mock | openai_compatible
    llm_api_key: str = ""
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"
    # 多模型分级路由（可选）：问答/闲聊/复盘走表达更自然的模型（如豆包 2.x）；留空则与主模型共用
    llm_chat_api_key: str = ""
    llm_chat_base_url: str = ""
    llm_chat_model: str = ""
    # 异构评测裁判（可选）：进程内试跑与后台跑分用不同家族模型（如千问 qwen3.7-plus）；留空则回落主模型
    eval_judge_api_key: str = ""
    eval_judge_base_url: str = "https://maas.qianwenaiapi.com/compatible-mode/v1"
    eval_judge_model: str = "qwen3.7-plus"
    # 意图改写：暂与主模型共用；换独立小模型时改 intent_rewrite_provider / 后续扩展字段即可
    intent_rewrite_mode: str = "llm"  # rules | llm | hybrid（暂默认纯模型，避开规则误命中）
    intent_rewrite_provider: str = "same"  # same | off（后续可加独立 openai_compatible）
    memory_token_budget: int = 1800
    cors_origins: str = (
        "http://localhost:5173,http://127.0.0.1:5173,"
        "http://localhost:5174,http://127.0.0.1:5174,"
        "capacitor://localhost,https://localhost"
    )
    # App 版本检查（GET /api/app/version；免鉴权，供原生壳强制更新）
    app_min_version: str = "0.1.0"
    app_latest_version: str = "0.1.0"
    app_release_notes: str = ""
    app_download_url: str = ""
    # 后台 gym-admin 登录口令；空则回落到 app_token
    admin_password: str = ""
    # 可选 Redis（家里 Docker 跑实战演练；未配置或断连时自动优雅降级，不阻塞公司机开发）
    redis_url: str = ""
    # 日限额；0 / 负数 = 不限次。白名单用户见 form_check_unlimited_user_ids。
    form_check_daily_quota: int = 5
    # 逗号分隔用户 ID；命中则跳过每日限额扣减（开发测试号）
    form_check_unlimited_user_ids: str = ""
    form_check_queue_limit: int = 20
    # upload-intent / local-upload 硬上限：H5 客户端 300MB，服务端留 10MB 容差
    form_check_intent_max_bytes: int = 310 * 1024 * 1024
    form_check_max_bytes: int = 310 * 1024 * 1024
    # FormCheck 器械无关 VLM 静态姿态观察员（默认关；对 H5 用户无可见开关，复用 VLM_* 凭据）
    form_check_vlm_enabled: bool = False
    # 配了 key 才把同一张图送到 LangSmith；本地 Debug 轨迹始终写库
    langsmith_tracing: bool = False
    langsmith_api_key: str = ""
    langsmith_project: str = "gym-coach"
    # Langfuse Cloud（配了 public/secret key 即自动上报；缺 key 或网络失败静默降级）
    langfuse_tracing: bool = True
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "https://cloud.langfuse.com"
    # 公共资源存储：local（默认写 static/）| s3（Cloudflare R2 / OSS 等）
    storage_backend: str = "local"
    s3_endpoint_url: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_bucket_name: str = ""
    s3_public_base_url: str = ""
    s3_region: str = "auto"
    # 进程内试跑。生产可在 .env 关成 False。连绿次数可单独调。
    eval_live_trial_enabled: bool = True
    eval_trial_repro_runs: int = 1
    eval_trial_fix_runs: int = 2
    # 内容工坊二次视觉校验（豆包等 OpenAI 兼容视觉模型）。默认关闭；未配 key 时跳过，不影响纯字幕流程
    vlm_enabled: bool = False
    vlm_api_key: str = ""
    vlm_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
    vlm_model: str = "doubao-seed-2-1-lite-260915"
    # /coach 多模态拍照输入（模块 A · 企业级可配置参数）
    vision_max_images: int = 3
    vision_max_upload_bytes: int = 5 * 1024 * 1024
    vision_max_edge_px: int = 1280
    vision_min_edge_px: int = 120
    vision_single_timeout_sec: float = 15.0
    vision_batch_timeout_sec: float = 20.0
    vision_cache_ttl_sec: int = 1800
    vision_daily_quota: int = 15
    vision_unlimited_user_ids: str = "1"
    vision_rate_limit_per_min: int = 6
    vision_upload_per_min: int = 12
    # /coach 语音转文字（火山引擎豆包 Seed-ASR 2.0 · 小时版）
    asr_enabled: bool = False
    asr_app_id: str = ""  # 旧版控制台 X-Api-App-Key
    asr_access_key: str = ""  # 旧版控制台 X-Api-Access-Key
    asr_api_key: str = ""  # 新版控制台 X-Api-Key（可选，优先或兼容）
    asr_resource_id: str = "volc.seedasr.sauc.duration"
    asr_ws_url: str = "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_nostream"
    asr_timeout_sec: float = 15.0
    asr_max_audio_sec: int = 62  # 前端 60s + 2s 容差
    asr_max_upload_bytes: int = 2_600_000  # ≈62s 16k/16bit mono WAV
    asr_rate_limit_per_min: int = 15
    asr_daily_quota: int = 60  # <=0 不限
    asr_unlimited_user_ids: str = "1"
    # 本机 ffmpeg 绝对路径（可选）。IDE 旧终端 PATH 未刷新时优先读这里，避免找不到 ffmpeg
    ffmpeg_bin: str = ""


settings = Settings()
