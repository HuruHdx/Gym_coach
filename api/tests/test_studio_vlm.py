"""豆包 VLM 抽帧窗口、封面帧与草稿回写。全程 Mock，不发真实请求。"""

from __future__ import annotations

import math
from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException
from sqlmodel import Session, SQLModel, create_engine

from app.config import settings
from app.models import StudioTask
from app.services import media_clip, studio_service, studio_vlm


def _session() -> Session:
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    return Session(engine)


def _enable_vlm(monkeypatch, *, base_url: str, model: str) -> None:
    monkeypatch.setattr(settings, "vlm_enabled", True)
    monkeypatch.setattr(settings, "vlm_api_key", "unit-test-placeholder")
    monkeypatch.setattr(settings, "vlm_base_url", base_url)
    monkeypatch.setattr(settings, "vlm_model", model)


def test_window_expand_cap_and_step():
    # 短窗无下一锚：前扩 5 + 后扩 5
    assert studio_vlm.normalize_contact_window(10, 16) == (5.0, 21.0)
    # 无下一锚、无片长：总长上限 120s（不再砍到 30）
    assert studio_vlm.normalize_contact_window(0, 80) == (0.0, 80.0)
    assert studio_vlm.normalize_contact_window(2, 6, video_duration=8) == (0.0, 8.0)
    # 前扩 5 后夹紧到片内
    assert studio_vlm.normalize_contact_window(90, 140, video_duration=100) == (85.0, 100.0)

    # next_anchor 扩窗：留 1.5s 缓冲，上限 120s
    wide = studio_vlm.normalize_contact_window(10, 15, next_anchor_sec=100)
    assert wide == (5.0, 98.5)
    capped = studio_vlm.normalize_contact_window(10, 15, next_anchor_sec=200)
    assert capped[0] == 5.0
    assert capped[1] == 125.0
    assert capped[1] - capped[0] == 120.0
    # 有下一锚时不盲目拉到片尾
    bounded = studio_vlm.normalize_contact_window(
        10, 15, video_duration=300, next_anchor_sec=40
    )
    assert bounded == (5.0, 38.5)

    step, times, rows = studio_vlm.contact_frame_plan(0, 30)
    assert step == max(1.0, round(30 / 16.0, 2))
    assert 12 <= len(times) <= 16
    assert rows == math.ceil(len(times) / 4)
    assert times[0] == 0
    assert times[-1] < 30

    step_short, times_short, _rows = studio_vlm.contact_frame_plan(0, 12)
    assert step_short == 1.0
    assert len(times_short) == 12

    # 120s 长窗仍控制在 ≤16 帧
    step_long, times_long, rows_long = studio_vlm.contact_frame_plan(0, 120)
    assert step_long == max(1.0, round(120 / 16.0, 2))
    assert 12 <= len(times_long) <= 16
    assert rows_long == math.ceil(len(times_long) / 4)


