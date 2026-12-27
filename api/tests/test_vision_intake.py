"""模块 A · /coach 多模态拍照输入 L0 确定性单测（0 Token）。"""

from __future__ import annotations

import asyncio
import io
import os
import time
from datetime import date

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app import cache
from app.auth import AuthContext, bind_auth
from app.brain import vision_intake
from app.brain.eval_runner import run_eval_qa_inprocess
from app.brain.memory_context import split_turns
from app.config import settings
from app.main import app
from app.models import ActiveChat, ChatTurn, FeedbackEvent
from app.services import storage
from app.tenancy import set_current_user_id


def _mem_engine():
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(eng)
    return eng


def _make_jpeg(w: int = 400, h: int = 300, color=(120, 180, 90)) -> bytes:
    img = Image.new("RGB", (w, h), color=color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def test_upload_validation_video_magic_min_edge_max_images_and_rate_limit(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "_STATIC_ROOT", tmp_path)
    monkeypatch.setattr(settings, "storage_backend", "local")
    monkeypatch.setattr(settings, "vision_unlimited_user_ids", "")
    monkeypatch.setattr(settings, "vision_daily_quota", 15)

    allow_calls = {"n": 0}
    monkeypatch.setattr(
        cache,
        "allow_rate_limit",
        lambda key, limit=12, window_sec=60: (allow_calls.__setitem__("n", allow_calls["n"] + 1) or True)
        and allow_calls["n"] <= 10,
    )
    monkeypatch.setattr(cache, "get_int", lambda key: 0)
    monkeypatch.setattr(cache, "incr", lambda key, ttl_sec=None: 1)

    app.dependency_overrides[bind_auth] = lambda: AuthContext(token="jwt", user_id=42)
    try:
        client = TestClient(app)
        # 1. 合法 JPG（超 1280px 会自动缩放并剥离 EXIF）
        big_jpg = _make_jpeg(1600, 900)
        r = client.post(
            "/api/chat/images",
            files=[("files", ("meal.jpg", big_jpg, "image/jpeg"))],
        )
        assert r.status_code == 200, r.text
        items = r.json()["items"]
        assert len(items) == 1
        assert items[0]["image_key"].startswith("chat-images/42/")
        saved_path = tmp_path / items[0]["image_key"]
        assert saved_path.is_file()
        with Image.open(saved_path) as out_img:
            assert max(out_img.size) == 1280

        # 2. 视频魔数（MP4 ftyp）拒收 400 并引导去动作分析
        fake_mp4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 64
        r_vid = client.post(
            "/api/chat/images",
            files=[("files", ("squat.mp4", fake_mp4, "video/mp4"))],
        )
        assert r_vid.status_code == 400
        assert "动作分析" in r_vid.json()["detail"]

        # 3. 过小图片（<120px）0 VLM 成本拒收 400
        tiny = _make_jpeg(80, 80)
        r_tiny = client.post(
            "/api/chat/images",
            files=[("files", ("emoji.jpg", tiny, "image/jpeg"))],
        )
        assert r_tiny.status_code == 400

        # 4. 超 3 张拒收 400
        ok_jpg = _make_jpeg(300, 300)
        r_many = client.post(
            "/api/chat/images",
            files=[("files", (f"p{i}.jpg", ok_jpg, "image/jpeg")) for i in range(4)],
        )
        assert r_many.status_code == 400
    finally:
        app.dependency_overrides.pop(bind_auth, None)


def test_vision_cache_quota_refund_content_blocked_and_cross_user_403(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "_STATIC_ROOT", tmp_path)
    monkeypatch.setattr(settings, "storage_backend", "local")
    monkeypatch.setattr(settings, "vision_unlimited_user_ids", "")
    monkeypatch.setattr(settings, "vision_daily_quota", 15)

    # 内存模拟 Redis 缓存与配额
    kv: dict[str, object] = {}
    counters: dict[str, int] = {}

    monkeypatch.setattr(cache, "allow_rate_limit", lambda *a, **k: True)
    monkeypatch.setattr(cache, "get_json", lambda k: kv.get(k))
    monkeypatch.setattr(cache, "set_json", lambda k, v, ttl_sec=600, jitter_pct=0.1: kv.__setitem__(k, v) or True)

    def _incr(k: str, ttl_sec=None):
        counters[k] = counters.get(k, 0) + 1
        return counters[k]

    def _decr_floor(k: str, floor: int = 0):
        counters[k] = max(floor, counters.get(k, 0) - 1)
        return counters[k]

    monkeypatch.setattr(cache, "incr", _incr)
    monkeypatch.setattr(cache, "decr_floor", _decr_floor)

    # 准备两张用户 5 的图
    k1 = "chat-images/5/img1.jpg"
    k2 = "chat-images/5/img2.jpg"
    storage.save_public_asset(_make_jpeg(300, 300, (10, 20, 30)), k1, "image/jpeg")
    storage.save_public_asset(_make_jpeg(300, 300, (40, 50, 60)), k2, "image/jpeg")

    # 1. 跨用户引用 403
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc_403:
        vision_intake.validate_owned_image_keys(99, [k1])
    assert exc_403.value.status_code == 403

    # 2. 多图联合调用：未命中按张数 N=2 扣额，再调用命中组合缓存不扣额
    vlm_calls = {"n": 0}

    async def _fake_vlm(imgs, *, user_text=""):
        vlm_calls["n"] += 1
        return {
            "category": "food",
            "summary": "鸡胸肉米饭盒饭与背面营养表",
            "facts": ["约 520kcal，蛋白 42g"],
            "food_items": [{"name": "鸡胸肉", "portion": "150g", "kcal": 240, "protein_g": 36, "carbs_g": 0, "fat_g": 5}],
            "posture_observations": [],
            "equipment_names": [],
            "unusable_reason": "",
        }, 120

    monkeypatch.setattr(vision_intake, "_call_vlm_intake", _fake_vlm)
    res1 = asyncio.run(vision_intake.analyze_chat_images(5, [k1, k2], user_text="估算热量"))
    assert res1.cache_hit is False
    assert vlm_calls["n"] == 1
    qkey = vision_intake._quota_key(5)
    assert counters[qkey] == 2
    assert any(k.startswith("vc:imgset:5:") for k in kv)

    # 第二次相同组合命中缓存：0 VLM 调用，配额不增加
    res2 = asyncio.run(vision_intake.analyze_chat_images(5, [k1, k2], user_text="估算热量"))
    assert res2.cache_hit is True
    assert vlm_calls["n"] == 1
    assert counters[qkey] == 2

    # 3. 超时/异常原子退额
    k3 = "chat-images/5/img3.jpg"
    storage.save_public_asset(_make_jpeg(300, 300, (99, 88, 77)), k3, "image/jpeg")

    async def _timeout_vlm(imgs, *, user_text=""):
        raise TimeoutError("vlm timeout")

    monkeypatch.setattr(vision_intake, "_call_vlm_intake", _timeout_vlm)
    res_to = asyncio.run(vision_intake.analyze_chat_images(5, [k3], user_text=""))
    assert res_to.timed_out is True
    assert counters[qkey] == 2  # 扣 1 又退 1，净增 0

    # 4. 内容安全拦截：立刻物理删原图且抛 VisionContentBlockedError
    k4 = "chat-images/5/blocked.jpg"
    storage.save_public_asset(_make_jpeg(300, 300, (11, 11, 11)), k4, "image/jpeg")
    assert (tmp_path / k4).is_file()

    async def _blocked_vlm(imgs, *, user_text=""):
        raise vision_intake.VisionContentBlockedError()

    monkeypatch.setattr(vision_intake, "_call_vlm_intake", _blocked_vlm)
    with pytest.raises(vision_intake.VisionContentBlockedError):
        asyncio.run(vision_intake.analyze_chat_images(5, [k4], user_text=""))
    assert not (tmp_path / k4).exists()


def test_split_turns_preserves_vision_summary_and_orphan_cleanup_protects_feedback(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "_STATIC_ROOT", tmp_path)
    monkeypatch.setattr(settings, "storage_backend", "local")
    eng = _mem_engine()

    # 准备 3 张 48 小时前的图片：1 张在 ChatTurn，1 张仅在 FeedbackEvent，1 张孤儿
    k_turn = "chat-images/8/in_turn.jpg"
    k_fb = "chat-images/8/in_feedback.jpg"
    k_orphan = "chat-images/8/orphan.jpg"
    old_mtime = time.time() - 48 * 3600
    for k in (k_turn, k_fb, k_orphan):
        storage.save_public_asset(_make_jpeg(200, 200), k, "image/jpeg")
        p = tmp_path / k
        os.utime(p, (old_mtime, old_mtime))

    with Session(eng) as s:
        set_current_user_id(8)
        try:
            s.add(ActiveChat(user_id=8, conversation_id="conv-v1", mode="coach"))
            # 只发图不打字（text=""）
            s.add(
                ChatTurn(
                    user_id=8,
                    conversation_id="conv-v1",
                    session_day=date.today(),
                    role="user",
                    text="",
                    attachments_json=[
                        {
                            "key": k_turn,
                            "url": f"/static/{k_turn}",
                            "vision_summary": "一盘水煮鸡胸肉配西兰花和糙米饭",
                            "category": "food",
                        }
                    ],
                )
            )
            s.add(
                FeedbackEvent(
                    rating="down",
                    snapshot={"replay_fixture": {"image_keys": [k_fb]}},
                )
            )
            s.commit()

            # 1. split_turns 多轮防失忆：次轮追问能看到 [附图摘要: ...]
            today_turns, _past = split_turns(s, "那我晚饭怎么补蛋白？", None)
            assert len(today_turns) == 1
            assert "[附图摘要: 一盘水煮鸡胸肉配西兰花和糙米饭]" in today_turns[0]["text"]

            # 2. 孤儿清理：只删 k_orphan，豁免 ChatTurn 与 FeedbackEvent 关联图
            removed = vision_intake.cleanup_orphan_chat_images(s, max_age_sec=86400)
            assert removed == 1
            assert (tmp_path / k_turn).is_file()
            assert (tmp_path / k_fb).is_file()
            assert not (tmp_path / k_orphan).exists()
        finally:
            set_current_user_id(None)


def test_eval_runner_replays_vision_facts_with_zero_vlm_calls(monkeypatch):
    # 确保即使 VLM 不可调用，带 vision_facts 的评测夹具也能 0 VLM 成本走完脑链路
    async def _forbid_vlm(*args, **kwargs):
        raise AssertionError("eval replay with vision_facts must not call VLM")

    monkeypatch.setattr(vision_intake, "_call_vlm_intake", _forbid_vlm)
    res = asyncio.run(
        run_eval_qa_inprocess(
            {
                "question": "这顿减脂能吃吗？",
                "vision_facts": "【附图客观识别结果（类别：food）】\n画面摘要：鸡胸肉沙拉配全麦面包，约 480kcal，蛋白 38g。",
                "profile": {"goal": "减脂", "experience": "新手", "weight_kg": 70, "days_per_week": 4},
            }
        )
    )
    assert res.get("route") in ("chat", "nutrition", "multi", "plan", "clarify")
    assert res.get("answer")


def test_vlm_empty_json_not_cached_and_content_filter_deletes_file(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "_STATIC_ROOT", tmp_path)
    monkeypatch.setattr(settings, "storage_backend", "local")
    monkeypatch.setattr(settings, "vision_unlimited_user_ids", "")
    monkeypatch.setattr(settings, "vision_daily_quota", 15)
    monkeypatch.setattr(settings, "vlm_api_key", "test-key")
    monkeypatch.setattr(settings, "vlm_base_url", "https://example.test/v1")
    monkeypatch.setattr(settings, "vlm_model", "doubao-vision")

    fake_cache: dict[str, dict] = {}
    quota = {"v": 0}
    monkeypatch.setattr(cache, "allow_rate_limit", lambda *a, **kw: True)
    monkeypatch.setattr(cache, "get_json", lambda k: fake_cache.get(k))
    monkeypatch.setattr(cache, "set_json", lambda k, v, ttl_sec=60: fake_cache.__setitem__(k, v) or True)

    def _incr(k, ttl_sec=60):
        quota["v"] += 1
        return quota["v"]

    def _decr(k, floor=0):
        quota["v"] = max(floor, quota["v"] - 1)
        return quota["v"]

    monkeypatch.setattr(cache, "incr", _incr)
    monkeypatch.setattr(cache, "decr_floor", _decr)

    # 1. VLM 返回不可解析空正文 → 退还配额且绝不写入缓存
    k1 = "chat-images/12/badjson.jpg"
    storage.save_public_asset(_make_jpeg(300, 300), k1, "image/jpeg")

    class _RespBadJson:
        status_code = 200
        text = "{}"

        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"finish_reason": "stop", "message": {"content": "非 JSON 纯文本"}}]}

    class _FakeClientBadJson:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return None

        async def post(self, *a, **kw):
            return _RespBadJson()

    monkeypatch.setattr(vision_intake.httpx, "AsyncClient", _FakeClientBadJson)
    res = asyncio.run(vision_intake.analyze_chat_images(12, [k1], user_text="看看"))
    assert res.timed_out is True
    assert quota["v"] == 0
    assert fake_cache == {}

    # 2. HTTP 200 但 finish_reason=content_filter → 物理删片并抛 VisionContentBlockedError
    k2 = "chat-images/12/filtered.jpg"
    storage.save_public_asset(_make_jpeg(300, 300, color=(200, 10, 10)), k2, "image/jpeg")

    class _RespFiltered:
        status_code = 200
        text = "{}"

        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"finish_reason": "content_filter", "message": {"content": ""}}]}

    class _FakeClientFiltered(_FakeClientBadJson):
        async def post(self, *a, **kw):
            return _RespFiltered()

    monkeypatch.setattr(vision_intake.httpx, "AsyncClient", _FakeClientFiltered)
    with pytest.raises(vision_intake.VisionContentBlockedError):
        asyncio.run(vision_intake.analyze_chat_images(12, [k2]))
    assert not (tmp_path / k2).exists()
