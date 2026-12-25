"""统一公共资源存储：默认本地 static/；可选 S3 兼容（Cloudflare R2 / OSS）。"""

from __future__ import annotations

import mimetypes
import shutil
import tempfile
import time
from pathlib import Path

from app.config import settings

_API_ROOT = Path(__file__).resolve().parents[2]
_STATIC_ROOT = _API_ROOT / "static"


def form_check_temp_dir() -> Path:
    """Dedicated temp folder for FormCheck scratch files (never pollutes api/ root)."""
    sys_tmp = Path(tempfile.gettempdir()).resolve()
    api_root = _API_ROOT.resolve()
    if sys_tmp == api_root or api_root in sys_tmp.parents:
        base = api_root / "data" / "tmp_fc"
    else:
        base = sys_tmp / "gym_fc_tmp"
    base.mkdir(parents=True, exist_ok=True)
    return base


def cleanup_stale_temp_files(max_age_sec: int = 3600) -> int:
    """Remove leftover FormCheck temp files older than max_age_sec."""
    root = form_check_temp_dir()
    cutoff = time.time() - max(0, int(max_age_sec))
    removed = 0
    for item in root.iterdir():
        if not item.is_file():
            continue
        try:
            if item.stat().st_mtime <= cutoff:
                item.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue
    return removed


def storage_backend() -> str:
    return (settings.storage_backend or "local").strip().lower()


def local_path_for(key: str) -> Path:
    key = _clean_key(key)
    return _STATIC_ROOT / key


def public_url_for(key: str) -> str:
    key = _clean_key(key)
    if storage_backend() == "s3":
        base = (settings.s3_public_base_url or "").rstrip("/")
        if not base:
            raise RuntimeError("S3_PUBLIC_BASE_URL 未配置")
        return f"{base}/{key}"
    return f"/static/{key}"


def _clean_key(key: str) -> str:
    key = key.lstrip("/").replace("\\", "/")
    if ".." in key.split("/"):
        raise ValueError("非法 key")
    return key


def _s3_client():
    try:
        import boto3
    except ImportError as e:
        raise RuntimeError("STORAGE_BACKEND=s3 需要安装 boto3：pip install boto3") from e

    if not settings.s3_bucket_name:
        raise RuntimeError("S3_BUCKET_NAME 未配置")
    if not settings.s3_endpoint_url:
        raise RuntimeError("S3_ENDPOINT_URL 未配置")

    return boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint_url,
        aws_access_key_id=settings.s3_access_key_id or None,
        aws_secret_access_key=settings.s3_secret_access_key or None,
        region_name=settings.s3_region or "auto",
    )


def save_public_asset(data: bytes, key: str, content_type: str) -> str:
    """写入公共可读资源，返回可给 H5 / 后台直接用的 URL。

    key 例：plans/three-split-classic/cover_abc.jpg
    """
    key = _clean_key(key)

    backend = storage_backend()
    if backend == "s3":
        return _save_s3(data, key, content_type)
    return _save_local(data, key)


def save_public_file(src_path: Path, key: str, content_type: str) -> str:
    """Stream-upload a local file into public storage (avoids reading big MP4s into RAM)."""
    key = _clean_key(key)
    ctype = content_type or mimetypes.guess_type(key)[0] or "application/octet-stream"
    if storage_backend() == "s3":
        client = _s3_client()
        client.upload_file(
            str(src_path),
            settings.s3_bucket_name,
            key,
            ExtraArgs={"ContentType": ctype},
        )
        return public_url_for(key)
    dest = _STATIC_ROOT / key
    dest.parent.mkdir(parents=True, exist_ok=True)
    if src_path.resolve() != dest.resolve():
        shutil.copyfile(src_path, dest)
    return f"/static/{key}"


def _save_local(data: bytes, key: str) -> str:
    dest = _STATIC_ROOT / key
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return f"/static/{key}"


def _save_s3(data: bytes, key: str, content_type: str) -> str:
    client = _s3_client()
    client.put_object(
        Bucket=settings.s3_bucket_name,
        Key=key,
        Body=data,
        ContentType=content_type or mimetypes.guess_type(key)[0] or "application/octet-stream",
    )
    base = (settings.s3_public_base_url or "").rstrip("/")
    if not base:
        raise RuntimeError("S3_PUBLIC_BASE_URL 未配置")
    return f"{base}/{key}"


def object_exists(key: str) -> bool:
    key = _clean_key(key)
    if storage_backend() == "s3":
        client = _s3_client()
        try:
            client.head_object(Bucket=settings.s3_bucket_name, Key=key)
            return True
        except Exception:  # noqa: BLE001
            return False
    return local_path_for(key).is_file()


