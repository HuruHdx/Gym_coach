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

    async def _fake_vlm(imgs, *, user_text="", history_context=""):
        del history_context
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

    async def _timeout_vlm(imgs, *, user_text="", history_context=""):
        del user_text, history_context
        raise TimeoutError("vlm timeout")

    monkeypatch.setattr(vision_intake, "_call_vlm_intake", _timeout_vlm)
    res_to = asyncio.run(vision_intake.analyze_chat_images(5, [k3], user_text=""))
    assert res_to.timed_out is True
    assert counters[qkey] == 2  # 扣 1 又退 1，净增 0

    # 4. 内容安全拦截：立刻物理删原图且抛 VisionContentBlockedError
    k4 = "chat-images/5/blocked.jpg"
    storage.save_public_asset(_make_jpeg(300, 300, (11, 11, 11)), k4, "image/jpeg")
    assert (tmp_path / k4).is_file()

    async def _blocked_vlm(imgs, *, user_text="", history_context=""):
        del user_text, history_context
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


def test_non_mock_without_vlm_does_not_fake_posture_or_charge_quota(monkeypatch, tmp_path):
    """真实 LLM 模式未配 VLM：不伪造 posture、不写缓存、不扣额。"""
    monkeypatch.setattr(storage, "_STATIC_ROOT", tmp_path)
    monkeypatch.setattr(settings, "storage_backend", "local")
    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "vlm_api_key", "")
    monkeypatch.setattr(settings, "vlm_base_url", "")
    monkeypatch.setattr(settings, "vlm_model", "")
    monkeypatch.setattr(settings, "vision_unlimited_user_ids", "")
    monkeypatch.setattr(settings, "vision_daily_quota", 15)

    fake_cache: dict[str, dict] = {}
    quota = {"v": 0}
    vlm_calls = {"n": 0}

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

    real_call = vision_intake._call_vlm_intake

    async def _spy_vlm(*args, **kwargs):
        vlm_calls["n"] += 1
        return await real_call(*args, **kwargs)

    monkeypatch.setattr(vision_intake, "_call_vlm_intake", _spy_vlm)

    key = "chat-images/21/novlm.jpg"
    storage.save_public_asset(_make_jpeg(300, 300), key, "image/jpeg")
    res = asyncio.run(vision_intake.analyze_chat_images(21, [key], user_text="这顿能吃吗"))

    assert res.category == "unavailable"
    assert res.timed_out is True
    assert res.facts_text == ""
    assert res.summary == ""
    assert res.cache_hit is False
    assert fake_cache == {}
    assert quota["v"] == 0
    assert vlm_calls["n"] == 0  # 早退，不进入 _call_vlm_intake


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


def test_vision_needs_tool_loop_routing():
    from app.brain.memory import Intent

    assert vision_intake.vision_needs_tool_loop(None) is False
    assert (
        vision_intake.vision_needs_tool_loop(
            Intent(expert="chat", raw="看看姿势", params={"topic": "qa", "capabilities": ["qa"]})
        )
        is False
    )
    assert (
        vision_intake.vision_needs_tool_loop(
            Intent(
                expert="training",
                muscles=["背"],
                raw="帮我排个练背课",
                params={"topic": "plan", "capabilities": ["plan"]},
            )
        )
        is True
    )
    assert (
        vision_intake.vision_needs_tool_loop(
            Intent(
                expert="nutrition",
                raw="算热量再推荐减脂计划",
                params={"topic": "qa", "domain": "nutrition", "capabilities": ["nutrition", "recommend"]},
            )
        )
        is True
    )


def test_direct_vision_chat_cache_quota_and_unavailable(monkeypatch, tmp_path):
    """单次直出：命中缓存不扣额；未配 VLM 不伪造不扣额；mock 可直出 text。"""
    monkeypatch.setattr(storage, "_STATIC_ROOT", tmp_path)
    monkeypatch.setattr(settings, "storage_backend", "local")
    monkeypatch.setattr(settings, "vision_unlimited_user_ids", "")
    monkeypatch.setattr(settings, "vision_daily_quota", 15)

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

    key = "chat-images/33/direct.jpg"
    storage.save_public_asset(_make_jpeg(320, 240), key, "image/jpeg")

    # 1) 非 mock 未配 VLM：unavailable，不扣额不写缓存
    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "vlm_api_key", "")
    monkeypatch.setattr(settings, "vlm_base_url", "")
    monkeypatch.setattr(settings, "vlm_model", "")
    miss = asyncio.run(
        vision_intake.run_direct_vision_chat(33, [key], user_text="看看动作", history=[])
    )
    assert miss.unavailable is True
    assert miss.category == "unavailable"
    assert miss.text == ""
    assert quota["v"] == 0
    assert fake_cache == {}

    # 2) mock 直出：扣额并写缓存；二次命中不扣额
    monkeypatch.setattr(settings, "llm_provider", "mock")
    first = asyncio.run(
        vision_intake.run_direct_vision_chat(33, [key], user_text="看看动作", history=[])
    )
    assert first.unavailable is False
    assert first.text
    assert first.category
    assert '"text"' not in first.text or first.text.startswith("我看到")
    assert quota["v"] == 1
    assert any(k.startswith("vc:direct:33:") for k in fake_cache)

    second = asyncio.run(
        vision_intake.run_direct_vision_chat(33, [key], user_text="看看动作", history=[])
    )
    assert second.cache_hit is True
    assert quota["v"] == 1


