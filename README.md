# ElevenLabs Homepage Screenshot

A small GitHub Actions project that opens the [ElevenLabs homepage](https://elevenlabs.io/) in a headless Chromium browser and saves a screenshot in this repository.

## Latest screenshot

Open [screenshots/elevenlabs-homepage.png](screenshots/elevenlabs-homepage.png) to see the most recently captured desktop viewport.

Capture details are written to [screenshots/latest.json](screenshots/latest.json), including the page title, final URL, HTTP status, and UTC capture time.

## Run it

1. Open the **Actions** tab in this repository.
2. Select **Capture ElevenLabs Homepage**.
3. Select **Run workflow**.

The workflow also runs once per day, and when its browser-capture code or workflow configuration changes on `main`.

## How it works

- Python + Playwright controls headless Chromium.
- The browser opens `https://elevenlabs.io/` at a 1440 × 1200 desktop viewport.
- The screenshot and capture metadata are committed to `main`.
- The workflow only creates a commit when the screenshot or metadata has changed.

No repository secrets are required. The workflow uses the built-in `GITHUB_TOKEN` with repository-content write permission.

## Run locally

Requires Python 3.10 or newer.

```bash
python -m pip install -r requirements.txt
python -m playwright install chromium
python scripts/capture_screenshot.py
```

The screenshot is written to `screenshots/elevenlabs-homepage.png`.

## Change the target

Set the `TARGET_URL` environment variable when running locally, or update the `TARGET_URL` value in the workflow file.
