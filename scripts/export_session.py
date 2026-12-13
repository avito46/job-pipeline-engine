"""One-time helper to open the persistent local Chrome profile and log into LinkedIn."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config_loader import load_preferences


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Launch local persistent Chrome profile for one-time LinkedIn login."
    )
    parser.add_argument(
        "--state-out",
        default="storage_state.json",
        help="Optional path to also export Playwright storage_state.json.",
    )
    args = parser.parse_args()

    prefs = load_preferences()
    profile_dir = prefs.execution.resolved_chrome_profile_dir()
    profile_dir.mkdir(parents=True, exist_ok=True)

    print(f"Using persistent Chrome profile: {profile_dir}")
    print("A Chrome window will open. Log into LinkedIn manually, then return here and press Enter.")

    with sync_playwright() as p:
        launch_kwargs = {
            "user_data_dir": str(profile_dir),
            "headless": False,
            "args": ["--disable-blink-features=AutomationControlled"],
            "viewport": {"width": 1366, "height": 768},
        }
        try:
            context = p.chromium.launch_persistent_context(channel="chrome", **launch_kwargs)
        except Exception:
            context = p.chromium.launch_persistent_context(**launch_kwargs)

        page = context.pages[0] if context.pages else context.new_page()
        page.goto("https://www.linkedin.com/login", wait_until="domcontentloaded")
        input("Press Enter AFTER completing LinkedIn login in the browser window...")

        state_path = Path(args.state_out)
        context.storage_state(path=str(state_path))
        print(f"Saved persistent Chrome profile at: {profile_dir}")
        print(f"Also exported storage_state backup to: {state_path.resolve()}")
        context.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
