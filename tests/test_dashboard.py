"""Tests for Filter Board HTML rendering and end-to-end fixture pipeline run."""

from __future__ import annotations

from pathlib import Path

from src.dashboard.build_board import build_filter_board
from src.database import JobDatabase
from src.main import run_pipeline


def test_build_filter_board_html_and_xss_safety(tmp_path: Path) -> None:
    db = JobDatabase(tmp_path / "board.db")
    db.upsert_job(
        source="linkedin",
        external_id="1001",
        company="Razorpay",
        title="Backend Developer Intern",
        location="Bengaluru",
        apply_url="https://www.linkedin.com/jobs/view/1001/",
        deterministic_score=90,
        llm_score=92,
        llm_reasoning="Great Python/AWS fit.",
        tailored_pitch="Pitch </script><script>alert(1)</script>",
        missing_skills=["Kubernetes"],
        status="READY_FOR_1CLICK",
    )
    db.upsert_job(
        source="lever",
        external_id="cred:2002",
        company="CRED",
        title="Python Intern",
        location="Bengaluru",
        apply_url="https://jobs.lever.co/cred/2002",
        deterministic_score=85,
        llm_score=87,
        tailored_pitch="Applied pitch",
        status="AUTO_APPLIED",
        applied_at="2026-12-12 10:00:00",
    )
    db.upsert_job(
        source="arbeitnow",
        external_id="3003",
        company="BerlinCo",
        title="Python Intern",
        location="Berlin",
        apply_url="https://example.com/3003",
        deterministic_score=0,
        status="FILTERED_OUT",
        filter_reason="Location 'Berlin' outside preferred locations",
    )

    out_html = build_filter_board(db, output_path=tmp_path / "index.html")
    content = out_html.read_text(encoding="utf-8")

    assert "Autonomous Job Filter Board" in content
    assert "Ready Queue" in content
    assert "Filter Audit Log" in content
    assert "Copy Pitch" in content
    assert "Apply Now" in content
    assert "min-score" in content
    # Inline script termination tag must be escaped
    assert "</script><script>alert(1)</script>" not in content
    assert "<\\/script>" in content


def test_end_to_end_dry_run_pipeline_with_fixtures(tmp_path: Path) -> None:
    db_file = tmp_path / "e2e.db"
    board_file = tmp_path / "docs" / "index.html"
    prefs_text = Path("config/preferences.yaml").read_text(encoding="utf-8")
    prefs_copy = tmp_path / "preferences.yaml"
    prefs_copy.write_text(
        prefs_text.replace("enable_browser_apply: true", "enable_browser_apply: false"),
        encoding="utf-8",
    )

    stats = run_pipeline(
        preferences_path=prefs_copy,
        db_path=db_file,
        board_path=board_file,
        use_fixtures=True,
        dry_run_override=True,
    )

    assert db_file.exists()
    assert board_file.exists()
    assert stats["total_discovered"] == 5
    assert stats["ready_count"] == 3
    assert stats["filtered_out"] == 2
