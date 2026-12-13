"""Public Greenhouse Job Board API collector."""

from __future__ import annotations

import logging

from src.collectors.base import BaseCollector, JobRecord, html_to_text

logger = logging.getLogger(__name__)


class GreenhouseCollector(BaseCollector):
    """Collect job postings from public Greenhouse board JSON endpoints."""

    source_name = "greenhouse"
    BASE_URL = "https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"

    def __init__(
        self,
        boards: list[str],
        timeout: int = 15,
        session=None,
    ) -> None:
        super().__init__(timeout=timeout, session=session)
        self.boards = [b.strip() for b in boards if b.strip()]

    def collect(self) -> list[JobRecord]:
        records: list[JobRecord] = []
        for board in self.boards:
            url = self.BASE_URL.format(board=board)
            try:
                resp = self.session.get(url, timeout=self.timeout)
                resp.raise_for_status()
                payload = resp.json()
            except Exception as exc:
                logger.warning("Greenhouse board '%s' fetch failed: %s", board, exc)
                continue

            for item in payload.get("jobs", []):
                job_id = str(item.get("id", "")).strip()
                title = str(item.get("title", "")).strip()
                apply_url = str(item.get("absolute_url", "")).strip()
                if not job_id or not title or not apply_url:
                    continue

                location_obj = item.get("location") or {}
                location = str(location_obj.get("name", "")).strip() or "Unspecified"
                company = str(item.get("company_name") or board).strip().title()
                jd_text = html_to_text(str(item.get("content", "")))

                records.append(
                    JobRecord(
                        source=self.source_name,
                        external_id=f"{board}:{job_id}",
                        company=company,
                        title=title,
                        location=location,
                        apply_url=apply_url,
                        jd_text=jd_text,
                        is_easy_apply=False,
                    )
                )

        logger.info("Collected %d jobs from Greenhouse", len(records))
        return records