def object_size(key: str) -> int:
    key = _clean_key(key)
    if storage_backend() == "s3":
        client = _s3_client()
        head = client.head_object(Bucket=settings.s3_bucket_name, Key=key)
        return int(head.get("ContentLength") or 0)
    path = local_path_for(key)
    return path.stat().st_size if path.is_file() else 0


def write_object_stream(key: str, chunks, *, max_bytes: int) -> int:
    """Stream-write an object. Raises ValueError if size exceeds max_bytes."""
    key = _clean_key(key)
    written = 0
    if storage_backend() == "s3":
        buf = bytearray()
        for chunk in chunks:
            if not chunk:
                continue
            written += len(chunk)
            if written > max_bytes:
                raise ValueError("文件超过大小上限")
            buf.extend(chunk)
        _save_s3(bytes(buf), key, mimetypes.guess_type(key)[0] or "application/octet-stream")
        return written

    dest = local_path_for(key)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    try:
        with tmp.open("wb") as fh:
            for chunk in chunks:
                if not chunk:
                    continue
                written += len(chunk)
                if written > max_bytes:
                    raise ValueError("文件超过大小上限")
                fh.write(chunk)
        tmp.replace(dest)
    except Exception:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        raise
    return written


async def write_object_async_stream(key: str, stream, *, max_bytes: int) -> int:
    """Async chunked stream write directly to disk/temp (never buffers 300MB in RAM)."""
    key = _clean_key(key)
    written = 0
    if storage_backend() == "s3":
        fd, raw = tempfile.mkstemp(prefix="fc_up_", suffix=".bin", dir=str(form_check_temp_dir()))
        tmp = Path(raw)
        try:
            import os

            os.close(fd)
            with tmp.open("wb") as fh:
                async for chunk in stream:
                    if not chunk:
                        continue
                    written += len(chunk)
                    if written > max_bytes:
                        raise ValueError("文件超过大小上限")
                    fh.write(chunk)
            save_public_file(tmp, key, mimetypes.guess_type(key)[0] or "application/octet-stream")
            return written
        finally:
            tmp.unlink(missing_ok=True)

    dest = local_path_for(key)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    try:
        with tmp.open("wb") as fh:
            async for chunk in stream:
                if not chunk:
                    continue
                written += len(chunk)
                if written > max_bytes:
                    raise ValueError("文件超过大小上限")
                fh.write(chunk)
        tmp.replace(dest)
    except Exception:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        raise
    return written


def download_to_temp(key: str, *, suffix: str = "") -> Path:
    key = _clean_key(key)
    suffix = suffix or Path(key).suffix or ".bin"
    fd, raw = tempfile.mkstemp(prefix="gym-fc-", suffix=suffix, dir=str(form_check_temp_dir()))
    path = Path(raw)
    try:
        import os

        os.close(fd)
        if storage_backend() == "s3":
            client = _s3_client()
            client.download_file(settings.s3_bucket_name, key, str(path))
        else:
            src = local_path_for(key)
            if not src.is_file():
                raise FileNotFoundError(key)
            shutil.copyfile(src, path)
        return path
    except Exception:
        path.unlink(missing_ok=True)
        raise


def delete_object(key: str) -> None:
    if not key:
        return
    key = _clean_key(key)
    if storage_backend() == "s3":
        try:
            _s3_client().delete_object(Bucket=settings.s3_bucket_name, Key=key)
        except Exception:  # noqa: BLE001
            return
        return
    path = local_path_for(key)
    path.unlink(missing_ok=True)
    # 清理 FormCheck 每任务 UUID 空目录，避免删除后残留大量空文件夹
    if key.startswith("form-check/"):
        fc_root = (_STATIC_ROOT / "form-check").resolve()
        parent = path.parent.resolve()
        if parent != fc_root and fc_root in parent.parents and parent.parent != fc_root:
            try:
                parent.rmdir()
            except OSError:
                pass


def create_presigned_put_url(
    key: str,
    *,
    content_type: str,
    expires_sec: int = 900,
    upload_token: str | None = None,
) -> dict:
    """Return client PUT target. local backend uses the API mock upload endpoint."""
    key = _clean_key(key)
    if storage_backend() == "s3":
        client = _s3_client()
        url = client.generate_presigned_url(
            "put_object",
            Params={
                "Bucket": settings.s3_bucket_name,
                "Key": key,
                "ContentType": content_type or "application/octet-stream",
            },
            ExpiresIn=max(60, int(expires_sec)),
        )
        return {
            "upload_url": url,
            "upload_headers": {"Content-Type": content_type or "application/octet-stream"},
        }
    token = upload_token or key
    return {
        "upload_url": f"/api/form-check/local-upload/{token}",
        "upload_headers": {"Content-Type": content_type or "application/octet-stream"},
    }
