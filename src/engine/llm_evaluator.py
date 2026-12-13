"""Stage 2 Gemini 2.5 Flash JD evaluator and dynamic screening answer generator."""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any

import requests
from pydantic import BaseModel, Field, field_validator

from src.collectors.base import JobRecord, build_http_session
from src.config_loader import CandidateProfile

logger = logging.getLogger(__name__)


class JobEvaluation(BaseModel):
    """Structured Gemini evaluation output for a single job posting."""

    match_score: int = Field(ge=0, le=100)
    reasoning: str = Field(min_length=1)
    missing_skills: list[str] = Field(default_factory=list)
    tailored_pitch: str = Field(min_length=1)

    @field_validator("match_score", mode="before")
    @classmethod
    def clamp_score(cls, value: Any) -> int:
        num = int(value)
        return max(0, min(100, num))


class FieldAnswer(BaseModel):
    """Structured Gemini answer for an application form field."""

    answer: str


def _import_genai() -> tuple[Any, Any]:
    """Lazily import google.genai and types so unit tests without live SDK stay isolated."""
    from google import genai
    from google.genai import types

    return genai, types


class _RestModelsProxy:
    """Minimal REST models adapter matching google.genai's client.models.generate_content."""

    ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def __init__(self, api_key: str, session: requests.Session | None = None) -> None:
        self._api_key = api_key
        self._session = session or build_http_session(timeout=30)

    def generate_content(self, *, model: str, contents: str, config: Any) -> Any:
        schema_cls = (
            config.get("response_schema")
            if isinstance(config, dict)
            else getattr(config, "response_schema", None)
        )
        gen_cfg: dict[str, Any] = {
            "responseMimeType": "application/json",
            "temperature": 0.2,
        }
        if schema_cls is not None and hasattr(schema_cls, "model_json_schema"):
            gen_cfg["responseJsonSchema"] = schema_cls.model_json_schema()

        url = self.ENDPOINT.format(model=model)
        resp = self._session.post(
            url,
            headers={"x-goog-api-key": self._api_key, "Content-Type": "application/json"},
            json={
                "contents": [{"parts": [{"text": contents}]}],
                "generationConfig": gen_cfg,
            },
            timeout=30,
        )
        resp.raise_for_status()
        payload = resp.json()
        text = (
            payload.get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [{}])[0]
            .get("text", "")
        )
        return type("RestResponse", (), {"parsed": None, "text": text})()


class _RestGeminiClient:
    """Verified requests+certifi Gemini REST client fallback."""

    def __init__(self, api_key: str, session: requests.Session | None = None) -> None:
        self.models = _RestModelsProxy(api_key=api_key, session=session)


