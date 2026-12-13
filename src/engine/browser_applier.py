"""Mode B (Opt-In): Local Real-Chrome Easy Apply Engine using ARIA Accessibility Tree."""

from __future__ import annotations

import logging
from pathlib import Path
import random
import re
import time
from typing import Any

from src.collectors.base import JobRecord
from src.config_loader import CandidateProfile, PreferencesConfig
from src.database import JobDatabase
from src.engine.llm_evaluator import GeminiEvaluator
from src.notifications.telegram import TelegramNotifier

logger = logging.getLogger(__name__)

_CHECKPOINT_MARKERS = (
    "/checkpoint/",
    "/uas/login",
    "/login",
    "/authwall",
)
_CAPTCHA_SELECTORS = (
    'iframe[src*="captcha"]',
    'iframe[src*="recaptcha"]',
    'iframe[title*="challenge" i]',
    "#captcha-internal",
)
_CLOSED_LISTING_PHRASES = (
    "no longer accepting applications",
    "no longer accepting responses",
    "this job is no longer available",
    "job is no longer available",
    "posting has expired",
    "this job is closed",
    "jobs/unavailable",
)
_ALREADY_APPLIED_PHRASES = (
    "application submitted",
    "applied on ",
)


def is_closed_listing_text(page_text: str, page_url: str = "") -> bool:
    """Return True if page text or URL indicates a closed/expired listing."""
    combined = f"{page_url}\n{page_text}".lower()
    return any(phrase in combined for phrase in _CLOSED_LISTING_PHRASES)


def match_standard_field(label: str, profile: CandidateProfile) -> str | None:
    """Deterministically map common Easy Apply labels to CandidateProfile values."""
    q = " ".join(label.lower().split())
    if not q:
        return None

    if "first name" in q:
        return profile.first_name
    if "last name" in q:
        return profile.last_name
    if "full name" in q or q == "name":
        return profile.full_name
    if "email" in q:
        return profile.email
    if "phone" in q or "mobile" in q or "contact number" in q:
        return profile.phone
    if "city" in q or "location" in q or "current address" in q:
        return profile.city
    if "linkedin" in q:
        return profile.linkedin_url
    if "github" in q:
        return profile.github_url
    if "portfolio" in q or "website" in q:
        return profile.portfolio_url or profile.github_url
    if "cgpa" in q or "gpa" in q:
        return profile.education.cgpa
    if "graduation" in q and "year" in q:
        return str(profile.education.graduation_year)
    if "start year" in q:
        return str(profile.education.start_year)
    if "degree" in q:
        return profile.education.degree
    if "college" in q or "university" in q or "institution" in q or "school" in q:
        return profile.education.institution
    if "notice period" in q:
        return str(profile.eligibility.notice_period_days)
    if "immediately" in q or "immediate" in q:
        return profile.eligibility.available_immediately
    if "authorized" in q or "legally" in q or "work in india" in q:
        return profile.eligibility.authorized_to_work_india
    if "sponsor" in q or "visa" in q:
        return profile.eligibility.requires_visa_sponsorship
    if "relocate" in q:
        return profile.eligibility.willing_to_relocate
    if "stipend" in q or "salary" in q or "compensation" in q or "ctc" in q:
        return str(profile.eligibility.expected_monthly_stipend_inr)

    # Experience years matching (e.g., "How many years of Python experience?")
    if "year" in q and ("experience" in q or "worked" in q or "using" in q):
        for skill, yrs in profile.experience_years.items():
            if skill.lower() != "default" and skill.lower() in q:
                return str(yrs)
        return str(profile.experience_years.get("default", 1))

    return None


