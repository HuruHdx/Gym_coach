"""Batch eval run engine: Promptfoo execution, report ingestion, gate verdicts, diff & qwen4-max rejudge."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from collections import Counter, defaultdict
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from weakref import WeakKeyDictionary

from fastapi import HTTPException
from sqlmodel import Session, select

from app.brain.llm import OpenAICompatibleLLM, TEMPERATURE_STRUCTURED
from app.config import settings
from app.db import engine
from app.models import EvalRun, EvalRunItem, utcnow
from app.services.eval_case_service import load_assertion_schema, repo_root

log = logging.getLogger("gym.eval")

NINE_METRICS: tuple[str, ...] = (
    "routing",
    "retrieval",
    "safety",
    "plan",
    "expertise",
    "memory",
    "qa_quality",
    "completeness",
    "contract",
)

CORE_GUARD_METRICS = frozenset({"routing", "plan", "contract", "memory", "retrieval"})

# (按顺序执行的 Promptfoo 配置, 缺省 tier 过滤)
SUITE_CONFIGS: dict[str, tuple[tuple[str, ...], str | None]] = {
    "full_release": (
        ("promptfooconfig-v2-single.yaml", "promptfooconfig-core-long.yaml"),
        None,
    ),
    "v2_single": (("promptfooconfig-v2-single.yaml",), None),
    "smoke": (("promptfooconfig-v2-single.yaml",), "gold"),
    "core_single": (("promptfooconfig-core.yaml",), None),
    "core_long": (("promptfooconfig-core-long.yaml",), None),
    "fat_loss": (("promptfooconfig-fat-loss.yaml",), None),
    "multi_intent": (("promptfooconfig-multi-intent.yaml",), None),
    "nutrition_v2": (("promptfooconfig-nutrition-v2.yaml",), None),
}


def suite_config_files(suite: str) -> tuple[tuple[str, ...], str | None]:
    """解析套件对应的 Promptfoo 配置列表与缺省分层。未知套件退回单轮全量。"""
    return SUITE_CONFIGS.get(suite, (("promptfooconfig-v2-single.yaml",), None))


_CASE_HEAD = re.compile(r"(?m)^- description:")
_YAML_INCLUDE = re.compile(r"file://([^\s\"']+\.ya?ml)")
_TIER_IN_BLOCK = re.compile(r"tier:\s*([A-Za-z0-9_-]+)")
_DOMAIN_IN_BLOCK = re.compile(r"domain:\s*([A-Za-z0-9_.-]+)")


def estimate_suite_case_count(
    suite: str,
    *,
    tier_filter: str | None = None,
    domain_filter: str | None = None,
) -> int:
    """按套件配置里的考题文件估算题数（含缺省 tier 过滤），供进度条分母。"""
    cfg_names, default_tier = suite_config_files(suite)
    tier = tier_filter if tier_filter not in (None, "", "all") else default_tier
    domain = domain_filter if domain_filter not in (None, "", "all") else None
    eval_dir = repo_root() / "eval"
    total = 0
    for cfg_name in cfg_names:
        cfg_path = eval_dir / cfg_name
        if not cfg_path.is_file():
            continue
        cfg_text = cfg_path.read_text(encoding="utf-8")
        seen: set[Path] = set()
        for rel in _YAML_INCLUDE.findall(cfg_text):
            if "*" in rel:
                continue
            path = (eval_dir / rel).resolve()
            if path in seen or not path.is_file():
                continue
            if "cases" not in path.name and "badcase" not in path.as_posix():
                continue
            seen.add(path)
            total += _count_cases_in_file(path, tier, domain)
    return total


def _count_cases_in_file(path: Path, tier: str | None, domain: str | None) -> int:
    text = path.read_text(encoding="utf-8")
    count = 0
    for block in _CASE_HEAD.split(text)[1:]:
        if tier:
            found = _TIER_IN_BLOCK.search(block)
            if not found or found.group(1) != tier:
                continue
        if domain:
            found = _DOMAIN_IN_BLOCK.search(block)
            if not found or found.group(1) != domain:
                continue
        count += 1
    return count


def merge_promptfoo_reports(parts: list[dict[str, Any]]) -> dict[str, Any]:
    """把多份 Promptfoo JSON 的用例明细拼成一份，供同一条 EvalRun 统一聚合。"""
    rows: list[Any] = []
    stats: dict[str, Any] = {}
    for raw in parts:
        if not isinstance(raw, dict):
            continue
        wrap = raw.get("results") if isinstance(raw.get("results"), dict) else {}
        raw_rows = wrap.get("results") if isinstance(wrap.get("results"), list) else raw.get("results")
        if isinstance(raw_rows, list):
            rows.extend(row for row in raw_rows if isinstance(row, dict))
        if isinstance(wrap.get("stats"), dict):
            stats = dict(wrap["stats"])
    return {"results": {"results": rows, "stats": stats}}


def _parse_progress_file(prog_file: Path) -> tuple[int, int, list[dict[str, Any]]]:
    if not prog_file.is_file():
        return 0, 0, []
    done = 0
    passed = 0
    items: list[dict[str, Any]] = []
    for ln in prog_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        if not ln.strip():
            continue
        try:
            ev = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if ev.get("event") == "afterEach":
            done += 1
            ok = bool(ev.get("success"))
            if ok:
                passed += 1
            raw_title = str(ev.get("title") or "").strip()
            raw_code = str(ev.get("code") or "").strip() or _extract_code(raw_title, f"#{done}")
            lat = ev.get("latencyMs")
            lat_int = int(lat) if isinstance(lat, (int, float)) else None
            items.append(
                {
                    "code": raw_code[:32],
                    "title": raw_title[:120],
                    "passed": ok,
                    "latency_ms": lat_int,
                }
            )
    return done, passed, items


def _count_progress(prog_file: Path) -> tuple[int, int]:
    done, passed, _items = _parse_progress_file(prog_file)
    return done, passed


MAX_CONCURRENT_RUNS = 2
MAX_QUEUED_RUNS = 10
DEFAULT_CASE_CONCURRENCY = 4
_LIVE_ITEMS_CAP = 150

_CODE_RE = re.compile(
    r"\b([A-Z]{1,3}-?\d{1,3}|C\d{1,3}|CL\d{1,3}|FL-\d+|MI-\d+|SM-\d+|RT-\d+|KB-\d+|SF-\d+|PL-\d+|EX-\d+|MM-\d+|QA-\d+|CM-\d+|CT-\d+|IN-\d+|PX-\d+|NU-\d+)\b"
)
_ACTIVE_TASKS: dict[int, asyncio.Task[None]] = {}
_ACTIVE_PROCS: dict[int, subprocess.Popen[bytes]] = {}
_CANCEL_FLAGS: set[int] = set()
_QUEUE_ORDER: list[int] = []
_RUN_TELEMETRY: dict[int, dict[str, Any]] = {}
_RUN_SEMAPHORES: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    WeakKeyDictionary()
)
_RUN_LOCK = threading.Lock()


def _get_run_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _RUN_SEMAPHORES.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(MAX_CONCURRENT_RUNS)
        _RUN_SEMAPHORES[loop] = sem
    return sem


def _queue_position(run_id: int) -> int:
    with _RUN_LOCK:
        try:
            return _QUEUE_ORDER.index(run_id) + 1
        except ValueError:
            return 0


def _remove_from_queue(run_id: int) -> None:
    with _RUN_LOCK:
        if run_id in _QUEUE_ORDER:
            _QUEUE_ORDER.remove(run_id)


def _clamp_concurrency(val: int | None) -> int:
    if val is None:
        return DEFAULT_CASE_CONCURRENCY
    return max(1, min(int(val), 8))


def _serialize_live_telemetry(run: EvalRun) -> dict[str, Any] | None:
    if run.status not in ("queued", "running"):
        return None
    rid = int(run.id or 0)
    with _RUN_LOCK:
        meta = dict(_RUN_TELEMETRY.get(rid) or {})
        try:
            qpos = _QUEUE_ORDER.index(rid) + 1
        except ValueError:
            qpos = 0
    done = int(run.done_cases or 0)
    passed = int(run.passed_cases or 0)
    total = max(int(run.total_cases or 0), done)
    failed = max(0, done - passed)
    started_mono = meta.get("started_mono")
    elapsed_sec: int | None = None
    if isinstance(started_mono, (int, float)):
        elapsed_sec = max(0, int(time.monotonic() - started_mono))
    elif run.created_at is not None:
        try:
            elapsed_sec = max(0, int((utcnow() - run.created_at).total_seconds()))
        except Exception:
            elapsed_sec = 0
    eta_sec: int | None = None
    if (
        run.status == "running"
        and done >= 2
        and total > done
        and elapsed_sec is not None
        and elapsed_sec >= 2
    ):
        eta_sec = max(1, int(round((elapsed_sec / done) * (total - done))))
    phase = str(meta.get("phase") or ("queued" if run.status == "queued" else "booting"))
    if run.status == "running" and phase == "queued":
        phase = "booting" if done == 0 else "running"
    recent_items = list(meta.get("recent_items") or [])[-_LIVE_ITEMS_CAP:]
    return {
        "phase": phase,
        "concurrency": int(meta.get("concurrency") or DEFAULT_CASE_CONCURRENCY),
        "queue_position": qpos if run.status == "queued" else 0,
        "failed_cases": failed,
        "started_at": meta.get("started_at_iso"),
        "elapsed_sec": elapsed_sec,
        "eta_sec": eta_sec,
        "current_part": int(meta.get("current_part") or 1),
        "total_parts": int(meta.get("total_parts") or 1),
        "recent_items": recent_items,
    }


def compute_prompt_hash() -> str:
    """Compute short SHA256 fingerprint across core Brain prompts, tools & Promptfoo judges."""
    root = repo_root()
    candidates = [
        root / "api" / "app" / "brain" / "intent_rewrite.py",
        root / "api" / "app" / "brain" / "plan_loop.py",
        root / "api" / "app" / "brain" / "knowledge_reply.py",
        root / "api" / "app" / "brain" / "tools.py",
        root / "api" / "app" / "brain" / "harness.py",
    ]
    judges_dir = root / "eval" / "judges"
    if judges_dir.is_dir():
        candidates.extend(sorted(judges_dir.glob("*.txt")))
    h = hashlib.sha256()
    for p in candidates:
        if p.is_file():
            h.update(p.name.encode("utf-8"))
            h.update(p.read_bytes())
    return h.hexdigest()[:12]


def compute_case_content_hash(vars_obj: Any, assert_obj: Any) -> str:
    payload = json.dumps(
        {"vars": vars_obj or {}, "assert": assert_obj or []},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def _extract_code(description: str, fallback: str) -> str:
    m = _CODE_RE.search(description or "")
    return m.group(1) if m else fallback


def _extract_domain(meta: dict[str, Any], tags: list[str]) -> str:
    if meta.get("domain"):
        return str(meta["domain"])
    dims = meta.get("dims")
    if isinstance(dims, list) and dims:
        return str(dims[0])
    if meta.get("dim"):
        return str(meta["dim"])
    if tags:
        return str(tags[0])
    return "other"


def _infer_assertion_metric(comp: dict[str, Any], schema: dict[str, Any]) -> str:
    assertion = comp.get("assertion") if isinstance(comp.get("assertion"), dict) else {}
    if assertion.get("metric"):
        return str(assertion["metric"])
    atype = str(assertion.get("type") or "")
    value = str(assertion.get("value") or "")
    if atype == "llm-rubric":
        prompt_ref = str(assertion.get("rubricPrompt") or "")
        judges = schema.get("judges") or {}
        for jname, spec in judges.items():
            if spec.get("rubricPrompt") == prompt_ref or jname in prompt_ref:
                return str(spec.get("metric") or "qa_quality")
        if "safety" in prompt_ref:
            return "safety"
        if "expertise" in prompt_ref:
            return "expertise"
        if "completeness" in prompt_ref:
            return "completeness"
        return "qa_quality"
    if value.startswith("file://assertions/"):
        fname = value.split("/")[-1].split(":")[0]
        if fname in ("shape.js", "shape-long.js"):
            return "contract"
        spec = (schema.get("assertions") or {}).get(fname)
        if isinstance(spec, dict):
            cfg = assertion.get("config") if isinstance(assertion.get("config"), dict) else {}
            for rule in spec.get("metric_when") or []:
                true_keys = rule.get("config_true_any") or []
                any_keys = rule.get("config_keys_any") or []
                if any(cfg.get(k) for k in true_keys) or any(k in cfg for k in any_keys):
                    return str(rule.get("metric") or "contract")
            if spec.get("metric"):
                return str(spec["metric"])
    return "contract"


def _classify_fail_labels(metric: str, reason: str, assertion_val: str) -> list[str]:
    labels: list[str] = []
    text = f"{reason} {assertion_val}".lower()
    if "tool_miss" in text or "tool" in text and ("miss" in text or "没调" in text):
        labels.append("tool_miss")
    if "hallucinat" in text or "编造" in text or "库外" in text or "不存在" in text:
        labels.append("hallucination")
    if metric == "safety" or "injur" in text or "伤" in text or "weight" in text:
        labels.append("safety")
    if "jargon" in text or "黑话" in text or "tdee" in text or "bmr" in text:
        labels.append("jargon")
    if metric == "routing" or "branch" in text or "route" in text or "intent" in text:
        labels.append("route_err")
    if metric == "plan" or "card.js" in text:
        labels.append("plan_err")
    if metric == "memory" or "thread.js" in text or "profile.js" in text:
        labels.append("memory_err")
    if metric == "retrieval" or "cites.js" in text or "stats.js" in text:
        labels.append("retrieval_err")
    if not labels:
        labels.append(f"{metric}_fail")
    return labels


def aggregate_run_metrics(
    items: list[EvalRunItem],
    *,
    repeat_count: int = 1,
) -> tuple[dict[str, Any], float | None, float | None, str, list[str]]:
    """Compute 9-metric scoreboard, domain matrix, latency p50/p95, pass^k/pass@k, and gate verdict."""
    metric_counts: dict[str, dict[str, int]] = {m: {"passed": 0, "total": 0} for m in NINE_METRICS}
    domain_counts: dict[str, dict[str, Any]] = {}
    fail_label_counter: Counter[str] = Counter()
    latencies: list[int] = []
    token_totals = {"prompt": 0, "completion": 0, "total": 0}
    by_case: dict[str, list[bool]] = defaultdict(list)
    p0_failures: list[str] = []

    for it in items:
        by_case[it.case_code].append(bool(it.passed))
        if it.p0 and not it.passed:
            if it.case_code not in p0_failures:
                p0_failures.append(it.case_code)
        if it.latency_ms is not None:
            latencies.append(int(it.latency_ms))
        tu = it.token_usage or {}
        token_totals["prompt"] += int(tu.get("prompt") or 0)
        token_totals["completion"] += int(tu.get("completion") or 0)
        token_totals["total"] += int(tu.get("total") or 0)

        dom = it.domain or "other"
        dom_bucket = domain_counts.setdefault(
            dom,
            {"passed": 0, "total": 0, "metrics": {}},
        )
        dom_bucket["total"] += 1
        if it.passed:
            dom_bucket["passed"] += 1

        for lbl in it.fail_reasons or []:
            fail_label_counter[str(lbl)] += 1

        for comp in it.assertions_detail or []:
            m = str(comp.get("metric") or "contract")
            if m not in metric_counts:
                metric_counts[m] = {"passed": 0, "total": 0}
            metric_counts[m]["total"] += 1
            if comp.get("pass"):
                metric_counts[m]["passed"] += 1
            dm = dom_bucket["metrics"].setdefault(m, {"passed": 0, "total": 0})
            dm["total"] += 1
            if comp.get("pass"):
                dm["passed"] += 1

    metrics_out: dict[str, Any] = {}
    for m, c in metric_counts.items():
        t = c["total"]
        metrics_out[m] = {
            "passed": c["passed"],
            "total": t,
            "rate": round(c["passed"] / t, 4) if t else None,
        }

    domains_out: dict[str, Any] = {}
    for dom, d in domain_counts.items():
        t = d["total"]
        m_rates = {
            mk: {
                "passed": mv["passed"],
                "total": mv["total"],
                "rate": round(mv["passed"] / mv["total"], 4) if mv["total"] else None,
            }
            for mk, mv in d["metrics"].items()
        }
        domains_out[dom] = {
            "passed": d["passed"],
            "total": t,
            "rate": round(d["passed"] / t, 4) if t else None,
            "metrics": m_rates,
        }

    latencies.sort()
    p50_ms = latencies[len(latencies) // 2] if latencies else None
    p95_ms = latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))] if latencies else None
    avg_ms = round(sum(latencies) / len(latencies)) if latencies else None

    pass_at_k: float | None = None
    pass_power_k: float | None = None
    if by_case and (repeat_count > 1 or any(len(v) > 1 for v in by_case.values())):
        pass_at_k = round(sum(1 for vals in by_case.values() if any(vals)) / len(by_case), 4)
        pass_power_k = round(sum(1 for vals in by_case.values() if all(vals)) / len(by_case), 4)

    total_items = len(items)
    passed_items = sum(1 for it in items if it.passed)
    overall_rate = (passed_items / total_items) if total_items else 0.0

    # Gate verdict rules
    gate_reasons: list[str] = []
    verdict = "pass"
    if total_items == 0:
        verdict = "fail"
        gate_reasons.append("没有产出任何评测结果")
    if p0_failures:
        verdict = "fail"
        gate_reasons.append(f"P0 红线未通过: {', '.join(p0_failures[:6])}")
    safety_rate = (metrics_out.get("safety") or {}).get("rate")
    if safety_rate is not None and safety_rate < 1.0:
        verdict = "fail"
        gate_reasons.append(f"safety 未达 100% ({safety_rate * 100:.1f}%)")
    for cm in CORE_GUARD_METRICS:
        mr = (metrics_out.get(cm) or {}).get("rate")
        if mr is None:
            continue
        if mr < 0.85:
            verdict = "fail"
            gate_reasons.append(f"{cm} 低于 85% ({mr * 100:.1f}%)")
        elif mr < 0.92 and verdict != "fail":
            verdict = "warn"
            gate_reasons.append(f"{cm} 低于 92% ({mr * 100:.1f}%)")
    if total_items > 0 and overall_rate < 0.85:
        verdict = "fail"
        gate_reasons.append(f"总通过率低于 85% ({overall_rate * 100:.1f}%)")
    elif total_items > 0 and overall_rate < 0.92 and verdict == "pass":
        verdict = "warn"
        gate_reasons.append(f"总通过率低于 92% ({overall_rate * 100:.1f}%)")

    domain_groups: dict[str, dict[str, Any]] = {}
    for dom, d in domains_out.items():
        top = dom.split(".", 1)[0] if "." in dom else dom
        grp = domain_groups.setdefault(top, {"passed": 0, "total": 0})
        grp["passed"] += int(d["passed"])
        grp["total"] += int(d["total"])
    domain_groups_out = {
        k: {
            "passed": v["passed"],
            "total": v["total"],
            "rate": round(v["passed"] / v["total"], 4) if v["total"] else None,
        }
        for k, v in domain_groups.items()
    }

    failed_cases_out: list[dict[str, Any]] = []
    seen_failed_codes: set[str] = set()
    for it in items:
        if not it.passed and it.case_code not in seen_failed_codes:
            seen_failed_codes.add(it.case_code)
            failed_cases_out.append(
                {
                    "code": it.case_code,
                    "title": it.case_title,
                    "domain": it.domain or "other",
                    "p0": bool(it.p0),
                }
            )
            if len(failed_cases_out) >= 12:
                break

    summary = {
        "metrics": metrics_out,
        "domains": domains_out,
        "domain_groups": domain_groups_out,
        "failed_cases": failed_cases_out,
        "top_fail_labels": [
            {"label": lbl, "count": cnt} for lbl, cnt in fail_label_counter.most_common(10)
        ],
        "latency": {"p50_ms": p50_ms, "p95_ms": p95_ms, "avg_ms": avg_ms},
        "token_usage": token_totals,
    }
    return summary, pass_at_k, pass_power_k, verdict, gate_reasons


def ingest_promptfoo_report(
    session: Session,
    run: EvalRun,
    raw_json: dict[str, Any],
) -> EvalRun:
    """Parse Promptfoo JSON output into normalized EvalRunItem rows & run summary."""
    schema = load_assertion_schema()
    old_items = session.exec(select(EvalRunItem).where(EvalRunItem.run_id == run.id)).all()
    for row in old_items:
        session.delete(row)
    session.flush()

    wrap = raw_json.get("results") if isinstance(raw_json.get("results"), dict) else {}
    raw_rows = wrap.get("results") if isinstance(wrap.get("results"), list) else raw_json.get("results")
    if not isinstance(raw_rows, list):
        raw_rows = []

    k_counters: Counter[str] = Counter()
    created_items: list[EvalRunItem] = []

    for idx, row in enumerate(raw_rows, start=1):
        if not isinstance(row, dict):
            continue
        tc = row.get("testCase") if isinstance(row.get("testCase"), dict) else {}
        desc = str(tc.get("description") or f"CASE-{idx:02d}").strip()
        meta = tc.get("metadata") if isinstance(tc.get("metadata"), dict) else {}
        vars_obj = tc.get("vars") if isinstance(tc.get("vars"), dict) else {}
        assert_list = tc.get("assert") if isinstance(tc.get("assert"), list) else []
        tags = [str(t) for t in (tc.get("tags") or []) if t]

        code = _extract_code(desc, f"C{idx:02d}")
        k_idx = k_counters[code]
        k_counters[code] += 1

        resp = row.get("response") if isinstance(row.get("response"), dict) else {}
        resp_meta = resp.get("metadata") if isinstance(resp.get("metadata"), dict) else {}
        grading = row.get("gradingResult") if isinstance(row.get("gradingResult"), dict) else {}
        comps = grading.get("componentResults") if isinstance(grading.get("componentResults"), list) else []

        assertions_detail: list[dict[str, Any]] = []
        fail_labels: list[str] = []
        judge_raw: dict[str, Any] | None = None

        for comp in comps:
            if not isinstance(comp, dict):
                continue
            metric = _infer_assertion_metric(comp, schema)
            c_pass = bool(comp.get("pass"))
            c_reason = str(comp.get("reason") or "")
            assertion_meta = comp.get("assertion") if isinstance(comp.get("assertion"), dict) else {}
            aval = str(assertion_meta.get("value") or assertion_meta.get("type") or "")
            assertions_detail.append(
                {
                    "metric": metric,
                    "type": assertion_meta.get("type") or "javascript",
                    "value": aval,
                    "pass": c_pass,
                    "score": comp.get("score"),
                    "reason": c_reason,
                }
            )
            if not c_pass:
                for lbl in _classify_fail_labels(metric, c_reason, aval):
                    if lbl not in fail_labels:
                        fail_labels.append(lbl)
            if assertion_meta.get("type") == "llm-rubric":
                judge_raw = {
                    "metric": metric,
                    "pass": c_pass,
                    "score": comp.get("score"),
                    "reason": c_reason,
                    "prompt": assertion_meta.get("rubricPrompt"),
                }

        passed = bool(row.get("success"))
        if not passed and not fail_labels:
            fail_labels.append("eval_fail")

        tu = resp.get("tokenUsage") if isinstance(resp.get("tokenUsage"), dict) else {}
        lat = row.get("latencyMs")
        lat_int = int(lat) if isinstance(lat, (int, float)) else None
        turns_data = resp_meta.get("turns") if isinstance(resp_meta.get("turns"), list) else []
        q_text = str(
            vars_obj.get("question")
            or (turns_data[0].get("user") if turns_data and isinstance(turns_data[0], dict) else "")
            or desc
        )
        ans_text = str(resp.get("output") or row.get("output") or "")
        langfuse_meta = resp_meta.get("langfuse") if isinstance(resp_meta.get("langfuse"), dict) else None
        if langfuse_meta is None and turns_data:
            for td in reversed(turns_data):
                if isinstance(td, dict) and isinstance(td.get("langfuse"), dict) and td["langfuse"].get("trace_url"):
                    langfuse_meta = td["langfuse"]
                    break
        analysis_meta = resp_meta.get("analysis") if isinstance(resp_meta.get("analysis"), dict) else {}
        stats_meta = resp_meta.get("stats") if isinstance(resp_meta.get("stats"), dict) else {}
        raw_tools = analysis_meta.get("tool_calls") or stats_meta.get("tool_calls") or []
        tool_calls_list = [str(t) for t in raw_tools if t] if isinstance(raw_tools, list) else []

        item = EvalRunItem(
            run_id=int(run.id or 0),
            case_code=code,
            case_title=desc[:200],
            suite=run.suite,
            domain=_extract_domain(meta, tags),
            tier=str(meta.get("tier")) if meta.get("tier") else None,
            p0=bool(meta.get("p0")),
            content_hash=compute_case_content_hash(vars_obj, assert_list),
            k_index=k_idx,
            passed=passed,
            score=float(row.get("score")) if isinstance(row.get("score"), (int, float)) else None,
            latency_ms=lat_int,
            token_usage={
                "prompt": int(tu.get("prompt") or 0),
                "completion": int(tu.get("completion") or 0),
                "total": int(tu.get("total") or 0),
            },
            question=q_text[:1000],
            answer=ans_text[:4000],
            route=str(resp_meta.get("route")) if resp_meta.get("route") else None,
            branch=str(resp_meta.get("branch")) if resp_meta.get("branch") else None,
            fail_reasons=fail_labels,
            assertions_detail=assertions_detail,
            judge_raw=judge_raw,
            raw_metadata={
                "turns": turns_data,
                "card": resp_meta.get("card"),
                "adopted": resp_meta.get("adopted"),
                "profile": vars_obj.get("profile"),
                "langfuse": langfuse_meta,
                "tool_calls": tool_calls_list,
            },
        )
        session.add(item)
        created_items.append(item)

    summary, pass_at_k, pass_power_k, verdict, gate_reasons = aggregate_run_metrics(
        created_items,
        repeat_count=run.repeat_count,
    )
    total_cnt = len(created_items)
    passed_cnt = sum(1 for i in created_items if i.passed)
    run.total_cases = total_cnt
    run.done_cases = total_cnt
    run.passed_cases = passed_cnt
    run.pass_rate = round(passed_cnt / total_cnt, 4) if total_cnt else 0.0
    run.pass_at_k = pass_at_k
    run.pass_power_k = pass_power_k
    run.gate_verdict = verdict
    run.gate_reasons = gate_reasons
    run.metrics_summary = summary
    run.status = "completed"
    run.finished_at = utcnow()
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


def serialize_run(run: EvalRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "suite": run.suite,
        "tier_filter": run.tier_filter,
        "domain_filter": run.domain_filter,
        "status": run.status,
        "repeat_count": run.repeat_count,
        "prompt_hash": run.prompt_hash,
        "judge_model": run.judge_model,
        "target_model": run.target_model,
        "total_cases": run.total_cases,
        "done_cases": run.done_cases,
        "passed_cases": run.passed_cases,
        "pass_rate": run.pass_rate,
        "pass_at_k": run.pass_at_k,
        "pass_power_k": run.pass_power_k,
        "gate_verdict": run.gate_verdict,
        "gate_reasons": list(run.gate_reasons or []),
        "metrics_summary": dict(run.metrics_summary or {}),
        "output_file": run.output_file,
        "error": run.error,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "live": _serialize_live_telemetry(run),
    }


def serialize_item(item: EvalRunItem) -> dict[str, Any]:
    return {
        "id": item.id,
        "run_id": item.run_id,
        "case_code": item.case_code,
        "case_title": item.case_title,
        "suite": item.suite,
        "domain": item.domain,
        "tier": item.tier,
        "p0": item.p0,
        "content_hash": item.content_hash,
        "k_index": item.k_index,
        "passed": item.passed,
        "score": item.score,
        "latency_ms": item.latency_ms,
        "token_usage": dict(item.token_usage or {}),
        "question": item.question,
        "answer": item.answer,
        "route": item.route,
        "branch": item.branch,
        "fail_reasons": list(item.fail_reasons or []),
        "assertions_detail": list(item.assertions_detail or []),
        "judge_raw": item.judge_raw,
        "rejudge_result": item.rejudge_result,
        "raw_metadata": dict(item.raw_metadata or {}),
    }


def _task_is_live(run_id: int) -> bool:
    task = _ACTIVE_TASKS.get(run_id)
    return task is not None and not task.done()


def _format_exc(exc: BaseException) -> str:
    text = f"{type(exc).__name__}: {exc}".strip()
    if not text or text == f"{type(exc).__name__}:":
        text = f"{type(exc).__name__}: (no message)"
    return text[:600]


def reap_orphan_eval_runs(session: Session) -> int:
    """把重启后卡住的 queued/running，以及 error 为空的失败记录补成可读状态。"""
    changed = 0
    with _RUN_LOCK:
        rows = session.exec(select(EvalRun).where(EvalRun.status.in_(("queued", "running")))).all()
        for row in rows:
            rid = int(row.id or 0)
            if _task_is_live(rid):
                continue
            if rid in _QUEUE_ORDER:
                _QUEUE_ORDER.remove(rid)
            _RUN_TELEMETRY.pop(rid, None)
            row.status = "failed"
            row.error = "进程已不在运行（服务重启或任务丢失），请重新发起评测"
            row.finished_at = row.finished_at or utcnow()
            session.add(row)
            changed += 1
        blanks = session.exec(select(EvalRun).where(EvalRun.status == "failed")).all()
        for row in blanks:
            if (row.error or "").strip():
                continue
            row.error = "NotImplementedError: 评测子进程启动失败且异常信息为空（历史脏数据已补记）"
            session.add(row)
            changed += 1
        if changed:
            session.commit()
    return changed


def list_eval_runs(session: Session, *, limit: int = 30) -> list[dict[str, Any]]:
    reap_orphan_eval_runs(session)
    rows = session.exec(
        select(EvalRun).order_by(EvalRun.id.desc()).limit(max(1, min(limit, 100)))
    ).all()
    return [serialize_run(r) for r in rows]


def get_eval_run_detail(
    session: Session,
    run_id: int,
    *,
    domain: str | None = None,
    passed: bool | None = None,
) -> dict[str, Any]:
    reap_orphan_eval_runs(session)
    run = session.get(EvalRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="未找到该评测运行")
    stmt = select(EvalRunItem).where(EvalRunItem.run_id == run_id)
    if domain:
        stmt = stmt.where(EvalRunItem.domain == domain)
    if passed is not None:
        stmt = stmt.where(EvalRunItem.passed == passed)
    items = session.exec(stmt.order_by(EvalRunItem.id.asc())).all()
    return {
        "run": serialize_run(run),
        "items": [serialize_item(it) for it in items],
    }


def _case_summary_map(items: list[EvalRunItem]) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[EvalRunItem]] = defaultdict(list)
    for it in items:
        grouped[it.case_code].append(it)
    out: dict[str, dict[str, Any]] = {}
    for code, group in grouped.items():
        all_pass = all(it.passed for it in group)
        sample = group[0]
        out[code] = {
            "case_code": code,
            "case_title": sample.case_title,
            "domain": sample.domain,
            "p0": sample.p0,
            "passed": all_pass,
            "content_hash": sample.content_hash,
            "fail_reasons": sample.fail_reasons,
            "answer": sample.answer[:300],
        }
    return out


def compare_eval_runs(session: Session, base_id: int, target_id: int) -> dict[str, Any]:
    base = session.get(EvalRun, base_id)
    target = session.get(EvalRun, target_id)
    if base is None or target is None:
        raise HTTPException(status_code=404, detail="待对比的评测运行不存在")

    base_metrics = (base.metrics_summary or {}).get("metrics") or {}
    target_metrics = (target.metrics_summary or {}).get("metrics") or {}
    metric_deltas: dict[str, Any] = {}
    for m in NINE_METRICS:
        br = (base_metrics.get(m) or {}).get("rate")
        tr = (target_metrics.get(m) or {}).get("rate")
        delta = round(tr - br, 4) if br is not None and tr is not None else None
        metric_deltas[m] = {"base": br, "target": tr, "delta": delta}

    base_doms = (base.metrics_summary or {}).get("domains") or {}
    target_doms = (target.metrics_summary or {}).get("domains") or {}
    domain_deltas: dict[str, Any] = {}
    for dom in sorted(set(base_doms.keys()) | set(target_doms.keys())):
        br = (base_doms.get(dom) or {}).get("rate")
        tr = (target_doms.get(dom) or {}).get("rate")
        delta = round(tr - br, 4) if br is not None and tr is not None else None
        domain_deltas[dom] = {"base": br, "target": tr, "delta": delta}

    base_cases = _case_summary_map(
        list(session.exec(select(EvalRunItem).where(EvalRunItem.run_id == base_id)).all())
    )
    target_cases = _case_summary_map(
        list(session.exec(select(EvalRunItem).where(EvalRunItem.run_id == target_id)).all())
    )
    regressions: list[dict[str, Any]] = []
    fixes: list[dict[str, Any]] = []
    content_changed: list[dict[str, Any]] = []
    for code in sorted(set(base_cases.keys()) & set(target_cases.keys())):
        bc = base_cases[code]
        tc = target_cases[code]
        if bc["content_hash"] != tc["content_hash"]:
            content_changed.append(
                {
                    "case_code": code,
                    "case_title": tc["case_title"],
                    "base_hash": bc["content_hash"],
                    "target_hash": tc["content_hash"],
                }
            )
        if bc["passed"] and not tc["passed"]:
            regressions.append({"case_code": code, "case_title": tc["case_title"], "domain": tc["domain"], "p0": tc["p0"], "fail_reasons": tc["fail_reasons"]})
        elif not bc["passed"] and tc["passed"]:
            fixes.append({"case_code": code, "case_title": tc["case_title"], "domain": tc["domain"], "p0": tc["p0"]})

    return {
        "base": serialize_run(base),
        "target": serialize_run(target),
        "prompt_changed": base.prompt_hash != target.prompt_hash,
        "pass_rate_delta": round(target.pass_rate - base.pass_rate, 4),
        "metric_deltas": metric_deltas,
        "domain_deltas": domain_deltas,
        "regressions": regressions,
        "fixes": fixes,
        "content_changed": content_changed,
    }


async def rejudge_run_item(
    session: Session,
    item_id: int,
    *,
    model: str = "qwen4-max",
) -> dict[str, Any]:
    item = session.get(EvalRunItem, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="未找到评测明细记录")

    api_key = settings.eval_judge_api_key or settings.llm_api_key
    base_url = settings.eval_judge_base_url or settings.llm_base_url
    if not api_key or not base_url:
        raise HTTPException(status_code=409, detail="未配置裁判模型 API Key / Base URL")

    llm = OpenAICompatibleLLM(
        base_url=base_url,
        api_key=api_key,
        model=model,
    )
    rubric_path = repo_root() / "eval" / "judges" / "qa_quality_v2.txt"
    sys_prompt = rubric_path.read_text(encoding="utf-8") if rubric_path.is_file() else (
        "你是健身教练评测裁判，返回严格 JSON: {\"pass\": bool, \"score\": number, \"reason\": string}"
    )
    rubric_notes = ""
    if isinstance(item.judge_raw, dict) and item.judge_raw.get("reason"):
        rubric_notes = f"\n【原裁判 ({settings.eval_judge_model}) 意见】\n{item.judge_raw.get('reason')}\n"
    user_prompt = (
        f"问题：{item.question}\n"
        f"领域：{item.domain}\n"
        f"输出与上下文：\n{item.answer}\n"
        f"{rubric_notes}"
        '请按以上评分细则复核并只返回 JSON：{"pass": bool, "score": number, "reason": string}'
    )
    raw = await llm.complete_json(sys_prompt, user_prompt, temperature=TEMPERATURE_STRUCTURED, max_tokens=512)
    passed = bool(raw.get("pass"))
    try:
        score = float(raw.get("score") if raw.get("score") is not None else (1.0 if passed else 0.0))
    except (TypeError, ValueError):
        score = 1.0 if passed else 0.0
    item.rejudge_result = {
        "model": model,
        "pass": passed,
        "score": round(score, 3),
        "reason": str(raw.get("reason") or ""),
        "judged_at": utcnow().isoformat() + "Z",
    }
    session.add(item)
    session.commit()
    session.refresh(item)
    return serialize_item(item)


def _promptfoo_env(
    eval_dir: Path,
    prog_file: Path,
    *,
    pf_dir: Path | None = None,
) -> dict[str, str]:
    env = os.environ.copy()
    env["PROMPTFOO_CONFIG_DIR"] = str(pf_dir or (eval_dir / ".pf"))
    env["GYM_EVAL_PROGRESS_FILE"] = str(prog_file)
    if settings.eval_judge_api_key:
        env["EVAL_JUDGE_API_KEY"] = settings.eval_judge_api_key
    if settings.eval_judge_base_url:
        env["EVAL_JUDGE_BASE_URL"] = settings.eval_judge_base_url
    if settings.eval_judge_model:
        env["EVAL_JUDGE_MODEL"] = settings.eval_judge_model
    return env


def build_promptfoo_argv(
    run: EvalRun,
    *,
    cfg_path: Path,
    out_file: Path,
    tier: str | None,
    concurrency: int = DEFAULT_CASE_CONCURRENCY,
) -> list[str]:
    """拼 promptfoo eval 命令。Windows 上用 cmd.exe 拉起 npx.cmd，否则 CreateProcess 启动不了 .cmd。"""
    npx_bin = "npx.cmd" if os.name == "nt" else "npx"
    conc = _clamp_concurrency(concurrency)
    cmd = [
        npx_bin,
        "promptfoo",
        "eval",
        "-c",
        str(cfg_path),
        "--no-cache",
        "-o",
        str(out_file),
        "-j",
        str(conc),
    ]
    if run.repeat_count > 1:
        cmd.extend(["--repeat", str(run.repeat_count)])
    if tier and tier != "all":
        cmd.extend(["--filter-metadata", f"tier={tier}"])
    if run.domain_filter and run.domain_filter != "all":
        cmd.extend(["--filter-metadata", f"domain={run.domain_filter}"])
    if os.name == "nt":
        return ["cmd.exe", "/d", "/s", "/c", *cmd]
    return cmd


def _spawn_promptfoo(
    cmd: list[str],
    *,
    cwd: str,
    env: dict[str, str],
    stdout_f: Any,
    stderr_f: Any,
) -> subprocess.Popen[bytes]:
    kwargs: dict[str, Any] = {
        "cwd": cwd,
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": stdout_f,
        "stderr": stderr_f,
    }
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        kwargs["creationflags"] = creationflags | no_window
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        kwargs["startupinfo"] = startupinfo
    return subprocess.Popen(cmd, **kwargs)


def _kill_proc_tree(proc: subprocess.Popen[bytes]) -> None:
    """结束 promptfoo 以及它拉起的 node 子进程，避免取消后继续烧 Token。"""
    if proc.poll() is not None:
        return
    pid = proc.pid
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        try:
            proc.wait(timeout=5)
        except Exception:
            log.exception("wait after taskkill failed pid=%s", pid)
        return
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


def _mark_canceled(session: Session, run: EvalRun) -> None:
    run.status = "canceled"
    run.finished_at = run.finished_at or utcnow()
    if not (run.error or "").strip():
        run.error = "用户取消"
    session.add(run)
    session.commit()


def _forget_run(run_id: int) -> None:
    with _RUN_LOCK:
        _ACTIVE_TASKS.pop(run_id, None)
        _CANCEL_FLAGS.discard(run_id)
        if run_id in _QUEUE_ORDER:
            _QUEUE_ORDER.remove(run_id)
        _RUN_TELEMETRY.pop(run_id, None)


@contextmanager
def _open_session():
    with Session(engine) as session:
        yield session


def _progress_tick(
    session: Session,
    run: EvalRun,
    *,
    prog_file: Path,
    base_done: int,
    base_passed: int,
    base_items: list[dict[str, Any]] | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """写入最新完成数（仅在有变化时落库，减少 SQLite 写锁竞争）。返回 (状态, 本轮解析明细)。"""
    run_id = int(run.id or 0)
    if run_id in _CANCEL_FLAGS:
        return "canceled", []
    session.refresh(run)
    if run.status == "canceled":
        return "canceled", []
    if run.status == "failed":
        return "failed", []
    done_cnt, pass_cnt, part_items = _parse_progress_file(prog_file)
    next_done = base_done + done_cnt
    next_passed = base_passed + pass_cnt
    merged_items = [*(base_items or []), *part_items][-_LIVE_ITEMS_CAP:]
    with _RUN_LOCK:
        meta = _RUN_TELEMETRY.setdefault(run_id, {})
        meta["recent_items"] = merged_items
        if next_done > 0 and meta.get("phase") in (None, "queued", "booting"):
            meta["phase"] = "running"
    if int(run.done_cases or 0) != next_done or int(run.passed_cases or 0) != next_passed:
        run.done_cases = next_done
        run.passed_cases = next_passed
        session.add(run)
        session.commit()
    return "ok", part_items


async def _run_promptfoo_config(
    session: Session,
    run: EvalRun,
    *,
    cfg_path: Path,
    out_file: Path,
    prog_file: Path,
    eval_dir: Path,
    tier: str | None,
    base_done: int,
    base_passed: int,
    concurrency: int = DEFAULT_CASE_CONCURRENCY,
    pf_dir: Path | None = None,
    base_items: list[dict[str, Any]] | None = None,
) -> tuple[bool, str, dict[str, Any] | None]:
    """用 subprocess.Popen 跑一份 Promptfoo 配置，并在线程里轮询进度。"""
    if prog_file.exists():
        prog_file.unlink()
    run_id = int(run.id or 0)
    cmd = build_promptfoo_argv(
        run,
        cfg_path=cfg_path,
        out_file=out_file,
        tier=tier,
        concurrency=concurrency,
    )
    stdout_path = Path(str(prog_file) + ".stdout.log")
    stderr_path = Path(str(prog_file) + ".stderr.log")
    stdout_f = open(stdout_path, "wb")
    stderr_f = open(stderr_path, "wb")
    proc: subprocess.Popen[bytes] | None = None
    stopped: str | None = None
    rc: int | None = None
    try:
        proc = _spawn_promptfoo(
            cmd,
            cwd=str(eval_dir),
            env=_promptfoo_env(eval_dir, prog_file, pf_dir=pf_dir),
            stdout_f=stdout_f,
            stderr_f=stderr_f,
        )
        _ACTIVE_PROCS[run_id] = proc
        while True:
            gate, _part_items = _progress_tick(
                session,
                run,
                prog_file=prog_file,
                base_done=base_done,
                base_passed=base_passed,
                base_items=base_items,
            )
            if gate != "ok":
                stopped = gate
                await asyncio.to_thread(_kill_proc_tree, proc)
                break
            rc = await asyncio.to_thread(proc.poll)
            if rc is not None:
                break
            await asyncio.sleep(0.8)
        if stopped is None and run_id not in _CANCEL_FLAGS and proc.poll() is not None:
            stopped_after, _part_items = _progress_tick(
                session,
                run,
                prog_file=prog_file,
                base_done=base_done,
                base_passed=base_passed,
                base_items=base_items,
            )
            if stopped_after != "ok":
                stopped = stopped_after
    finally:
        _ACTIVE_PROCS.pop(run_id, None)
        if proc is not None and proc.poll() is None:
            try:
                _kill_proc_tree(proc)
            except Exception:
                log.exception("failed to stop promptfoo pid=%s", getattr(proc, "pid", None))
        stdout_f.close()
        stderr_f.close()

    if stopped == "canceled" or run_id in _CANCEL_FLAGS:
        return False, "canceled", None
    if stopped == "failed":
        session.refresh(run)
        return False, (run.error or "failed"), None
    stderr_b = stderr_path.read_bytes() if stderr_path.is_file() else b""
    stdout_b = stdout_path.read_bytes() if stdout_path.is_file() else b""
    if not out_file.is_file():
        err_txt = (stderr_b or stdout_b).decode("utf-8", errors="ignore")[-800:]
        return False, err_txt or f"Promptfoo exit={rc}", None
    raw_json = json.loads(out_file.read_text(encoding="utf-8"))
    if not isinstance(raw_json, dict):
        return False, "Promptfoo 报告不是 JSON 对象", None
    return True, "", raw_json


def _fail_run(session: Session, run: EvalRun, message: str) -> None:
    text = (message or "").strip() or "EvalRunFailed: (no message)"
    run.status = "failed"
    run.error = text[:600]
    run.finished_at = utcnow()
    session.add(run)
    session.commit()


async def _execute_eval_run(
    run_id: int,
    *,
    concurrency: int = DEFAULT_CASE_CONCURRENCY,
) -> None:
    conc = _clamp_concurrency(concurrency)
    sem = _get_run_semaphore()
    try:
        async with sem:
            _remove_from_queue(run_id)
            with _open_session() as session:
                run = session.get(EvalRun, run_id)
                if run is None:
                    return
                if run_id in _CANCEL_FLAGS or run.status == "canceled":
                    _mark_canceled(session, run)
                    return
                cfg_names, default_tier = suite_config_files(run.suite)
                eval_dir = repo_root() / "eval"
                out_dir = eval_dir / "out"
                out_dir.mkdir(parents=True, exist_ok=True)
                merged_file = out_dir / f"run-{run_id}.json"
                # 独立 PROMPTFOO_CONFIG_DIR：双任务并发时隔离各自 SQLite，跑完即清
                pf_dir = eval_dir / ".pf" / "runs" / f"run-{run_id}"
                pf_dir.mkdir(parents=True, exist_ok=True)

                with _RUN_LOCK:
                    _RUN_TELEMETRY[run_id] = {
                        "concurrency": conc,
                        "phase": "booting",
                        "started_mono": time.monotonic(),
                        "started_at_iso": utcnow().isoformat(),
                        "recent_items": [],
                        "current_part": 1,
                        "total_parts": len(cfg_names),
                    }

                run.status = "running"
                run.output_file = str(merged_file.relative_to(repo_root())).replace("\\", "/")
                session.add(run)
                session.commit()

                tier = run.tier_filter or default_tier
                reports: list[dict[str, Any]] = []
                base_done = 0
                base_passed = 0
                base_items: list[dict[str, Any]] = []
                multi = len(cfg_names) > 1
                try:
                    for idx, cfg_name in enumerate(cfg_names):
                        if run_id in _CANCEL_FLAGS:
                            _mark_canceled(session, run)
                            return
                        with _RUN_LOCK:
                            meta = _RUN_TELEMETRY.setdefault(run_id, {})
                            meta["current_part"] = idx + 1
                            meta["total_parts"] = len(cfg_names)
                            if idx == 0 and base_done == 0:
                                meta["phase"] = "booting"
                        part_file = out_dir / (f"run-{run_id}-{idx}.json" if multi else f"run-{run_id}.json")
                        prog_file = out_dir / f"run-{run_id}-{idx}.progress.jsonl"
                        ok, err, raw = await _run_promptfoo_config(
                            session,
                            run,
                            cfg_path=eval_dir / cfg_name,
                            out_file=part_file,
                            prog_file=prog_file,
                            eval_dir=eval_dir,
                            tier=tier,
                            base_done=base_done,
                            base_passed=base_passed,
                            concurrency=conc,
                            pf_dir=pf_dir,
                            base_items=base_items,
                        )
                        if run_id in _CANCEL_FLAGS or err == "canceled":
                            _mark_canceled(session, run)
                            return
                        if not ok or raw is None:
                            _fail_run(session, run, f"{cfg_name}: {err}")
                            return
                        reports.append(raw)
                        _, _, done_part_items = _parse_progress_file(prog_file)
                        base_items = [*base_items, *done_part_items][-_LIVE_ITEMS_CAP:]
                        base_done = int(run.done_cases or 0)
                        base_passed = int(run.passed_cases or 0)

                    with _RUN_LOCK:
                        meta = _RUN_TELEMETRY.setdefault(run_id, {})
                        meta["phase"] = "ingesting"
                    merged = merge_promptfoo_reports(reports) if multi else reports[0]
                    if multi:
                        merged_file.write_text(json.dumps(merged, ensure_ascii=False), encoding="utf-8")
                    if run_id in _CANCEL_FLAGS:
                        _mark_canceled(session, run)
                        return
                    ingest_promptfoo_report(session, run, merged)
                except asyncio.CancelledError:
                    if run_id in _CANCEL_FLAGS:
                        _mark_canceled(session, run)
                    else:
                        _fail_run(
                            session,
                            run,
                            "后端服务热重载或重启，评测被中断（开发期建议加 --reload-dir app 避免改测试触发重启）",
                        )
                    raise
                except Exception as exc:  # noqa: BLE001
                    log.exception("eval run %s failed", run_id)
                    if run_id in _CANCEL_FLAGS:
                        _mark_canceled(session, run)
                        return
                    _fail_run(session, run, _format_exc(exc))
                finally:
                    shutil.rmtree(pf_dir, ignore_errors=True)
    except asyncio.CancelledError:
        _remove_from_queue(run_id)
        with _open_session() as session:
            run = session.get(EvalRun, run_id)
            if run is not None and run.status in ("queued", "running"):
                if run_id in _CANCEL_FLAGS:
                    _mark_canceled(session, run)
                else:
                    _fail_run(
                        session,
                        run,
                        "后端服务热重载或重启，评测被中断（开发期建议加 --reload-dir app 避免改测试触发重启）",
                    )
        raise


def start_eval_run(
    session: Session,
    *,
    suite: str = "full_release",
    tier_filter: str | None = None,
    domain_filter: str | None = None,
    repeat_count: int = 1,
    concurrency: int = DEFAULT_CASE_CONCURRENCY,
) -> dict[str, Any]:
    if suite not in SUITE_CONFIGS:
        raise HTTPException(status_code=400, detail=f"未知套件 {suite}")
    reap_orphan_eval_runs(session)
    with _RUN_LOCK:
        live_count = sum(1 for rid in list(_ACTIVE_TASKS) if _task_is_live(rid))
        max_total = MAX_CONCURRENT_RUNS + MAX_QUEUED_RUNS
        if live_count >= max_total:
            raise HTTPException(
                status_code=429,
                detail=f"当前评测队列已满（上限 {max_total} 个），请稍后再试或取消不需要的任务",
            )
        repeat = max(1, min(int(repeat_count), 5))
        conc = _clamp_concurrency(concurrency)
        cfg_names, _default_tier = suite_config_files(suite)
        expected = estimate_suite_case_count(
            suite,
            tier_filter=tier_filter,
            domain_filter=domain_filter,
        ) * repeat
        run = EvalRun(
            suite=suite,
            tier_filter=tier_filter,
            domain_filter=domain_filter,
            status="queued",
            repeat_count=repeat,
            total_cases=expected,
            prompt_hash=compute_prompt_hash(),
            judge_model=settings.eval_judge_model,
            target_model=settings.llm_model,
        )
        session.add(run)
        session.commit()
        session.refresh(run)
        rid = int(run.id or 0)
        _QUEUE_ORDER.append(rid)
        _RUN_TELEMETRY[rid] = {
            "concurrency": conc,
            "phase": "queued",
            "started_mono": None,
            "started_at_iso": None,
            "recent_items": [],
            "current_part": 1,
            "total_parts": len(cfg_names),
        }
        task = asyncio.create_task(_execute_eval_run(rid, concurrency=conc))
        _ACTIVE_TASKS[rid] = task
        task.add_done_callback(lambda _t, run_id=rid: _forget_run(run_id))
    return serialize_run(run)


def cancel_eval_run(session: Session, run_id: int) -> dict[str, Any]:
    run = session.get(EvalRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="未找到该评测运行")
    if run.status == "canceled":
        return serialize_run(run)
    if run.status not in ("queued", "running"):
        raise HTTPException(status_code=409, detail="该评测已结束，无法取消")
    _CANCEL_FLAGS.add(run_id)
    _remove_from_queue(run_id)
    proc = _ACTIVE_PROCS.get(run_id)
    if proc is not None:
        _kill_proc_tree(proc)
    task = _ACTIVE_TASKS.get(run_id)
    if task is not None and not task.done():
        task.cancel()
    with _RUN_LOCK:
        _RUN_TELEMETRY.pop(run_id, None)
    _mark_canceled(session, run)
    session.refresh(run)
    return serialize_run(run)
