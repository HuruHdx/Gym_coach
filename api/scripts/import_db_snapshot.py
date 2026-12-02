"""Load a committed JSON snapshot back into whatever database DATABASE_URL points at.

Usage (from api/):

    # 公司机空库：整库覆盖
    uv run python scripts/import_db_snapshot.py --replace

    # 本机已有库：按主键 upsert，不删旧数据
    uv run python scripts/import_db_snapshot.py

    uv run python scripts/import_db_snapshot.py --file assets/snapshot/db_snapshot.json --dry-run

Pairs with scripts/export_db_snapshot.py. Works on Postgres and SQLite: it only
uses portable SQL plus each dialect's ON CONFLICT upsert.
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

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    MetaData,
    Numeric,
    Table,
    Time,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.db import engine, init_db

DEFAULT_FILE = ROOT / "assets" / "snapshot" / "db_snapshot.json"
SNAPSHOT_VERSION = 1
BATCH = 500


def _load_snapshot(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise SystemExit(f"Snapshot not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    version = (data.get("meta") or {}).get("snapshot_version")
    if version != SNAPSHOT_VERSION:
        raise SystemExit(f"Unsupported snapshot_version={version!r} (expected {SNAPSHOT_VERSION})")
    tables = data.get("tables")
    if not isinstance(tables, dict):
        raise SystemExit("Snapshot is missing a 'tables' object")
    return data


def _table_order(metadata: MetaData, names: list[str]) -> list[str]:
    """Parents before children, so foreign keys hold on Postgres."""
    deps: dict[str, set[str]] = {}
    for name in names:
        deps[name] = {
            fk.column.table.name
            for fk in metadata.tables[name].foreign_keys
            if fk.column.table.name in names and fk.column.table.name != name
        }
    ordered: list[str] = []
    done: set[str] = set()
    pending = {name: set(parents) for name, parents in deps.items()}
    while pending:
        ready = sorted(name for name, parents in pending.items() if not (parents - done))
        if not ready:  # FK cycle: fall back to name order rather than looping forever
            ready = sorted(pending)
        for name in ready:
            ordered.append(name)
            done.add(name)
            pending.pop(name)
    return ordered


def _coerce(value: Any, column_type: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, dict):
        marker = value.get("__bytes_b64__")
        if isinstance(marker, str):
            return base64.b64decode(marker)
        return value if isinstance(column_type, (JSON, JSONB)) else json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return value if isinstance(column_type, (JSON, JSONB)) else json.dumps(value, ensure_ascii=False)
    if isinstance(value, str):
        if isinstance(column_type, DateTime):
            return datetime.fromisoformat(value)
        if isinstance(column_type, Time):
            return time.fromisoformat(value)
        if isinstance(column_type, Date) and not isinstance(column_type, DateTime):
            return date.fromisoformat(value)
        if isinstance(column_type, Numeric):
            return Decimal(value)
        if isinstance(column_type, Boolean) and value.lower() in {"true", "false"}:
            return value.lower() == "true"
    return value


def _prepare_rows(table: Table, raw_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    columns = {column.name: column for column in table.columns}
    rows: list[dict[str, Any]] = []
    unknown: set[str] = set()
    for raw in raw_rows:
        row = {}
        for key, value in raw.items():
            column = columns.get(key)
            if column is None:
                unknown.add(key)
                continue
            row[key] = _coerce(value, column.type)
        rows.append(row)
    if unknown:
        print(f"  [skip] {table.name}: snapshot columns not in target schema: {sorted(unknown)}")
    return rows


def _batched(items: list[dict[str, Any]], size: int) -> list[list[dict[str, Any]]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def _upsert_statement(table: Table, pk: list[str]):
    dialect = engine.dialect.name
    if dialect == "postgresql":
        stmt = pg_insert(table)
    elif dialect == "sqlite":
        stmt = sqlite_insert(table)
    else:
        return None
    targets = [table.c[name] for name in pk]
    payload = [column.name for column in table.columns if column.name not in pk]
    if payload:
        return stmt.on_conflict_do_update(
            index_elements=targets,
            set_={name: stmt.excluded[name] for name in payload},
        )
    return stmt.on_conflict_do_nothing(index_elements=targets)


def _write_table(conn, table: Table, rows: list[dict[str, Any]], *, replace: bool) -> None:
    pk = [column.name for column in table.primary_key.columns]
    upsert = None if replace else _upsert_statement(table, pk)
    for batch in _batched(rows, BATCH):
        if upsert is not None:
            conn.execute(upsert, batch)
        else:
            conn.execute(table.insert(), batch)


def _reset_sequences(conn, tables: list[Table]) -> None:
    """Postgres: explicit ids do not move the serial sequence; next insert would collide."""
    if engine.dialect.name != "postgresql":
        return
    for table in tables:
        if "id" not in table.c:
            continue
        sequence = conn.execute(
            text("SELECT pg_get_serial_sequence(:table, :column)"),
            {"table": table.name, "column": "id"},
        ).scalar()
        if not sequence:
            continue
        max_id = conn.execute(text(f'SELECT max(id) FROM "{table.name}"')).scalar()
        if max_id is None:
            continue
        conn.execute(text("SELECT setval(:sequence, :value, true)"), {"sequence": sequence, "value": max_id})


def import_snapshot(path: Path, *, replace: bool = False, dry_run: bool = False) -> dict[str, int]:
    data = _load_snapshot(path)
    snapshot_tables: dict[str, list[dict[str, Any]]] = data["tables"]

    init_db()  # create_all + 补列：空库也能直接灌

    metadata = MetaData()
    metadata.reflect(bind=engine)
    known = set(metadata.tables)
    unknown_tables = [name for name in snapshot_tables if name not in known]
    if unknown_tables:
        print(f"[skip] tables not present in target schema: {unknown_tables}")

    names = _table_order(metadata, [name for name in snapshot_tables if name in known])
    plan: list[tuple[Table, list[dict[str, Any]]]] = []
    for name in names:
        rows = snapshot_tables[name]
        table = metadata.tables[name]
        prepared = _prepare_rows(table, rows) if rows else []
        plan.append((table, prepared))

    if dry_run:
        print(f"DRY RUN against {engine.url.render_as_string(hide_password=True)}")
        for table, rows in plan:
            print(f"  {table.name}: {len(rows)} rows{' (replace)' if replace else ' (upsert)'}")
        return {table.name: len(rows) for table, rows in plan}

    with engine.begin() as conn:
        if replace:
            for table, _ in reversed(plan):
                conn.execute(text(f'DELETE FROM "{table.name}"'))
        for table, rows in plan:
            if rows:
                _write_table(conn, table, rows, replace=replace)
        _reset_sequences(conn, [table for table, _ in plan])

        actual: dict[str, int] = {}
        for table, _ in plan:
            actual[table.name] = conn.execute(
                text(f'SELECT count(*) FROM "{table.name}"')
            ).scalar_one()
    return actual


def main() -> None:
    parser = argparse.ArgumentParser(description="Import a JSON DB snapshot into DATABASE_URL")
    parser.add_argument("--file", type=Path, default=DEFAULT_FILE)
    parser.add_argument(
        "--replace",
        action="store_true",
        help="Wipe every table in the snapshot first (use for a fresh machine, not a live DB)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Print the plan, write nothing")
    args = parser.parse_args()

    expected = (json.loads(args.file.read_text(encoding="utf-8")).get("meta") or {}).get("table_counts", {})
    actual = import_snapshot(args.file, replace=args.replace, dry_run=args.dry_run)

    print(f"Target: {engine.url.render_as_string(hide_password=True)}")
    print(f"Snapshot: {args.file.name}  mode: {'replace' if args.replace else 'upsert'}")
    mismatched = 0
    for name, count in actual.items():
        want = expected.get(name)
        flag = ""
        if isinstance(want, int) and want != count:
            flag = f"  <-- snapshot had {want}"
            mismatched += 1
        print(f"  {name}: {count}{flag}")
    if mismatched:
        print(f"{mismatched} table(s) differ from the snapshot counts (live DB may hold newer rows)")
    print("ok")


if __name__ == "__main__":
    main()
