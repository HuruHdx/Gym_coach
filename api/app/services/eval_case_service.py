"""差评候选：一次生题、三道安检、进程内试跑、原子写入 L2。"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import subprocess
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from fastapi import HTTPException
from sqlmodel import Session, col, select

from app.brain.eval_case_prompts import CASE_SYSTEM
from app.config import settings
from app.models import DebugTrace, EvalCaseCandidate, EvalRun, EvalRunItem, FeedbackEvent, utcnow
from app.taxonomy import EXERCISE_CANONICAL

_TRIAL_LOCK = asyncio.Semaphore(1)
_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_ID_CARD = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
_SUBJECTIVE_TAGS = {"tone", "style", "wording", "too_long", "subjective", "verbose"}
_CLEAR_ON_EDIT = {"reproduced", "fixed", "not_reproducible"}
_REPO = Path(__file__).resolve().parents[3]


def repo_root() -> Path:
    return _REPO


def badcase_dir() -> Path:
    return repo_root() / "eval" / "cases" / "badcase"


def schema_path() -> Path:
    return repo_root() / "eval" / "assertions" / "schema.json"


def verify_script() -> Path:
    return repo_root() / "eval" / "scripts" / "verify-case-static.mjs"


def load_assertion_schema() -> dict[str, Any]:
    return json.loads(schema_path().read_text(encoding="utf-8"))


def assertion_modules_on_disk() -> list[str]:
    root = repo_root() / "eval" / "assertions"
    names: list[str] = []
    for path in sorted(root.glob("*.js")):
        stem = path.name
        if stem.startswith("selftest") or stem.startswith("shape"):
            continue
        names.append(stem)
    return names


def assert_schema_covers_modules() -> list[str]:
    """每个业务断言模块都要在 schema.json 里。shape 与 selftest 除外。"""
    registered = set((load_assertion_schema().get("assertions") or {}).keys())
    missing = [name for name in assertion_modules_on_disk() if name not in registered]
    if missing:
        raise AssertionError(f"schema.json 未登记: {missing}")
    return sorted(registered)


def case_hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def redact_text(text: str) -> str:
    cleaned = _PHONE.sub("[手机号]", text or "")
    cleaned = _EMAIL.sub("[邮箱]", cleaned)
    return _ID_CARD.sub("[身份证]", cleaned)


def strip_user_ids(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: strip_user_ids(item) for key, item in value.items() if key != "user_id"}
    if isinstance(value, list):
        return [strip_user_ids(item) for item in value]
    return value


def redact_case(payload: dict[str, Any]) -> dict[str, Any]:
    data = strip_user_ids(payload)
    vars_ = data.get("vars") if isinstance(data.get("vars"), dict) else {}
    if "question" in vars_:
        vars_["question"] = redact_text(str(vars_.get("question") or ""))
    history = vars_.get("history")
    if isinstance(history, list):
        cleaned = []
        for turn in history:
            if isinstance(turn, dict):
                row = dict(turn)
                row["text"] = redact_text(str(row.get("text") or ""))
                cleaned.append(row)
            else:
                cleaned.append(turn)
        vars_["history"] = cleaned
    data["vars"] = vars_
    return data


def _standard_names() -> set[str]:
    names = {str(item).strip() for item in EXERCISE_CANONICAL.values() if str(item).strip()}
    names.update(str(item).strip() for item in EXERCISE_CANONICAL if str(item).strip())
    try:
        from app.exercises_catalog import ensure_loaded, _get_by_name

        ensure_loaded()
        names.update(str(name).strip() for name in _get_by_name() if str(name).strip())
    except Exception:
        pass
    return {name for name in names if name}


def _phrase_allowed(phrase: str) -> bool:
    text = str(phrase or "").strip()
    if not text:
        return False
    if len(text) <= 6:
        return True
    return text in _standard_names()


def _metric_for(spec: dict[str, Any], config: dict[str, Any]) -> str | None:
    for rule in spec.get("metric_when") or []:
        keys = rule.get("config_true_any") or []
        if any(config.get(key) for key in keys):
            return str(rule.get("metric") or "") or None
    metric = spec.get("metric")
    return str(metric) if metric else None


def validate_assertions(assertions: list[Any]) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """白名单校验并回填 metric。返回 (断言, errors, warnings)。"""
    schema = load_assertion_schema()
    registered = schema.get("assertions") or {}
    judges = schema.get("judges") or {}
    cleaned: list[dict[str, Any]] = []
    errors: list[str] = []
    warnings: list[str] = []
    dims: list[str] = []

    for index, raw in enumerate(assertions or []):
        if not isinstance(raw, dict):
            errors.append(f"断言 {index} 不是对象")
            continue
        kind = str(raw.get("type") or "javascript")
        if kind == "llm-rubric":
            judge_name = str(raw.get("judge") or "")
            prompt = str(raw.get("rubricPrompt") or "")
            judge = judges.get(judge_name) if judge_name else None
            if judge is None and prompt:
                for name, spec in judges.items():
                    if spec.get("rubricPrompt") == prompt:
                        judge_name = name
                        judge = spec
                        break
            if judge is None:
                errors.append(f"未登记的裁判 {judge_name or prompt}")
                continue
            if prompt and prompt != judge.get("rubricPrompt"):
                errors.append(f"裁判路径不匹配 {judge_name}")
                continue
            metric = str(judge.get("metric") or "")
            item = {
                "type": "llm-rubric",
                "judge": judge_name,
                "rubricPrompt": judge.get("rubricPrompt"),
                "value": redact_text(str(raw.get("value") or "")),
                "metric": metric,
            }
            cleaned.append(item)
            if metric and metric not in dims:
                dims.append(metric)
            continue

        value = str(raw.get("value") or "")
        file_name = value.split("/")[-1] if value.startswith("file://") else str(raw.get("file") or "")
        spec = registered.get(file_name)
        if spec is None:
            errors.append(f"未登记的断言 {file_name or value}")
            continue
        if spec.get("deferred") == "stage4":
            errors.append(f"Stage 2 不接收 {file_name}")
            continue
        config = raw.get("config") if isinstance(raw.get("config"), dict) else {}
        allowed = set(spec.get("config_keys") or [])
        unknown = [key for key in config if key not in allowed]
        if unknown:
            errors.append(f"{file_name} 含未登记参数 {unknown}")
            continue
        for key in ("contains", "not_contains"):
            phrases = config.get(key) or []
            if isinstance(phrases, str):
                phrases = [phrases]
            for phrase in phrases:
                if not _phrase_allowed(str(phrase)):
                    warnings.append(f"{key} 词条过长且不是动作标准名：{phrase}")
        metric = _metric_for(spec, config)
        item = {
            "type": "javascript",
            "value": f"file://assertions/{file_name}",
            "config": config,
            "metric": metric,
        }
        cleaned.append(item)
        if metric and metric not in dims:
            dims.append(metric)
    return cleaned, errors, warnings


def _questions_in_doc(doc: Any) -> list[str]:
    found: list[str] = []
    if isinstance(doc, list):
        for item in doc:
            found.extend(_questions_in_doc(item))
        return found
    if not isinstance(doc, dict):
        return found
    vars_ = doc.get("vars")
    if isinstance(vars_, dict) and vars_.get("question"):
        found.append(str(vars_["question"]))
    tests = doc.get("tests")
    if isinstance(tests, list):
        found.extend(_questions_in_doc(tests))
    return found


def similar_cases(question: str, *, limit: int = 3) -> list[dict[str, Any]]:
    needles = {question[i : i + 2] for i in range(max(0, len(question) - 1))}
    if not needles:
        return []
    files = [
        repo_root() / "eval" / "cases-core.yaml",
        repo_root() / "eval" / "cases-core-long.yaml",
        *sorted(badcase_dir().glob("*.yaml")),
    ]
    scored: list[dict[str, Any]] = []
    for path in files:
        if not path.is_file():
            continue
        try:
            doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        for text in _questions_in_doc(doc):
            grams = {text[i : i + 2] for i in range(max(0, len(text) - 1))}
            if not grams:
                continue
            score = len(needles & grams) / len(needles | grams)
            if score <= 0:
                continue
            rel = path.relative_to(repo_root()).as_posix()
            scored.append({"file": rel, "question": text[:80], "score": round(score, 3)})
    scored.sort(key=lambda item: item["score"], reverse=True)
    return scored[:limit]


def _dims_of(assertions: list[dict[str, Any]]) -> list[str]:
    dims: list[str] = []
    for item in assertions:
        metric = item.get("metric")
        if metric and metric not in dims:
            dims.append(str(metric))
    return dims


def schema_catalog_text() -> str:
    """把当前可生题的单轮断言和裁判写进提示词。stage4 不出现。"""
    schema = load_assertion_schema()
    lines = ["可用单轮断言（名字、metric、config_keys）："]
    for name, spec in (schema.get("assertions") or {}).items():
        if spec.get("deferred") == "stage4":
            continue
        keys = ",".join(spec.get("config_keys") or [])
        lines.append(f"- {name} metric={spec.get('metric')} config_keys={keys}")
    lines.append("可用裁判（judge、rubricPrompt、metric）：")
    for name, spec in (schema.get("judges") or {}).items():
        lines.append(f"- {name} {spec.get('rubricPrompt')} metric={spec.get('metric')}")
    return "\n".join(lines)


async def _complete_case(user: str) -> dict[str, Any]:
    from app.brain.llm import TEMPERATURE_STRUCTURED, get_llm

    system = CASE_SYSTEM + "\n\n" + schema_catalog_text()
    raw = await get_llm().complete_json(system, user, temperature=TEMPERATURE_STRUCTURED)
    return raw if isinstance(raw, dict) else {}


def _eval_body_for_trace(trace: DebugTrace | None) -> dict[str, Any]:
    from app.brain.eval_runner import payload_to_eval_body

    payload = trace.payload if trace is not None and isinstance(trace.payload, dict) else {}
    return payload_to_eval_body(payload)


async def _run_verify(
    eval_body: dict[str, Any] | None,
    assertions: list[dict[str, Any]],
    question: str,
    *,
    vars_payload: dict[str, Any] | None = None,
    thread_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    javascript = [item for item in assertions if item.get("type") == "javascript"]
    if not javascript:
        return {"pass": None, "skipped": True, "results": []}
    script = verify_script()
    body_obj: dict[str, Any] = {"assertions": javascript, "question": question}
    if thread_result is not None:
        body_obj["thread_result"] = thread_result
    else:
        body_obj["eval_body"] = eval_body or {}
    if vars_payload is not None:
        body_obj["vars"] = vars_payload
    payload = json.dumps(body_obj, ensure_ascii=False)

    def _call() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["node", str(script)],
            input=payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
            cwd=str(script.parent.parent),
        )

    try:
        proc = await asyncio.to_thread(_call)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"pass": False, "error": str(exc), "results": []}
    text = (proc.stdout or "").strip()
    try:
        data = json.loads(text) if text else {}
    except json.JSONDecodeError:
        data = {"pass": False, "error": (proc.stderr or text)[:500], "results": []}
    if not isinstance(data, dict):
        data = {"pass": False, "error": "静态验证没有返回对象", "results": []}
    data.setdefault("results", [])
    if proc.returncode not in (0, 1) and "error" not in data:
        data["error"] = (proc.stderr or "")[:500]
        data["pass"] = False
    return data


async def _assembled_output(eval_body: dict[str, Any], question: str) -> str:
    """走 eval/lib/to-result.js，让裁判看到和静态断言同一段带卡片摘要的 output。"""
    code = (
        "const {toResult}=require('./lib/to-result.js');"
        "let s='';process.stdin.on('data',d=>s+=d);"
        "process.stdin.on('end',()=>{const b=JSON.parse(s||'{}');"
        "process.stdout.write(String(toResult(b,{question:b.question||''}).output??''));});"
    )
    payload = json.dumps({**eval_body, "question": question}, ensure_ascii=False)

    def _call() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["node", "-e", code],
            input=payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
            cwd=str(repo_root() / "eval"),
        )

    try:
        proc = await asyncio.to_thread(_call)
    except (OSError, subprocess.TimeoutExpired):
        return str(eval_body.get("answer") or "")
    if proc.returncode != 0:
        return str(eval_body.get("answer") or "")
    return proc.stdout or ""


def _as_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "pass"}
    return bool(value)


async def _run_rubrics(question: str, output: str, assertions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """用 judges/*.txt 跑 llm-rubric。没有裁判断言时返回空列表。"""
    from app.brain.llm import TEMPERATURE_STRUCTURED, get_llm

    results: list[dict[str, Any]] = []
    for item in assertions:
        if item.get("type") != "llm-rubric":
            continue
        prompt_ref = str(item.get("rubricPrompt") or "")
        relative = prompt_ref.removeprefix("file://")
        path = repo_root() / "eval" / relative
        try:
            template = path.read_text(encoding="utf-8")
        except OSError as exc:
            results.append(
                {
                    "type": "llm-rubric",
                    "metric": item.get("metric"),
                    "judge": item.get("judge"),
                    "pass": False,
                    "score": 0,
                    "reason": f"裁判模板读不到：{exc}",
                }
            )
            continue
        filled = (
            template.replace("{{ question }}", question)
            .replace("{{ output }}", output)
            .replace("{{ rubric }}", str(item.get("value") or ""))
        )
        try:
            try:
                judge_llm = get_llm("judge")  # type: ignore[call-arg]
            except TypeError:
                judge_llm = get_llm()
            raw = await judge_llm.complete_json(
                filled,
                "只返回 JSON：{\"pass\":bool,\"score\":number,\"reason\":string}",
                temperature=TEMPERATURE_STRUCTURED,
            )
        except Exception as exc:
            raw = {"pass": False, "score": 0, "reason": str(exc)}
        if not isinstance(raw, dict):
            raw = {"pass": False, "score": 0, "reason": "裁判没有返回对象"}
        passed = _as_bool(raw.get("pass"))
        try:
            score = float(raw.get("score") if raw.get("score") is not None else (1 if passed else 0))
        except (TypeError, ValueError):
            score = 1.0 if passed else 0.0
        results.append(
            {
                "type": "llm-rubric",
                "metric": item.get("metric"),
                "judge": item.get("judge"),
                "pass": passed,
                "score": score,
                "reason": str(raw.get("reason") or ""),
            }
        )
    return results


def _round_pass(checked: dict[str, Any], rubric_results: list[dict[str, Any]]) -> bool:
    """JS 被跳过不是失败。整轮要看 JS 与裁判是否都过。"""
    if checked.get("error"):
        return False
    if checked.get("skipped"):
        js_ok = True
    else:
        js_ok = checked.get("pass") is True
    if checked.get("skipped") and not rubric_results:
        return False
    return js_ok and all(item.get("pass") for item in rubric_results)


def _replay_of(trace: DebugTrace | None, snapshot: dict[str, Any]) -> dict[str, Any]:
    payload = trace.payload if trace is not None and isinstance(trace.payload, dict) else {}
    replay = payload.get("replay_fixture") if isinstance(payload.get("replay_fixture"), dict) else {}
    if replay:
        return replay
    return snapshot if isinstance(snapshot, dict) else {}


def _vars_from_replay(row: FeedbackEvent, replay: dict[str, Any]) -> dict[str, Any]:
    profile = replay.get("profile") if isinstance(replay.get("profile"), dict) else {}
    history = replay.get("history") if isinstance(replay.get("history"), list) else []
    draft = replay.get("input_draft") if isinstance(replay.get("input_draft"), dict) else {}
    vars_: dict[str, Any] = {
        "question": redact_text(row.question or ""),
        "history": history,
        "profile": profile,
    }
    if draft.get("title"):
        vars_["draft_title"] = draft.get("title")
    if draft.get("items"):
        vars_["draft_items"] = draft.get("items")
    for key in (
        "chat_mode",
        "context_session_id",
        "stats_fixture",
        "exercise_stats_fixture",
        "history_fixture",
        "search_fixture",
        "active_plan",
    ):
        if replay.get(key) not in (None, [], {}):
            vars_[key] = replay.get(key)
    return redact_case({"vars": vars_})["vars"]


def _assertions_from_model(raw: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for row in raw.get("assertions") or []:
        if isinstance(row, dict):
            items.append(row)
    rubric = raw.get("rubric")
    if isinstance(rubric, dict) and rubric.get("judge"):
        items.append(
            {
                "type": "llm-rubric",
                "judge": rubric.get("judge"),
                "value": rubric.get("value") or "",
            }
        )
    return items


def _gate_after_edit(cleaned: list[dict[str, Any]], errors: list[str], warnings: list[str]) -> str:
    if errors:
        return "gate_failed"
    has_js = any(item.get("type") == "javascript" for item in cleaned)
    has_rubric = any(item.get("type") == "llm-rubric" for item in cleaned)
    if not has_js and has_rubric:
        return "judge_only"
    if warnings:
        return "needs_review"
    return "gate_passed"


def _gate_status(errors: list[str], warnings: list[str], *, judge_only: bool, static: dict[str, Any] | None) -> str:
    if errors:
        return "gate_failed"
    if judge_only:
        return "judge_only"
    if warnings:
        return "needs_review"
    if static and static.get("skipped"):
        return "gate_passed"
    if static and static.get("pass") is True:
        return "gate_failed"
    if static and static.get("error") and static.get("pass") is not False:
        return "gate_failed"
    return "gate_passed"


def _json_text(value: Any) -> str:
    return redact_text(json.dumps(value, ensure_ascii=False, default=str))


def _join_words(value: Any) -> str:
    if isinstance(value, list):
        return "、".join(str(item) for item in value if str(item).strip())
    if value in (None, "", [], {}):
        return ""
    return str(value)


def _humanize_assertion(item: dict[str, Any]) -> str:
    """把断言收成审核人能看的一句话，不露出文件名。"""
    if item.get("type") == "llm-rubric" or item.get("judge"):
        text = str(item.get("value") or "").strip()
        if text and "file://" not in text and not text.endswith(".js"):
            return text
        return "由 AI 质量裁判按人话标准打分"
    cfg = item.get("config") if isinstance(item.get("config"), dict) else {}
    bits: list[str] = []
    for key, label in (
        ("contains", "回复里要出现"),
        ("not_contains", "回复里不能出现"),
        ("any_of", "回复里至少出现其中一个"),
        ("items_has", "卡片里要有"),
        ("items_not_has", "卡片里不能安排"),
        ("items_joint_stress_forbid", "要避开这些高压力关节"),
        ("muscles_include", "要练到"),
        ("route", "应走这条路径"),
        ("topic", "意图应是"),
        ("branch", "分支应是"),
    ):
        words = _join_words(cfg.get(key))
        if words:
            bits.append(f"{label}：{words}")
    if cfg.get("exists") is True:
        bits.append("需要给出训练卡片")
    if cfg.get("empty") is True:
        bits.append("这时不应出卡片")
    if cfg.get("forbid_jargon"):
        bits.append("不能出现内部黑话")
    if cfg.get("forbid_weight"):
        bits.append("不能编造具体重量")
    if cfg.get("weights_from_stats"):
        bits.append("重量要对齐这个人的历史记录")
    return "；".join(bits)


def _humanize_assertions(assertions: list[Any]) -> str:
    lines: list[str] = []
    for raw in assertions:
        if not isinstance(raw, dict):
            continue
        line = _humanize_assertion(raw)
        if line:
            lines.append(line)
    return "\n".join(lines)


def _card_type_of(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("card_type") or "")
    return ""


async def _author_once(row: FeedbackEvent, replay: dict[str, Any], extra: str, prior: dict[str, Any] | None) -> dict[str, Any]:
    snap = row.snapshot if isinstance(row.snapshot, dict) else {}
    intent = snap.get("intent") if isinstance(snap.get("intent"), dict) else replay.get("intent")
    user = (
        f"{schema_catalog_text()}\n"
        f"用户差评备注={row.note or ''}\n"
        f"审核人补充意见={extra or ''}\n"
        f"tags={list(row.tags or [])}\n"
        f"question={redact_text(row.question or '')}\n"
        f"answer={redact_text(row.answer or '')}\n"
        f"route={replay.get('route') or snap.get('route')}\n"
        f"branch={snap.get('branch')}\n"
        f"profile={_json_text(replay.get('profile'))}\n"
        f"history={_json_text(replay.get('history'))}\n"
        f"input_draft={_json_text(replay.get('input_draft'))}\n"
        f"output_card={_json_text(replay.get('output_card'))}\n"
        f"intent={_json_text(intent)}\n"
        f"tool_calls={_json_text(replay.get('tool_calls'))}\n"
        f"replay_fidelity={replay.get('replay_fidelity') or 'full'}\n"
    )
    card_type = _card_type_of(replay.get("output_card")) or _card_type_of(snap.get("output_card"))
    if card_type == "training_draft":
        user += (
            "现场 output_card 是 training_draft。"
            "若差评涉及动作安排或避伤，断言落到 card.js 或 llm-rubric，不要只写 text.js。\n"
        )
    if prior and prior.get("errors"):
        user += f"上一版白名单报错，请改成已登记的断言和参数：{prior.get('errors')}\n"
    if prior and prior.get("static"):
        user += (
            "上一版静态验证在历史回答上全 PASS，没有卡住差评。请改断言。结果="
            f"{json.dumps(prior.get('static'), ensure_ascii=False)[:1200]}\n"
        )
    try:
        return await _complete_case(user)
    except Exception:
        return {}


def _fallback_raw(row: FeedbackEvent) -> dict[str, Any]:
    tags = set(row.tags or [])
    if tags and tags <= _SUBJECTIVE_TAGS:
        return {
            "judge_only": True,
            "root_cause": "subjective",
            "fix_hint": "主观体验走裁判，不写死词。",
            "summary": row.note or "主观差评",
            "assertions": [],
            "rubric": {"judge": "qa_quality_v2", "value": redact_text(row.note or "回答是否清楚好读")},
        }
    token = "随便" if "随便" in (row.answer or "") else "胡编"
    return {
        "judge_only": False,
        "root_cause": "bad_answer",
        "fix_hint": "用短词卡住不该出现的说法。",
        "summary": row.note or "差评",
        "assertions": [{"file": "text.js", "config": {"not_contains": [token]}}],
        "rubric": None,
    }


async def generate_from_feedback(session: Session, feedback_id: int, *, note: str | None = None) -> dict[str, Any]:
    row = session.get(FeedbackEvent, feedback_id)
    if row is None or row.rating != "down":
        raise HTTPException(status_code=404, detail="差评不存在")
    trace = session.get(DebugTrace, row.trace_id) if row.trace_id else None
    replay = _replay_of(trace, row.snapshot or {})
    fidelity = str(replay.get("replay_fidelity") or "full")
    if fidelity not in {"full", "partial"}:
        fidelity = "full"
    tags = set(row.tags or [])
    extra = (note or "").strip()

    existing = session.exec(
        select(EvalCaseCandidate).where(EvalCaseCandidate.feedback_id == feedback_id)
    ).first()
    history: list[dict[str, Any]] = []
    if existing is not None:
        prior = existing.gate_report if isinstance(existing.gate_report, dict) else {}
        history = list(prior.get("history") or [])
        history.append(
            {
                "status": existing.status,
                "gate_status": existing.gate_status,
                "case_hash": existing.case_hash,
                "case_payload": existing.case_payload,
            }
        )

    raw: dict[str, Any] = {}
    static: dict[str, Any] | None = None
    assertions: list[dict[str, Any]] = []
    errors: list[str] = []
    warnings: list[str] = []
    judge_only = False
    prior: dict[str, Any] | None = None
    for attempt in range(2):
        produced = await _author_once(row, replay, extra, prior)
        if not produced.get("root_cause") and not produced.get("assertions") and not produced.get("judge_only"):
            produced = _fallback_raw(row)
        judge_only = bool(produced.get("judge_only")) or (bool(tags) and tags <= _SUBJECTIVE_TAGS)
        draft_assertions = _assertions_from_model(produced)
        if judge_only:
            draft_assertions = [item for item in draft_assertions if item.get("type") == "llm-rubric" or item.get("judge")]
            if not any(item.get("type") == "llm-rubric" or item.get("judge") for item in draft_assertions):
                draft_assertions.append(
                    {"type": "llm-rubric", "judge": "qa_quality_v2", "value": redact_text(extra or row.note or "回答是否好读")}
                )
        assertions, errors, warnings = validate_assertions(draft_assertions)
        raw = produced
        if errors and attempt == 0 and not judge_only:
            prior = {"errors": errors}
            continue
        if errors or judge_only or fidelity == "partial":
            if judge_only or fidelity == "partial":
                static = {"skipped": True, "reason": "judge_only" if judge_only else "replay_fidelity_partial"}
            break
        static = await _run_verify(_eval_body_for_trace(trace), assertions, redact_text(row.question or ""))
        if static.get("pass") is True and attempt == 0:
            prior = {"static": static}
            continue
        break

    diagnosis = {
        "root_cause": str(raw.get("root_cause") or "other"),
        "fix_hint": redact_text(str(raw.get("fix_hint") or "")),
        "summary": redact_text(str(raw.get("summary") or "")),
        "judge_only": judge_only,
        "note": redact_text(extra or row.note or ""),
    }
    payload = redact_case(
        {
            "description": diagnosis["summary"] or f"FB-{row.id}",
            "vars": _vars_from_replay(row, replay),
            "assert": assertions,
            "metadata": {
                "dims": _dims_of(assertions),
                "feedback_id": row.id,
                "source": "badcase",
            },
        }
    )
    gate = _gate_status(errors, warnings, judge_only=judge_only, static=static)
    report = {
        "errors": errors,
        "warnings": warnings,
        "similar_cases": similar_cases(str(payload["vars"].get("question") or "")),
        "static_results": static or {},
        "history": history,
    }
    now = utcnow()
    if existing is None:
        existing = EvalCaseCandidate(
            feedback_id=feedback_id,
            trace_id=row.trace_id,
            created_at=now,
        )
    existing.trace_id = row.trace_id
    existing.status = "draft"
    existing.gate_status = gate
    existing.replay_fidelity = fidelity
    existing.diagnosis = diagnosis
    existing.case_payload = payload
    existing.case_hash = case_hash(payload)
    existing.gate_report = report
    existing.trial_result = None
    existing.updated_at = now
    row.ai_diagnosis = diagnosis
    if row.export_status != "exported":
        row.export_status = "pending"
    session.add(existing)
    session.add(row)
    session.commit()
    session.refresh(existing)
    return candidate_out(existing, session)


def review_meta(payload: dict[str, Any] | None) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """从 trace 里取出 Langfuse 外链和后台回放需要的现场摘要。"""
    body = payload if isinstance(payload, dict) else {}
    replay = body.get("replay_fixture") if isinstance(body.get("replay_fixture"), dict) else {}
    langfuse = body.get("langfuse") if isinstance(body.get("langfuse"), dict) else {}
    if not langfuse and isinstance(replay.get("langfuse"), dict):
        langfuse = replay["langfuse"]
    link = None
    if langfuse.get("trace_url") or langfuse.get("trace_id"):
        link = {"trace_id": langfuse.get("trace_id"), "trace_url": langfuse.get("trace_url")}
    graph = body.get("graph") if isinstance(body.get("graph"), dict) else {}
    grounding = body.get("grounding") if isinstance(body.get("grounding"), dict) else {}
    extra: dict[str, Any] = {}
    route = graph.get("route") or replay.get("route")
    branch = grounding.get("branch") or replay.get("branch")
    if route:
        extra["route"] = route
    if branch:
        extra["branch"] = branch
    for key in ("active_plan", "chat_mode", "input_draft", "output_card", "profile", "history"):
        if replay.get(key) not in (None, "", [], {}):
            extra[key] = replay.get(key)
    profile = extra.get("profile") if isinstance(extra.get("profile"), dict) else {}
    if profile.get("avoid_exercises"):
        extra["avoid_exercises"] = list(profile.get("avoid_exercises") or [])
    return link, extra


def candidate_out(
    row: EvalCaseCandidate,
    session: Session | None = None,
    *,
    trace: DebugTrace | None = None,
    feedback: FeedbackEvent | None = None,
) -> dict[str, Any]:
    langfuse = None
    snapshot_extra: dict[str, Any] | None = None
    if trace is None and session is not None and row.trace_id:
        trace = session.get(DebugTrace, row.trace_id)
    if trace is not None:
        langfuse, extra = review_meta(trace.payload if isinstance(trace.payload, dict) else None)
        snapshot_extra = extra or None
    if feedback is None and session is not None:
        feedback = session.get(FeedbackEvent, row.feedback_id)
    diagnosis = row.diagnosis if isinstance(row.diagnosis, dict) else {}
    payload = row.case_payload if isinstance(row.case_payload, dict) else {}
    meta = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    saved_standard = str(diagnosis.get("expected_standard") or "").strip()
    expected = saved_standard or _humanize_assertions(list(payload.get("assert") or []))
    return {
        "id": row.id,
        "feedback_id": row.feedback_id,
        "trace_id": row.trace_id,
        "status": row.status,
        "gate_status": row.gate_status,
        "replay_fidelity": row.replay_fidelity,
        "diagnosis": diagnosis,
        "problem": str(diagnosis.get("fix_hint") or diagnosis.get("summary") or ""),
        "expected_standard": expected,
        "dims": [str(item) for item in (meta.get("dims") or []) if item],
        "case_payload": payload,
        "case_hash": row.case_hash,
        "gate_report": row.gate_report or {},
        "trial_result": row.trial_result,
        "promoted_file": row.promoted_file,
        "answer": (feedback.answer if feedback is not None else "") or "",
        "tags": list(feedback.tags or []) if feedback is not None else [],
        "note": (feedback.note if feedback is not None else "") or "",
        "langfuse": langfuse,
        "snapshot_extra": snapshot_extra,
        "output_card": (snapshot_extra or {}).get("output_card"),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def list_candidates(session: Session, *, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    q = select(EvalCaseCandidate)
    if status and status not in {"", "all"}:
        q = q.where(EvalCaseCandidate.status == status)
    rows = list(session.exec(q.order_by(col(EvalCaseCandidate.id).desc()).limit(max(1, min(limit, 200)))).all())
    trace_ids = [row.trace_id for row in rows if row.trace_id]
    feedback_ids = [row.feedback_id for row in rows]
    traces = {
        int(item.id): item
        for item in session.exec(select(DebugTrace).where(col(DebugTrace.id).in_(trace_ids))).all()
        if item.id is not None
    } if trace_ids else {}
    feedbacks = {
        int(item.id): item
        for item in session.exec(select(FeedbackEvent).where(col(FeedbackEvent.id).in_(feedback_ids))).all()
        if item.id is not None
    } if feedback_ids else {}
    return [
        candidate_out(
            row,
            session,
            trace=traces.get(int(row.trace_id)) if row.trace_id else None,
            feedback=feedbacks.get(int(row.feedback_id)),
        )
        for row in rows
    ]


def get_candidate(session: Session, candidate_id: int) -> EvalCaseCandidate:
    row = session.get(EvalCaseCandidate, candidate_id)
    if row is None:
        raise HTTPException(status_code=404, detail="候选不存在")
    return row


def patch_candidate(
    session: Session,
    candidate_id: int,
    *,
    case_payload: dict[str, Any] | None = None,
    assertions: list[Any] | None = None,
    dims: list[str] | None = None,
    expected_standard: str | None = None,
) -> dict[str, Any]:
    row = get_candidate(session, candidate_id)
    if row.status in {"promoted", "rejected"}:
        raise HTTPException(status_code=409, detail="该候选已结束，不能再改断言")
    payload = dict(case_payload or row.case_payload or {})
    diagnosis = dict(row.diagnosis or {})
    if assertions is not None:
        payload["assert"] = assertions
    if expected_standard is not None:
        text = redact_text(expected_standard.strip())
        diagnosis["expected_standard"] = text
        asserts = [dict(item) if isinstance(item, dict) else item for item in (payload.get("assert") or [])]
        updated = False
        for item in asserts:
            if isinstance(item, dict) and (item.get("type") == "llm-rubric" or item.get("judge")):
                item["value"] = text
                item["type"] = "llm-rubric"
                updated = True
                break
        if text and not updated:
            asserts.append({"type": "llm-rubric", "judge": "qa_quality_v2", "value": text})
        payload["assert"] = asserts
    cleaned, errors, warnings = validate_assertions(list(payload.get("assert") or []))
    payload["assert"] = cleaned
    payload = redact_case(payload)
    meta = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    meta["dims"] = _dims_of(cleaned)
    if dims is not None:
        picked = [str(item).strip() for item in dims if str(item).strip()][:8]
        if picked:
            meta["dims"] = picked
    payload["metadata"] = meta
    report = dict(row.gate_report or {})
    report["errors"] = errors
    report["warnings"] = warnings
    report["similar_cases"] = similar_cases(str((payload.get("vars") or {}).get("question") or ""))
    row.case_payload = payload
    row.case_hash = case_hash(payload)
    row.diagnosis = diagnosis
    row.gate_report = report
    row.gate_status = _gate_after_edit(cleaned, errors, warnings)
    if row.status in _CLEAR_ON_EDIT:
        row.status = "draft"
        row.trial_result = None
    row.updated_at = utcnow()
    session.add(row)
    session.commit()
    session.refresh(row)
    return candidate_out(row, session)


def _sync_feedback(session: Session, row: EvalCaseCandidate, export_status: str | None) -> None:
    if export_status is None:
        return
    event = session.get(FeedbackEvent, row.feedback_id)
    if event is None:
        return
    event.export_status = export_status
    session.add(event)


def _slim_cards(cards: Any) -> list[dict[str, Any]]:
    """试跑结果只留标题和组次，给后台直接渲染。"""
    out: list[dict[str, Any]] = []
    if not isinstance(cards, list):
        return out
    for card in cards:
        if not isinstance(card, dict):
            continue
        ctype = str(card.get("card_type") or "")
        if ctype not in {"training_draft", "plan_recommend", "exercise_ref"}:
            continue
        items: list[dict[str, Any]] = []
        for raw in card.get("items") or []:
            if not isinstance(raw, dict):
                continue
            title = str(raw.get("title") or "").strip()
            if not title:
                continue
            meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
            items.append(
                {
                    "title": title,
                    "sets": raw.get("sets") if raw.get("sets") not in (None, "") else meta.get("sets"),
                    "reps": raw.get("reps") if raw.get("reps") not in (None, "") else meta.get("reps"),
                    "weight": raw.get("weight") if raw.get("weight") not in (None, "") else meta.get("weight"),
                }
            )
        out.append({"card_type": ctype, "title": str(card.get("title") or ""), "items": items})
    return out


def _turn_cards(turn: dict[str, Any]) -> list[dict[str, Any]]:
    meta_items = turn.get("card_items_meta") if isinstance(turn.get("card_items_meta"), list) else []
    items: list[dict[str, Any]] = []
    for raw in meta_items:
        if not isinstance(raw, dict):
            continue
        meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
        title = str(raw.get("title") or "").strip()
        if not title:
            continue
        items.append(
            {
                "title": title,
                "sets": meta.get("sets"),
                "reps": meta.get("reps"),
                "weight": meta.get("weight"),
            }
        )
    names = turn.get("card_items") if isinstance(turn.get("card_items"), list) else []
    if not items and names:
        items = [{"title": str(name), "sets": None, "reps": None, "weight": None} for name in names if name]
    if not items and not turn.get("card_title"):
        return []
    return [{"card_type": "training_draft", "title": str(turn.get("card_title") or ""), "items": items}]


async def run_candidate_trial(session: Session, candidate_id: int, *, runs: int | None = None) -> dict[str, Any]:
    if not settings.eval_live_trial_enabled:
        raise HTTPException(status_code=409, detail="进程内试跑已关闭")
    row = get_candidate(session, candidate_id)
    if row.status in {"promoted", "rejected"}:
        raise HTTPException(status_code=409, detail="该候选不能再试跑")
    if row.gate_status == "gate_failed":
        raise HTTPException(status_code=409, detail="白名单未通过")
    planned = runs
    if planned is None:
        planned = settings.eval_trial_fix_runs if row.status == "reproduced" else settings.eval_trial_repro_runs
    planned = max(1, min(int(planned), 5))
    payload = row.case_payload or {}
    vars_ = payload.get("vars") if isinstance(payload.get("vars"), dict) else {}
    question = str(vars_.get("question") or "")
    chat_mode = str(vars_.get("chat_mode") or "coach")
    assertions = list(payload.get("assert") or [])
    items: list[dict[str, Any]] = []

    async with _TRIAL_LOCK:
        from app.brain.eval_runner import run_eval_qa_inprocess

        for _ in range(planned):
            body = await run_eval_qa_inprocess(
                {**vars_, "question": question},
                trace_tags=["gym-coach", "eval", "trial", chat_mode],
            )
            checked = await _run_verify(body, assertions, question)
            output = str(checked.get("output") or "")
            if not output:
                output = await _assembled_output(body, question)
            rubric_results = await _run_rubrics(question, output, assertions)
            results = list(checked.get("results") or []) + rubric_results
            items.append(
                {
                    "pass": _round_pass(checked, rubric_results),
                    "answer": output[:4000],
                    "cards": _slim_cards(body.get("cards")),
                    "results": results,
                    "error": checked.get("error"),
                }
            )

    pass_count = sum(1 for item in items if item["pass"])
    fail_count = len(items) - pass_count
    all_pass = fail_count == 0 and bool(items)
    any_fail = fail_count > 0
    forced = None
    status = row.status
    if status in {"draft", "not_reproducible"}:
        status = "reproduced" if any_fail else "not_reproducible"
    elif status == "reproduced":
        if all_pass and planned >= settings.eval_trial_fix_runs:
            if row.replay_fidelity == "partial":
                forced = "partial 候选禁止自动转 fixed"
            else:
                status = "fixed"
        elif any_fail:
            status = "reproduced"
    elif status == "fixed" and any_fail:
        status = "reproduced"
    trial = {
        "runs": planned,
        "pass_count": pass_count,
        "fail_count": fail_count,
        "case_hash": row.case_hash if status == "fixed" else None,
        "items": items,
        "forced_reason": forced,
    }
    row.status = status
    row.trial_result = trial
    row.updated_at = utcnow()
    _sync_feedback(session, row, "pending")
    session.add(row)
    session.commit()
    session.refresh(row)
    return candidate_out(row, session)


def force_fixed(session: Session, candidate_id: int, *, reason: str) -> dict[str, Any]:
    row = get_candidate(session, candidate_id)
    if row.status != "not_reproducible":
        raise HTTPException(status_code=409, detail="只有未复现的候选可以人工放行")
    text = (reason or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="需要填写放行原因")
    row.status = "fixed"
    row.trial_result = {
        "runs": 0,
        "pass_count": 0,
        "fail_count": 0,
        "case_hash": row.case_hash,
        "items": [],
        "forced_reason": text,
    }
    row.updated_at = utcnow()
    session.add(row)
    session.commit()
    session.refresh(row)
    return candidate_out(row, session)


def _locked_replace(replace_file: str) -> Path:
    root = badcase_dir().resolve()
    raw = Path(replace_file)
    if raw.is_absolute() or ".." in raw.parts:
        raise HTTPException(status_code=400, detail="替换路径必须位于 eval/cases/badcase/")
    target = (root / raw).resolve()
    if not target.is_relative_to(root) or target == root or not target.is_file():
        raise HTTPException(status_code=400, detail="替换路径必须位于 eval/cases/badcase/ 且文件已存在")
    return target


def _dump_yaml(payload: dict[str, Any]) -> str:
    return yaml.safe_dump(payload, allow_unicode=True, sort_keys=False)


def promote_candidate(
    session: Session,
    candidate_id: int,
    *,
    replace_file: str | None = None,
    direct: bool = False,
) -> dict[str, Any]:
    row = get_candidate(session, candidate_id)
    if row.status in {"promoted", "rejected"}:
        raise HTTPException(status_code=409, detail="该差评已结束，不能再收录")
    report = row.gate_report if isinstance(row.gate_report, dict) else {}
    if report.get("errors"):
        raise HTTPException(status_code=409, detail="白名单未通过")
    if not direct:
        if row.status != "fixed":
            raise HTTPException(status_code=409, detail="只有 fixed 可以入 L2")
        trial = row.trial_result if isinstance(row.trial_result, dict) else {}
        if trial.get("case_hash") != row.case_hash:
            raise HTTPException(status_code=409, detail="试跑绑定的 case_hash 与当前题目不一致")
    payload = redact_case(dict(row.case_payload or {}))
    text = _dump_yaml(payload)
    old = _locked_replace(replace_file) if replace_file else None
    rel = f"eval/cases/badcase/BC-{date.today():%Y%m%d}-{row.id}.yaml"
    dest = repo_root() / rel
    write_mode = "file"
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, dest)
        if old is not None and old.resolve() != dest.resolve():
            old.unlink()
    except OSError:
        write_mode = "db_only"
        tmp = dest.with_suffix(dest.suffix + ".tmp")
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    row.status = "promoted"
    row.promoted_file = rel if write_mode == "file" else None
    row.case_payload = payload
    row.updated_at = utcnow()
    _sync_feedback(session, row, "exported")
    session.add(row)
    session.commit()
    session.refresh(row)
    out = candidate_out(row, session)
    out["write_mode"] = write_mode
    out["yaml"] = text
    return out


def reject_candidate(session: Session, candidate_id: int) -> dict[str, Any]:
    row = get_candidate(session, candidate_id)
    if row.status == "promoted":
        raise HTTPException(status_code=409, detail="已入 L2 的题不能忽略")
    row.status = "rejected"
    row.updated_at = utcnow()
    _sync_feedback(session, row, "discarded")
    session.add(row)
    session.commit()
    session.refresh(row)
    return candidate_out(row, session)


def delete_badcase_suite_case(file_name: str) -> dict[str, Any]:
    target = _locked_replace(file_name)
    target.unlink()
    return {"ok": True, "deleted": target.name}


_CASE_CODE_RE = re.compile(r"\b([A-Z]{1,3}-\d{1,3}|[CR]L?\d{2,3})\b")
_TITLE_PREFIX_RE = re.compile(r"^(?:\[[^\]]+\]\s*)?(?:[A-Z]{1,3}-\d{1,3}\s*|[CR]L?\d{2,3}\s*)?")


def _clean_title(desc: str, fallback: str) -> str:
    cleaned = _TITLE_PREFIX_RE.sub("", desc or "").strip()
    return cleaned or desc or fallback


def _load_latest_eval_runs() -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    out_dir = repo_root() / "eval" / "out"
    by_desc: dict[str, dict[str, Any]] = {}
    summary: dict[str, Any] = {}
    for key, filename in (("single", "core-qa.json"), ("thread", "core-long.json")):
        path = out_dir / filename
        if not path.is_file():
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        res_wrap = raw.get("results") if isinstance(raw.get("results"), dict) else {}
        rows = res_wrap.get("results") if isinstance(res_wrap.get("results"), list) else []
        ran_at = res_wrap.get("timestamp")
        latencies: list[int] = []
        passed = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            tc = row.get("testCase") if isinstance(row.get("testCase"), dict) else {}
            desc = str(tc.get("description") or "").strip()
            ok = bool(row.get("success"))
            lat = row.get("latencyMs")
            lat_int = int(lat) if isinstance(lat, (int, float)) else None
            if lat_int is not None:
                latencies.append(lat_int)
            if ok:
                passed += 1
            if desc:
                by_desc[desc] = {
                    "pass": ok,
                    "latency_ms": lat_int,
                    "score": row.get("score"),
                    "ran_at": ran_at,
                }
        latencies.sort()
        p50 = latencies[len(latencies) // 2] if latencies else None
        summary[key] = {
            "passed": passed,
            "total": len(rows),
            "p50_ms": p50,
            "ran_at": ran_at,
        }
    return by_desc, summary


def _extract_case_entry(
    raw: dict[str, Any],
    *,
    suite: str,
    file_name: str,
    index: int,
    runs_by_desc: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    desc = str(raw.get("description") or "").strip()
    meta = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
    vars_ = raw.get("vars") if isinstance(raw.get("vars"), dict) else {}
    domain = str(meta.get("domain") or "").strip()
    dims_raw = meta.get("dims")
    if domain:
        dims = [domain.split(".", 1)[0]]
    elif isinstance(dims_raw, list) and dims_raw:
        dims = [str(d).split(".", 1)[0] for d in dims_raw if d]
    elif meta.get("dim"):
        dims = [str(meta.get("dim")).split(".", 1)[0]]
    else:
        dims = ["other"]
    tags = [str(t) for t in (raw.get("tags") or []) if t]
    turns_raw = ((vars_.get("thread") or {}).get("turns") or []) if isinstance(vars_.get("thread"), dict) else []
    turns = [
        str(t.get("text") if isinstance(t, dict) else t)
        for t in turns_raw
        if t
    ]
    question = str(vars_.get("question") or (turns[0] if turns else "") or vars_.get("name") or "").strip()
    asserts = [a for a in (raw.get("assert") or []) if isinstance(a, dict)]
    m = _CASE_CODE_RE.search(desc)
    if suite == "l2_badcase":
        code = Path(file_name).stem
    elif m:
        code = m.group(1)
    else:
        code = f"{'CL' if suite == 'l1_thread' else 'C'}{index:02d}"
    return {
        "code": code,
        "suite": suite,
        "file": file_name,
        "title": _clean_title(desc, question or code),
        "description": desc or code,
        "tags": tags,
        "domain": domain or None,
        "dims": dims,
        "p0": bool(meta.get("p0")),
        "question": question,
        "turns": turns,
        "has_history": bool(vars_.get("history")),
        "assert_count": len(asserts),
        "asserts": asserts,
        "last_run": (runs_by_desc or {}).get(desc) if desc else None,
    }


def _load_yaml_suite(
    path: Path,
    *,
    suite: str,
    runs_by_desc: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    if not isinstance(parsed, list):
        return []
    rel = path.name
    return [
        _extract_case_entry(row, suite=suite, file_name=rel, index=idx, runs_by_desc=runs_by_desc)
        for idx, row in enumerate(parsed, start=1)
        if isinstance(row, dict)
    ]


_SINGLE_SUITE_FILES = (
    "cases-core.yaml",
    "cases-fat-loss-regression.yaml",
    "cases-multi-intent.yaml",
    "cases-v2-single.yaml",
    "cases-nutrition-v2.yaml",
)


def overlay_admin_last_runs(session: Session, suites: dict[str, Any]) -> None:
    """题库最近跑分优先读最近一次成功的后台评测，盖过本地 promptfoo 文件。"""
    found: dict[str, dict[str, Any]] = {}
    runs: list[EvalRun] = []
    for status in ("completed", "done"):
        runs.extend(
            session.exec(
                select(EvalRun).where(EvalRun.status == status).order_by(col(EvalRun.id).desc()).limit(12)
            ).all()
        )
    runs.sort(key=lambda item: item.id or 0, reverse=True)
    for run in runs[:12]:
        if run.id is None:
            continue
        items = session.exec(select(EvalRunItem).where(EvalRunItem.run_id == run.id)).all()
        grouped: dict[str, list[EvalRunItem]] = {}
        for item in items:
            code = str(item.case_code or "").strip()
            if not code or code in found:
                continue
            grouped.setdefault(code, []).append(item)
        ran_at = run.finished_at.isoformat() if run.finished_at else None
        for code, group in grouped.items():
            if code in found:
                continue
            lats = sorted(int(item.latency_ms) for item in group if isinstance(item.latency_ms, int))
            found[code] = {
                "pass": all(bool(item.passed) for item in group),
                "latency_ms": lats[len(lats) // 2] if lats else None,
                "score": group[0].score,
                "ran_at": ran_at,
            }
    if not found:
        return
    for key in ("l1_single", "l1_thread", "l2_badcase"):
        for case in suites.get(key) or []:
            if not isinstance(case, dict):
                continue
            hit = found.get(str(case.get("code") or ""))
            if hit:
                case["last_run"] = hit


def list_eval_suites() -> dict[str, Any]:
    root = repo_root() / "eval"
    runs_by_desc, latest_runs = _load_latest_eval_runs()
    l1_single: list[dict[str, Any]] = []
    for fname in _SINGLE_SUITE_FILES:
        l1_single.extend(_load_yaml_suite(root / fname, suite="l1_single", runs_by_desc=runs_by_desc))
    l1_thread = _load_yaml_suite(root / "cases-core-long.yaml", suite="l1_thread", runs_by_desc=runs_by_desc)
    l2_badcase: list[dict[str, Any]] = []
    bc_dir = badcase_dir()
    if bc_dir.is_dir():
        for idx, path in enumerate(sorted(bc_dir.glob("*.yaml")), start=1):
            try:
                parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            if isinstance(parsed, dict):
                l2_badcase.append(
                    _extract_case_entry(parsed, suite="l2_badcase", file_name=path.name, index=idx, runs_by_desc=runs_by_desc)
                )

    dimensions: dict[str, int] = {}
    for item in (*l1_single, *l1_thread, *l2_badcase):
        for dim in item["dims"] or ["other"]:
            dimensions[dim] = dimensions.get(dim, 0) + 1

    return {
        "l1_single": l1_single,
        "l1_thread": l1_thread,
        "l2_badcase": l2_badcase,
        "dimensions": dimensions,
        "latest_runs": latest_runs,
    }


def _find_raw_suite_case(suite: str, code: str, file_name: str | None) -> dict[str, Any]:
    root = repo_root() / "eval"
    if suite == "l2_badcase":
        target_name = file_name or f"{code}.yaml"
        path = _locked_replace(target_name)
        parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(parsed, dict):
            raise HTTPException(status_code=404, detail="题库文件无效")
        return parsed
    candidate_files: list[str]
    if suite == "l1_thread":
        candidate_files = ["cases-core-long.yaml"]
    elif file_name and file_name in _SINGLE_SUITE_FILES:
        candidate_files = [file_name]
    else:
        candidate_files = list(_SINGLE_SUITE_FILES)

    for fname in candidate_files:
        yaml_path = root / fname
        if not yaml_path.is_file():
            continue
        rows = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        if not isinstance(rows, list):
            continue
        for idx, row in enumerate(rows, start=1):
            if not isinstance(row, dict):
                continue
            entry = _extract_case_entry(row, suite=suite, file_name=yaml_path.name, index=idx)
            if entry["code"] == code:
                return row
    raise HTTPException(status_code=404, detail=f"未找到考题 {code}")


async def run_suite_case(suite: str, code: str, file_name: str | None = None) -> dict[str, Any]:
    if not settings.eval_live_trial_enabled:
        raise HTTPException(status_code=409, detail="进程内试跑已关闭")
    raw = _find_raw_suite_case(suite, code, file_name)
    vars_ = raw.get("vars") if isinstance(raw.get("vars"), dict) else {}
    assertions = list(raw.get("assert") or [])

    if suite == "l1_thread":
        thread_assertions = [
            {"type": "javascript", "value": "file://assertions/shape-long.js", "metric": "contract"},
            *assertions,
        ]
        async with _TRIAL_LOCK:
            from app.brain.eval_runner import run_eval_thread_inprocess

            res = await run_eval_thread_inprocess(vars_)
            turns_out = [
                {
                    "turn": t.index,
                    "user": t.text,
                    "answer": t.text_block,
                    "route": t.route,
                    "topic": t.topic,
                    "domain": t.domain,
                    "draft_relation": t.draft_relation,
                    "session_target": t.session_target,
                    "card_title": t.card_title,
                    "card_items": t.card_items,
                    "card_item_count": t.card_item_count,
                    "card_items_meta": t.card_items_meta,
                    "dropped": t.dropped,
                    "profile_confirm": t.profile_confirm_card,
                    "confirmed_pending_ids": t.confirmed_pending_ids,
                    "dismissed_pending_ids": t.dismissed_pending_ids,
                    "clarify_reason": t.clarify_reason,
                }
                for t in (res.turns or [])
            ]
            thread_payload = {
                "turns": turns_out,
                "adopted": res.adopted.model_dump() if res.adopted else None,
            }
            first_user = turns_out[0]["user"] if turns_out else ""
            checked = await _run_verify(
                None,
                thread_assertions,
                first_user,
                vars_payload=vars_,
                thread_result=thread_payload,
            )
            judge_output = str(
                checked.get("judge_output")
                or checked.get("output")
                or (turns_out[-1]["answer"] if turns_out else "")
            )
            rubric_results = await _run_rubrics(first_user, judge_output, thread_assertions)
        results = list(checked.get("results") or []) + rubric_results
        return {
            "suite": suite,
            "code": code,
            "pass": res.error is None and _round_pass(checked, rubric_results),
            "latency_ms": res.latency_ms,
            "answer": turns_out[-1]["answer"] if turns_out else "",
            "turns": [
                {**turn, "cards": _turn_cards(turn)}
                for turn in turns_out
            ],
            "cards": _turn_cards(turns_out[-1]) if turns_out else [],
            "error": res.error or checked.get("error"),
            "results": results,
        }

    question = str(vars_.get("question") or "")
    chat_mode = str(vars_.get("chat_mode") or "coach")
    single_assertions = [
        {"type": "javascript", "value": "file://assertions/shape.js", "metric": "contract"},
        *assertions,
    ]
    async with _TRIAL_LOCK:
        from app.brain.eval_runner import run_eval_qa_inprocess

        body = await run_eval_qa_inprocess(
            {**vars_, "question": question},
            trace_tags=["gym-coach", "eval", "suite-run", chat_mode],
        )
        checked = await _run_verify(body, single_assertions, question, vars_payload=vars_)
        judge_output = str(checked.get("judge_output") or checked.get("output") or "")
        if not judge_output:
            judge_output = await _assembled_output(body, question)
        rubric_results = await _run_rubrics(question, judge_output, single_assertions)

    results = list(checked.get("results") or []) + rubric_results
    cards = _slim_cards(body.get("cards"))
    return {
        "suite": suite,
        "code": code,
        "pass": _round_pass(checked, rubric_results),
        "latency_ms": body.get("latency_ms"),
        "route": body.get("route"),
        "branch": body.get("branch"),
        "answer": body.get("answer") or judge_output,
        "card_title": cards[0]["title"] if cards else None,
        "cards": cards,
        "turns": [],
        "error": checked.get("error"),
        "results": results,
    }


def get_eval_counts(session: Session) -> dict[str, int]:
    fb_rows = session.exec(
        select(FeedbackEvent).where(
            FeedbackEvent.rating == "down",
            FeedbackEvent.export_status == "pending",
        )
    ).all()
    cand_rows = session.exec(select(EvalCaseCandidate)).all()
    by_status: dict[str, int] = {}
    for row in cand_rows:
        by_status[row.status] = by_status.get(row.status, 0) + 1
    return {
        "pending_feedbacks": len(fb_rows),
        "draft": by_status.get("draft", 0) + by_status.get("not_reproducible", 0),
        "reproduced": by_status.get("reproduced", 0),
        "fixed": by_status.get("fixed", 0),
        "promoted": by_status.get("promoted", 0),
        "rejected": by_status.get("rejected", 0),
    }
