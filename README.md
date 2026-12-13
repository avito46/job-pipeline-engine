# Autonomous Zero-Cost Job Discovery, Filter Board & Application Engine

Zero-intervention job discovery, deterministic + Gemini 2.5 Flash scoring, ATS submission, interactive GitHub Pages Filter Board, and optional local real-Chrome Easy Apply engine running at **$0.00/month**.

---

## Architecture & Dual-Mode Compliance

- **Mode A — Platform-Compliant Pipeline (Default: `enable_browser_apply: false`)**:
  - Ingests LinkedIn Job Alert emails via Gmail IMAP (`jobalerts-noreply@linkedin.com`).
  - Queries public ATS & job board APIs (Greenhouse, Lever, Ashby, Remotive, Arbeitnow).
  - Filters & scores roles in two stages: deterministic rules (`src/engine/filter_board.py`) + Gemini 2.5 Flash (`src/engine/llm_evaluator.py`).
  - Auto-submits to open ATS endpoints (`src/engine/ats_submitter.py`) and publishes LinkedIn roles to the **Filter Board** (`docs/index.html`) with pre-written pitches and 1-click Apply links.
- **Mode B — Local Real-Chrome Easy Apply Engine (Opt-In: `enable_browser_apply: true`)**:
  - Attaches Playwright to a persistent local Chrome profile (`%LOCALAPPDATA%\Google\Chrome\AutoApplyProfile`) using your residential IP.
  - Navigates forms strictly via semantic ARIA locators (`textbox`, `combobox`, `radio`, `button`), fills standard fields deterministically from `config/profile.json`, and answers unknown screening questions via `gemini-2.5-flash`.
  - Enforces human-like pacing (cubic-bezier mouse curves, per-character typing delays, inter-action & inter-app cooldowns), daily hard cap (`max_applications_per_day: 12`), and immediate checkpoint/CAPTCHA abort with Telegram alerts.

---

## Repository Layout

- `config/preferences.yaml` — Role keywords, location rules, stipend floor, ATS boards, and Mode A/B flags.
- `config/profile.json` — Candidate profile, skills, experience years, internships, projects, and eligibility.
- `assets/resume.pdf` — Resume PDF used for automated uploads (replace with your latest designed PDF).
- `src/database.py` — SQLite WAL-mode repository (`data/jobs.db`) with SHA-256 deduplication and daily cap tracking.
- `src/collectors/` — Gmail IMAP LinkedIn alert parser + Greenhouse, Lever, Ashby, Remotive, and Arbeitnow collectors.
- `src/engine/` — Stage 1 deterministic filter, Stage 2 Gemini 2.5 Flash evaluator, ATS submitter, and local Chrome Easy Apply engine.
- `src/dashboard/build_board.py` — Self-contained interactive Filter Board compiled to `docs/index.html`.
- `src/notifications/telegram.py` — Telegram Bot API run digests and urgent alerts.
- `scripts/export_session.py` — One-time helper to sign into LinkedIn inside the persistent Chrome profile.
- `scripts/register_windows_task.ps1` & `scripts/run_local_pipeline.ps1` — Native Windows Task Scheduler setup (10:00 AM & 6:00 PM IST) that runs locally and pushes `data/jobs.db` + `docs/index.html` to GitHub.
- `.github/workflows/autonomous_pipeline.yml` — Optional GitHub Actions CRON workflow & GitHub Pages deployer.

---

## Quick Setup

1. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   ```
2. **Configure environment variables** (in `.env` locally or GitHub Repository Secrets):
   - `GEMINI_API_KEY`
   - `GMAIL_USER`
   - `GMAIL_APP_PASSWORD`
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
3. **Verify your profile & resume**:
   - Update `linkedin_url` in `config/profile.json` with your real handle.
   - Replace `assets/resume.pdf` with your final resume PDF.
4. **Optional Mode B one-time LinkedIn login**:
   ```bash
   python scripts/export_session.py
   ```
5. **Schedule twice-daily local runs on Windows (10:00 AM & 6:00 PM)**:
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts/register_windows_task.ps1
   ```

---

## Verification

Run the test suite:
```bash
pytest -v
```

Run a dry-run pass with sample fixtures:
```powershell
$env:DRY_RUN = "true"
python -m src.main --fixtures
```
