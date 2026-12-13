"""Public JSON job feed collectors (Remotive and Arbeitnow)."""

from __future__ import annotations

import logging

from src.collectors.base import BaseCollector, JobRecord, html_to_text

logger = logging.getLogger(__name__)


class RemotiveCollector(BaseCollector):
    """Collect remote tech jobs from Remotive's public API."""

    source_name = "remotive"
    API_URL = "https://remotive.com/api/remote-jobs?category=software-dev&limit=50"

    def collect(self) -> list[JobRecord]:
        records: list[JobRecord] = []
        try:
            resp = self.session.get(self.API_URL, timeout=self.timeout)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            logger.warning("Remotive fetch failed: %s", exc)
            return records

        for item in payload.get("jobs", []):
            job_id = str(item.get("id", "")).strip()
            title = str(item.get("title", "")).strip()
            company = str(item.get("company_name", "")).strip()
            apply_url = str(item.get("url", "")).strip()
            if not job_id or not title or not company or not apply_url:
                continue

            location = str(item.get("candidate_required_location", "")).strip() or "Remote"
            salary = str(item.get("salary", "")).strip()
            desc = html_to_text(str(item.get("description", "")))
            jd_text = f"Compensation: {salary}. {desc}".strip() if salary else desc

            records.append(
                JobRecord(
                    source=self.source_name,
                    external_id=job_id,
                    company=company,
                    title=title,
                    location=location,
                    apply_url=apply_url,
                    jd_text=jd_text,
                    is_easy_apply=False,
                )
            )

        logger.info("Collected %d jobs from Remotive", len(records))
        return records


class ArbeitnowCollector(BaseCollector):
    """Collect public job listings from Arbeitnow's JSON job board API."""

    source_name = "arbeitnow"
    API_URL = "https://www.arbeitnow.com/api/job-board-api"

    def collect(self) -> list[JobRecord]:
        records: list[JobRecord] = []
        try:
            resp = self.session.get(self.API_URL, timeout=self.timeout)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            logger.warning("Arbeitnow fetch failed: %s", exc)
            return records

        for item in payload.get("data", []):
            slug = str(item.get("slug", "")).strip()
            title = str(item.get("title", "")).strip()
            company = str(item.get("company_name", "")).strip()
            apply_url = str(item.get("url", "")).strip()
            if not slug or not title or not company or not apply_url:
                continue

            raw_location = str(item.get("location", "")).strip()
            if item.get("remote") and "remote" not in raw_location.lower():
                location = f"{raw_location} (Remote)" if raw_location else "Remote"
            else:
                location = raw_location or "Unspecified"

            jd_text = html_to_text(str(item.get("description", "")))
            records.append(
                JobRecord(
                    source=self.source_name,
                    external_id=slug,
                    company=company,
                    title=title,
                    location=location,
                    apply_url=apply_url,
                    jd_text=jd_text,
                    is_easy_apply=False,
                )
            )

        logger.info("Collected %d jobs from Arbeitnow", len(records))
        return records
