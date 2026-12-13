"""SQLite repository with WAL mode, SHA-256 deduplication, daily caps, and audit logs."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

VALID_STATUSES = frozenset(
    {
        "FILTERED_OUT",
        "QUEUED",
        "AUTO_APPLIED",
        "READY_FOR_1CLICK",
        "MANUAL_REVIEW",
        "FAILED",
    }
)


def compute_job_uid(source: str, external_id: str) -> str:
    """Compute deterministic SHA-256 primary key for a job posting."""
    raw = f"{source.strip().lower()}:{external_id.strip()}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class JobDatabase:
    """Thread-safe SQLite repository for jobs and pipeline audit events."""

    def __init__(self, db_path: str | Path = "data/jobs.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_uid TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    external_id TEXT NOT NULL,
                    company TEXT NOT NULL,
                    title TEXT NOT NULL,
                    location TEXT NOT NULL,
                    apply_url TEXT NOT NULL,
                    jd_text TEXT,
                    deterministic_score INTEGER,
                    llm_score INTEGER,
                    llm_reasoning TEXT,
                    tailored_pitch TEXT,
                    missing_skills TEXT DEFAULT '[]',
                    is_easy_apply INTEGER DEFAULT 0,
                    status TEXT NOT NULL,
                    filter_reason TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    applied_at TIMESTAMP
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_uid TEXT,
                    event TEXT NOT NULL,
                    detail TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_applied_at ON jobs(applied_at);")

    def job_exists(self, job_uid: str) -> bool:
        """Return True if a job with the given SHA-256 UID already exists."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM jobs WHERE job_uid = ? LIMIT 1;", (job_uid,)
            ).fetchone()
            return row is not None

    def get_job(self, job_uid: str) -> dict[str, Any] | None:
        """Fetch a single job row by job_uid."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE job_uid = ?;", (job_uid,)
            ).fetchone()
            return self._row_to_dict(row) if row else None

    def upsert_job(
        self,
        *,
        source: str,
        external_id: str,
        company: str,
        title: str,
        location: str,
        apply_url: str,
        jd_text: str = "",
        deterministic_score: int | None = None,
        llm_score: int | None = None,
        llm_reasoning: str | None = None,
        tailored_pitch: str | None = None,
        missing_skills: list[str] | None = None,
        is_easy_apply: bool = False,
        status: str = "QUEUED",
        filter_reason: str | None = None,
        applied_at: str | None = None,
    ) -> tuple[str, bool]:
        """Insert a job if new, or update mutable evaluation/status fields.

        Returns (job_uid, inserted_new).
        """
        if status not in VALID_STATUSES:
            raise ValueError(f"Unsupported job status: {status}")

        job_uid = compute_job_uid(source, external_id)
        missing_json = json.dumps(missing_skills or [])

        with self._connect() as conn:
            existing = conn.execute(
                "SELECT job_uid FROM jobs WHERE job_uid = ?;", (job_uid,)
            ).fetchone()

            if existing is None:
                conn.execute(
                    """
                    INSERT INTO jobs (
                        job_uid, source, external_id, company, title, location,
                        apply_url, jd_text, deterministic_score, llm_score,
                        llm_reasoning, tailored_pitch, missing_skills, is_easy_apply,
                        status, filter_reason, applied_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        job_uid,
                        source,
                        external_id,
                        company,
                        title,
                        location,
                        apply_url,
                        jd_text,
                        deterministic_score,
                        llm_score,
                        llm_reasoning,
                        tailored_pitch,
                        missing_json,
                        int(is_easy_apply),
                        status,
                        filter_reason,
                        applied_at,
                    ),
                )
                return job_uid, True

            conn.execute(
                """
                UPDATE jobs
                SET company = ?,
                    title = ?,
                    location = ?,
                    apply_url = ?,
                    jd_text = COALESCE(NULLIF(?, ''), jd_text),
                    deterministic_score = COALESCE(?, deterministic_score),
                    llm_score = COALESCE(?, llm_score),
                    llm_reasoning = COALESCE(?, llm_reasoning),
                    tailored_pitch = COALESCE(?, tailored_pitch),
                    missing_skills = CASE WHEN ? != '[]' THEN ? ELSE missing_skills END,
                    is_easy_apply = ?,
                    status = ?,
                    filter_reason = ?,
                    applied_at = COALESCE(?, applied_at)
                WHERE job_uid = ?;
                """,
                (
                    company,
                    title,
                    location,
                    apply_url,
                    jd_text,
                    deterministic_score,
                    llm_score,
                    llm_reasoning,
                    tailored_pitch,
                    missing_json,
                    missing_json,
                    int(is_easy_apply),
                    status,
                    filter_reason,
                    applied_at,
                    job_uid,
                ),
            )
            return job_uid, False

    def update_status(
        self,
        job_uid: str,
        status: str,
        *,
        filter_reason: str | None = None,
        mark_applied: bool = False,
    ) -> None:
        """Update job status and optionally set applied_at UTC timestamp."""
        if status not in VALID_STATUSES:
            raise ValueError(f"Unsupported job status: {status}")

        applied_ts = (
            datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            if mark_applied
            else None
        )
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE jobs
                SET status = ?,
                    filter_reason = COALESCE(?, filter_reason),
                    applied_at = COALESCE(?, applied_at)
                WHERE job_uid = ?;
                """,
                (status, filter_reason, applied_ts, job_uid),
            )

    def log_event(self, event: str, detail: str = "", job_uid: str | None = None) -> None:
        """Append an audit trail entry."""
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO audit_logs (job_uid, event, detail) VALUES (?, ?, ?);",
                (job_uid, event, detail),
            )

    def get_daily_applied_count(self, utc_offset_minutes: int = 330) -> int:
        """Count AUTO_APPLIED jobs for the current calendar date (default IST +05:30)."""
        modifier = f"{utc_offset_minutes:+d} minutes"
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM jobs
                WHERE status = 'AUTO_APPLIED'
                  AND applied_at IS NOT NULL
                  AND DATE(applied_at, ?) = DATE('now', ?);
                """,
                (modifier, modifier),
            ).fetchone()
            return int(row["cnt"]) if row else 0

    def get_jobs_by_status(self, statuses: list[str] | None = None) -> list[dict[str, Any]]:
        """Return jobs optionally filtered by status list, ordered by llm_score then created_at."""
        with self._connect() as conn:
            if statuses:
                placeholders = ",".join("?" for _ in statuses)
                rows = conn.execute(
                    f"""
                    SELECT * FROM jobs
                    WHERE status IN ({placeholders})
                    ORDER BY COALESCE(llm_score, deterministic_score, 0) DESC, created_at DESC;
                    """,
                    tuple(statuses),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM jobs
                    ORDER BY COALESCE(llm_score, deterministic_score, 0) DESC, created_at DESC;
                    """
                ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def get_all_jobs(self) -> list[dict[str, Any]]:
        """Return every job stored in SQLite."""
        return self.get_jobs_by_status(None)

    def get_summary_stats(self) -> dict[str, Any]:
        """Return aggregate KPI counts and average LLM score for the Filter Board."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_discovered,
                    SUM(CASE WHEN status = 'AUTO_APPLIED' THEN 1 ELSE 0 END) AS auto_applied,
                    SUM(CASE WHEN status IN ('READY_FOR_1CLICK', 'QUEUED') THEN 1 ELSE 0 END) AS ready_count,
                    SUM(CASE WHEN status = 'FILTERED_OUT' THEN 1 ELSE 0 END) AS filtered_out,
                    SUM(CASE WHEN status IN ('MANUAL_REVIEW', 'FAILED') THEN 1 ELSE 0 END) AS review_or_failed,
                    AVG(CASE WHEN llm_score IS NOT NULL THEN llm_score END) AS avg_llm_score
                FROM jobs;
                """
            ).fetchone()
        avg_score = round(float(row["avg_llm_score"]), 1) if row and row["avg_llm_score"] is not None else 0.0
        return {
            "total_discovered": int(row["total_discovered"] or 0),
            "auto_applied": int(row["auto_applied"] or 0),
            "ready_count": int(row["ready_count"] or 0),
            "filtered_out": int(row["filtered_out"] or 0),
            "review_or_failed": int(row["review_or_failed"] or 0),
            "avg_match_score": avg_score,
        }

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        raw_missing = data.get("missing_skills") or "[]"
        try:
            data["missing_skills"] = json.loads(raw_missing)
        except (TypeError, json.JSONDecodeError):
            data["missing_skills"] = []
        data["is_easy_apply"] = bool(data.get("is_easy_apply"))
        return data