def test_contact_sheet_ffmpeg_flags(monkeypatch, tmp_path: Path):
    cmds: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        cmds.append(list(cmd))
        Path(cmd[-1]).write_bytes(b"\xff\xd8\xff\xd9")

        class _Proc:
            returncode = 0
            stderr = ""
            stdout = ""

        return _Proc()

    monkeypatch.setattr(studio_vlm.subprocess, "run", fake_run)
    monkeypatch.setattr(studio_vlm, "resolve_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(studio_vlm, "find_drawtext_font", lambda: Path("C:/Windows/Fonts/arial.ttf"))
    video = tmp_path / "v.mp4"
    video.write_bytes(b"v")
    out = tmp_path / "sheet.jpg"
    path, start, end = studio_vlm.build_contact_sheet(
        video, win_start=0, win_end=80, out_path=out, video_duration=100
    )
    assert path == out
    # 无下一锚：拉到片尾（本例片长 100），不再砍 30s
    assert (start, end) == (0.0, 100.0)
    cmd = cmds[0]
    vf = cmd[cmd.index("-vf") + 1]
    assert cmd[cmd.index("-ss") + 1] == "0.000"
    assert cmd[cmd.index("-t") + 1] == "100.000"
    assert cmd[cmd.index("-q:v") + 1] == "6"
    assert cmd[cmd.index("-frames:v") + 1] == "1"
    assert cmd[cmd.index("-update") + 1] == "1"
    assert "scale=320:-2" in vf
    assert "tile=4x" in vf
    assert r"C\:/Windows/Fonts/arial.ttf" in vf
    assert r"%{eif\:t+0.000\:d}s" in vf

    monkeypatch.setattr(studio_vlm, "find_drawtext_font", lambda: None)
    studio_vlm.build_contact_sheet(video, win_start=10, win_end=16, out_path=out)
    plain = cmds[1][cmds[1].index("-vf") + 1]
    assert "drawtext" not in plain
    assert "tile=4x" in plain
    assert cmds[1][cmds[1].index("-ss") + 1] == "5.000"


def test_judge_doubao_json_and_bad_seconds(monkeypatch, tmp_path: Path):
    _enable_vlm(
        monkeypatch,
        base_url="https://ark.cn-beijing.volces.com/api/v3",
        model="doubao-seed-2-1-lite-260915",
    )
    monkeypatch.setattr(studio_vlm, "find_drawtext_font", lambda: None)

    def fake_sheet(
        video_path, *, win_start, win_end, out_path, video_duration=None, next_anchor_sec=None
    ):
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"\xff\xd8\xff\xd9")
        return out_path, 10.0, 40.0

    monkeypatch.setattr(studio_vlm, "build_contact_sheet", fake_sheet)
    captured: list[dict] = []
    payloads = [
        '```json\n{"verdict":"green","reason":"标准示范清晰","start_sec":12.0,"end_sec":17.0,"cover_sec":14.5}\n```',
        '{"verdict":"green","reason":"秒数乱了","start_sec":1.0,"end_sec":1.5,"cover_sec":1.2}',
        '{"verdict":"yellow","reason":"封面跑出选区","start_sec":12,"end_sec":16,"cover_sec":30}',
    ]

    def fake_post(url, **kwargs):
        captured.append({"url": url, "json": kwargs["json"], "headers": kwargs["headers"]})

        class _Resp:
            def raise_for_status(self):
                return None

            def json(self):
                return {"choices": [{"message": {"content": payloads[len(captured) - 1]}}]}

        return _Resp()

    monkeypatch.setattr(studio_vlm.httpx, "post", fake_post)
    video = tmp_path / "v.mp4"
    video.write_bytes(b"v")
    good = studio_vlm.judge_exercise_window(
        video, exercise_name="杠铃卧推", win_start=12, win_end=20, subtitle_text="下放再推起"
    )
    assert good["verdict"] == "green"
    assert good["start_sec"] == 12.0
    assert good["end_sec"] == 17.0
    assert good["cover_sec"] == 14.5
    assert "error" not in good
    body = captured[0]["json"]
    assert body["model"] == "doubao-seed-2-1-lite-260915"
    assert body["temperature"] == 0.1
    assert body["max_tokens"] == 400
    assert body["thinking"] == {"type": "disabled"}
    assert captured[0]["url"].endswith("/chat/completions")
    assert captured[0]["headers"]["Authorization"] == "Bearer unit-test-placeholder"
    user = body["messages"][1]["content"][0]["text"]
    assert "第1格=" in user
    assert "杠铃卧推" in user
    assert "下放再推起" in user

    bad = studio_vlm.judge_exercise_window(video, exercise_name="杠铃卧推", win_start=12, win_end=20)
    assert bad["verdict"] == "yellow"
    assert bad["start_sec"] is None
    assert bad["end_sec"] is None
    assert bad["cover_sec"] is None
    assert bad["reason"] == "起止秒不稳，请人工确认"

    off_cover = studio_vlm.judge_exercise_window(
        video, exercise_name="杠铃卧推", win_start=12, win_end=20
    )
    assert off_cover["start_sec"] == 12.0
    assert off_cover["end_sec"] == 16.0
    assert off_cover["cover_sec"] is None

    monkeypatch.setattr(settings, "vlm_base_url", "https://example.com/v1")
    monkeypatch.setattr(settings, "vlm_model", "vision-lite")
    studio_vlm.judge_exercise_window(video, exercise_name="杠铃卧推", win_start=12, win_end=20)
    assert "thinking" not in captured[-1]["json"]


