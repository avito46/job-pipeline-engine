"""Master orchestrator entrypoint for the Autonomous Job Engine."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import sys
from typing import Any

from src.collectors import (
    ArbeitnowCollector,
    AshbyCollector,
    GreenhouseCollector,
    JobRecord,
    LeverCollector,
    LinkedInAlertCollector,
    RemotiveCollector,
)
from src.config_loader import CandidateProfile, PreferencesConfig, load_preferences, load_profile
from src.dashboard.build_board import build_filter_board
from src.database import JobDatabase, compute_job_uid
from src.engine.ats_submitter import ATSSubmitter
from src.engine.filter_board import evaluate_deterministic_filter
from src.engine.llm_evaluator import GeminiEvaluator, JobEvaluation
from src.notifications.telegram import TelegramNotifier


class JsonLogFormatter(logging.Formatter):
    """Emit structured JSON log records to stdout."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: int = logging.INFO) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(line_buffering=True)
        except Exception:
            pass
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonLogFormatter())
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)


logger = logging.getLogger(__name__)


def build_sample_fixtures() -> list[JobRecord]:
    """Return realistic sample fixtures for DRY_RUN verification without external network."""
    return [
        JobRecord(
            source="linkedin",
            external_id="4011223344",
            company="Razorpay",
            title="Backend Developer Intern (Python)",
            location="Bengaluru, India",
            apply_url="https://www.linkedin.com/jobs/view/4011223344/",
            jd_text=(
                "Looking for a Backend Developer Intern skilled in Python, Flask, REST APIs, "
                "Docker, AWS Lambda, boto3, MySQL, and pytest. Stipend INR 25,000/month."
            ),
            is_easy_apply=True,
        ),
        JobRecord(
            source="greenhouse",
            external_id="postman:998877",
            company="Postman",
            title="Software Engineer Intern - Cloud & DevOps",
            location="Remote, India",
            apply_url="https://boards.greenhouse.io/postman/jobs/998877",
            jd_text=(
                "Join our platform team working with Python, Docker, Kubernetes, Linux, "
                "CI/CD, AWS, and REST APIs. Monthly stipend Rs. 30,000/month."
            ),
            is_easy_apply=False,
        ),
        JobRecord(
            source="lever",
            external_id="cred:abc-123",
            company="CRED",
            title="Python Backend Intern",
            location="Bengaluru",
            apply_url="https://jobs.lever.co/cred/abc-123",
            jd_text=(
                "Build reliable microservices using Python, Flask, PostgreSQL, SQLite, "
                "Docker, and pytest. Stipend INR 20,000/month."
            ),
            is_easy_apply=False,
        ),
        JobRecord(
            source="remotive",
            external_id="rem-5511",
            company="Acme Cloud",
            title="Senior Staff Infrastructure Architect",
            location="Remote",
            apply_url="https://remotive.com/remote-jobs/5511",
            jd_text="Requires 5+ years of distributed systems architecture experience.",
            is_easy_apply=False,
        ),
        JobRecord(
            source="arbeitnow",
            external_id="arb-7788",
            company="EuroTech GmbH",
            title="Python Intern",
            location="Berlin, Germany",
            apply_url="https://www.arbeitnow.com/view/arb-7788",
            jd_text="Python and Docker internship on-site in Berlin.",
            is_easy_apply=False,
        ),
    ]


def _dry_run_fallback_evaluation(
    job: JobRecord, det_score: int, profile: CandidateProfile
) -> JobEvaluation:
    """Deterministic fallback evaluation used only when DRY_RUN=true and GEMINI_API_KEY is unset."""
    jd_lower = f"{job.title} {job.jd_text}".lower()
    matched = [s for s in profile.skills if s.lower() in jd_lower][:4]
    missing = [
        s for s in ("Kubernetes", "Terraform", "Go", "Redis") if s.lower() in jd_lower and s not in profile.skills
    ]
    score = min(100, max(det_score, 74 if matched else det_score))
    skills_str = ", ".join(matched) if matched else "Python, Flask, and AWS"
    pitch = (
        f"I am a B.Tech CSE student (CGPA {profile.education.cgpa}) with hands-on experience in "
        f"{skills_str} across my QSkill and GenAxle internships. I have also built serverless AWS "
        f"and Dockerized Python/Flask projects tested with pytest, making me ready to contribute immediately."
    )
    return JobEvaluation(
        match_score=score,
        reasoning=f"Dry-run heuristic match on skills ({skills_str}) and location ({job.location}).",
        missing_skills=missing,
        tailored_pitch=pitch,
    )


