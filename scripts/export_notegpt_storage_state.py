from __future__ import annotations

import json
from pathlib import Path

from playwright.sync_api import sync_playwright


OUTPUT = Path("notegpt-storage-state.json")
TARGET_URL = "https://notegpt.io/text-to-speech"


def main() -> int:
    print("A browser window will open. Sign in to your own NoteGPT account there.")
    print("After the text-to-speech page is signed in and loaded, return here and press Enter.")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=False)
        context = browser.new_context(locale="en-US")
        page = context.new_page()
        page.goto(TARGET_URL, wait_until="domcontentloaded", timeout=60_000)
        input("After signing in successfully, press Enter to export session state: ")
        state = context.storage_state()
        OUTPUT.write_text(json.dumps(state), encoding="utf-8")
        browser.close()

    print(f"Saved {OUTPUT}. This file contains login cookies/tokens.")
    print("Do not commit it, upload it to a public location, or paste its contents into chat.")
    print("Convert it to Base64 and save that value as the NOTEGPT_STORAGE_STATE_B64 Actions secret.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
