"""Stage 1 deterministic rule filter and 0-100 keyword scorer."""

from __future__ import annotations

from dataclasses import dataclass
import re

from src.collectors.base import JobRecord
from src.config_loader import CandidateProfile, PreferencesConfig

_STIPEND_PATTERN = re.compile(
    r"(?:₹|rs\.?|inr)\s*([\d,]+(?:\.\d+)?)\s*(k)?\s*"
    r"(?:(?:-|to|–)\s*(?:₹|rs\.?|inr)?\s*([\d,]+(?:\.\d+)?)\s*(k)?)?"
    r"\s*(?:/|\s*per\s+)?\s*(?:mo|month|pm|p\.m\.)\b"
    r"|([\d,]+(?:\.\d+)?)\s*(k)\s*(?:/|\s*per\s+)?\s*(?:mo|month|pm)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class FilterResult:
    """Result of Stage 1 deterministic filtering and scoring."""

    passed: bool
    deterministic_score: int
    filter_reason: str | None = None


def _keyword_in_text(keyword: str, text: str) -> bool:
    """Case-insensitive keyword match respecting alphanumeric word boundaries."""
    kw = keyword.strip()
    if not kw:
        return False
    escaped = re.escape(kw)
    prefix = r"\b" if kw[0].isalnum() else ""
    suffix = r"\b" if kw[-1].isalnum() else ""
    return re.search(f"{prefix}{escaped}{suffix}", text, re.IGNORECASE) is not None


def _to_inr(num_str: str, is_k: str | None) -> int:
    value = float(num_str.replace(",", ""))
    if is_k:
        value *= 1000.0
    return int(round(value))


def parse_monthly_stipend_inr(text: str) -> int | None:
    """Extract an explicit monthly INR stipend from job text, returning upper bound if a range."""
    if not text:
        return None
    amounts: list[int] = []
    for match in _STIPEND_PATTERN.finditer(text):
        if match.group(1):
            low = _to_inr(match.group(1), match.group(2))
            if match.group(3):
                high = _to_inr(match.group(3), match.group(4))
                amounts.append(max(low, high))
            else:
                amounts.append(low)
        elif match.group(5):
            amounts.append(_to_inr(match.group(5), match.group(6)))
    return max(amounts) if amounts else None


def evaluate_deterministic_filter(
    job: JobRecord,
    preferences: PreferencesConfig,
    profile: CandidateProfile,
) -> FilterResult:
    """Apply Stage 1 hard filters and compute a 0-100 deterministic score."""
    company_lower = job.company.strip().lower()
    title_text = job.title.strip()
    combined_text = f"{title_text}\n{job.jd_text}".strip()

    # 1. Company blacklist
    for blocked in preferences.companies.blacklist:
        b = blocked.strip().lower()
        if b and b in company_lower:
            return FilterResult(
                passed=False,
                deterministic_score=0,
                filter_reason=f"Blacklisted company: {blocked}",
            )

    # 2. Exclude keywords in title or JD
    for excluded in preferences.target_roles.exclude_keywords:
        if _keyword_in_text(excluded, combined_text):
            return FilterResult(
                passed=False,
                deterministic_score=0,
                filter_reason=f"Excluded keyword matched: {excluded}",
            )

    # 3. Location strict match
    loc_lower = job.location.strip().lower()
    location_matched = any(
        pref.strip().lower() in loc_lower
        for pref in preferences.locations.preferred
        if pref.strip()
    )
    if preferences.locations.strict_match and not location_matched:
        return FilterResult(
            passed=False,
            deterministic_score=0,
            filter_reason=f"Location '{job.location}' outside preferred locations",
        )

    # 4. Compensation floor check
    stipend_inr = parse_monthly_stipend_inr(combined_text)
    floor_inr = preferences.compensation.min_monthly_stipend_inr
    if stipend_inr is not None and stipend_inr < floor_inr:
        return FilterResult(
            passed=False,
            deterministic_score=0,
            filter_reason=f"Stipend INR {stipend_inr}/mo below floor {floor_inr}",
        )
    if stipend_inr is None and not preferences.compensation.allow_unlisted:
        return FilterResult(
            passed=False,
            deterministic_score=0,
            filter_reason="Unlisted stipend disallowed by preferences",
        )

    # Score 1: Role keyword match weight (up to 40 pts)
    role_score = 0
    include_matches = sum(
        1
        for kw in preferences.target_roles.include_keywords
        if _keyword_in_text(kw, title_text)
    )
    if include_matches >= 1:
        role_score = 40
    else:
        jd_role_matches = sum(
            1
            for kw in preferences.target_roles.include_keywords
            if _keyword_in_text(kw, combined_text)
        )
        if jd_role_matches >= 1:
            role_score = 32
        else:
            # Partial intern/developer signal
            role_terms = ("intern", "backend", "python", "software", "devops", "cloud", "sde", "full stack")
            term_hits = sum(1 for t in role_terms if _keyword_in_text(t, title_text))
            role_score = min(30, term_hits * 10)

    # Score 2: Candidate skill overlap from profile.json experience_years & high_priority_skills (up to 40 pts)
    exp_keys = [k for k in profile.experience_years.keys() if k.lower() != "default"]
    candidate_skills = list(dict.fromkeys([*exp_keys, *preferences.scoring.high_priority_skills]))
    matched_skills = [
        skill for skill in candidate_skills if _keyword_in_text(skill, combined_text)
    ]
    if candidate_skills:
        # 6+ matched skills achieves full 40 pts
        skill_score = min(40, int(round((len(matched_skills) / 6.0) * 40)))
    else:
        skill_score = 0

    # Email alert cards (e.g. LinkedIn Job Alerts) carry title/company/location without full JD text;
    # avoid rejecting exact target-role matches purely for missing full JD skill keywords.
    if job.source == "linkedin" and len(job.jd_text.strip()) < 250 and role_score >= 30:
        skill_score = max(skill_score, 15)

    # Score 3: Priority company or preferred city/remote bonus (up to 20 pts)
    bonus_score = 0
    if any(p.strip().lower() in company_lower for p in preferences.companies.priority if p.strip()):
        bonus_score += 10
    if location_matched:
        bonus_score += 10

    total_score = min(100, role_score + skill_score + bonus_score)
    if total_score < preferences.scoring.min_deterministic_score:
        return FilterResult(
            passed=False,
            deterministic_score=total_score,
            filter_reason=f"Low deterministic score ({total_score})",
        )

    return FilterResult(
        passed=True,
        deterministic_score=total_score,
        filter_reason=None,
    )
