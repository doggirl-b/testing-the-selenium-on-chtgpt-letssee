# ElevenLabs Homepage Screenshot

A small GitHub Actions project that opens the [ElevenLabs homepage](https://elevenlabs.io/) in a headless Chromium browser, captures the homepage, clicks the **Text to Speech** demo tab, and saves both screenshots in this repository.

## Latest screenshots

- [Homepage screenshot](screenshots/elevenlabs-homepage.png)
- [Text to Speech tab screenshot](screenshots/elevenlabs-text-to-speech.png)
- [Latest capture metadata](screenshots/latest.json)

The metadata includes the final URL, page title, HTTP status, capture time, viewport, and whether the Text to Speech tab was successfully selected.

## Run it

1. Open the **Actions** tab in this repository.
2. Select **Capture ElevenLabs Homepage**.
3. Select **Run workflow**.

The workflow also runs once per day, and when its browser-capture code or workflow configuration changes on `main`.

## How it works

- Python + Playwright controls headless Chromium.
- The browser opens `https://elevenlabs.io/` at a 1440 × 1200 desktop viewport.
- It saves a baseline homepage screenshot.
- It finds the accessible tab named `Text to Speech`, clicks it, and verifies that it is selected.
- It saves a second screenshot after the tab is selected.
- Both screenshots and the capture metadata are committed to `main`.
- A workflow artifact is also uploaded and retained for 14 days.

No repository secrets are required. The workflow uses the built-in `GITHUB_TOKEN` with repository-content write permission.

## Run locally

Requires Python 3.10 or newer.

```bash
python -m pip install -r requirements.txt
python -m playwright install chromium
python scripts/capture_screenshot.py
```

The screenshots are written to the `screenshots/` directory.

## Change the target

Set the `TARGET_URL` environment variable when running locally, or update the `TARGET_URL` value in the workflow file.
