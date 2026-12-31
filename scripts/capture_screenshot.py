"""Capture the ElevenLabs homepage using headless Chromium."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


TARGET_URL = os.environ.get("TARGET_URL", "https://elevenlabs.io/")
SCREENSHOT_DIR = Path("screenshots")
SCREENSHOT_PATH = SCREENSHOT_DIR / "elevenlabs-homepage.png"
METADATA_PATH = SCREENSHOT_DIR / "latest.json"
VIEWPORT = {"width": 1440, "height": 1200}


def main() -> int:
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(
            viewport=VIEWPORT,
            device_scale_factor=1,
            locale="en-US",
            color_scheme="light",
        )

        response = page.goto(
            TARGET_URL,
            wait_until="domcontentloaded",
            timeout=60_000,
        )

        # Some marketing sites keep analytics or other requests open indefinitely.
        # A network-idle timeout should not prevent us from capturing the page.
        try:
            page.wait_for_load_state("networkidle", timeout=15_000)
        except PlaywrightTimeoutError:
            print("Network did not become idle; continuing with the rendered page.")

        # Give client-side content and fonts a moment to settle.
        try:
            page.evaluate("() => document.fonts.ready.then(() => true)")
        except Exception as exc:  # noqa: BLE001 - screenshot should still be attempted
            print(f"Font readiness check was skipped: {exc}")

        page.wait_for_timeout(2_500)
        page.screenshot(
            path=str(SCREENSHOT_PATH),
            full_page=False,
            animations="disabled",
        )

        status_code = response.status if response is not None else None
        metadata = {
            "requested_url": TARGET_URL,
            "final_url": page.url,
            "page_title": page.title(),
            "http_status": status_code,
            "captured_at_utc": datetime.now(timezone.utc).isoformat(),
            "viewport": VIEWPORT,
            "browser": "Chromium (headless)",
            "screenshot": str(SCREENSHOT_PATH),
        }

        METADATA_PATH.write_text(
            json.dumps(metadata, indent=2) + "\n",
            encoding="utf-8",
        )

        print(json.dumps(metadata, indent=2))

        if status_code is not None and status_code >= 400:
            print(
                f"WARNING: The website returned HTTP {status_code}. "
                "The screenshot was still saved so the response can be inspected."
            )

        browser.close()

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001 - print a useful CI error
        print(f"Screenshot capture failed: {exc}", file=sys.stderr)
        raise
