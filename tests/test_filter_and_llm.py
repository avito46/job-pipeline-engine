"""Tests for Stage 1 deterministic filtering, Gemini evaluator, ATS submitter, and Chrome field mapping."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from src.collectors.base import JobRecord
from src.config_loader import load_preferences, load_profile
from src.database import JobDatabase
from src.engine.ats_submitter import ATSSubmitter
from src.engine.browser_applier import is_closed_listing_text, match_standard_field
from src.engine.filter_board import evaluate_deterministic_filter, parse_monthly_stipend_inr
from src.engine.llm_evaluator import GeminiEvaluator, JobEvaluation


def test_deterministic_filter_rejections_and_passing() -> None:
    prefs = load_preferences("config/preferences.yaml")
    profile = load_profile("config/profile.json")

    # Blacklisted company
    prefs_with_bl = prefs.model_copy(deep=True)
    prefs_with_bl.companies.blacklist = ["SpamCorp"]
    res_bl = evaluate_deterministic_filter(
        JobRecord(
            source="linkedin",
            external_id="1",
            company="SpamCorp Pvt Ltd",
            title="Backend Developer Intern",
            location="Remote",
            apply_url="https://example.com/1",
        ),
        prefs_with_bl,
        profile,
    )
    assert res_bl.passed is False
    assert "Blacklisted" in (res_bl.filter_reason or "")

    # Excluded keyword (and verify "Three" does NOT trigger "HR")
    res_ex = evaluate_deterministic_filter(
        JobRecord(
            source="linkedin",
            external_id="2",
            company="TechCo",
            title="Senior Backend Engineer",
            location="Bengaluru",
            apply_url="https://example.com/2",
        ),
        prefs,
        profile,
    )
    assert res_ex.passed is False
    assert "Excluded keyword" in (res_ex.filter_reason or "")

    # Strict location mismatch
    res_loc = evaluate_deterministic_filter(
        JobRecord(
            source="arbeitnow",
            external_id="3",
            company="BerlinCo",
            title="Python Developer Intern",
            location="Berlin, Germany",
            apply_url="https://example.com/3",
        ),
        prefs,
        profile,
    )
    assert res_loc.passed is False
    assert "Location" in (res_loc.filter_reason or "")

    # Stipend below floor
    assert parse_monthly_stipend_inr("Stipend: ₹6,000/month") == 6000
    assert parse_monthly_stipend_inr("Stipend: INR 15,000 - 20,000 / month") == 20000
    res_stipend = evaluate_deterministic_filter(
        JobRecord(
            source="linkedin",
            external_id="4",
            company="LowPay",
            title="Python Intern",
            location="Noida",
            apply_url="https://example.com/4",
            jd_text="Monthly stipend ₹6,000/month. Three rounds of interviews.",
        ),
        prefs,
        profile,
    )
    assert res_stipend.passed is False
    assert "Stipend" in (res_stipend.filter_reason or "")

    # Strong passing job ("Three" must not trigger "HR")
    res_pass = evaluate_deterministic_filter(
        JobRecord(
            source="linkedin",
            external_id="5",
            company="Razorpay",
            title="Backend Developer Intern",
            location="Bengaluru, India",
            apply_url="https://www.linkedin.com/jobs/view/5/",
            jd_text="Three month internship using Python, Flask, REST API, Docker, AWS, MySQL, pytest.",
        ),
        prefs,
        profile,
    )
    assert res_pass.passed is True
    assert res_pass.deterministic_score >= 80

    # LinkedIn digest alert card (title + location, no full JD) should still clear min_deterministic_score=55
    res_li_alert = evaluate_deterministic_filter(
        JobRecord(
            source="linkedin",
            external_id="6",
            company="Pronnel",
            title="Backend Developer Intern",
            location="Noida (On-site)",
            apply_url="https://www.linkedin.com/jobs/view/6/",
            jd_text="Backend Developer Intern | Pronnel | Noida (On-site)",
            is_easy_apply=True,
        ),
        prefs,
        profile,
    )
    assert res_li_alert.passed is True
    assert res_li_alert.deterministic_score >= 55


def test_gemini_evaluator_json_schema_and_retry() -> None:
    profile = load_profile("config/profile.json")
    job = JobRecord(
        source="linkedin",
        external_id="99",
        company="Postman",
        title="Backend Developer Intern",
        location="Remote",
        apply_url="https://www.linkedin.com/jobs/view/99/",
        jd_text="Python, Flask, Docker, AWS Lambda, pytest.",
    )

    mock_client = MagicMock()
    # Fail first attempt, succeed second attempt
    mock_client.models.generate_content.side_effect = [
        RuntimeError("429 rate limited"),
        SimpleNamespace(
            parsed=None,
            text='{"match_score": 88, "reasoning": "Strong Python/AWS fit", "missing_skills": ["Terraform"], "tailored_pitch": "I build serverless AWS and Flask backends."}',
        ),
    ]

    evaluator = GeminiEvaluator(client=mock_client, rate_limit_sec=0.0, max_retries=2)
    # Monkeypatch sleep inside test to avoid waiting
    import src.engine.llm_evaluator as llm_mod

    orig_sleep = llm_mod.time.sleep
    llm_mod.time.sleep = lambda _s: None
    try:
        ev: JobEvaluation = evaluator.evaluate_job(job, profile)
        assert ev.match_score == 88
        assert ev.missing_skills == ["Terraform"]
        assert "AWS" in ev.tailored_pitch

        mock_client.models.generate_content.side_effect = [
            SimpleNamespace(parsed=None, text='{"answer": "Yes"}')
        ]
        ans = evaluator.answer_application_field(
            "Are you authorized to work in India?",
            "radio",
            ["Yes", "No"],
            profile,
        )
        assert ans == "Yes"
    finally:
        llm_mod.time.sleep = orig_sleep


def test_match_standard_field_and_ats_submitter(tmp_path: Path) -> None:
    profile = load_profile("config/profile.json")
    prefs = load_preferences("config/preferences.yaml")

    assert match_standard_field("Full Name", profile) == "Aviral Dwivedi"
    assert match_standard_field("Mobile Phone Number", profile) == "+91-6387828394"
    assert match_standard_field("Email Address", profile) == "aviraldwivedi410@gmail.com"
    assert match_standard_field("Current CGPA", profile) == "9.33"
    assert match_standard_field("Graduation Year", profile) == "2029"
    assert match_standard_field("Years of experience with Python", profile) == "2"

    db = JobDatabase(tmp_path / "ats.db")
    mock_session = MagicMock()
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_session.post.return_value = mock_resp

    submitter = ATSSubmitter(db=db, preferences=prefs, profile=profile, session=mock_session)

    # Mode A LinkedIn -> READY_FOR_1CLICK (force enable_browser_apply=False for test isolation)
    prefs_mode_a = prefs.model_copy(deep=True)
    prefs_mode_a.execution.enable_browser_apply = False
    submitter_mode_a = ATSSubmitter(db=db, preferences=prefs_mode_a, profile=profile, session=mock_session)

    li_job = JobRecord(
        source="linkedin",
        external_id="li-1",
        company="Razorpay",
        title="Backend Intern",
        location="Bengaluru",
        apply_url="https://www.linkedin.com/jobs/view/1/",
    )
    li_uid, _ = db.upsert_job(
        source=li_job.source,
        external_id=li_job.external_id,
        company=li_job.company,
        title=li_job.title,
        location=li_job.location,
        apply_url=li_job.apply_url,
        status="QUEUED",
    )
    assert submitter_mode_a.process_qualified_job(job=li_job, job_uid=li_uid, tailored_pitch="Pitch") == "READY_FOR_1CLICK"

    # Mode B LinkedIn -> stays QUEUED for Chrome Easy Apply
    prefs_mode_b = prefs.model_copy(deep=True)
    prefs_mode_b.execution.enable_browser_apply = True
    submitter_mode_b = ATSSubmitter(db=db, preferences=prefs_mode_b, profile=profile, session=mock_session)
    assert submitter_mode_b.process_qualified_job(job=li_job, job_uid=li_uid, tailored_pitch="Pitch") == "QUEUED"

    # Closed / unavailable listing detection
    assert prefs.execution.only_accepting_responses is True
    assert prefs.execution.alert_lookback_days == 3
    assert is_closed_listing_text("No longer accepting applications") is True
    assert is_closed_listing_text("This job is no longer available") is True
    assert is_closed_listing_text("Easy Apply · 12 applicants", "https://www.linkedin.com/jobs/view/123/") is False

    # Lever open ATS -> AUTO_APPLIED
    lever_job = JobRecord(
        source="lever",
        external_id="cred:xyz",
        company="CRED",
        title="Python Intern",
        location="Bengaluru",
        apply_url="https://jobs.lever.co/cred/xyz",
    )
    lever_uid, _ = db.upsert_job(
        source=lever_job.source,
        external_id=lever_job.external_id,
        company=lever_job.company,
        title=lever_job.title,
        location=lever_job.location,
        apply_url=lever_job.apply_url,
        status="QUEUED",
    )
    assert submitter.process_qualified_job(job=lever_job, job_uid=lever_uid, tailored_pitch="Pitch") == "AUTO_APPLIED"
    assert db.get_daily_applied_count() == 1
