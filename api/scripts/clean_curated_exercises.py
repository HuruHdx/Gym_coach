"""Curated exercise cleansing workflow: export review CSV & apply canonical renames safely.

Usage (from repo root or api/):
  1) Export review CSV (uses DATABASE_URL from api/.env by default, or pass --db for a SQLite file):
     .\\.venv\\Scripts\\python.exe scripts/clean_curated_exercises.py export
  2) Review `assets/opengym/curated_review.csv` (check non-exact rows, set approve=1),
     then apply (creates automatic DB/JSON backup first):
     .\\.venv\\Scripts\\python.exe scripts/clean_curated_exercises.py apply --demote-others
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import shutil
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import JSON, bindparam, create_engine, text
from sqlalchemy.engine import Connection, Engine

API_DIR = Path(__file__).resolve().parent.parent
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

DEFAULT_SEED = API_DIR / "assets" / "opengym" / "curated_exercises.json"
DEFAULT_CSV = API_DIR / "assets" / "opengym" / "curated_review.csv"

CSV_FIELDS = [
    "seed_name_zh",
    "seed_name_en",
    "seed_muscle",
    "seed_gear",
    "seed_modality",
    "slot_roles",
    "match_status",
    "matched_id",
    "db_name_zh",
    "db_name_en",
    "db_muscle",
    "db_gear",
    "has_media",
    "in_plans",
    "approve",
]

_STOP_TOKENS = {"barbell", "dumbbell", "cable", "lever", "smith", "band", "kettlebell", "with", "on", "v.", "2", "3"}


def _resolve_engine(db_path: Path | None) -> Engine:
    if db_path is not None:
        return create_engine(f"sqlite:///{db_path.resolve()}", connect_args={"check_same_thread": False})
    from app.db import engine

    return engine


def _load_db_context(conn: Connection) -> tuple[list[dict[str, Any]], set[str], set[str]]:
    res = conn.execute(
        text(
            """
            SELECT id, name_zh, name_en, muscle, gear, modality, slot_roles, coach_core, is_valid_exercise
            FROM exercises
            WHERE is_valid_exercise = :valid
            """
        ),
        {"valid": True},
    )
    rows = [
        {
            "id": str(r[0]),
            "name_zh": r[1] or "",
            "name_en": r[2] or "",
            "muscle": r[3] or "",
            "gear": r[4] or "",
            "modality": r[5] or "",
            "slot_roles": r[6] if isinstance(r[6], str) else json.dumps(r[6] or [], ensure_ascii=False),
            "coach_core": bool(r[7]),
        }
        for r in res.fetchall()
    ]

    media_ids: set[str] = set()
    try:
        mres = conn.execute(text("SELECT DISTINCT exercise_id FROM exercise_media WHERE status = 'published'"))
        media_ids = {str(r[0]) for r in mres.fetchall() if r[0]}
    except Exception:
        pass

    plan_ids: set[str] = set()
    try:
        pres = conn.execute(text("SELECT DISTINCT exercise_id FROM plan_exercises WHERE exercise_id IS NOT NULL"))
        plan_ids = {str(r[0]) for r in pres.fetchall() if r[0]}
    except Exception:
        pass

    return rows, media_ids, plan_ids


def _pick_best(
    candidates: list[dict[str, Any]],
    *,
    seed_muscle: str,
    seed_gear: str,
    media_ids: set[str],
    plan_ids: set[str],
) -> dict[str, Any]:
    def rank_key(row: dict[str, Any]) -> tuple[int, int, int, int, int, str]:
        eid = row["id"]
        return (
            0 if eid in plan_ids else 1,
            0 if eid in media_ids else 1,
            0 if row["muscle"] == seed_muscle else 1,
            0 if row["gear"] == seed_gear else 1,
            len(row["name_en"]),
            eid,
        )

    return min(candidates, key=rank_key)


def _find_match(
    seed: dict[str, Any],
    by_en: dict[str, list[dict[str, Any]]],
    rows: list[dict[str, Any]],
    media_ids: set[str],
    plan_ids: set[str],
) -> tuple[str, dict[str, Any] | None]:
    keys = [str(seed.get("name_en") or "").strip().lower()]
    for al in seed.get("en_aliases") or []:
        s = str(al or "").strip().lower()
        if s and s not in keys:
            keys.append(s)

    for k in keys:
        hits = by_en.get(k)
        if hits:
            picked = _pick_best(
                hits,
                seed_muscle=seed["muscle"],
                seed_gear=seed["gear"],
                media_ids=media_ids,
                plan_ids=plan_ids,
            )
            return "exact_en", picked

    tokens = [
        t
        for t in keys[0].replace("-", " ").split()
        if t and t not in _STOP_TOKENS
    ]
    if not tokens:
        return "unmatched", None

    bucket = [r for r in rows if r["muscle"] == seed["muscle"] and r["gear"] == seed["gear"]]
    if not bucket:
        bucket = [r for r in rows if r["muscle"] == seed["muscle"]]

    scored: list[tuple[int, dict[str, Any]]] = []
    for r in bucket:
        en_l = r["name_en"].lower()
        overlap = sum(1 for t in tokens if t in en_l)
        if overlap == len(tokens):
            scored.append((overlap, r))
    if not scored:
        return "unmatched", None
    picked = _pick_best(
        [r for _, r in scored],
        seed_muscle=seed["muscle"],
        seed_gear=seed["gear"],
        media_ids=media_ids,
        plan_ids=plan_ids,
    )
    return "token_candidate", picked


def cmd_export(db_path: Path | None, seed_path: Path, out_csv: Path) -> None:
    seed_rows = json.loads(seed_path.read_text(encoding="utf-8"))
    engine = _resolve_engine(db_path)
    with engine.connect() as conn:
        db_rows, media_ids, plan_ids = _load_db_context(conn)

    by_en: dict[str, list[dict[str, Any]]] = {}
    for r in db_rows:
        en_k = r["name_en"].strip().lower()
        if en_k:
            by_en.setdefault(en_k, []).append(r)

    out_csv.parent.mkdir(parents=True, exist_ok=True)
    counts = {"exact_en": 0, "token_candidate": 0, "unmatched": 0}
    with out_csv.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for seed in seed_rows:
            status, hit = _find_match(seed, by_en, db_rows, media_ids, plan_ids)
            counts[status] += 1
            eid = hit["id"] if hit else ""
            writer.writerow(
                {
                    "seed_name_zh": seed["name_zh"],
                    "seed_name_en": seed["name_en"],
                    "seed_muscle": seed["muscle"],
                    "seed_gear": seed["gear"],
                    "seed_modality": seed.get("modality") or "抗阻",
                    "slot_roles": json.dumps(seed.get("slot_roles") or [], ensure_ascii=False),
                    "match_status": status,
                    "matched_id": eid,
                    "db_name_zh": hit["name_zh"] if hit else "",
                    "db_name_en": hit["name_en"] if hit else "",
                    "db_muscle": hit["muscle"] if hit else "",
                    "db_gear": hit["gear"] if hit else "",
                    "has_media": "1" if eid in media_ids else "0",
                    "in_plans": "1" if eid in plan_ids else "0",
                    "approve": "1" if status == "exact_en" else "",
                }
            )
    print(f"Exported {len(seed_rows)} rows to {out_csv} (db={engine.url.drivername})")
    print(f"Match summary: {counts}")


def _backup_before_apply(engine: Engine, db_path: Path | None) -> Path:
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    if db_path is not None and db_path.exists():
        backup = db_path.with_name(f"{db_path.name}.bak-{stamp}")
        shutil.copy2(db_path, backup)
        return backup
    if engine.url.drivername.startswith("sqlite") and engine.url.database:
        sqlite_file = Path(engine.url.database)
        if not sqlite_file.is_absolute():
            sqlite_file = (API_DIR / sqlite_file).resolve()
        if sqlite_file.exists():
            backup = sqlite_file.with_name(f"{sqlite_file.name}.bak-{stamp}")
            shutil.copy2(sqlite_file, backup)
            return backup

    backup_dir = API_DIR / "data" / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"curated_exercises_bak_{stamp}.json"
    with engine.connect() as conn:
        ex_rows = [
            dict(r._mapping)
            for r in conn.execute(
                text(
                    "SELECT id, name_zh, muscle, gear, modality, slot_roles, coach_core, is_valid_exercise "
                    "FROM exercises"
                )
            ).fetchall()
        ]
        al_rows = [
            dict(r._mapping)
            for r in conn.execute(
                text("SELECT id, exercise_id, alias, status FROM exercise_aliases")
            ).fetchall()
        ]
    backup.write_text(
        json.dumps({"exercises": ex_rows, "exercise_aliases": al_rows}, ensure_ascii=False, default=str),
        encoding="utf-8",
    )
    return backup


def cmd_apply(db_path: Path | None, csv_path: Path, *, demote_others: bool, overwrite_roles: bool) -> None:
    if not csv_path.exists():
        raise SystemExit(f"Review CSV not found: {csv_path}. Run `export` first.")

    engine = _resolve_engine(db_path)
    backup = _backup_before_apply(engine, db_path)
    print(f"Backup created: {backup}")

    with csv_path.open("r", encoding="utf-8-sig", newline="") as fp:
        rows = list(csv.DictReader(fp))

    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    approved_ids: set[str] = set()
    renamed = 0
    aliases_added = 0
    updated_meta = 0

    with engine.begin() as conn:
        _, media_ids, plan_ids = _load_db_context(conn)

        for r in rows:
            if str(r.get("approve") or "").strip() not in ("1", "true", "yes", "y", "是"):
                continue
            eid = str(r.get("matched_id") or "").strip()
            new_zh = str(r.get("seed_name_zh") or "").strip()
            if not eid or not new_zh:
                continue

            db_row = conn.execute(
                text("SELECT name_zh, slot_roles FROM exercises WHERE id = :eid"),
                {"eid": eid},
            ).fetchone()
            if not db_row:
                print(f"[WARN] matched_id={eid} ({new_zh}) not found in exercises, skipped.")
                continue

            raw_roles = db_row[1]
            old_zh = str(db_row[0] or "").strip()
            old_roles = raw_roles if isinstance(raw_roles, str) else json.dumps(raw_roles or [], ensure_ascii=False)
            approved_ids.add(eid)

            if old_zh and old_zh != new_zh:
                exists = conn.execute(
                    text("SELECT 1 FROM exercise_aliases WHERE exercise_id = :eid AND alias = :alias"),
                    {"eid": eid, "alias": old_zh},
                ).fetchone()
                if not exists:
                    conn.execute(
                        text(
                            "INSERT INTO exercise_aliases (exercise_id, alias, status, created_at) "
                            "VALUES (:eid, :alias, 'published', :now)"
                        ),
                        {"eid": eid, "alias": old_zh, "now": now},
                    )
                    aliases_added += 1
                renamed += 1

            next_roles_raw = old_roles
            if overwrite_roles or old_roles in ("", "[]", "null", "None"):
                next_roles_raw = r.get("slot_roles") or "[]"
            try:
                next_roles = json.loads(next_roles_raw) if isinstance(next_roles_raw, str) else list(next_roles_raw or [])
            except Exception:
                next_roles = []

            conn.execute(
                text(
                    """
                    UPDATE exercises
                    SET name_zh = :name_zh,
                        muscle = :muscle,
                        gear = :gear,
                        modality = :modality,
                        slot_roles = :slot_roles,
                        coach_core = :coach_core,
                        is_valid_exercise = :is_valid,
                        updated_at = :now
                    WHERE id = :eid
                    """
                ).bindparams(bindparam("slot_roles", type_=JSON())),
                {
                    "name_zh": new_zh,
                    "muscle": r["seed_muscle"],
                    "gear": r["seed_gear"],
                    "modality": r["seed_modality"] or "抗阻",
                    "slot_roles": next_roles,
                    "coach_core": True,
                    "is_valid": True,
                    "now": now,
                    "eid": eid,
                },
            )
            updated_meta += 1

        demoted = 0
        preserved = 0
        if demote_others:
            core_ids = [
                str(x[0])
                for x in conn.execute(
                    text("SELECT id FROM exercises WHERE coach_core = :core"),
                    {"core": True},
                ).fetchall()
            ]
            keep_ids = approved_ids | media_ids | plan_ids
            for cid in core_ids:
                if cid in keep_ids:
                    if cid not in approved_ids:
                        preserved += 1
                    continue
                conn.execute(
                    text("UPDATE exercises SET coach_core = :core WHERE id = :cid"),
                    {"core": False, "cid": cid},
                )
                demoted += 1

    print(
        f"Applied {updated_meta} curated exercises: renamed={renamed}, "
        f"aliases_added={aliases_added}, demoted={demoted}, preserved_media_or_plan={preserved}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Curated exercise cleansing tool.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_exp = sub.add_parser("export", help="Export review CSV from curated seed + DB")
    p_exp.add_argument("--db", type=Path, default=None, help="Optional SQLite DB path (defaults to app.db engine)")
    p_exp.add_argument("--seed", type=Path, default=DEFAULT_SEED)
    p_exp.add_argument("--out", type=Path, default=DEFAULT_CSV)

    p_app = sub.add_parser("apply", help="Apply approved renames & curated flags to DB")
    p_app.add_argument("--db", type=Path, default=None, help="Optional SQLite DB path (defaults to app.db engine)")
    p_app.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    p_app.add_argument("--demote-others", action="store_true")
    p_app.add_argument("--overwrite-roles", action="store_true")

    args = parser.parse_args()
    if args.cmd == "export":
        cmd_export(args.db, args.seed, args.out)
    else:
        cmd_apply(
            args.db,
            args.csv,
            demote_others=bool(args.demote_others),
            overwrite_roles=bool(args.overwrite_roles),
        )


if __name__ == "__main__":
    main()
