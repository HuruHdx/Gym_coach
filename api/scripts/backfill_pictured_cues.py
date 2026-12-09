"""批量为「有图但 cues 为空」的非核心动作补齐中文要点（可断点续传 / 并发 / 限额）。

复用 app.brain.llm；只填空白，不覆盖已有 cues_zh。

Usage (from api/):
  python scripts/backfill_pictured_cues.py --dry-run --limit 3
  python scripts/backfill_pictured_cues.py --limit 50 --concurrency 5
  python scripts/backfill_pictured_cues.py --limit 3   # 小批量实写验证
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from sqlmodel import Session, col, select

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.db import engine, init_db  # noqa: E402
from app.models import Exercise, ExerciseMedia, utcnow  # noqa: E402

DEFAULT_CHECKPOINT = ROOT / "data" / "backfill_pictured_cues_checkpoint.json"

SYSTEM = """【动作要点补齐】你是健身房内容编辑。根据动作信息生成简明中文教案，只返回 JSON：
{"instructions_zh": string[3|4], "cues_zh": string[2|3], "common_mistakes_zh": string[1|2]}
要求：
1) 口语短句，适合手机扫读；不要编号前缀；不要英文长句。
2) cues_zh 2~3 条可执行口令；common_mistakes_zh 1~2 条常见错误。
3) 不要编造器械编号或库外别名；不要排成整堂课。
"""


def _clean_list(raw: Any, *, limit: int) -> list[str]:
    if isinstance(raw, str):
        raw = [p.strip() for p in raw.replace("、", ",").split(",") if p.strip()]
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text)
        if len(out) >= limit:
            break
    return out


def _load_checkpoint(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"done_ids": [], "failed": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"done_ids": [], "failed": {}}
    if not isinstance(data, dict):
        return {"done_ids": [], "failed": {}}
    done = [str(x) for x in (data.get("done_ids") or []) if x]
    failed = data.get("failed") if isinstance(data.get("failed"), dict) else {}
    return {"done_ids": done, "failed": {str(k): str(v) for k, v in failed.items()}}


def _save_checkpoint(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def iter_candidates(session: Session, *, include_core: bool = False) -> list[Exercise]:
    """有图且 cues 为空的有效动作；默认跳过 coach_core。"""
    from sqlalchemy import and_, or_

    published_media = select(ExerciseMedia.exercise_id).where(ExerciseMedia.status == "published")
    has_image = or_(
        and_(col(Exercise.image_start).is_not(None), Exercise.image_start != ""),
        col(Exercise.id).in_(published_media),
    )
    # cues_zh 在 SQLite/JSON 里空列表常存成 '[]'；两边都挡
    empty_cues = or_(
        col(Exercise.cues_zh).is_(None),
        Exercise.cues_zh == [],  # type: ignore[arg-type]
        Exercise.cues_zh == "[]",  # type: ignore[arg-type]
    )
    filters = [
        Exercise.is_valid_exercise.is_(True),
        has_image,
        empty_cues,
    ]
    if not include_core:
        filters.append(Exercise.coach_core.is_(False))
    return list(
        session.exec(select(Exercise).where(and_(*filters)).order_by(col(Exercise.id))).all()
    )


async def _generate_for(ex: Exercise) -> dict[str, list[str]]:
    from app.brain.llm import TEMPERATURE_STRUCTURED, get_llm

    user = (
        f"id={ex.id}\nname_zh={ex.name_zh}\nname_en={ex.name_en}\n"
        f"muscle={ex.muscle}\nsub_region={ex.sub_region}\n"
        f"movement_pattern={ex.movement_pattern}\ngear={ex.gear}\nmodality={ex.modality}\n"
        f"existing_instructions={ex.instructions_zh or []}\n"
    )
    raw = await get_llm().complete_json(SYSTEM, user, temperature=TEMPERATURE_STRUCTURED, max_tokens=500)
    if not isinstance(raw, dict):
        raw = {}
    instructions = _clean_list(raw.get("instructions_zh"), limit=4)
    cues = _clean_list(raw.get("cues_zh"), limit=3)
    mistakes = _clean_list(raw.get("common_mistakes_zh"), limit=2)
    if len(cues) < 2:
        raise ValueError("cues_zh too short")
    if not mistakes:
        raise ValueError("common_mistakes_zh empty")
    if not instructions:
        instructions = list(ex.instructions_zh or [])[:4] or [
            f"准备好{ex.gear or '器械'}，站位稳定，核心收紧。",
            "按标准幅度控制离心与向心，呼吸均匀。",
            "回到起始位后重复，避免借力甩动。",
        ]
    return {
        "instructions_zh": instructions,
        "cues_zh": cues,
        "common_mistakes_zh": mistakes,
    }


async def run_backfill(
    *,
    limit: int,
    concurrency: int,
    dry_run: bool,
    checkpoint_path: Path,
    include_core: bool,
) -> dict[str, Any]:
    checkpoint = _load_checkpoint(checkpoint_path)
    done_ids = set(checkpoint.get("done_ids") or [])
    failed: dict[str, str] = dict(checkpoint.get("failed") or {})

    with Session(engine) as session:
        candidates = [
            {
                "id": ex.id,
                "name_zh": ex.name_zh,
                "name_en": ex.name_en,
                "muscle": ex.muscle,
                "sub_region": ex.sub_region,
                "movement_pattern": ex.movement_pattern,
                "gear": ex.gear,
                "modality": ex.modality,
                "instructions_zh": list(ex.instructions_zh or []),
            }
            for ex in iter_candidates(session, include_core=include_core)
            if ex.id not in done_ids
        ]
    if limit > 0:
        candidates = candidates[:limit]

    print(f"待处理 {len(candidates)} 条（已跳过 checkpoint {len(done_ids)}） dry_run={dry_run}")
    if dry_run:
        for item in candidates[:20]:
            print(f"  would fill {item['id']} {item['name_zh']}")
        if len(candidates) > 20:
            print(f"  ... 另有 {len(candidates) - 20} 条")
        return {"planned": len(candidates), "filled": 0, "failed": 0, "dry_run": True}

    sem = asyncio.Semaphore(max(1, concurrency))
    write_lock = asyncio.Lock()
    filled = 0
    fail_n = 0

    async def one(item: dict[str, Any]) -> None:
        nonlocal filled, fail_n
        ex_id = str(item["id"])
        name_zh = str(item["name_zh"] or "")
        async with sem:
            try:
                # 用快照构造临时对象，避免并发读 SQLite
                snap = Exercise(
                    id=ex_id,
                    name_en=str(item.get("name_en") or ""),
                    name_zh=name_zh,
                    muscle=str(item.get("muscle") or "全身"),
                    sub_region=item.get("sub_region"),
                    movement_pattern=item.get("movement_pattern"),
                    gear=str(item.get("gear") or "固定器械"),
                    modality=str(item.get("modality") or "抗阻"),
                    instructions_zh=list(item.get("instructions_zh") or []),
                )
                payload = await _generate_for(snap)
                async with write_lock:
                    with Session(engine) as session:
                        ex = session.get(Exercise, ex_id)
                        if not ex or ex.cues_zh:
                            done_ids.add(ex_id)
                            return
                        if not (ex.instructions_zh or []):
                            ex.instructions_zh = payload["instructions_zh"]
                        ex.cues_zh = payload["cues_zh"]
                        if not (ex.common_mistakes_zh or []):
                            ex.common_mistakes_zh = payload["common_mistakes_zh"]
                        ex.updated_at = utcnow()
                        session.add(ex)
                        session.commit()
                    done_ids.add(ex_id)
                    failed.pop(ex_id, None)
                    filled += 1
                    print(f"  + {ex_id} {name_zh}")
            except Exception as exc:  # noqa: BLE001
                fail_n += 1
                failed[ex_id] = str(exc)[:200]
                print(f"  ! {ex_id} {name_zh}: {exc}")
            finally:
                _save_checkpoint(
                    checkpoint_path,
                    {"done_ids": sorted(done_ids), "failed": failed},
                )

    await asyncio.gather(*(one(item) for item in candidates))
    return {
        "planned": len(candidates),
        "filled": filled,
        "failed": fail_n,
        "checkpoint": str(checkpoint_path),
        "dry_run": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Backfill cues for pictured non-core exercises")
    parser.add_argument("--limit", type=int, default=50, help="本批最多处理条数；0=不限")
    parser.add_argument("--concurrency", type=int, default=5)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--checkpoint", default=str(DEFAULT_CHECKPOINT))
    parser.add_argument(
        "--include-core",
        action="store_true",
        help="默认跳过 coach_core（核心已有要点）；需要时再打开",
    )
    args = parser.parse_args()

    # 相对 sqlite 路径依赖 cwd；保证从任意启动目录都能打开 ./data/gym.db
    import os

    os.chdir(ROOT)
    init_db()
    result = asyncio.run(
        run_backfill(
            limit=int(args.limit),
            concurrency=int(args.concurrency),
            dry_run=bool(args.dry_run),
            checkpoint_path=Path(args.checkpoint),
            include_core=bool(args.include_core),
        )
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
