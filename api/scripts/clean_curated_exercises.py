r"""Curated exercise cleansing workflow: export review CSV & apply canonical renames safely.

Usage (from repo root or api/):
  1) Export review CSV:
     .\.venv\Scripts\python.exe scripts/clean_curated_exercises.py export
  2) Review `assets/opengym/curated_review.csv` (check non-exact rows, set approve=1),
     then apply (creates automatic DB backup first):
     .\.venv\Scripts\python.exe scripts/clean_curated_exercises.py apply --demote-others
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any

API_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB = API_DIR / "data" / "gym.db"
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


def _load_db_context(conn: sqlite3.Connection) -> tuple[list[dict[str, Any]], set[str], set[str]]:
    cur = conn.cursor()
    cur.execute(
        """
        SELECT id, name_zh, name_en, muscle, gear, modality, slot_roles, coach_core, is_valid_exercise
        FROM exercises
        WHERE is_valid_exercise = 1
        """
    )
    rows = [
        {
            "id": str(r[0]),
            "name_zh": r[1] or "",
            "name_en": r[2] or "",
            "muscle": r[3] or "",
            "gear": r[4] or "",
            "modality": r[5] or "",
            "slot_roles": r[6] or "[]",
            "coach_core": bool(r[7]),
        }
        for r in cur.fetchall()
    ]

    media_ids: set[str] = set()
    try:
        cur.execute("SELECT DISTINCT exercise_id FROM exercise_media WHERE status = 'published'")
        media_ids = {str(r[0]) for r in cur.fetchall() if r[0]}
    except sqlite3.OperationalError:
        pass

    plan_ids: set[str] = set()
    try:
        cur.execute("SELECT DISTINCT exercise_id FROM plan_exercises WHERE exercise_id IS NOT NULL")
        plan_ids = {str(r[0]) for r in cur.fetchall() if r[0]}
    except sqlite3.OperationalError:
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


def cmd_export(db_path: Path, seed_path: Path, out_csv: Path) -> None:
    seed_rows = json.loads(seed_path.read_text(encoding="utf-8"))
    with sqlite3.connect(db_path) as conn:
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
    print(f"Exported {len(seed_rows)} rows to {out_csv}")
    print(f"Match summary: {counts}")


def _backup_db(db_path: Path) -> Path:
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = db_path.with_name(f"{db_path.name}.bak-{stamp}")
    shutil.copy2(db_path, backup)
    return backup


def cmd_apply(db_path: Path, csv_path: Path, *, demote_others: bool, overwrite_roles: bool) -> None:
    if not csv_path.exists():
        raise SystemExit(f"Review CSV not found: {csv_path}. Run `export` first.")

    backup = _backup_db(db_path)
    print(f"Backup created: {backup}")

    with csv_path.open("r", encoding="utf-8-sig", newline="") as fp:
        rows = list(csv.DictReader(fp))

    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S.%f")
    approved_ids: set[str] = set()
    renamed = 0
    aliases_added = 0
    updated_meta = 0

    with sqlite3.connect(db_path) as conn:
        cur = conn.cursor()
        _, media_ids, plan_ids = _load_db_context(conn)

        for r in rows:
            if str(r.get("approve") or "").strip() not in ("1", "true", "yes", "y", "是"):
                continue
            eid = str(r.get("matched_id") or "").strip()
            new_zh = str(r.get("seed_name_zh") or "").strip()
            if not eid or not new_zh:
                continue

            cur.execute("SELECT name_zh, slot_roles FROM exercises WHERE id = ?", (eid,))
            db_row = cur.fetchone()
            if not db_row:
                print(f"[WARN] matched_id={eid} ({new_zh}) not found in exercises, skipped.")
                continue

            old_zh, old_roles = str(db_row[0] or "").strip(), str(db_row[1] or "[]")
            approved_ids.add(eid)

            if old_zh and old_zh != new_zh:
                cur.execute(
                    "SELECT 1 FROM exercise_aliases WHERE exercise_id = ? AND alias = ?",
                    (eid, old_zh),
                )
                if not cur.fetchone():
                    cur.execute(
                        "INSERT INTO exercise_aliases (exercise_id, alias, status, created_at) VALUES (?, ?, 'published', ?)",
                        (eid, old_zh, now),
                    )
                    aliases_added += 1
                renamed += 1

            next_roles = old_roles
            if overwrite_roles or old_roles in ("", "[]", "null", "None"):
                next_roles = r.get("slot_roles") or "[]"

            cur.execute(
                """
                UPDATE exercises
                SET name_zh = ?,
                    muscle = ?,
                    gear = ?,
                    modality = ?,
                    slot_roles = ?,
                    coach_core = 1,
                    is_valid_exercise = 1,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    new_zh,
                    r["seed_muscle"],
                    r["seed_gear"],
                    r["seed_modality"] or "抗阻",
                    next_roles,
                    now,
                    eid,
                ),
            )
            updated_meta += 1

        demoted = 0
        preserved = 0
        if demote_others:
            cur.execute("SELECT id FROM exercises WHERE coach_core = 1")
            core_ids = [str(x[0]) for x in cur.fetchall()]
            keep_ids = approved_ids | media_ids | plan_ids
            for cid in core_ids:
                if cid in keep_ids:
                    if cid not in approved_ids:
                        preserved += 1
                    continue
                cur.execute("UPDATE exercises SET coach_core = 0 WHERE id = ?", (cid,))
                demoted += 1

        conn.commit()

    print(
        f"Applied {updated_meta} curated exercises: renamed={renamed}, "
        f"aliases_added={aliases_added}, demoted={demoted}, preserved_media_or_plan={preserved}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Curated exercise cleansing tool.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_exp = sub.add_parser("export", help="Export review CSV from curated seed + DB")
    p_exp.add_argument("--db", type=Path, default=DEFAULT_DB)
    p_exp.add_argument("--seed", type=Path, default=DEFAULT_SEED)
    p_exp.add_argument("--out", type=Path, default=DEFAULT_CSV)

    p_app = sub.add_parser("apply", help="Apply approved renames & curated flags to DB")
    p_app.add_argument("--db", type=Path, default=DEFAULT_DB)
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
