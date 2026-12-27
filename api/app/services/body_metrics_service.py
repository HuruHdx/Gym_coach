"""C1 · 身体围度 / 目标体重 / 体脂落库与按需 AI 回流服务。"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session, col, select

from app.models import BodyMeasurement, Profile, utcnow
from app.schemas import (
    BodyMeasurementCreate,
    BodyMeasurementOut,
    BodyMetricsImportIn,
    BodyMetricsOut,
)
from app.time_utils import utc_iso

CIRCUMFERENCE_KEYS: tuple[str, ...] = (
    "neck",
    "arm_left",
    "arm_right",
    "hip",
    "calf_left",
    "calf_right",
    "shoulder",
    "chest",
    "waist",
    "thigh_left",
    "thigh_right",
)
CIRCUMFERENCE_KEY_SET = frozenset(CIRCUMFERENCE_KEYS)
FRESHNESS_TTL_DAYS = 30


def _normalize_measurements(raw: Any, *, strict: bool = True) -> dict[str, float]:
    """校验并清洗围度字典：键名白名单 + 0 < cm <= 300。"""
    if raw is None:
        return {}
    if isinstance(raw, str):
        text = raw.strip()
        if not text or text in ("{}", "null"):
            return {}
        try:
            raw = json.loads(text)
        except json.JSONDecodeError:
            return {}
    if not isinstance(raw, dict):
        if strict:
            raise HTTPException(status_code=422, detail="measurements 必须为对象")
        return {}

    out: dict[str, float] = {}
    for k, v in raw.items():
        key = str(k).strip()
        if key not in CIRCUMFERENCE_KEY_SET:
            if strict:
                raise HTTPException(status_code=422, detail=f"不支持的围度字段：{key}")
            continue
        if v is None:
            continue
        try:
            num = float(v)
        except (TypeError, ValueError):
            if strict:
                raise HTTPException(status_code=422, detail=f"{key} 必须为有效数字") from None
            continue
        if not math.isfinite(num) or num <= 0 or num > 300:
            if strict:
                raise HTTPException(status_code=422, detail=f"{key} 范围需在 0～300 cm 之间")
            continue
        out[key] = round(num, 1)
    return out


def _to_naive_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return utcnow()
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _parse_iso_utc(raw: str | None) -> datetime:
    if not raw or not str(raw).strip():
        return utcnow()
    try:
        dt = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
        return _to_naive_utc(dt)
    except ValueError:
        return utcnow()


def _row_to_out(row: BodyMeasurement) -> BodyMeasurementOut:
    return BodyMeasurementOut(
        id=row.id or 0,
        measured_at=utc_iso(row.measured_at) or row.measured_at.isoformat() + "Z",
        body_fat_pct=row.body_fat_pct,
        body_fat_source=row.body_fat_source,
        measurements=_normalize_measurements(row.measurements_json, strict=False),
        created_at=utc_iso(row.created_at) or row.created_at.isoformat() + "Z",
    )


def get_body_metrics(session: Session, uid: int, *, limit: int = 60) -> BodyMetricsOut:
    """读取身体目标与快照列表；latest_measurements 按 11 键做 Last-Non-Null Merge。"""
    lim = max(1, min(int(limit), 200))
    profile = session.exec(select(Profile).where(Profile.user_id == uid)).first()
    target_w = getattr(profile, "target_weight_kg", None) if profile else None

    scan_limit = max(lim, 200)
    rows = list(
        session.exec(
            select(BodyMeasurement)
            .where(BodyMeasurement.user_id == uid)
            .order_by(col(BodyMeasurement.measured_at).desc(), col(BodyMeasurement.id).desc())
            .limit(scan_limit)
        ).all()
    )

    latest_bf: float | None = None
    latest_bf_source: str | None = None
    latest_measures: dict[str, float] = {}

    for row in rows:
        if latest_bf is None and row.body_fat_pct is not None:
            latest_bf = float(row.body_fat_pct)
            latest_bf_source = row.body_fat_source or "manual"
        parsed = _normalize_measurements(row.measurements_json, strict=False)
        for k, v in parsed.items():
            if k not in latest_measures:
                latest_measures[k] = v
        if latest_bf is not None and len(latest_measures) >= len(CIRCUMFERENCE_KEYS):
            break

    return BodyMetricsOut(
        target_weight_kg=target_w,
        latest_body_fat_pct=latest_bf,
        latest_body_fat_source=latest_bf_source,
        latest_measurements=latest_measures,
        items=[_row_to_out(r) for r in rows[:lim]],
    )


def create_body_measurement(
    session: Session,
    uid: int,
    body: BodyMeasurementCreate,
) -> BodyMeasurementOut:
    measures = _normalize_measurements(body.measurements, strict=True)
    bf = round(float(body.body_fat_pct), 1) if body.body_fat_pct is not None else None
    if bf is None and not measures:
        raise HTTPException(status_code=422, detail="请至少填写体脂率或一项围度")
    bf_source = body.body_fat_source if bf is not None else None
    if bf is not None and bf_source is None:
        bf_source = "manual"

    row = BodyMeasurement(
        user_id=uid,
        measured_at=_to_naive_utc(body.measured_at),
        body_fat_pct=bf,
        body_fat_source=bf_source,
        measurements_json=measures,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return _row_to_out(row)


def delete_body_measurement(session: Session, uid: int, measurement_id: int) -> None:
    row = session.get(BodyMeasurement, measurement_id)
    if not row or row.user_id != uid:
        raise HTTPException(status_code=404, detail="身体记录不存在")
    session.delete(row)
    session.commit()


def import_body_metrics(
    session: Session,
    uid: int,
    body: BodyMetricsImportIn,
) -> BodyMetricsOut:
    """一次性迁移本地旧 bodyMetricsStore 数据（按时间戳聚合去重，幂等可重入）。"""
    profile = session.exec(select(Profile).where(Profile.user_id == uid)).first()
    if (
        profile is not None
        and body.target_weight_kg is not None
        and getattr(profile, "target_weight_kg", None) is None
    ):
        profile.target_weight_kg = round(float(body.target_weight_kg), 1)
        profile.updated_at = utcnow()
        session.add(profile)

    existing_rows = list(
        session.exec(
            select(BodyMeasurement).where(BodyMeasurement.user_id == uid).limit(300)
        ).all()
    )
    existing_stamps = {
        r.measured_at.replace(microsecond=0) for r in existing_rows if r.measured_at is not None
    }

    # 按秒聚合老 entries 为快照
    buckets: dict[datetime, dict[str, Any]] = {}
    has_bf_entry = False
    for entry in (body.entries or [])[:200]:
        key = str(entry.key or "").strip()
        try:
            val = float(entry.value)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(val):
            continue
        stamp = _parse_iso_utc(entry.recorded_at).replace(microsecond=0)
        if stamp in existing_stamps:
            continue
        slot = buckets.setdefault(stamp, {"body_fat_pct": None, "body_fat_source": None, "measurements": {}})
        if key == "body_fat":
            if 3.0 <= val <= 69.0:
                slot["body_fat_pct"] = round(val, 1)
                slot["body_fat_source"] = "navy" if body.body_fat_estimated else "manual"
                has_bf_entry = True
        elif key in CIRCUMFERENCE_KEY_SET and 0 < val <= 300:
            slot["measurements"][key] = round(val, 1)

    for stamp in sorted(buckets.keys()):
        slot = buckets[stamp]
        if slot["body_fat_pct"] is None and not slot["measurements"]:
            continue
        session.add(
            BodyMeasurement(
                user_id=uid,
                measured_at=stamp,
                body_fat_pct=slot["body_fat_pct"],
                body_fat_source=slot["body_fat_source"],
                measurements_json=slot["measurements"],
            )
        )
        existing_stamps.add(stamp)

    # 若本地仅有顶层 bodyFatPct 而无对应 entry，且库里尚无体脂记录，补写一条
    has_existing_bf = any(r.body_fat_pct is not None for r in existing_rows)
    if body.body_fat_pct is not None and not has_bf_entry and not has_existing_bf:
        session.add(
            BodyMeasurement(
                user_id=uid,
                measured_at=utcnow(),
                body_fat_pct=round(float(body.body_fat_pct), 1),
                body_fat_source="navy" if body.body_fat_estimated else "manual",
                measurements_json={},
            )
        )

    session.commit()
    return get_body_metrics(session, uid, limit=60)


def format_body_metrics_for_llm(
    session: Session | None,
    profile: Profile | None,
    *,
    now: datetime | None = None,
    include_target_weight: bool = True,
) -> list[str]:
    """按需生成纯客观事实片段（可选目标体重 + ≤30 天新鲜体脂/腰围）。

    严守 AGENTS.md §9：
    - 未填字段缺省静默（返回空列表，存量评测 Prompt 0 字节变动）；
    - 超 30 天体脂/腰围自动静默降级不传；
    - 其余 10 项围度永不进对话 Prompt。
    """
    if profile is None:
        return []
    parts: list[str] = []
    if include_target_weight:
        target_w = getattr(profile, "target_weight_kg", None)
        if target_w is not None and math.isfinite(float(target_w)) and float(target_w) > 0:
            parts.append(f"目标体重：{float(target_w):g}kg")

    uid = getattr(profile, "user_id", None)
    if session is None or uid is None:
        return parts

    ref_now = _to_naive_utc(now) if now is not None else utcnow()
    rows = list(
        session.exec(
            select(BodyMeasurement)
            .where(BodyMeasurement.user_id == uid)
            .order_by(col(BodyMeasurement.measured_at).desc(), col(BodyMeasurement.id).desc())
            .limit(40)
        ).all()
    )
    if not rows:
        return parts

    # 1. 最近体脂（≤30 天才注入，带天数）
    for row in rows:
        if row.body_fat_pct is None:
            continue
        age_days = max(0, (ref_now - row.measured_at).days)
        if age_days <= FRESHNESS_TTL_DAYS:
            age_label = "今天" if age_days == 0 else f"{age_days}天前"
            parts.append(f"最近体脂：{float(row.body_fat_pct):g}%（{age_label}）")
        break

    # 2. 近期腰围（最新 ≤30 天才注入；有前值则展示趋势 prev→cur）
    waist_points: list[tuple[datetime, float]] = []
    for row in rows:
        parsed = _normalize_measurements(row.measurements_json, strict=False)
        w = parsed.get("waist")
        if w is not None:
            waist_points.append((row.measured_at, w))
            if len(waist_points) >= 2:
                break
    if waist_points:
        latest_ts, latest_waist = waist_points[0]
        age_days = max(0, (ref_now - latest_ts).days)
        if age_days <= FRESHNESS_TTL_DAYS:
            if len(waist_points) >= 2 and abs(waist_points[1][1] - latest_waist) >= 0.05:
                parts.append(f"近期腰围：{waist_points[1][1]:g}→{latest_waist:g}cm")
            else:
                parts.append(f"近期腰围：{latest_waist:g}cm")

    return parts
