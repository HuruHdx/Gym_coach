"""Postgres TEXT → JSONB 升级：已是 jsonb 跳过，空值按数组/对象/NULL。"""

from __future__ import annotations

from app.db import _JSON_TEXT_PROMOTIONS, _promote_text_to_jsonb


class _Result:
    def __init__(self, scalar=None, rows=None):
        self._scalar = scalar
        self._rows = rows or []

    def scalar(self):
        return self._scalar

    def fetchall(self):
        return self._rows


class _Conn:
    def __init__(self, types: dict[tuple[str, str], str | None], tables: set[str] | None = None):
        self.types = types
        self.tables = tables if tables is not None else {table for table, _ in types}
        self.alters: list[str] = []

    def execute(self, statement, params=None):  # type: ignore[no-untyped-def]
        sql = str(statement)
        params = params or {}
        if "to_regclass" in sql:
            name = params["name"]
            return _Result(name if name in self.tables else None)
        if "information_schema.columns" in sql:
            return _Result(self.types.get((params["table"], params["column"])))
        if sql.lstrip().upper().startswith("SELECT "):
            return _Result(rows=[('["\\u80a9\\u80db\\u4e0b\\u6c89"]',)])
        if sql.lstrip().upper().startswith("ALTER "):
            self.alters.append(sql)
            return _Result()
        raise AssertionError(sql)


def test_promotion_catalog_covers_plan_exercise_text_columns():
    spec = {(table, column): empty for table, column, empty in _JSON_TEXT_PROMOTIONS}
    assert spec[("plan_exercises", "cues_zh")] == "'[]'::jsonb"
    assert spec[("plan_exercises", "common_mistakes_zh")] == "'[]'::jsonb"
    assert spec[("plan_exercises", "source_snippet")] == "NULL"
    assert spec[("exercises", "joint_stress")] == "'{}'::jsonb"
    assert spec[("exercises", "slot_roles")] == "'[]'::jsonb"
    assert spec[("profile", "avoid_exercises")] == "'[]'::jsonb"
    assert spec[("feedbackevent", "ai_diagnosis")] == "NULL"
    assert spec[("studio_tasks", "draft_json")] == "'{}'::jsonb"


def test_promote_skips_jsonb_and_rewrites_text():
    types = {(table, column): "text" for table, column, _ in _JSON_TEXT_PROMOTIONS}
    conn = _Conn(types)
    _promote_text_to_jsonb(conn)
    assert len(conn.alters) == len(_JSON_TEXT_PROMOTIONS)
    cues = next(sql for sql in conn.alters if "plan_exercises" in sql and "cues_zh" in sql)
    assert "THEN '[]'::jsonb" in cues
    assert "cues_zh::jsonb" in cues
    joint = next(sql for sql in conn.alters if "joint_stress" in sql)
    assert "THEN '{}'::jsonb" in joint
    snippet = next(sql for sql in conn.alters if "source_snippet" in sql)
    assert "THEN NULL" in snippet

    already = _Conn({key: "jsonb" for key in types})
    _promote_text_to_jsonb(already)
    assert already.alters == []

    native_json = _Conn({("plan_exercises", "cues_zh"): "json"})
    _promote_text_to_jsonb(native_json)
    assert native_json.alters == []

    missing_table = _Conn(
        {("plan_exercises", "cues_zh"): "text", ("profile", "avoid_exercises"): "text"},
        tables={"profile"},
    )
    _promote_text_to_jsonb(missing_table)
    assert len(missing_table.alters) == 1
    assert "avoid_exercises" in missing_table.alters[0]
