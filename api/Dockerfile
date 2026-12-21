# Gym Coach API — 独立部署轻量镜像（不含 studio/faster-whisper）
FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# 先只拷 pyproject，利用层缓存；从 project.dependencies 安装，不装 [studio]
COPY pyproject.toml ./
RUN pip install --upgrade pip && python -c "import tomllib, subprocess, sys; deps = tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']; subprocess.check_call([sys.executable, '-m', 'pip', 'install', *deps])"

COPY app ./app
COPY assets ./assets

# 运行期会 mkdir 本地 static 子目录；媒体建议切 STORAGE_BACKEND=s3
RUN mkdir -p data static/exercises static/plans static/studio

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
