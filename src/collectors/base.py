"""Abstract base collector, normalized JobRecord schema, and shared HTTP session."""

from __future__ import annotations

from abc import ABC, abstractmethod
from bs4 import BeautifulSoup
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from pydantic import BaseModel, Field


class JobRecord(BaseModel):
    """Normalized job representation emitted by every collector."""

    source: str = Field(min_length=1)
    external_id: str = Field(min_length=1)
    company: str = Field(min_length=1)
    title: str = Field(min_length=1)
    location: str = Field(default="Unspecified")
    apply_url: str = Field(min_length=1)
    jd_text: str = ""
    is_easy_apply: bool = False


def build_http_session(
    *,
    retries: int = 3,
    backoff_factor: float = 0.8,
    timeout: int = 15,
) -> requests.Session:
    """Create a requests.Session with retry adapter and default User-Agent."""
    session = requests.Session()
    retry_cfg = Retry(
        total=retries,
        read=retries,
        connect=retries,
        backoff_factor=backoff_factor,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET", "POST"}),
    )
    adapter = HTTPAdapter(max_retries=retry_cfg)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/html;q=0.9",
        }
    )
    session.request_timeout = timeout  # type: ignore[attr-defined]
    return session


def html_to_text(raw_html: str) -> str:
    """Convert HTML job description markup into clean single-spaced plain text."""
    if not raw_html:
        return ""
    soup = BeautifulSoup(raw_html, "html.parser")
    return " ".join(soup.get_text(" ").split())


class BaseCollector(ABC):
    """Abstract base class for multi-source job collectors."""

    source_name: str = "unknown"

    def __init__(self, timeout: int = 15, session: requests.Session | None = None) -> None:
        self.timeout = timeout
        self.session = session or build_http_session(timeout=timeout)

    @abstractmethod
    def collect(self) -> list[JobRecord]:
        """Fetch and normalize jobs from this collector's source."""
