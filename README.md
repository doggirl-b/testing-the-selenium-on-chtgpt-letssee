# ElevenLabs TTS Capture

A GitHub Actions project that opens the [ElevenLabs homepage](https://elevenlabs.io/) in headless Chromium, selects the **Text to Speech** demo, clicks **Play**, captures the matching TTS network response, reconstructs the MP3, and saves the results in this repository.

## Latest captures

- [Homepage screenshot](screenshots/elevenlabs-homepage.png)
- [Text to Speech tab screenshot](screenshots/elevenlabs-text-to-speech.png)
- [After clicking Play](screenshots/elevenlabs-text-to-speech-played.png)
- [Audio output folder and setup note](audio/README.md)
- [Capture and network metadata](screenshots/latest.json)

## How the audio capture works

1. Playwright opens `https://elevenlabs.io/` and selects the accessible tab named `Text to Speech`.
2. A document-start script wraps the page's own `window.fetch`, matching the two URL fragments used by the supplied Tampermonkey script.
3. After clicking `button[aria-label="Play"]`, it waits up to three minutes for that page-owned fetch to return and for the background read of its cloned response to finish.
4. The original response is returned untouched to the ElevenLabs page. The cloned JSON body is passed to Python, parsed into chunks, and every `audio_base64` value is decoded and concatenated.
5. It looks for the sentinel phrase `You can cut this sentence.` in the alignment data. When found, it applies the same approximate MP3 trim and 150 ms padding as the supplied Tampermonkey script. When the phrase or alignment is absent, it keeps the complete audio.
6. It saves the reconstructed MP3 and metadata, including the matched request path, response status, chunk counts, and trim details.

The interceptor does not create a second API request or modify the request URL, headers, or body. It observes the page's own fetch and reads a clone of its response in the background, just like the supplied Tampermonkey script. The original response is returned to the page without waiting for the clone to finish. Query strings are omitted from saved metadata to avoid persisting transient tokens.

### Network response note

An earlier Playwright response-listener attempt observed an HTTP 401 response. The current implementation no longer makes or modifies an API request: it mirrors the userscript's `window.fetch` interception and captures the JSON body returned to the page. If ElevenLabs itself returns an error response, the diagnostic JSON records that response and no MP3 is fabricated.

## Run it

1. Open the **Actions** tab.
2. Select **Capture ElevenLabs Homepage**.
3. Select **Run workflow**.

The workflow also runs daily and when the capture script or workflow configuration changes on `main`.

The screenshots and audio are committed to `main`. A backup workflow artifact is retained for 14 days.

## Run locally

Requires Python 3.10 or newer.

```bash
python -m pip install -r requirements.txt
python -m playwright install chromium
python scripts/capture_screenshot.py
```

Outputs are written to `screenshots/` and `audio/`.

## Change the target

Set the `TARGET_URL` environment variable locally, or update the `TARGET_URL` value in the workflow file.
