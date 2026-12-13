"""Programmatic ATS submitter (Mode A compliant) and LinkedIn 1-Click router."""

from __future__ import annotations

import logging
from pathlib import Path
import re
from typing import Any

import requests

from src.collectors.base import JobRecord, build_http_session
from src.config_loader import CandidateProfile, PreferencesConfig
from src.database import JobDatabase

logger = logging.getLogger(__name__)

_GREENHOUSE_URL_RE = re.compile(
    r"boards\.greenhouse\.io/(?P<board>[^/]+)/jobs/(?P<job_id>\d+)", re.IGNORECASE
)
_LEVER_URL_RE = re.compile(
    r"jobs\.lever\.co/(?P<board>[^/]+)/(?P<job_id>[0-9a-fA-F-]+)", re.IGNORECASE
)


class ATSSubmitter:
    """Handles open ATS programmatic POST submissions and Mode A 1-click queueing."""

    def __init__(
        self,
        db: JobDatabase,
        preferences: PreferencesConfig,
        profile: CandidateProfile,
        session: requests.Session | None = None,
    ) -> None:
        self.db = db
        self.preferences = preferences
        self.profile = profile
        self.session = session or build_http_session(timeout=20)

    def process_qualified_job(
        self,
        *,
        job: JobRecord,
        job_uid: str,
        tailored_pitch: str,
    ) -> str:
        """Route a qualified job to ATS submission or READY_FOR_1CLICK.

        Returns the resulting job status.
        """
        if job.source == "linkedin":
            if not self.preferences.execution.enable_browser_apply:
                self.db.update_status(job_uid, "READY_FOR_1CLICK")
                self.db.log_event(
                    "ROUTED_1CLICK",
                    "Mode A active (enable_browser_apply=false): queued for 1-click apply",
                    job_uid=job_uid,
                )
                return "READY_FOR_1CLICK"
            # When enable_browser_apply is true, keep QUEUED for browser_applier
            self.db.update_status(job_uid, "QUEUED")
            return "QUEUED"

        if self.preferences.execution.dry_run:
            self.db.update_status(job_uid, "READY_FOR_1CLICK")
            self.db.log_event(
                "DRY_RUN_ATS_SKIP",
                f"Dry-run mode: skipped programmatic POST to {job.apply_url}",
                job_uid=job_uid,
            )
            return "READY_FOR_1CLICK"

        if self.db.get_daily_applied_count() >= self.preferences.execution.max_applications_per_day:
            self.db.update_status(job_uid, "READY_FOR_1CLICK")
            self.db.log_event(
                "DAILY_CAP_REACHED",
                "Daily application cap reached; left in 1-click queue",
                job_uid=job_uid,
            )
            return "READY_FOR_1CLICK"

        submitted, reason = self._submit_open_ats(job, tailored_pitch)
        if submitted:
            self.db.update_status(job_uid, "AUTO_APPLIED", mark_applied=True)
            self.db.log_event("AUTO_APPLIED_ATS", reason, job_uid=job_uid)
            return "AUTO_APPLIED"

        self.db.update_status(job_uid, "READY_FOR_1CLICK")
        self.db.log_event("ATS_FALLBACK_1CLICK", reason, job_uid=job_uid)
        return "READY_FOR_1CLICK"

    def _submit_open_ats(self, job: JobRecord, tailored_pitch: str) -> tuple[bool, str]:
        """Attempt programmatic POST submission for supported open ATS endpoints."""
        endpoint = self._resolve_post_endpoint(job)
        if endpoint is None:
            return False, f"Source '{job.source}' has no open programmatic POST endpoint"

        resume_path = Path(self.profile.resume_path)
        if not resume_path.exists():
            return False, f"Resume file not found at {resume_path}"

        form_data: dict[str, Any] = {
            "first_name": self.profile.first_name,
            "last_name": self.profile.last_name,
            "name": self.profile.full_name,
            "email": self.profile.email,
            "phone": self.profile.phone,
            "location": self.profile.city,
            "urls[LinkedIn]": self.profile.linkedin_url,
            "urls[GitHub]": self.profile.github_url,
            "comments": tailored_pitch,
            "cover_letter": tailored_pitch,
        }

        try:
            with resume_path.open("rb") as resume_fh:
                files = {"resume": (resume_path.name, resume_fh, "application/pdf")}
                resp = self.session.post(endpoint, data=form_data, files=files, timeout=20)
            if resp.status_code in (200, 201, 202):
                return True, f"Submitted programmatically to {endpoint} (HTTP {resp.status_code})"
            return (
                False,
                f"ATS endpoint {endpoint} returned HTTP {resp.status_code}; queued for 1-click apply",
            )
        except Exception as exc:
            logger.warning("ATS submission error for %s: %s", job.apply_url, exc)
            return False, f"ATS POST error ({exc}); queued for 1-click apply"

    @staticmethod
    def _resolve_post_endpoint(job: JobRecord) -> str | None:
        if job.source == "lever":
            match = _LEVER_URL_RE.search(job.apply_url)
            if match:
                return f"https://api.lever.co/v0/postings/{match.group('board')}/{match.group('job_id')}"
            if ":" in job.external_id:
                board, job_id = job.external_id.split(":", 1)
                return f"https://api.lever.co/v0/postings/{board}/{job_id}"
        elif job.source == "greenhouse":
            match = _GREENHOUSE_URL_RE.search(job.apply_url)
            if match:
                return f"https://boards-api.greenhouse.io/v1/boards/{match.group('board')}/jobs/{match.group('job_id')}"
        return None
