"""Pytest session-level isolation: prevent tests from reading local dev DB overlays."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True, scope="session")
def _isolate_catalog_and_knowledge_from_local_db() -> None:
    from app import exercises_catalog
    from app.brain import knowledge

    exercises_catalog._load_db_enabled = False
    knowledge._load_db_aliases = False
    knowledge._load_db_exercises = False
    exercises_catalog.reload_catalog()
    knowledge.reload_index()
