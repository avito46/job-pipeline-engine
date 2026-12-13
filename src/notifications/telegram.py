"""Telegram Bot API notifier for run digests and checkpoint/error alerts."""

from __future__ import annotations

import logging
import os
from typing import Any

import requests

from src.collectors.base import build_http_session

logger = logging.getLogger(__name__)


class TelegramNotifier:
    """Send run summaries and urgent alerts via Telegram Bot API."""

    API_TEMPLATE = "https://api.telegram.org/bot{token}/sendMessage"

    def __init__(
        self,
        bot_token: str | None = None,
        chat_id: str | None = None,
        session: requests.Session | None = None,
        timeout: int = 15,
    ) -> None:
        self.bot_token = (
            bot_token if bot_token is not None else os.environ.get("TELEGRAM_BOT_TOKEN", "")
        )
        self.chat_id = (
            chat_id if chat_id is not None else os.environ.get("TELEGRAM_CHAT_ID", "")
        )
        self.session = session or build_http_session(timeout=timeout)
        self.timeout = timeout

    @property
    def is_configured(self) -> bool:
        return bool(self.bot_token and self.chat_id)

    def send_message(self, text: str, disable_web_page_preview: bool = True) -> bool:
        """Send a plain/markdown message to the configured Telegram chat."""
        if not self.is_configured:
            logger.info("Telegram not configured; skipping notification")
            return False

        url = self.API_TEMPLATE.format(token=self.bot_token)
        payload = {
            "chat_id": self.chat_id,
            "text": text[:4096],
            "disable_web_page_preview": disable_web_page_preview,
        }
        try:
            resp = self.session.post(url, json=payload, timeout=self.timeout)
            resp.raise_for_status()
            return True
        except Exception as exc:
            sanitized = str(exc).replace(self.bot_token, "***")
            logger.warning("Failed to send Telegram message: %s", sanitized)
            return False

    def send_alert(self, message: str) -> bool:
        """Send an urgent checkpoint/error alert."""
        return self.send_message(f"[ALERT] Job Engine: {message}")

    def send_run_digest(
        self,
        stats: dict[str, Any],
        top_jobs: list[dict[str, Any]],
        board_url: str = "",
    ) -> bool:
        """Post a concise run summary with top 3 matching roles and Filter Board URL."""
        lines = [
            "Autonomous Job Engine — Run Summary",
            f"Discovered: {stats.get('total_discovered', 0)} | "
            f"Applied: {stats.get('auto_applied', 0)} | "
            f"Ready: {stats.get('ready_count', 0)} | "
            f"Filtered Out: {stats.get('filtered_out', 0)}",
            f"Average Match Score: {stats.get('avg_match_score', 0)}%",
        ]
        if top_jobs:
            lines.append("")
            lines.append("Top Matches:")
            for idx, job in enumerate(top_jobs[:3], start=1):
                score = job.get("llm_score") or job.get("deterministic_score") or 0
                lines.append(
                    f"{idx}. [{score}%] {job.get('title')} @ {job.get('company')} — {job.get('apply_url')}"
                )
        if board_url:
            lines.append("")
            lines.append(f"Filter Board: {board_url}")

        return self.send_message("\n".join(lines))