def _jpeg(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xd8\xff\xd9")


def _fake_post(payloads: list[str], captured: list[dict]):
    def fake_post(url, **kwargs):
        captured.append({"url": url, "json": kwargs["json"], "headers": kwargs["headers"]})

        class _Resp:
            def raise_for_status(self):
                return None

            def json(self):
                return {"choices": [{"message": {"content": payloads[len(captured) - 1]}}]}

        return _Resp()

    return fake_post


def test_short_window_asks_vlm_once(monkeypatch, tmp_path: Path):
    _enable_vlm(
        monkeypatch,
        base_url="https://ark.cn-beijing.volces.com/api/v3",
        model="doubao-seed-2-1-lite-260915",
    )
    monkeypatch.setattr(studio_vlm, "find_drawtext_font", lambda: None)

    def fake_sheet(video_path, *, win_start, win_end, out_path, video_duration=None, next_anchor_sec=None):
        _jpeg(out_path)
        return out_path, 0.0, 16.0

    exact_calls: list[tuple[float, float]] = []

    def fake_exact(video_path, start, end, out_path):
        exact_calls.append((start, end))
        _jpeg(out_path)
        return out_path, start, end

    monkeypatch.setattr(studio_vlm, "build_contact_sheet", fake_sheet)
    monkeypatch.setattr(studio_vlm, "_build_exact_sheet", fake_exact)
    captured: list[dict] = []
    monkeypatch.setattr(
        studio_vlm.httpx,
        "post",
        _fake_post(
            ['{"verdict":"green","reason":"标准示范清晰","start_sec":2.0,"end_sec":6.0,"cover_sec":4.0}'],
            captured,
        ),
    )
    video = tmp_path / "v.mp4"
    video.write_bytes(b"v")
    step, _times, _rows = studio_vlm.contact_frame_plan(0, 16)
    assert step <= 2.0
    result = studio_vlm.judge_exercise_window(video, exercise_name="卧推", win_start=0, win_end=16)
    assert len(captured) == 1
    assert exact_calls == []
    assert "已经进入标准动作执行中" in captured[0]["json"]["messages"][0]["content"]
    assert "粗扫" not in captured[0]["json"]["messages"][0]["content"]
    assert result["verdict"] == "green"
    assert result["start_sec"] == 2.0
    assert result["end_sec"] == 6.0


def test_long_window_coarse_then_fine(monkeypatch, tmp_path: Path):
    _enable_vlm(
        monkeypatch,
        base_url="https://ark.cn-beijing.volces.com/api/v3",
        model="doubao-seed-2-1-lite-260915",
    )
    monkeypatch.setattr(studio_vlm, "find_drawtext_font", lambda: None)

    def fake_sheet(video_path, *, win_start, win_end, out_path, video_duration=None, next_anchor_sec=None):
        _jpeg(out_path)
        return out_path, 0.0, 120.0

    exact_calls: list[tuple[float, float]] = []

    def fake_exact(video_path, start, end, out_path):
        exact_calls.append((float(start), float(end)))
        _jpeg(out_path)
        return out_path, float(start), float(end)

    monkeypatch.setattr(studio_vlm, "build_contact_sheet", fake_sheet)
    monkeypatch.setattr(studio_vlm, "_build_exact_sheet", fake_exact)
    captured: list[dict] = []
    monkeypatch.setattr(
        studio_vlm.httpx,
        "post",
        _fake_post(
            [
                '{"verdict":"green","reason":"粗定位到示范","start_sec":50.0,"end_sec":64.0,"cover_sec":57.0}',
                '{"verdict":"green","reason":"标准示范清晰","start_sec":52.0,"end_sec":56.5,"cover_sec":54.0}',
            ],
            captured,
        ),
    )
    video = tmp_path / "v.mp4"
    video.write_bytes(b"v")
    step, _times, _rows = studio_vlm.contact_frame_plan(0, 120)
    assert step == 7.5
    result = studio_vlm.judge_exercise_window(video, exercise_name="卧推", win_start=0, win_end=120)
    assert len(captured) == 2
    assert "粗扫" in captured[0]["json"]["messages"][0]["content"]
    assert "3～30" in captured[0]["json"]["messages"][0]["content"]
    assert exact_calls == [(50.0, 64.0)]
    fine_step, fine_times, _rows = studio_vlm.contact_frame_plan(50.0, 64.0)
    assert fine_step == 1.0
    assert "已经进入标准动作执行中" in captured[1]["json"]["messages"][0]["content"]
    assert "50.00s" in captured[1]["json"]["messages"][1]["content"][0]["text"]
    assert f"第1格={fine_times[0]:.1f}s" in captured[1]["json"]["messages"][1]["content"][0]["text"]
    assert result["verdict"] == "green"
    assert result["start_sec"] == 52.0
    assert result["end_sec"] == 56.5
    assert 4.0 <= result["end_sec"] - result["start_sec"] <= 6.0
    assert result["cover_sec"] == 54.0


def test_long_window_red_skips_fine_scan(monkeypatch, tmp_path: Path):
    _enable_vlm(
        monkeypatch,
        base_url="https://ark.cn-beijing.volces.com/api/v3",
        model="doubao-seed-2-1-lite-260915",
    )

    def fake_sheet(video_path, *, win_start, win_end, out_path, video_duration=None, next_anchor_sec=None):
        _jpeg(out_path)
        return out_path, 0.0, 120.0

    exact_calls: list[tuple[float, float]] = []

    def fake_exact(video_path, start, end, out_path):
        exact_calls.append((start, end))
        _jpeg(out_path)
        return out_path, start, end

    monkeypatch.setattr(studio_vlm, "build_contact_sheet", fake_sheet)
    monkeypatch.setattr(studio_vlm, "_build_exact_sheet", fake_exact)
    captured: list[dict] = []
    monkeypatch.setattr(
        studio_vlm.httpx,
        "post",
        _fake_post(
            ['{"verdict":"red","reason":"没有标准示范","start_sec":null,"end_sec":null,"cover_sec":null}'],
            captured,
        ),
    )
    video = tmp_path / "v.mp4"
    video.write_bytes(b"v")
    result = studio_vlm.judge_exercise_window(video, exercise_name="卧推", win_start=0, win_end=120)
    assert len(captured) == 1
    assert exact_calls == []
    assert result["verdict"] == "red"
    assert result["start_sec"] is None


def test_coarse_45s_enters_cover_centered_fine_scan(monkeypatch, tmp_path: Path):
    """长跟练连续示范 45s 不再被 40s 上限丢掉，精扫窗以 cover_sec 为中心。"""
    _enable_vlm(
        monkeypatch,
        base_url="https://ark.cn-beijing.volces.com/api/v3",
        model="doubao-seed-2-1-lite-260915",
    )
    monkeypatch.setattr(studio_vlm, "find_drawtext_font", lambda: None)

    def fake_sheet(video_path, *, win_start, win_end, out_path, video_duration=None, next_anchor_sec=None):
        _jpeg(out_path)
        return out_path, 250.0, 400.0

    exact_calls: list[tuple[float, float]] = []

    def fake_exact(video_path, start, end, out_path):
        exact_calls.append((float(start), float(end)))
        _jpeg(out_path)
        return out_path, float(start), float(end)

    monkeypatch.setattr(studio_vlm, "build_contact_sheet", fake_sheet)
    monkeypatch.setattr(studio_vlm, "_build_exact_sheet", fake_exact)
    captured: list[dict] = []
    monkeypatch.setattr(
        studio_vlm.httpx,
        "post",
        _fake_post(
            [
                '{"verdict":"green","reason":"连续示范清晰","start_sec":297.0,"end_sec":342.0,"cover_sec":320.0}',
                '{"verdict":"green","reason":"标准示范清晰","start_sec":316.0,"end_sec":320.0,"cover_sec":318.0}',
            ],
            captured,
        ),
    )
    video = tmp_path / "v.mp4"
    video.write_bytes(b"v")
    result = studio_vlm.judge_exercise_window(video, exercise_name="哥本哈根支撑", win_start=290, win_end=350)
    assert len(captured) == 2
    assert exact_calls == [(312.0, 328.0)]
    assert exact_calls[0][1] - exact_calls[0][0] == 16.0
    assert result["verdict"] == "green"
    assert result["start_sec"] == 316.0
    assert result["end_sec"] == 320.0
    assert result["cover_sec"] == 318.0


def test_fine_11s_span_shrinks_to_8s_and_stays_green(monkeypatch, tmp_path: Path):
    """慢速/拉伸完整一周期 11s 收成 8s，保留绿灯，不再整段降黄。"""
    _enable_vlm(
        monkeypatch,
        base_url="https://ark.cn-beijing.volces.com/api/v3",
        model="doubao-seed-2-1-lite-260915",
    )
    monkeypatch.setattr(studio_vlm, "find_drawtext_font", lambda: None)

    def fake_sheet(video_path, *, win_start, win_end, out_path, video_duration=None, next_anchor_sec=None):
        _jpeg(out_path)
        return out_path, 0.0, 120.0

    def fake_exact(video_path, start, end, out_path):
        _jpeg(out_path)
        return out_path, float(start), float(end)

    monkeypatch.setattr(studio_vlm, "build_contact_sheet", fake_sheet)
    monkeypatch.setattr(studio_vlm, "_build_exact_sheet", fake_exact)
    monkeypatch.setattr(
        studio_vlm.httpx,
        "post",
        _fake_post(
            [
                '{"verdict":"green","reason":"粗定位到示范","start_sec":47.0,"end_sec":58.0,"cover_sec":57.0}',
                '{"verdict":"green","reason":"慢速完整一周期","start_sec":47.0,"end_sec":58.0,"cover_sec":57.0}',
            ],
            [],
        ),
    )
    video = tmp_path / "v.mp4"
    video.write_bytes(b"v")
    result = studio_vlm.judge_exercise_window(video, exercise_name="伟大者伸展", win_start=40, win_end=70)
    assert result["verdict"] == "green"
    assert result["reason"] == "慢速完整一周期"
    assert result["start_sec"] == 50.0
    assert result["end_sec"] == 58.0
    assert result["end_sec"] - result["start_sec"] == 8.0
    assert result["cover_sec"] == 57.0
    assert result["start_sec"] <= result["cover_sec"] <= result["end_sec"]


def test_apply_vlm_green_without_span_downgrades(monkeypatch, tmp_path: Path):
    video = tmp_path / "source.mp4"
    video.write_bytes(b"video")
    monkeypatch.setattr(studio_service, "_probe_duration_sec", lambda path: 90.0)

    def fake_judge(
        video_path,
        *,
        exercise_name,
        win_start,
        win_end,
        subtitle_text="",
        video_duration=None,
        next_anchor_sec=None,
        work_dir=None,
    ):
        return {
            "verdict": "green",
            "reason": "",
            "start_sec": None,
            "end_sec": None,
            "cover_sec": None,
        }

    monkeypatch.setattr(studio_service, "judge_exercise_window", fake_judge)
    task = StudioTask(id=9, stored_path=str(video), status="done")
    draft = {
        "blocks": [
            {
                "exercises": [
                    {
                        "id": "row-a",
                        "exercise_name": "卧推",
                        "snippet": {"start": 10, "end": 18, "spoken_at": 10.2},
                    }
                ]
            }
        ]
    }
    counts = studio_service._apply_vlm_to_draft(task, draft)
    row = draft["blocks"][0]["exercises"][0]
    assert counts["green"] == 0
    assert counts["yellow"] == 1
    assert row["vlm_verdict"] == "yellow"
    assert row["vlm_reason"] == "起止秒无效，请人工确认"
    assert row["snippet"]["start"] == 10
    assert row["snippet"]["end"] == 18
    assert "cover_sec" not in row


def test_judge_network_and_ffmpeg_degrade(monkeypatch, tmp_path: Path):
    _enable_vlm(
        monkeypatch,
        base_url="https://ark.cn-beijing.volces.com/api/v3",
        model="doubao-seed-2-1-lite-260915",
    )

    def fake_post(*args, **kwargs):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(studio_vlm.httpx, "post", fake_post)

    def fake_sheet(
        video_path, *, win_start, win_end, out_path, video_duration=None, next_anchor_sec=None
    ):
        out_path.write_bytes(b"\xff\xd8\xff\xd9")
        return out_path, 0.0, 20.0

    monkeypatch.setattr(studio_vlm, "build_contact_sheet", fake_sheet)
    video = tmp_path / "v.mp4"
    video.write_bytes(b"v")
    failed = studio_vlm.judge_exercise_window(video, exercise_name="深蹲", win_start=1, win_end=8)
    assert failed["verdict"] == "yellow"
    assert failed["reason"] == "视觉校验失败，请人工确认"
    assert "offline" in failed["error"]

    def boom(*args, **kwargs):
        raise RuntimeError("ffmpeg missing")

    monkeypatch.setattr(studio_vlm, "build_contact_sheet", boom)
    again = studio_vlm.judge_exercise_window(video, exercise_name="深蹲", win_start=1, win_end=8)
    assert again["verdict"] == "yellow"
    assert again["reason"] == "视觉校验失败，请人工确认"
    assert "ffmpeg missing" in again["error"]


def test_make_demo_pair_cover_offset(monkeypatch, tmp_path: Path):
    seen: dict[str, float] = {}

    def fake_clip(inp, out, *, start, duration):
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_bytes(b"mp4")
        return Path(out)

    def fake_poster(inp, out, *, at_time):
        seen["at"] = at_time
        Path(out).write_bytes(b"jpg")
        return Path(out)

    monkeypatch.setattr(media_clip, "make_loop_clip", fake_clip)
    monkeypatch.setattr(media_clip, "make_highlight_clip", fake_clip)
    monkeypatch.setattr(media_clip, "make_poster_frame", fake_poster)
    media_clip.make_demo_pair(tmp_path / "v.mp4", start=10, end=20, out_dir=tmp_path)
    assert seen["at"] == round(10 * 0.45, 3)
    media_clip.make_demo_pair(tmp_path / "v.mp4", start=10, end=20, out_dir=tmp_path, cover_sec=16)
    assert seen["at"] == 6.0
    media_clip.make_demo_pair(tmp_path / "v.mp4", start=10, end=20, out_dir=tmp_path, cover_sec=30)
    assert seen["at"] == round(10 * 0.45, 3)
    media_clip.make_highlight_pair(tmp_path / "v.mp4", start=10, end=20, out_dir=tmp_path / "hi")
    assert seen["at"] == round(10 * 0.45, 3)


def _task_with_rows(session: Session, video: Path) -> StudioTask:
    task = StudioTask(
        stored_path=str(video),
        status="done",
        mode="plan_single",
        draft_json={
            "blocks": [
                {
                    "title": "胸",
                    "exercises": [
                        {
                            "id": "row-a",
                            "spoken_name": "卧推",
                            "exercise_name": "卧推",
                            "traffic": "green",
                            "snippet": {"start": 10, "end": 18, "spoken_at": 10.2},
                        },
                        {
                            "id": "row-b",
                            "spoken_name": "跳过",
                            "exercise_name": "跳过",
                            "traffic": "amber",
                        },
                        {
                            "id": "row-c",
                            "spoken_name": "错误示范",
                            "exercise_name": "错误示范",
                            "traffic": "red",
                            "snippet": {"start": 40, "end": 48, "spoken_at": 40},
                        },
                        {
                            "id": "row-d",
                            "spoken_name": "口播",
                            "exercise_name": "口播",
                            "traffic": "amber",
                            "spoken_at": 70,
                        },
                    ],
                }
            ]
        },
        transcript_json={"segments": [{"start": 10, "end": 14, "text": "标准卧推，再来一次"}]},
    )
    session.add(task)
    session.commit()
    session.refresh(task)
    return task


def test_vlm_next_anchor_skips_near_same_second(monkeypatch, tmp_path: Path):
    """同秒附近（<= +1.5s）的后续锚点应跳过，取第一个严格更晚的。"""
    video = tmp_path / "source.mp4"
    video.write_bytes(b"video")
    monkeypatch.setattr(studio_service, "vlm_available", lambda: True)
    monkeypatch.setattr(studio_service, "_probe_duration_sec", lambda path: 120.0)
    seen: dict[str, float | None] = {}

    def fake_judge(
        video_path,
        *,
        exercise_name,
        win_start,
        win_end,
        subtitle_text="",
        video_duration=None,
        next_anchor_sec=None,
        work_dir=None,
    ):
        seen[exercise_name] = next_anchor_sec
        return {"verdict": "yellow", "reason": "跳过", "start_sec": None, "end_sec": None}

    monkeypatch.setattr(studio_service, "judge_exercise_window", fake_judge)
    session = _session()
    task = StudioTask(
        stored_path=str(video),
        status="done",
        mode="plan_single",
        draft_json={
            "blocks": [
                {
                    "title": "胸",
                    "exercises": [
                        {
                            "id": "r1",
                            "exercise_name": "A",
                            "spoken_at": 10.0,
                            "snippet": {"start": 10, "end": 16, "spoken_at": 10},
                        },
                        {
                            "id": "r2",
                            "exercise_name": "B",
                            "spoken_at": 11.0,  # <= 10 + 1.5，应跳过
                            "snippet": {"start": 11, "end": 17, "spoken_at": 11},
                        },
                        {
                            "id": "r3",
                            "exercise_name": "C",
                            "spoken_at": 40.0,
                            "snippet": {"start": 40, "end": 46, "spoken_at": 40},
                        },
                    ],
                }
            ]
        },
    )
    session.add(task)
    session.commit()
    session.refresh(task)
    studio_service.verify_task_with_vlm(session, int(task.id or 0))
    assert seen["A"] == 40.0
    assert seen["B"] == 40.0
    assert seen["C"] is None


def test_verify_task_with_vlm_writes_draft(monkeypatch, tmp_path: Path):
    video = tmp_path / "source.mp4"
    video.write_bytes(b"video")
    monkeypatch.setattr(studio_service, "vlm_available", lambda: True)
    monkeypatch.setattr(studio_service, "_probe_duration_sec", lambda path: 90.0)

    def fake_judge(
        video_path,
        *,
        exercise_name,
        win_start,
        win_end,
        subtitle_text="",
        video_duration=None,
        next_anchor_sec=None,
        work_dir=None,
    ):
        if exercise_name == "跳过":
            raise AssertionError("无时间锚点的行不应送审")
        if exercise_name == "错误示范":
            return {
                "verdict": "red",
                "reason": "画面为错误示范",
                "start_sec": 30.0,
                "end_sec": 34.0,
                "cover_sec": 32.0,
            }
        if exercise_name == "口播":
            raise RuntimeError("boom")
        assert "标准卧推" in subtitle_text
        # row-a 下一锚是 row-c@40
        if exercise_name == "卧推":
            assert next_anchor_sec == 40.0
        return {
            "verdict": "green",
            "reason": "标准示范清晰",
            "start_sec": win_start + 1,
            "end_sec": win_start + 5,
            "cover_sec": win_start + 3,
        }

    monkeypatch.setattr(studio_service, "judge_exercise_window", fake_judge)
    session = _session()
    task = _task_with_rows(session, video)
    res = studio_service.verify_task_with_vlm(session, int(task.id or 0))
    assert res["ok"] is True
    assert res["checked"] == 3
    assert res["green"] == 1
    assert res["yellow"] == 1
    assert res["red"] == 1
    rows = {
        ex["id"]: ex
        for ex in res["task"]["draft_json"]["blocks"][0]["exercises"]
    }
    assert rows["row-a"]["vlm_verdict"] == "green"
    assert rows["row-a"]["vlm_reason"] == "标准示范清晰"
    assert rows["row-a"]["vlm_checked_at"]
    assert rows["row-a"]["snippet"]["start"] == 11
    assert rows["row-a"]["snippet"]["end"] == 15
    assert rows["row-a"]["snippet"]["spoken_at"] == 10.2
    assert rows["row-a"]["cover_sec"] == 13
    assert rows["row-a"]["traffic"] == "green"
    assert "vlm_verdict" not in rows["row-b"]
    assert rows["row-c"]["vlm_verdict"] == "red"
    assert rows["row-c"]["snippet"]["start"] == 40
    assert rows["row-c"]["snippet"]["end"] == 48
    assert "cover_sec" not in rows["row-c"]
    assert rows["row-d"]["vlm_verdict"] == "yellow"
    assert rows["row-d"]["vlm_reason"] == "视觉校验失败，请人工确认"

    only = studio_service.verify_task_with_vlm(session, int(task.id or 0), row_ids=["row-c"])
    assert only["checked"] == 1
    assert only["red"] == 1


def test_verify_requires_vlm_switch(monkeypatch, tmp_path: Path):
    video = tmp_path / "source.mp4"
    video.write_bytes(b"v")
    monkeypatch.setattr(studio_service, "vlm_available", lambda: False)
    session = _session()
    task = StudioTask(stored_path=str(video), status="done", draft_json={"blocks": []})
    session.add(task)
    session.commit()
    session.refresh(task)
    with pytest.raises(HTTPException) as exc:
        studio_service.verify_task_with_vlm(session, int(task.id or 0))
    assert exc.value.status_code == 400
    assert "VLM_ENABLED" in str(exc.value.detail)
    assert "VLM_API_KEY" in str(exc.value.detail)


def test_build_draft_auto_vlm_is_optional(monkeypatch, tmp_path: Path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"v")
    calls: list[int] = []

    def fake_apply(task, draft, row_ids=None):
        calls.append(1)
        draft["blocks"][0]["exercises"][0]["vlm_verdict"] = "yellow"
        return {"checked": 1, "green": 0, "yellow": 1, "red": 0}

    def fresh_row() -> dict:
        return {
            "id": "row-0",
            "spoken_name": "卧推",
            "snippet": {"start": 1, "end": 6, "spoken_at": 1},
            "match_score": 10,
            "match_confidence": 0.1,
            "role": "main",
        }

    monkeypatch.setattr(studio_service, "vlm_available", lambda: True)
    monkeypatch.setattr(studio_service, "_apply_vlm_to_draft", fake_apply)
    task = StudioTask(id=3, stored_path=str(video), mode="plan_single", status="parsing")
    draft, _score = studio_service._build_draft(
        task,
        [{"block_title": "胸", "target_muscle": "胸", "exercises": [fresh_row()]}],
        title="胸",
        parse_engine="heuristic",
    )
    assert calls == [1]
    assert draft["blocks"][0]["exercises"][0]["vlm_verdict"] == "yellow"
    assert draft["blocks"][0]["exercises"][0]["traffic"] == "red"

    def boom(*args, **kwargs):
        raise RuntimeError("vlm down")

    monkeypatch.setattr(studio_service, "_apply_vlm_to_draft", boom)
    draft2, _score2 = studio_service._build_draft(
        task,
        [{"block_title": "胸", "target_muscle": "胸", "exercises": [fresh_row()]}],
        title="胸",
        parse_engine="heuristic",
    )
    assert "vlm_verdict" not in draft2["blocks"][0]["exercises"][0]

    calls.clear()
    monkeypatch.setattr(studio_service, "vlm_available", lambda: False)
    monkeypatch.setattr(studio_service, "_apply_vlm_to_draft", fake_apply)
    studio_service._build_draft(
        task,
        [{"block_title": "胸", "target_muscle": "胸", "exercises": [fresh_row()]}],
        title="胸",
        parse_engine="heuristic",
    )
    assert calls == []
