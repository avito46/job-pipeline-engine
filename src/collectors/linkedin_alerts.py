"""Gmail IMAP collector for LinkedIn Job Alert emails."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import email
from email.message import Message
import imaplib
import logging
import os
import re
from typing import Iterable

from bs4 import BeautifulSoup

from src.collectors.base import BaseCollector, JobRecord

logger = logging.getLogger(__name__)

_LINKEDIN_JOB_ID_RE = re.compile(
    r"linkedin\.com/(?:comm/)?jobs/view/(?:[^/?#]*-)?(\d+)",
    re.IGNORECASE,
)


def extract_linkedin_job_id(url: str) -> str | None:
    """Extract numeric LinkedIn job ID from tracking or canonical job URLs."""
    match = _LINKEDIN_JOB_ID_RE.search(url or "")
    return match.group(1) if match else None


def canonical_linkedin_url(job_id: str) -> str:
    """Build canonical LinkedIn job URL without tracking parameters."""
    return f"https://www.linkedin.com/jobs/view/{job_id}/"


def parse_linkedin_alert_html(html_body: str, plain_body: str = "") -> list[JobRecord]:
    """Parse a LinkedIn Job Alert HTML email body into normalized JobRecords."""
    if not html_body:
        return []

    soup = BeautifulSoup(html_body, "html.parser")
    seen_ids: set[str] = set()
    records: list[JobRecord] = []

    for anchor in soup.find_all("a", href=True):
        href = anchor["href"]
        job_id = extract_linkedin_job_id(href)
        if not job_id or job_id in seen_ids:
            continue

        anchor_lines = [
            " ".join(seg.split())
            for seg in anchor.get_text("\n").splitlines()
            if seg.strip()
        ]
        if not anchor_lines:
            continue

        title_text = anchor_lines[0]
        if not title_text or title_text.lower() in {"view job", "apply", "see all jobs"}:
            continue

        # Walk up to nearest card/table-row/list container to extract company & location.
        container = anchor.find_parent(["tr", "td", "div", "li", "table"])
        company = "Unknown Company"
        location = "India"
        is_easy_apply = False

        noise_phrases = (
            "easy apply",
            "actively recruiting",
            "view job",
            "be an early applicant",
            "fast response",
            "connections work here",
        )
        candidate_lines: list[str] = list(anchor_lines[1:])
        if container is not None:
            for seg in container.get_text("\n").splitlines():
                cleaned = " ".join(seg.split())
                if cleaned and cleaned not in candidate_lines:
                    candidate_lines.append(cleaned)

        if any("easy apply" in line.lower() for line in [*anchor_lines, *candidate_lines]):
            is_easy_apply = True

        meta_lines = [
            line
            for line in candidate_lines
            if line != title_text
            and not any(phrase in line.lower() for phrase in noise_phrases)
        ]

        if meta_lines:
            first_meta = meta_lines[0]
            if " · " in first_meta:
                parts = [p.strip() for p in first_meta.split("·", 1)]
                company = parts[0] or company
                location = parts[1] or location
            elif " - " in first_meta and len(meta_lines) == 1:
                parts = [p.strip() for p in first_meta.split(" - ", 1)]
                company = parts[0] or company
                location = parts[1] or location
            else:
                company = first_meta
                if len(meta_lines) >= 2:
                    location = meta_lines[1]

        card_snippet = " | ".join([title_text, company, location]).strip()
        seen_ids.add(job_id)
        records.append(
            JobRecord(
                source="linkedin",
                external_id=job_id,
                company=company[:120],
                title=title_text[:180],
                location=location[:120],
                apply_url=canonical_linkedin_url(job_id),
                jd_text=card_snippet if len(soup.find_all("a", href=True)) > 1 else (plain_body[:2000] or card_snippet),
                is_easy_apply=is_easy_apply,
            )
        )

    return records


def _extract_email_bodies(msg: Message) -> tuple[str, str]:
    """Extract (html_body, plain_body) from an email.message.Message."""
    html_parts: list[str] = []
    plain_parts: list[str] = []

    if msg.is_multipart():
        for part in msg.walk():
            content_type = part.get_content_type()
            disposition = str(part.get("Content-Disposition", "")).lower()
            if "attachment" in disposition:
                continue
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if content_type == "text/html":
                html_parts.append(decoded)
            elif content_type == "text/plain":
                plain_parts.append(decoded)
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if msg.get_content_type() == "text/html":
                html_parts.append(decoded)
            else:
                plain_parts.append(decoded)

    return "\n".join(html_parts), "\n".join(plain_parts)


class LinkedInAlertCollector(BaseCollector):
    """Fetch unread LinkedIn Job Alert emails from Gmail IMAP and mark as Seen."""

    source_name = "linkedin"

    def __init__(
        self,
        gmail_user: str | None = None,
        gmail_app_password: str | None = None,
        imap_host: str = "imap.gmail.com",
        sender_filter: str = "jobalerts-noreply@linkedin.com",
        max_emails: int = 25,
        since_days: int = 14,
        timeout: int = 15,
    ) -> None:
        super().__init__(timeout=timeout)
        self.gmail_user = gmail_user if gmail_user is not None else os.environ.get("GMAIL_USER", "")
        self.gmail_app_password = (
            gmail_app_password
            if gmail_app_password is not None
            else os.environ.get("GMAIL_APP_PASSWORD", "")
        )
        self.imap_host = imap_host
        self.sender_filter = sender_filter
        self.max_emails = max_emails
        self.since_days = since_days

    def collect(self) -> list[JobRecord]:
        if not self.gmail_user or not self.gmail_app_password:
            logger.info(
                "Skipping LinkedIn IMAP collector: GMAIL_USER or GMAIL_APP_PASSWORD not set"
            )
            return []

        collected: list[JobRecord] = []
        seen_ids: set[str] = set()
        mail: imaplib.IMAP4_SSL | None = None
        try:
            logger.info("Connecting to Gmail IMAP (%s)...", self.imap_host)
            mail = imaplib.IMAP4_SSL(self.imap_host, timeout=self.timeout)
            mail.login(self.gmail_user, self.gmail_app_password)
            mail.select("INBOX")

            since_date = (
                datetime.now(timezone.utc) - timedelta(days=self.since_days)
            ).strftime("%d-%b-%Y")
            status, data = mail.search(
                None, "UNSEEN", "SINCE", since_date, "FROM", f'"{self.sender_filter}"'
            )
            if status != "OK" or not data or not data[0]:
                logger.info("No unread LinkedIn Job Alert emails found in last %d days", self.since_days)
                return []

            all_ids = data[0].split()
            msg_ids: list[bytes] = all_ids[-self.max_emails :]
            logger.info(
                "Found %d unread LinkedIn alert emails (processing latest %d)",
                len(all_ids),
                len(msg_ids),
            )
            for idx, msg_id in enumerate(msg_ids, start=1):
                fetch_status, msg_data = mail.fetch(msg_id, "(RFC822)")
                if fetch_status != "OK" or not msg_data:
                    continue

                raw_email = b""
                for item in msg_data:
                    if isinstance(item, tuple) and len(item) >= 2:
                        raw_email = item[1]
                        break
                if not raw_email:
                    continue

                parsed_msg = email.message_from_bytes(raw_email)
                html_body, plain_body = _extract_email_bodies(parsed_msg)
                jobs = parse_linkedin_alert_html(html_body, plain_body)
                for job in jobs:
                    if job.external_id not in seen_ids:
                        seen_ids.add(job.external_id)
                        collected.append(job)

                mail.store(msg_id, "+FLAGS", "\\Seen")
                if idx % 5 == 0 or idx == len(msg_ids):
                    logger.info("Processed %d/%d LinkedIn alert emails", idx, len(msg_ids))

            logger.info("Collected %d LinkedIn jobs from Gmail IMAP", len(collected))
            return collected
        except Exception as exc:
            logger.warning("LinkedIn IMAP collection failed: %s", exc)
            return collected
        finally:
            if mail is not None:
                try:
                    mail.close()
                except Exception:
                    pass
                try:
                    mail.logout()
                except Exception:
                    pass