def _cubic_bezier_points(
    start: tuple[float, float],
    end: tuple[float, float],
    steps: int = 12,
) -> list[tuple[float, float]]:
    """Generate smooth cubic-bezier cursor coordinates for human-like mouse movement."""
    x0, y0 = start
    x3, y3 = end
    dx = x3 - x0
    dy = y3 - y0
    x1 = x0 + dx * random.uniform(0.2, 0.45) + random.uniform(-25, 25)
    y1 = y0 + dy * random.uniform(0.1, 0.4) + random.uniform(-25, 25)
    x2 = x0 + dx * random.uniform(0.55, 0.85) + random.uniform(-20, 20)
    y2 = y0 + dy * random.uniform(0.6, 0.9) + random.uniform(-20, 20)

    pts: list[tuple[float, float]] = []
    for i in range(1, steps + 1):
        t = i / steps
        mt = 1.0 - t
        bx = (mt**3) * x0 + 3 * (mt**2) * t * x1 + 3 * mt * (t**2) * x2 + (t**3) * x3
        by = (mt**3) * y0 + 3 * (mt**2) * t * y1 + 3 * mt * (t**2) * y2 + (t**3) * y3
        pts.append((bx, by))
    return pts


class LocalChromeBrowserApplier:
    """Attaches Playwright to a persistent local Chrome profile and applies via ARIA locators."""

    def __init__(
        self,
        db: JobDatabase,
        preferences: PreferencesConfig,
        profile: CandidateProfile,
        evaluator: GeminiEvaluator | None = None,
        notifier: TelegramNotifier | None = None,
    ) -> None:
        self.db = db
        self.preferences = preferences
        self.profile = profile
        self.evaluator = evaluator or GeminiEvaluator()
        self.notifier = notifier or TelegramNotifier()
        self._cursor: tuple[float, float] = (320.0, 240.0)

    def _pause_action(self) -> None:
        delay = random.uniform(
            self.preferences.execution.min_action_delay_sec,
            self.preferences.execution.max_action_delay_sec,
        )
        time.sleep(delay)

    def _pause_between_apps(self) -> None:
        low, high = self.preferences.execution.between_apps_delay_sec
        time.sleep(random.uniform(low, high))

    def _human_click(self, page: Any, locator: Any) -> None:
        box = locator.bounding_box()
        if box:
            target_x = box["x"] + box["width"] * random.uniform(0.3, 0.7)
            target_y = box["y"] + box["height"] * random.uniform(0.3, 0.7)
            for px, py in _cubic_bezier_points(self._cursor, (target_x, target_y)):
                page.mouse.move(px, py)
                time.sleep(random.uniform(0.008, 0.02))
            self._cursor = (target_x, target_y)
        locator.click()

    def _human_type(self, page: Any, locator: Any, value: str) -> None:
        self._human_click(page, locator)
        locator.fill("")
        locator.press_sequentially(value, delay=random.randint(35, 95))

    def _is_checkpoint_or_captcha(self, page: Any) -> bool:
        current_url = (page.url or "").lower()
        if any(marker in current_url for marker in _CHECKPOINT_MARKERS):
            return True
        for selector in _CAPTCHA_SELECTORS:
            try:
                if page.locator(selector).count() > 0:
                    return True
            except Exception:
                continue
        try:
            body_text = (page.inner_text("body") or "").lower()
            if "security check" in body_text or "verify you are human" in body_text:
                return True
        except Exception:
            pass
        return False

    def _is_listing_closed(self, page: Any) -> bool:
        try:
            body_text = page.inner_text("body") or ""
        except Exception:
            body_text = ""
        return is_closed_listing_text(body_text, page.url or "")

    def _is_already_applied(self, page: Any) -> bool:
        try:
            if page.locator(".artdeco-inline-feedback--success, .jobs-s-apply__application-link").count() > 0:
                return True
            body_text = (page.inner_text("body") or "").lower()
            return any(phrase in body_text for phrase in _ALREADY_APPLIED_PHRASES)
        except Exception:
            return False

    def apply_queued_jobs(self, queued_jobs: list[tuple[str, JobRecord]]) -> dict[str, int]:
        """Process queued LinkedIn Easy Apply jobs up to daily & per-run caps.

        Returns counts: {"applied": ..., "ready_1click": ..., "failed": ...}.
        """
        stats = {"applied": 0, "ready_1click": 0, "failed": 0}
        if not self.preferences.execution.enable_browser_apply:
            logger.info("Browser apply disabled by config; skipping Mode B")
            return stats

        if not queued_jobs:
            return stats

        from playwright.sync_api import sync_playwright

        profile_dir = self.preferences.execution.resolved_chrome_profile_dir()
        profile_dir.mkdir(parents=True, exist_ok=True)
        logger.info("Launching persistent local Chrome context at %s", profile_dir)

        with sync_playwright() as p:
            launch_kwargs: dict[str, Any] = {
                "user_data_dir": str(profile_dir),
                "headless": False,
                "args": ["--disable-blink-features=AutomationControlled"],
                "viewport": {"width": 1366, "height": 768},
            }
            try:
                context = p.chromium.launch_persistent_context(channel="chrome", **launch_kwargs)
            except Exception:
                logger.warning("System Chrome channel unavailable; falling back to Playwright Chromium")
                context = p.chromium.launch_persistent_context(**launch_kwargs)

            page = context.pages[0] if context.pages else context.new_page()
            try:
                for idx, (job_uid, job) in enumerate(queued_jobs):
                    daily_used = self.db.get_daily_applied_count()
                    if (
                        daily_used >= self.preferences.execution.max_applications_per_day
                        or stats["applied"] >= self.preferences.execution.max_applications_per_run
                    ):
                        self.db.update_status(job_uid, "READY_FOR_1CLICK")
                        stats["ready_1click"] += 1
                        continue

                    if page.is_closed():
                        page = context.pages[0] if context.pages else context.new_page()

                    logger.info(
                        "Browser Easy Apply [%d/%d]: %s @ %s (%s)",
                        idx + 1,
                        len(queued_jobs),
                        job.title,
                        job.company,
                        job.apply_url,
                    )
                    result = self._apply_single_job(page, job_uid, job)
                    if result == "CHECKPOINT_ABORT":
                        # Leave current and all remaining jobs ready for 1-click apply
                        self.db.update_status(job_uid, "READY_FOR_1CLICK")
                        stats["ready_1click"] += 1
                        for rem_uid, _ in queued_jobs[idx + 1 :]:
                            self.db.update_status(rem_uid, "READY_FOR_1CLICK")
                            stats["ready_1click"] += 1
                        break
                    elif result == "AUTO_APPLIED":
                        stats["applied"] += 1
                        if idx < len(queued_jobs) - 1:
                            self._pause_between_apps()
                    elif result == "READY_FOR_1CLICK":
                        stats["ready_1click"] += 1
                    elif result == "FILTERED_OUT":
                        stats.setdefault("filtered_out", 0)
                        stats["filtered_out"] += 1
                    else:
                        stats["failed"] += 1
            finally:
                context.close()

        return stats

    def _apply_single_job(self, page: Any, job_uid: str, job: JobRecord) -> str:
        """Navigate to a LinkedIn job URL and complete the Easy Apply ARIA modal."""
        try:
            page.goto(job.apply_url, wait_until="domcontentloaded", timeout=30000)
            self._pause_action()

            if self._is_checkpoint_or_captcha(page):
                self.notifier.send_alert("LinkedIn checkpoint detected — manual check required")
                self.db.log_event(
                    "CHECKPOINT_ABORT",
                    "LinkedIn checkpoint/login/CAPTCHA detected; aborted browser loop",
                    job_uid=job_uid,
                )
                return "CHECKPOINT_ABORT"

            if self.preferences.execution.only_accepting_responses and self._is_listing_closed(page):
                reason = "Listing closed / no longer accepting responses"
                self.db.update_status(job_uid, "FILTERED_OUT", filter_reason=reason)
                self.db.log_event("LISTING_CLOSED", reason, job_uid=job_uid)
                return "FILTERED_OUT"

            if self._is_already_applied(page):
                reason = "Already applied on LinkedIn"
                self.db.update_status(job_uid, "FILTERED_OUT", filter_reason=reason)
                self.db.log_event("ALREADY_APPLIED", reason, job_uid=job_uid)
                return "FILTERED_OUT"

            easy_apply_btn = page.get_by_role("button", name=re.compile(r"Easy Apply", re.I)).first
            try:
                easy_apply_btn.wait_for(state="visible", timeout=5000)
            except Exception:
                pass
            if easy_apply_btn.count() == 0:
                if self.preferences.execution.only_accepting_responses and self._is_listing_closed(page):
                    reason = "Listing closed / no longer accepting responses"
                    self.db.update_status(job_uid, "FILTERED_OUT", filter_reason=reason)
                    self.db.log_event("LISTING_CLOSED", reason, job_uid=job_uid)
                    return "FILTERED_OUT"
                is_logged_in = (
                    page.locator(
                        'a[href*="/feed"], img.global-nav__me-photo, button[aria-label*="Me" i]'
                    ).count()
                    > 0
                )
                if not is_logged_in and page.locator('a[href*="/login"], form[action*="login"]').count() > 0:
                    self.notifier.send_alert("LinkedIn session not signed in — run scripts/export_session.py")
                    self.db.log_event("LOGIN_REQUIRED", "Unauthenticated LinkedIn job page; aborted browser loop", job_uid=job_uid)
                    return "CHECKPOINT_ABORT"
                self.db.update_status(job_uid, "READY_FOR_1CLICK")
                self.db.log_event("NO_EASY_APPLY", "No Easy Apply button found; routed to 1-click", job_uid=job_uid)
                return "READY_FOR_1CLICK"

            if self.preferences.execution.only_accepting_responses:
                try:
                    if easy_apply_btn.is_disabled():
                        reason = "Easy Apply disabled / listing closed"
                        self.db.update_status(job_uid, "FILTERED_OUT", filter_reason=reason)
                        self.db.log_event("LISTING_CLOSED", reason, job_uid=job_uid)
                        return "FILTERED_OUT"
                except Exception:
                    pass

            self._human_click(page, easy_apply_btn)
            self._pause_action()

            for _step in range(10):
                if self._is_checkpoint_or_captcha(page):
                    self.notifier.send_alert("LinkedIn checkpoint detected — manual check required")
                    return "CHECKPOINT_ABORT"

                modal = page.get_by_role("dialog").first
                self._fill_modal_fields(page, modal)
                self._pause_action()

                submit_btn = modal.get_by_role("button", name=re.compile(r"Submit application", re.I))
                if submit_btn.count() > 0:
                    # Uncheck "Follow company" if present
                    follow_cb = modal.get_by_role("checkbox", name=re.compile(r"follow", re.I))
                    if follow_cb.count() > 0:
                        try:
                            if follow_cb.first.is_checked():
                                self._human_click(page, follow_cb.first)
                        except Exception:
                            pass

                    if self.preferences.execution.dry_run:
                        shot_dir = Path("dry_run_screenshots")
                        shot_dir.mkdir(exist_ok=True)
                        page.screenshot(path=str(shot_dir / f"{job_uid[:12]}.png"))
                        self.db.update_status(job_uid, "READY_FOR_1CLICK")
                        self.db.log_event("DRY_RUN_BROWSER_SKIP", "Screenshot captured; skipped final submit", job_uid=job_uid)
                        return "READY_FOR_1CLICK"

                    if self.preferences.execution.require_final_confirmation:
                        self.notifier.send_alert(
                            f"Awaiting final confirmation for {job.title} at {job.company}: {job.apply_url}"
                        )
                        confirm = input(f"Submit Easy Apply for {job.title} @ {job.company}? [y/N]: ").strip().lower()
                        if confirm not in {"y", "yes"}:
                            self.db.update_status(job_uid, "MANUAL_REVIEW")
                            return "READY_FOR_1CLICK"

                    self._human_click(page, submit_btn.first)
                    self._pause_action()
                    self.db.update_status(job_uid, "AUTO_APPLIED", mark_applied=True)
                    self.db.log_event("AUTO_APPLIED_BROWSER", f"Submitted Easy Apply via local Chrome", job_uid=job_uid)
                    return "AUTO_APPLIED"

                next_btn = modal.get_by_role("button", name=re.compile(r"^(Next|Continue to next step|Review)$", re.I))
                if next_btn.count() > 0:
                    self._human_click(page, next_btn.first)
                    self._pause_action()
                else:
                    break

            self.db.update_status(job_uid, "MANUAL_REVIEW")
            self.db.log_event("MODAL_INCOMPLETE", "Could not reach Submit button in Easy Apply modal", job_uid=job_uid)
            return "READY_FOR_1CLICK"
        except Exception as exc:
            logger.warning("Browser apply failed for %s: %s", job.apply_url, exc)
            self.db.update_status(job_uid, "FAILED", filter_reason=str(exc)[:240])
            self.db.log_event("BROWSER_APPLY_ERROR", str(exc), job_uid=job_uid)
            return "FAILED"

    def _fill_modal_fields(self, page: Any, modal: Any) -> None:
        """Inspect ARIA controls inside the Easy Apply dialog and populate missing answers."""
        # File upload (resume)
        resume_path = Path(self.profile.resume_path)
        file_inputs = modal.locator('input[type="file"]')
        if resume_path.exists() and file_inputs.count() > 0:
            try:
                file_inputs.first.set_input_files(str(resume_path.resolve()))
            except Exception as exc:
                logger.debug("Resume upload skipped: %s", exc)

        # Textboxes via ARIA role
        textboxes = modal.get_by_role("textbox")
        for i in range(textboxes.count()):
            tb = textboxes.nth(i)
            try:
                if not tb.is_visible() or (tb.input_value() or "").strip():
                    continue
                label = self._resolve_accessible_label(modal, tb)
                answer = match_standard_field(label, self.profile)
                if answer is None:
                    answer = self.evaluator.answer_application_field(label, "text", None, self.profile)
                if answer:
                    self._human_type(page, tb, answer)
            except Exception as exc:
                logger.debug("Textbox fill skipped: %s", exc)

        # Comboboxes / select dropdowns via ARIA role
        combos = modal.get_by_role("combobox")
        for i in range(combos.count()):
            cb = combos.nth(i)
            try:
                if not cb.is_visible():
                    continue
                label = self._resolve_accessible_label(modal, cb)
                options = [
                    opt.inner_text().strip()
                    for opt in cb.locator("option").all()
                    if opt.inner_text().strip() and "select an option" not in opt.inner_text().lower()
                ]
                if not options:
                    continue
                answer = match_standard_field(label, self.profile)
                if answer is None or answer not in options:
                    answer = self.evaluator.answer_application_field(label, "select", options, self.profile)
                if answer in options:
                    cb.select_option(label=answer)
            except Exception as exc:
                logger.debug("Combobox selection skipped: %s", exc)

        # Radio groups
        radios = modal.get_by_role("radio")
        if radios.count() > 0:
            self._handle_radio_groups(page, modal, radios)

    def _handle_radio_groups(self, page: Any, modal: Any, radios: Any) -> None:
        grouped: dict[str, list[Any]] = {}
        for i in range(radios.count()):
            r = radios.nth(i)
            try:
                name = r.get_attribute("name") or f"group_{i}"
                grouped.setdefault(name, []).append(r)
            except Exception:
                continue

        for _name, group in grouped.items():
            try:
                if any(r.is_checked() for r in group):
                    continue
                options: list[str] = []
                for r in group:
                    opt_label = self._resolve_accessible_label(modal, r)
                    options.append(opt_label or (r.get_attribute("value") or ""))
                question = self._resolve_fieldset_legend(group[0]) or "Select option"
                answer = match_standard_field(question, self.profile)
                if answer is None or answer not in options:
                    answer = self.evaluator.answer_application_field(question, "radio", options, self.profile)
                for r, opt_text in zip(group, options):
                    if opt_text.strip().lower() == answer.strip().lower():
                        self._human_click(page, r)
                        break
            except Exception as exc:
                logger.debug("Radio group skipped: %s", exc)

    @staticmethod
    def _resolve_accessible_label(modal: Any, control: Any) -> str:
        aria = control.get_attribute("aria-label")
        if aria:
            return aria.strip()
        ctrl_id = control.get_attribute("id")
        if ctrl_id:
            lbl = modal.locator(f'label[for="{ctrl_id}"]')
            if lbl.count() > 0:
                return lbl.first.inner_text().strip()
        placeholder = control.get_attribute("placeholder")
        return (placeholder or "Application Question").strip()

    @staticmethod
    def _resolve_fieldset_legend(control: Any) -> str:
        try:
            legend = control.locator("xpath=ancestor::fieldset[1]//legend")
            if legend.count() > 0:
                return legend.first.inner_text().strip()
        except Exception:
            pass
        return ""
