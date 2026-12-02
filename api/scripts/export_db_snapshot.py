"""Export the whole database into one JSON asset, for moving data to another machine.

Usage (from api/):

    uv run python scripts/export_db_snapshot.py
    uv run python scripts/export_db_snapshot.py --out assets/snapshot/db_snapshot.json
    uv run python scripts/export_db_snapshot.py --tables exercises,plan_templates

The file is meant to be committed: it is line-oriented (one row per line) so a
re-export after a data edit produces a small diff instead of rewriting the file.

Pairs with scripts/import_db_snapshot.py.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import MetaData, Table, select

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.db import engine

DEFAULT_OUT = ROOT / "assets" / "snapshot" / "db_snapshot.json"
SNAPSHOT_VERSION = 1


def _jsonable(value: Any) -> Any:
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, bytes):
        return {"__bytes_b64__": base64.b64encode(value).decode("ascii")}
    if isinstance(value, (set, tuple)):
        return list(value)
    return value


def _primary_key_columns(table: Table) -> list[str]:
    return [col.name for col in table.primary_key.columns] or [c.name for c in table.columns][:1]


def _dump_table(conn, table: Table) -> list[dict[str, Any]]:
    pk = _primary_key_columns(table)
    order = [table.c[name] for name in pk if name in table.c]
    stmt = select(table)
    if order:
        stmt = stmt.order_by(*order)
    rows: list[dict[str, Any]] = []
    for row in conn.execute(stmt):
        rows.append({key: _jsonable(value) for key, value in row._mapping.items()})
    return rows


def _write_snapshot(path: Path, meta: dict[str, Any], tables: dict[str, list[dict[str, Any]]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    names = list(tables)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write("{\n")
        fh.write('  "meta": ' + json.dumps(meta, ensure_ascii=False, sort_keys=True) + ",\n")
        fh.write('  "tables": {\n')
        for index, name in enumerate(names):
            rows = tables[name]
            fh.write(f'    "{name}": [\n')
            for row_index, row in enumerate(rows):
                line = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(", ", ": "))
                suffix = "," if row_index < len(rows) - 1 else ""
                fh.write(f"      {line}{suffix}\n")
            fh.write("    ]" + ("," if index < len(names) - 1 else "") + "\n")
        fh.write("  }\n}\n")


def export_snapshot(out: Path, only: list[str] | None = None) -> dict[str, Any]:
    metadata = MetaData()
    metadata.reflect(bind=engine)
    available = sorted(metadata.tables)
    if only:
        missing = [name for name in only if name not in metadata.tables]
        if missing:
            raise SystemExit(f"Unknown tables: {', '.join(missing)}")
        selected = [name for name in available if name in set(only)]
    else:
        selected = available

    tables: dict[str, list[dict[str, Any]]] = {}
    with engine.connect() as conn:
        for name in selected:
            tables[name] = _dump_table(conn, metadata.tables[name])

    meta = {
        "snapshot_version": SNAPSHOT_VERSION,
        "exported_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source_dialect": engine.dialect.name,
        "source_database": engine.url.render_as_string(hide_password=True),
        "table_counts": {name: len(rows) for name, rows in tables.items()},
        "total_rows": sum(len(rows) for rows in tables.values()),
    }
    _write_snapshot(out, meta, tables)
    return meta


def main() -> None:
    parser = argparse.ArgumentParser(description="Export DB rows into a committed JSON snapshot")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--tables",
        default=None,
        help="Comma separated table names (default: every table in the database)",
    )
    args = parser.parse_args()
    only = [name.strip() for name in args.tables.split(",") if name.strip()] if args.tables else None
    meta = export_snapshot(args.out, only)
    size_mb = args.out.stat().st_size / (1024 * 1024)
    print(f"Snapshot written: {args.out} ({size_mb:.1f} MB)")
    print(f"  exported_at: {meta['exported_at']}  source: {meta['source_dialect']}")
    for name, count in meta["table_counts"].items():
        print(f"  {name}: {count}")
    print(f"  total: {meta['total_rows']}")


if __name__ == "__main__":
    main()
