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
2. It waits for the visible `button[aria-label="Play"]` and arms a network-response waiter before clicking it.
3. It waits up to three minutes for a response whose URL contains both `/v1/text-to-speech/` and `/stream/with-timestamps/`.
4. It reads the completed response body, parses the streamed JSON chunks, decodes every `audio_base64` value, and concatenates the audio bytes.
5. It looks for the sentinel phrase `You can cut this sentence.` in the alignment data. When found, it applies the same approximate MP3 trim and 150 ms padding as the supplied Tampermonkey script. When the phrase or alignment is absent, it keeps the complete audio.
6. It saves the reconstructed MP3 and metadata, including the matched request path, response status, chunk counts, and trim details.

The query string is omitted from the stored request URL to avoid persisting request tokens. Request bodies and generated text are not stored. If you configure the optional `ELEVENLABS_API_KEY` repository secret, the workflow adds it only to the matching ElevenLabs TTS API request. Secret values are never written to logs or metadata. When a request fails, the response error body and whether authentication-related headers were present are saved for diagnosis.

### Current ElevenLabs access note

The latest browser run successfully clicked **Play** and matched the expected endpoint, but ElevenLabs returned `401 detected_unusual_activity` for its anonymous Free Tier request and stated that Free Tier access had been disabled. Consequently, no MP3 was produced by that run.

To try authenticated API access, add a key from an eligible paid ElevenLabs account as a repository Actions secret named `ELEVENLABS_API_KEY`. In GitHub, open **Settings → Secrets and variables → Actions → New repository secret**. Do not paste the key into source code or commit it. The workflow will attach the key only to the matching TTS request.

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