def run_pipeline(
    *,
    preferences_path: str | Path = "config/preferences.yaml",
    profile_path: str | Path = "config/profile.json",
    db_path: str | Path = "data/jobs.db",
    board_path: str | Path = "docs/index.html",
    use_fixtures: bool = False,
    dry_run_override: bool | None = None,
    recheck_linkedin: bool = False,
) -> dict[str, Any]:
    """Execute discovery, Stage 1 filter, Stage 2 Gemini eval, submission, board build, and alerts."""
    preferences: PreferencesConfig = load_preferences(preferences_path)
    profile: CandidateProfile = load_profile(profile_path)

    if dry_run_override is not None:
        preferences.execution.dry_run = dry_run_override

    db = JobDatabase(db_path=db_path)
    notifier = TelegramNotifier()
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    evaluator: GeminiEvaluator | None = GeminiEvaluator(api_key=gemini_key) if gemini_key else None
    ats_submitter = ATSSubmitter(db=db, preferences=preferences, profile=profile)

    # 1. Collect jobs
    if use_fixtures:
        discovered = build_sample_fixtures()
        logger.info("Loaded %d sample fixture jobs", len(discovered))
    else:
        collectors = [
            LinkedInAlertCollector(since_days=preferences.execution.alert_lookback_days),
            GreenhouseCollector(preferences.companies.greenhouse_boards),
            LeverCollector(preferences.companies.lever_boards),
            AshbyCollector(preferences.companies.ashby_boards),
            RemotiveCollector(),
            ArbeitnowCollector(),
        ]
        discovered = []
        for collector in collectors:
            try:
                logger.info("Running collector: %s", collector.source_name)
                discovered.extend(collector.collect())
            except Exception as exc:
                logger.warning("Collector %s failed: %s", collector.source_name, exc)

    logger.info("Total jobs collected before deduplication: %d", len(discovered))

    if recheck_linkedin:
        recheck_rows = [
            row
            for row in db.get_jobs_by_status(["FILTERED_OUT", "MANUAL_REVIEW"])
            if row.get("source") == "linkedin"
        ]
        logger.info("Rechecking %d existing LinkedIn jobs from database", len(recheck_rows))
        for row in recheck_rows:
            discovered.append(
                JobRecord(
                    source=row["source"],
                    external_id=row["external_id"],
                    company=row["company"],
                    title=row["title"],
                    location=row["location"],
                    apply_url=row["apply_url"],
                    jd_text=row.get("jd_text") or "",
                    is_easy_apply=bool(row.get("is_easy_apply")),
                )
            )
    else:
        # Automatically retry jobs previously parked in MANUAL_REVIEW due to transient LLM errors
        for row in db.get_jobs_by_status(["MANUAL_REVIEW"]):
            reason = str(row.get("filter_reason") or "")
            if evaluator is not None and reason.startswith("LLM evaluation error"):
                discovered.append(
                    JobRecord(
                        source=row["source"],
                        external_id=row["external_id"],
                        company=row["company"],
                        title=row["title"],
                        location=row["location"],
                        apply_url=row["apply_url"],
                        jd_text=row.get("jd_text") or "",
                        is_easy_apply=bool(row.get("is_easy_apply")),
                    )
                )

    queued_for_browser: list[tuple[str, JobRecord]] = []
    seen_uids_in_run: set[str] = set()
    new_count = 0

    # 2. Deduplicate, Stage 1 filter, Stage 2 Gemini eval, and route
    for job in discovered:
        job_uid = compute_job_uid(job.source, job.external_id)
        if job_uid in seen_uids_in_run:
            continue
        seen_uids_in_run.add(job_uid)

        if db.job_exists(job_uid):
            existing = db.get_job(job_uid)
            existing_status = existing.get("status") if existing else None
            should_recheck = (
                recheck_linkedin
                and job.source == "linkedin"
                and existing_status in {"FILTERED_OUT", "MANUAL_REVIEW"}
            )
            should_retry_llm = (
                existing_status == "MANUAL_REVIEW"
                and evaluator is not None
                and str((existing or {}).get("filter_reason") or "").startswith("LLM evaluation error")
            )
            if not (should_recheck or should_retry_llm):
                if (
                    existing_status == "QUEUED"
                    and job.source == "linkedin"
                    and preferences.execution.enable_browser_apply
                ):
                    queued_for_browser.append((job_uid, job))
                continue

        new_count += 1
        stage1 = evaluate_deterministic_filter(job, preferences, profile)
        if not stage1.passed:
            db.upsert_job(
                source=job.source,
                external_id=job.external_id,
                company=job.company,
                title=job.title,
                location=job.location,
                apply_url=job.apply_url,
                jd_text=job.jd_text,
                deterministic_score=stage1.deterministic_score,
                is_easy_apply=job.is_easy_apply,
                status="FILTERED_OUT",
                filter_reason=stage1.filter_reason,
            )
            db.log_event("FILTERED_STAGE_1", stage1.filter_reason or "", job_uid=job_uid)
            continue

        # Stage 2 LLM Evaluation
        if evaluator is not None:
            try:
                evaluation = evaluator.evaluate_job(job, profile)
            except Exception as exc:
                logger.warning("Gemini evaluation failed for %s: %s", job_uid, exc)
                db.upsert_job(
                    source=job.source,
                    external_id=job.external_id,
                    company=job.company,
                    title=job.title,
                    location=job.location,
                    apply_url=job.apply_url,
                    jd_text=job.jd_text,
                    deterministic_score=stage1.deterministic_score,
                    is_easy_apply=job.is_easy_apply,
                    status="MANUAL_REVIEW",
                    filter_reason=f"LLM evaluation error: {exc}",
                )
                continue
        elif preferences.execution.dry_run:
            evaluation = _dry_run_fallback_evaluation(job, stage1.deterministic_score, profile)
        else:
            logger.warning("GEMINI_API_KEY missing; routing %s to MANUAL_REVIEW", job_uid)
            db.upsert_job(
                source=job.source,
                external_id=job.external_id,
                company=job.company,
                title=job.title,
                location=job.location,
                apply_url=job.apply_url,
                jd_text=job.jd_text,
                deterministic_score=stage1.deterministic_score,
                is_easy_apply=job.is_easy_apply,
                status="MANUAL_REVIEW",
                filter_reason="GEMINI_API_KEY not configured",
            )
            continue

        if evaluation.match_score < preferences.scoring.min_llm_score:
            reason = f"Low LLM score ({evaluation.match_score} < {preferences.scoring.min_llm_score})"
            db.upsert_job(
                source=job.source,
                external_id=job.external_id,
                company=job.company,
                title=job.title,
                location=job.location,
                apply_url=job.apply_url,
                jd_text=job.jd_text,
                deterministic_score=stage1.deterministic_score,
                llm_score=evaluation.match_score,
                llm_reasoning=evaluation.reasoning,
                tailored_pitch=evaluation.tailored_pitch,
                missing_skills=evaluation.missing_skills,
                is_easy_apply=job.is_easy_apply,
                status="FILTERED_OUT",
                filter_reason=reason,
            )
            db.log_event("FILTERED_STAGE_2", reason, job_uid=job_uid)
            continue

        db.upsert_job(
            source=job.source,
            external_id=job.external_id,
            company=job.company,
            title=job.title,
            location=job.location,
            apply_url=job.apply_url,
            jd_text=job.jd_text,
            deterministic_score=stage1.deterministic_score,
            llm_score=evaluation.match_score,
            llm_reasoning=evaluation.reasoning,
            tailored_pitch=evaluation.tailored_pitch,
            missing_skills=evaluation.missing_skills,
            is_easy_apply=job.is_easy_apply,
            status="QUEUED",
        )

        routed_status = ats_submitter.process_qualified_job(
            job=job,
            job_uid=job_uid,
            tailored_pitch=evaluation.tailored_pitch,
        )
        if routed_status == "QUEUED" and job.source == "linkedin":
            queued_for_browser.append((job_uid, job))

    # 3. Mode B Opt-In Local Chrome Browser Easy Apply
    if preferences.execution.enable_browser_apply:
        queued_uids = {uid for uid, _ in queued_for_browser}
        for row in db.get_jobs_by_status(["QUEUED"]):
            if row.get("source") == "linkedin" and row["job_uid"] not in queued_uids:
                queued_uids.add(row["job_uid"])
                queued_for_browser.append(
                    (
                        row["job_uid"],
                        JobRecord(
                            source=row["source"],
                            external_id=row["external_id"],
                            company=row["company"],
                            title=row["title"],
                            location=row["location"],
                            apply_url=row["apply_url"],
                            jd_text=row.get("jd_text") or "",
                            is_easy_apply=bool(row.get("is_easy_apply")),
                        ),
                    )
                )

    if preferences.execution.enable_browser_apply and queued_for_browser:
        from src.engine.browser_applier import LocalChromeBrowserApplier

        logger.info("Starting Mode B Chrome Easy Apply for %d queued LinkedIn jobs", len(queued_for_browser))
        applier = LocalChromeBrowserApplier(
            db=db,
            preferences=preferences,
            profile=profile,
            evaluator=evaluator,
            notifier=notifier,
        )
        applier.apply_queued_jobs(queued_for_browser)

    # 4. Build Filter Board
    generated_board = build_filter_board(db=db, output_path=board_path)
    stats = db.get_summary_stats()
    top_jobs = db.get_jobs_by_status(["READY_FOR_1CLICK", "AUTO_APPLIED", "QUEUED"])[:3]

    # 5. Send Telegram run digest
    board_url = os.environ.get("GITHUB_PAGES_URL", "").strip()
    if not board_url and "/" in os.environ.get("GITHUB_REPOSITORY", ""):
        owner, repo = os.environ["GITHUB_REPOSITORY"].split("/", 1)
        board_url = f"https://{owner}.github.io/{repo}/"
    notifier.send_run_digest(stats=stats, top_jobs=top_jobs, board_url=board_url)

    logger.info(
        "Pipeline finished: new=%d stats=%s board=%s",
        new_count,
        json.dumps(stats),
        generated_board,
    )
    return stats


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    parser = argparse.ArgumentParser(description="Autonomous Zero-Cost Job Application Engine")
    parser.add_argument("--fixtures", action="store_true", help="Run with built-in sample fixtures")
    parser.add_argument("--dry-run", action="store_true", help="Force dry-run mode")
    parser.add_argument(
        "--recheck-linkedin",
        action="store_true",
        help="Re-evaluate existing FILTERED_OUT/MANUAL_REVIEW LinkedIn jobs in jobs.db",
    )
    args = parser.parse_args(argv)

    env_dry = os.environ.get("DRY_RUN", "").strip().lower() in {"1", "true", "yes"}
    env_fixtures = os.environ.get("USE_FIXTURES", "").strip().lower() in {"1", "true", "yes"}
    dry_run_override: bool | None = True if (args.dry_run or env_dry) else None
    use_fixtures = args.fixtures or env_fixtures

    run_pipeline(
        use_fixtures=use_fixtures,
        dry_run_override=dry_run_override,
        recheck_linkedin=args.recheck_linkedin,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