class GeminiEvaluator:
    """Rate-limited Gemini Flash evaluator with exponential backoff retries."""

    MODEL_NAME = "gemini-3.5-flash-lite"
    FALLBACK_MODELS = (
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-flash-latest",
        "gemini-2.5-flash",
    )

    def __init__(
        self,
        api_key: str | None = None,
        client: Any | None = None,
        model_name: str | None = None,
        rate_limit_sec: float = 4.5,
        max_retries: int = 3,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")
        self._client = client
        self.model_name = model_name or self.MODEL_NAME
        self.rate_limit_sec = rate_limit_sec
        self.max_retries = max_retries
        self._last_call_ts: float = 0.0

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured")
        try:
            genai, _ = _import_genai()
            self._client = genai.Client(api_key=self.api_key)
        except OSError as exc:
            # Windows hosts with a malformed Windows store cert cause aiohttp import inside
            # google-genai to raise OSError; fall back to verified REST via requests+certifi.
            logger.warning(
                "google-genai SDK import hit OS SSL store error (%s); using verified REST fallback",
                exc,
            )
            self._client = _RestGeminiClient(api_key=self.api_key)
        return self._client

    def _throttle(self) -> None:
        if self.rate_limit_sec <= 0 or self._last_call_ts <= 0:
            self._last_call_ts = time.monotonic()
            return
        elapsed = time.monotonic() - self._last_call_ts
        remaining = self.rate_limit_sec - elapsed
        if remaining > 0:
            time.sleep(remaining)
        self._last_call_ts = time.monotonic()

    def _call_structured(self, prompt: str, schema_cls: type[BaseModel]) -> Any:
        client = self._get_client()
        try:
            _, types = _import_genai()
            config: Any = types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=schema_cls,
                temperature=0.2,
            )
        except Exception:
            # Allows mocked clients in isolated environments without loading genai.types
            config = {
                "response_mime_type": "application/json",
                "response_schema": schema_cls,
                "temperature": 0.2,
            }

        models_to_try = [self.model_name] + [
            m for m in self.FALLBACK_MODELS if m != self.model_name
        ]
        model_idx = 0
        last_exc: Exception | None = None
        for attempt in range(self.max_retries):
            self._throttle()
            active_model = models_to_try[min(model_idx, len(models_to_try) - 1)]
            try:
                response = client.models.generate_content(
                    model=active_model,
                    contents=prompt,
                    config=config,
                )
                self.model_name = active_model
                parsed = getattr(response, "parsed", None)
                if isinstance(parsed, schema_cls):
                    return parsed
                raw_text = getattr(response, "text", "") or ""
                return schema_cls.model_validate_json(raw_text)
            except Exception as exc:
                last_exc = exc
                if "404" in str(exc) and model_idx + 1 < len(models_to_try):
                    model_idx += 1
                    logger.warning(
                        "Gemini model '%s' returned 404; switching to '%s'",
                        active_model,
                        models_to_try[model_idx],
                    )
                    continue
                backoff = min(30.0, (2 ** attempt) * 2.0)
                logger.warning(
                    "Gemini call attempt %d/%d failed (%s); retrying in %.1fs",
                    attempt + 1,
                    self.max_retries,
                    exc,
                    backoff,
                )
                if attempt < self.max_retries - 1:
                    time.sleep(backoff)

        raise RuntimeError(f"Gemini API call failed after {self.max_retries} attempts: {last_exc}")

    def evaluate_job(self, job: JobRecord, profile: CandidateProfile) -> JobEvaluation:
        """Score a job against the candidate profile and generate a 2-3 sentence pitch."""
        profile_summary = {
            "full_name": profile.full_name,
            "education": profile.education.model_dump(),
            "skills": profile.skills,
            "experience_years": profile.experience_years,
            "internships": [i.model_dump() for i in profile.internships],
            "projects_summary": profile.projects_summary,
            "eligibility": profile.eligibility.model_dump(),
        }
        prompt = (
            "You are a technical recruiter evaluating an internship candidate.\n"
            "Score how well the candidate matches the job description from 0 to 100.\n"
            "Provide concise reasoning, list concrete missing_skills from the JD not in the profile, "
            "and write a tailored_pitch (2-3 crisp sentences, first-person, referencing relevant projects/skills).\n\n"
            f"Candidate Profile:\n{json.dumps(profile_summary, indent=2)}\n\n"
            f"Job Posting:\n"
            f"Company: {job.company}\n"
            f"Title: {job.title}\n"
            f"Location: {job.location}\n"
            f"Description:\n{job.jd_text[:5000]}\n"
        )
        return self._call_structured(prompt, JobEvaluation)

    def answer_application_field(
        self,
        question: str,
        field_type: str,
        options: list[str] | None,
        profile: CandidateProfile,
    ) -> str:
        """Resolve an unknown application form field strictly grounded in profile.json."""
        options_block = json.dumps(options) if options else "None (free input)"
        prompt = (
            "You are filling an internship application form strictly on behalf of the candidate.\n"
            "Rules:\n"
            "1. Ground every fact strictly in the candidate profile JSON below. Never fabricate credentials.\n"
            "2. If field_type is 'select' or 'radio' and options are provided, your answer MUST match one of the options verbatim.\n"
            "3. If field_type is 'number', return digits only (e.g., '1' or '15000').\n"
            "4. If field_type is 'text', return a concise, direct value.\n\n"
            f"Question / Label: {question}\n"
            f"Field Type: {field_type}\n"
            f"Available Options: {options_block}\n\n"
            f"Candidate Profile:\n{profile.model_dump_json(indent=2)}\n"
        )
        result: FieldAnswer = self._call_structured(prompt, FieldAnswer)
        answer = result.answer.strip()
        if options and answer not in options:
            lowered = answer.lower()
            for opt in options:
                if opt.strip().lower() == lowered or lowered in opt.strip().lower():
                    return opt
            return options[0]
        return answer


def evaluate_job(
    job: JobRecord,
    profile: CandidateProfile,
    evaluator: GeminiEvaluator | None = None,
) -> JobEvaluation:
    """Module-level helper for Stage 2 job evaluation."""
    engine = evaluator or GeminiEvaluator()
    return engine.evaluate_job(job, profile)


def answer_application_field(
    question: str,
    field_type: str,
    options: list[str] | None,
    profile: CandidateProfile,
    evaluator: GeminiEvaluator | None = None,
) -> str:
    """Module-level helper for dynamic screening field answering."""
    engine = evaluator or GeminiEvaluator()
    return engine.answer_application_field(question, field_type, options, profile)
