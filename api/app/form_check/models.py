from __future__ import annotations

from typing import Any, Optional
from uuid import uuid4

from pydantic import NaiveDatetime
from sqlalchemy import Column, JSON
from sqlmodel import Field, SQLModel

from app.models import utcnow


class FormCheckTask(SQLModel, table=True):
    """Independent FormCheck task row. All reads/writes must filter user_id."""

    __tablename__ = "form_check_tasks"

    id: str = Field(default_factory=lambda: str(uuid4()), primary_key=True, max_length=36)
    user_id: int = Field(index=True)
    status: str = Field(default="uploading", max_length=16, index=True)
    exercise_mode: str = Field(max_length=24, index=True)
    exercise_name: Optional[str] = Field(default=None, max_length=80)
    exercise_id: Optional[str] = Field(default=None, max_length=32)
    weight_kg: Optional[float] = None
    theme: str = Field(default="shadow", max_length=24)
    # Client-declared camera view (side|oblique|front|back); None = auto-detect fallback.
    camera_view: Optional[str] = Field(default=None, max_length=16)
    # After needs_confirm continue: skip strong cross-mode mismatch gate (idempotent).
    skip_mismatch_check: bool = Field(default=False)
    suggested_mode: Optional[str] = Field(default=None, max_length=24)
    suggested_reason: Optional[str] = Field(default=None, max_length=240)
    source_object_key: str = Field(default="", max_length=256)
    source_duration_sec: Optional[float] = None
    rendered_video_url: Optional[str] = Field(default=None, max_length=512)
    keyframes_json: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    pose_summary_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    metrics_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    precheck_level: Optional[str] = Field(default=None, max_length=12)
    precheck_notes: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    ai_diagnosis_json: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSON))
    error_code: Optional[str] = Field(default=None, max_length=40)
    error_message: Optional[str] = Field(default=None, max_length=240)
    elapsed_ms: Optional[int] = None
    upload_token: Optional[str] = Field(default=None, max_length=64, index=True)
    quota_consumed: bool = Field(default=False)
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    completed_at: Optional[NaiveDatetime] = None
