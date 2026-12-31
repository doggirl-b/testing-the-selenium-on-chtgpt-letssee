"""Capture the ElevenLabs homepage and its Text to Speech demo tab."""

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
HOMEPAGE_SCREENSHOT = SCREENSHOT_DIR / "elevenlabs-homepage.png"
TAB_SCREENSHOT = SCREENSHOT_DIR / "elevenlabs-text-to-speech.png"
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

        # Marketing sites may keep analytics or other requests open indefinitely.
        # A network-idle timeout must not prevent the screenshots.
        try:
            page.wait_for_load_state("networkidle", timeout=15_000)
        except PlaywrightTimeoutError:
            print("Network did not become idle; continuing with the rendered page.")

        try:
            page.evaluate("() => document.fonts.ready.then(() => true)")
        except Exception as exc:  # noqa: BLE001 - screenshots should still be attempted
            print(f"Font readiness check was skipped: {exc}")

        page.wait_for_timeout(2_500)

        # Keep a baseline homepage screenshot before interacting with the demo.
        page.screenshot(
            path=str(HOMEPAGE_SCREENSHOT),
            full_page=False,
            animations="disabled",
        )

        # Use the accessible tab name instead of the generated React/Aria ID.
        # This is more stable across page renders and deployments.
        tab = page.get_by_role("tab", name="Text to Speech", exact=True)
        tab.wait_for(state="visible", timeout=30_000)
        tab.click(timeout=15_000)

        # Verify that the requested tab really became active before capturing it.
        page.wait_for_function(
            """() => Array.from(document.querySelectorAll('[role="tab"]'))
                .some((element) =>
                    element.innerText.trim() === "Text to Speech" &&
                    element.getAttribute("aria-selected") === "true"
                )""",
            timeout=15_000,
        )
        page.wait_for_timeout(1_000)

        page.screenshot(
            path=str(TAB_SCREENSHOT),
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
            "homepage_screenshot": str(HOMEPAGE_SCREENSHOT),
            "interaction": {
                "action": "click tab",
                "role": "tab",
                "accessible_name": "Text to Speech",
                "selected": True,
                "screenshot": str(TAB_SCREENSHOT),
            },
        }

        METADATA_PATH.write_text(
            json.dumps(metadata, indent=2) + "\n",
            encoding="utf-8",
        )

        print(json.dumps(metadata, indent=2))

        if status_code is not None and status_code >= 400:
            print(
                f"WARNING: The website returned HTTP {status_code}. "
                "The screenshots were still saved for inspection."
            )

        browser.close()

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001 - print a useful CI error
        print(f"Screenshot capture failed: {exc}", file=sys.stderr)
        raise