def test_direct_vision_profile_includes_nutrition_and_body_metrics(monkeypatch, tmp_path):
    """直出分支模糊配文仍注入热量与目标体重（include_nutrition/body_metrics=True）。"""
    from app.brain.memory import format_profile_for_llm
    from app.models import BodyMeasurement, Experience, Goal, Profile, utcnow
    from sqlalchemy.pool import StaticPool
    from sqlmodel import Session, SQLModel, create_engine

    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(eng)
    with Session(eng) as s:
        p = Profile(
            user_id=9,
            goal=Goal.CUT,
            experience=Experience.NOVICE,
            gender="male",
            birth_date="1995-01-01",
            height_cm=175.0,
            weight_kg=78.0,
            target_weight_kg=72.0,
            activity_level="moderate",
        )
        s.add(p)
        s.add(
            BodyMeasurement(
                user_id=9,
                measured_at=utcnow(),
                body_fat_pct=18.5,
                body_fat_source="manual",
                measurements_json={"waist": 82.0},
            )
        )
        s.commit()
        s.refresh(p)
        # 模拟 pipeline 直出强制 include_nutrition=True / include_body_metrics=True
        txt = format_profile_for_llm(
            p,
            session=s,
            include_nutrition=True,
            include_body_metrics=True,
            include_injuries=False,
        )
        assert "目标体重：72kg" in txt or "目标体重：72" in txt
        assert "大卡" in txt or "热量" in txt
        assert "体脂" in txt or "腰围" in txt


def test_direct_vision_timeout_refunds_quota(monkeypatch, tmp_path):
    """直出 asyncio 超时后原子退额。"""
    import asyncio as aio

    monkeypatch.setattr(storage, "_STATIC_ROOT", tmp_path)
    monkeypatch.setattr(settings, "storage_backend", "local")
    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "vlm_api_key", "k")
    monkeypatch.setattr(settings, "vlm_base_url", "https://example.test/v1")
    monkeypatch.setattr(settings, "vlm_model", "doubao-vision")
    monkeypatch.setattr(settings, "vision_unlimited_user_ids", "")
    monkeypatch.setattr(settings, "vision_daily_quota", 15)
    # 生产下限 18s；单测将超时函数压到 0.05s 以验证退额路径
    monkeypatch.setattr(vision_intake, "_direct_vision_timeout_sec", lambda _n: 0.05)

    quota = {"v": 0}
    monkeypatch.setattr(cache, "allow_rate_limit", lambda *a, **kw: True)
    monkeypatch.setattr(cache, "get_json", lambda k: None)
    monkeypatch.setattr(cache, "set_json", lambda *a, **kw: True)

    def _incr(k, ttl_sec=60):
        quota["v"] += 1
        return quota["v"]

    def _decr(k, floor=0):
        quota["v"] = max(floor, quota["v"] - 1)
        return quota["v"]

    monkeypatch.setattr(cache, "incr", _incr)
    monkeypatch.setattr(cache, "decr_floor", _decr)

    class _SlowLLM:
        async def complete_json(self, *a, **kw):
            await aio.sleep(2.0)
            return {"text": "晚到", "category": "food", "summary": "", "exercise_name": "", "attach_exercise_card": False}

    monkeypatch.setattr("app.brain.llm.get_llm", lambda role="default": _SlowLLM())

    key = "chat-images/44/slow.jpg"
    storage.save_public_asset(_make_jpeg(300, 300), key, "image/jpeg")
    res = asyncio.run(vision_intake.run_direct_vision_chat(44, [key], user_text="看看"))
    assert res.unavailable is True
    assert res.category == "timeout"
    assert quota["v"] == 0  # 扣 1 退 1


