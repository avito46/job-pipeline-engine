"""Public Ashby Job Board API collector."""

from __future__ import annotations

import logging

from src.collectors.base import BaseCollector, JobRecord, html_to_text

logger = logging.getLogger(__name__)


class AshbyCollector(BaseCollector):
    """Collect job postings from public Ashby posting-api JSON endpoints."""

    source_name = "ashby"
    BASE_URL = "https://api.ashbyhq.com/posting-api/job-board/{board}"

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
                logger.warning("Ashby board '%s' fetch failed: %s", board, exc)
                continue

            for item in payload.get("jobs", []):
                job_id = str(item.get("id", "")).strip()
                title = str(item.get("title", "")).strip()
                apply_url = str(item.get("jobUrl") or item.get("applyUrl") or "").strip()
                if not job_id or not title or not apply_url:
                    continue

                location = str(item.get("location", "")).strip()
                if not location:
                    addr = (item.get("address") or {}).get("postalAddress") or {}
                    location = str(addr.get("addressLocality") or "").strip() or (
                        "Remote" if item.get("isRemote") else "Unspecified"
                    )

                jd_text = str(item.get("descriptionPlain", "")).strip() or html_to_text(
                    str(item.get("descriptionHtml", ""))
                )

                records.append(
                    JobRecord(
                        source=self.source_name,
                        external_id=f"{board}:{job_id}",
                        company=board.title(),
                        title=title,
                        location=location,
                        apply_url=apply_url,
                        jd_text=jd_text,
                        is_easy_apply=False,
                    )
                )

        logger.info("Collected %d jobs from Ashby", len(records))
        return records
