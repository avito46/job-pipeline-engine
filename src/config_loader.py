"""Strict Pydantic v2 configuration loaders for preferences.yaml and profile.json."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ExecutionConfig(BaseModel):
    """Execution mode, rate-limit, and pacing controls."""

    model_config = ConfigDict(extra="forbid")

    enable_browser_apply: bool = False
    dry_run: bool = False
    require_final_confirmation: bool = False
    only_accepting_responses: bool = True
    alert_lookback_days: int = Field(default=3, ge=1, le=30)
    chrome_profile_dir: str = "%LOCALAPPDATA%/Google/Chrome/AutoApplyProfile"
    max_applications_per_run: int = Field(default=10, ge=1, le=50)
    max_applications_per_day: int = Field(default=12, ge=1, le=50)
    min_action_delay_sec: float = Field(default=3.5, ge=0.0)
    max_action_delay_sec: float = Field(default=8.5, ge=0.0)
    between_apps_delay_sec: tuple[float, float] = (45.0, 110.0)

    @model_validator(mode="after")
    def validate_delay_ranges(self) -> "ExecutionConfig":
        if self.max_action_delay_sec < self.min_action_delay_sec:
            raise ValueError("max_action_delay_sec must be >= min_action_delay_sec")
        low, high = self.between_apps_delay_sec
        if low < 0 or high < low:
            raise ValueError("between_apps_delay_sec must be a valid [min, max] pair")
        return self

    def resolved_chrome_profile_dir(self) -> Path:
        """Expand environment variables like %LOCALAPPDATA% or $HOME into a Path."""
        raw = self.chrome_profile_dir
        if "%LOCALAPPDATA%" in raw:
            local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
            raw = raw.replace("%LOCALAPPDATA%", local_app_data)
        return Path(os.path.expandvars(os.path.expanduser(raw))).resolve()


class TargetRolesConfig(BaseModel):
    """Include/exclude role title and JD keyword filters."""

    model_config = ConfigDict(extra="forbid")

    include_keywords: list[str] = Field(min_length=1)
    exclude_keywords: list[str] = Field(default_factory=list)


class LocationsConfig(BaseModel):
    """Location matching rules."""

    model_config = ConfigDict(extra="forbid")

    preferred: list[str] = Field(min_length=1)
    strict_match: bool = True


class CompensationConfig(BaseModel):
    """Minimum stipend floor and unlisted stipend policy."""

    model_config = ConfigDict(extra="forbid")

    min_monthly_stipend_inr: int = Field(default=0, ge=0)
    allow_unlisted: bool = True


class CompaniesConfig(BaseModel):
    """Company lists and ATS board identifiers."""

    model_config = ConfigDict(extra="forbid")

    blacklist: list[str] = Field(default_factory=list)
    priority: list[str] = Field(default_factory=list)
    greenhouse_boards: list[str] = Field(default_factory=list)
    lever_boards: list[str] = Field(default_factory=list)
    ashby_boards: list[str] = Field(default_factory=list)


class ScoringConfig(BaseModel):
    """Deterministic and Gemini scoring thresholds."""

    model_config = ConfigDict(extra="forbid")

    min_deterministic_score: int = Field(default=55, ge=0, le=100)
    min_llm_score: int = Field(default=72, ge=0, le=100)
    high_priority_skills: list[str] = Field(default_factory=list)


class PreferencesConfig(BaseModel):
    """Root schema for config/preferences.yaml."""

    model_config = ConfigDict(extra="forbid")

    execution: ExecutionConfig
    target_roles: TargetRolesConfig
    locations: LocationsConfig
    compensation: CompensationConfig
    companies: CompaniesConfig
    scoring: ScoringConfig


class EducationInfo(BaseModel):
    """Candidate education record."""

    model_config = ConfigDict(extra="forbid")

    degree: str = Field(min_length=1)
    institution: str = Field(min_length=1)
    start_year: int = Field(ge=1990, le=2040)
    graduation_year: int = Field(ge=1990, le=2045)
    cgpa: str = Field(min_length=1)


class InternshipExperience(BaseModel):
    """Past or upcoming internship record."""

    model_config = ConfigDict(extra="forbid")

    role: str = Field(min_length=1)
    company: str = Field(min_length=1)
    duration: str = Field(min_length=1)
    highlights: str = Field(min_length=1)


class EligibilityInfo(BaseModel):
    """Work authorization, notice, relocation, and stipend expectations."""

    model_config = ConfigDict(extra="forbid")

    authorized_to_work_india: Literal["Yes", "No"]
    requires_visa_sponsorship: Literal["Yes", "No"]
    notice_period_days: int = Field(ge=0)
    available_immediately: Literal["Yes", "No"]
    willing_to_relocate: Literal["Yes", "No"]
    preferred_work_mode: str = Field(min_length=1)
    expected_monthly_stipend_inr: int = Field(ge=0)


class CandidateProfile(BaseModel):
    """Root schema for config/profile.json."""

    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(min_length=1)
    email: str = Field(min_length=3)
    phone: str = Field(min_length=5)
    city: str = Field(min_length=1)
    linkedin_url: str = ""
    github_url: str = ""
    portfolio_url: str = ""
    education: EducationInfo
    skills: list[str] = Field(min_length=1)
    experience_years: dict[str, int] = Field(default_factory=dict)
    internships: list[InternshipExperience] = Field(default_factory=list)
    projects_summary: list[str] = Field(default_factory=list)
    eligibility: EligibilityInfo
    resume_path: str = Field(min_length=1)

    @field_validator("email")
    @classmethod
    def validate_email_format(cls, value: str) -> str:
        if "@" not in value or "." not in value.split("@")[-1]:
            raise ValueError("Invalid email address")
        return value.strip()

    @property
    def first_name(self) -> str:
        return self.full_name.strip().split()[0]

    @property
    def last_name(self) -> str:
        parts = self.full_name.strip().split()
        return " ".join(parts[1:]) if len(parts) > 1 else parts[0]


def load_preferences(path: str | Path = "config/preferences.yaml") -> PreferencesConfig:
    """Load and strictly validate config/preferences.yaml."""
    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(f"Preferences config not found: {config_path}")
    with config_path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    if not isinstance(raw, dict):
        raise ValueError(f"Preferences YAML must be a mapping: {config_path}")
    return PreferencesConfig.model_validate(raw)


def load_profile(path: str | Path = "config/profile.json") -> CandidateProfile:
    """Load and strictly validate config/profile.json."""
    profile_path = Path(path)
    if not profile_path.exists():
        raise FileNotFoundError(f"Candidate profile not found: {profile_path}")
    with profile_path.open("r", encoding="utf-8") as fh:
        raw = json.load(fh)
    if not isinstance(raw, dict):
        raise ValueError(f"Profile JSON must be an object: {profile_path}")
    return CandidateProfile.model_validate(raw)