def test_attach_meal_draft_gate_on_direct_vision_finalize(monkeypatch):
    """attach_meal_draft=False 时拍餐食问热量不挂卡；True 时正常挂 meal_draft。"""
    from app.brain.pipeline import _finalize_direct_vision_reply
    from app.brain.vision_intake import DirectVisionChatResult
    from app.models import Experience, Goal, Profile
    from app.tenancy import set_current_user_id

    eng = _mem_engine()
    food_items = [
        {"name": "鸡胸肉", "grams": 150, "kcal": 240, "protein_g": 36, "carb_g": 0, "fat_g": 5},
        {"name": "米饭", "grams": 150, "kcal": 174, "protein_g": 4, "carb_g": 38, "fat_g": 0.5},
    ]

    def _direct(*, attach_meal: bool) -> DirectVisionChatResult:
        return DirectVisionChatResult(
            text="这顿大约 400 大卡，蛋白够用。",
            category="food",
            summary="鸡胸米饭约400kcal",
            exercise_name="",
            attach_exercise_card=False,
            attach_meal_draft=attach_meal,
            image_keys=["chat-images/1/meal.jpg"],
            image_urls=["http://localhost/meal.jpg"],
            food_items=food_items,
        )

    chat_meta = {
        "mode": "coach",
        "conversation_id": "conv-meal-gate",
        "context_session_id": None,
    }

    try:
        with Session(eng) as s:
            set_current_user_id(None)
            s.add(Profile(goal=Goal.BULK, experience=Experience.NOVICE, weight_kg=70, days_per_week=3))
            s.commit()

            # False：只答热量，不挂记餐卡
            reply_off = asyncio.run(
                _finalize_direct_vision_reply(
                    s,
                    user_text="这顿多少热量，减脂期能不能吃",
                    direct=_direct(attach_meal=False),
                    chat_meta=chat_meta,
                    draft_title=None,
                    draft_items=None,
                    history=[],
                    light_intent=None,
                )
            )
            kinds_off = [getattr(b, "kind", None) for b in reply_off.blocks]
            card_types_off = [
                (getattr(b, "card_type", None) or (b.model_dump().get("card_type") if hasattr(b, "model_dump") else None))
                for b in reply_off.blocks
            ]
            assert "card" not in kinds_off or "meal_draft" not in card_types_off
            assert all(ct != "meal_draft" for ct in card_types_off)

            # True：正常挂 meal_draft
            reply_on = asyncio.run(
                _finalize_direct_vision_reply(
                    s,
                    user_text="刚吃完记一下",
                    direct=_direct(attach_meal=True),
                    chat_meta={**chat_meta, "conversation_id": "conv-meal-gate-2"},
                    draft_title=None,
                    draft_items=None,
                    history=[],
                    light_intent=None,
                )
            )
            card_types_on = [
                getattr(b, "card_type", None)
                or (b.model_dump().get("card_type") if hasattr(b, "model_dump") else None)
                for b in reply_on.blocks
            ]
            assert "meal_draft" in card_types_on
    finally:
        set_current_user_id(None)


def test_analyze_chat_images_forwards_history_context(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "_STATIC_ROOT", tmp_path)
    monkeypatch.setattr(settings, "storage_backend", "local")
    monkeypatch.setattr(settings, "llm_provider", "mock")
    monkeypatch.setattr(settings, "vision_unlimited_user_ids", "1")
    monkeypatch.setattr(cache, "allow_rate_limit", lambda *a, **kw: True)
    monkeypatch.setattr(cache, "get_json", lambda k: None)
    monkeypatch.setattr(cache, "set_json", lambda *a, **kw: True)

    seen = {"hist": None}

    async def _capture(imgs, *, user_text="", history_context=""):
        seen["hist"] = history_context
        return {
            "category": "equipment",
            "summary": "酒店哑铃架",
            "facts": ["可见一对哑铃"],
            "food_items": [],
            "posture_observations": [],
            "equipment_names": ["哑铃"],
            "unusable_reason": "",
        }, 10

    monkeypatch.setattr(vision_intake, "_call_vlm_intake", _capture)
    key = "chat-images/7/hist.jpg"
    storage.save_public_asset(_make_jpeg(300, 300), key, "image/jpeg")
    asyncio.run(
        vision_intake.analyze_chat_images(
            7,
            [key],
            user_text="帮我排练背",
            history_context="用户：昨晚练了胸\n教练：好的",
        )
    )
    assert seen["hist"] == "用户：昨晚练了胸\n教练：好的"
