# Gym Coach API — 独立部署轻量镜像（不含 studio/faster-whisper/torch）
FROM python:3.11-slim

ARG PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# 先只拷 pyproject，利用层缓存；从 project.dependencies 安装，不装 [studio]/[form_check]
COPY pyproject.toml ./
RUN pip install --upgrade pip -i "${PIP_INDEX_URL}" \
    && python -c "import os, tomllib, subprocess, sys; deps=tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']; subprocess.check_call([sys.executable,'-m','pip','install','-i',os.environ['PIP_INDEX_URL'],*deps])"

COPY app ./app
COPY assets ./assets

# 运行期会 mkdir 本地 static 子目录；媒体建议切 STORAGE_BACKEND=s3
RUN mkdir -p data static/exercises static/plans static/studio static/form-check

EXPOSE 8000

# 启用 --proxy-headers 识别 Caddy 转发的真实客户端 IP（供登录防爆破限流）；配优雅停机防硬切进行中的 SSE 流
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*", "--timeout-graceful-shutdown", "25"]
