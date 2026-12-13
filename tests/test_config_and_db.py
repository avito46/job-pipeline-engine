"""Tests for Pydantic config validation and SQLite WAL repository."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3

from pydantic import ValidationError
import pytest

from src.config_loader import load_preferences, load_profile
from src.database import JobDatabase, compute_job_uid


def test_load_real_configs() -> None:
    prefs = load_preferences("config/preferences.yaml")
    profile = load_profile("config/profile.json")

    assert isinstance(prefs.execution.enable_browser_apply, bool)
    assert prefs.execution.max_applications_per_day == 12
    assert prefs.scoring.min_deterministic_score == 55
    assert prefs.scoring.min_llm_score == 72

    assert profile.full_name == "Aviral Dwivedi"
    assert profile.first_name == "Aviral"
    assert profile.last_name == "Dwivedi"
    assert profile.education.cgpa == "9.33"
    assert profile.education.graduation_year == 2029


def test_config_rejects_invalid_profile_email(tmp_path: Path) -> None:
    bad_profile = json.loads(Path("config/profile.json").read_text(encoding="utf-8"))
    bad_profile["email"] = "not-an-email"
    bad_path = tmp_path / "bad_profile.json"
    bad_path.write_text(json.dumps(bad_profile), encoding="utf-8")

    with pytest.raises(ValidationError):
        load_profile(bad_path)


def test_sqlite_wal_dedup_and_daily_cap(tmp_path: Path) -> None:
    db_file = tmp_path / "test_jobs.db"
    db = JobDatabase(db_path=db_file)

    with sqlite3.connect(db_file) as conn:
        mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
    assert str(mode).lower() == "wal"

    uid1, inserted1 = db.upsert_job(
        source="linkedin",
        external_id="12345",
        company="Razorpay",
        title="Backend Developer Intern",
        location="Bengaluru",
        apply_url="https://www.linkedin.com/jobs/view/12345/",
        deterministic_score=85,
        llm_score=88,
        status="QUEUED",
    )
    assert inserted1 is True
    assert uid1 == compute_job_uid("linkedin", "12345")
    assert db.job_exists(uid1) is True

    uid2, inserted2 = db.upsert_job(
        source="linkedin",
        external_id="12345",
        company="Razorpay",
        title="Backend Developer Intern",
        location="Bengaluru",
        apply_url="https://www.linkedin.com/jobs/view/12345/",
        status="READY_FOR_1CLICK",
    )
    assert inserted2 is False
    assert uid2 == uid1

    assert db.get_daily_applied_count() == 0
    db.update_status(uid1, "AUTO_APPLIED", mark_applied=True)
    assert db.get_daily_applied_count() == 1

    stats = db.get_summary_stats()
    assert stats["total_discovered"] == 1
    assert stats["auto_applied"] == 1
    assert stats["ready_count"] == 0
