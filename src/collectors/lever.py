"""Public Lever Postings API collector."""

from __future__ import annotations

import logging

from src.collectors.base import BaseCollector, JobRecord, html_to_text

logger = logging.getLogger(__name__)


class LeverCollector(BaseCollector):
    """Collect job postings from public Lever JSON endpoints."""

    source_name = "lever"
    BASE_URL = "https://api.lever.co/v0/postings/{board}?mode=json"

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
                postings = resp.json()
            except Exception as exc:
                logger.warning("Lever board '%s' fetch failed: %s", board, exc)
                continue

            if not isinstance(postings, list):
                continue

            for item in postings:
                job_id = str(item.get("id", "")).strip()
                title = str(item.get("text", "")).strip()
                apply_url = str(item.get("hostedUrl") or item.get("applyUrl") or "").strip()
                if not job_id or not title or not apply_url:
                    continue

                categories = item.get("categories") or {}
                location = str(categories.get("location", "")).strip() or "Unspecified"

                desc_parts = [
                    str(item.get("descriptionPlain", "")).strip(),
                    html_to_text(str(item.get("description", ""))),
                    str(item.get("additionalPlain", "")).strip(),
                ]
                for lst in item.get("lists", []) or []:
                    lst_text = str(lst.get("text", "")).strip()
                    lst_content = html_to_text(str(lst.get("content", "")))
                    if lst_text or lst_content:
                        desc_parts.append(f"{lst_text}: {lst_content}".strip(": "))

                jd_text = " ".join(p for p in desc_parts if p).strip()

                records.append(
                    JobRecord(
                        source=self.source_name,
                        external_id=f"{board}:{job_id}",
                        company=board.upper() if len(board) <= 4 else board.title(),
                        title=title,
                        location=location,
                        apply_url=apply_url,
                        jd_text=jd_text,
                        is_easy_apply=False,
                    )
                )

        logger.info("Collected %d jobs from Lever", len(records))
        return records
