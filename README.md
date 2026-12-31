# NoteGPT Text-to-Speech Diagnostic

A GitHub Actions workflow that opens NoteGPT Text to Speech in headless Chromium, enters a controlled test payload into the page's text editor, clicks Generate Speech, and reports whether the maximum character-length request generated audio successfully.

## What the workflow does

1. Opens https://notegpt.io/text-to-speech in Chromium.
2. Dismisses an optional promotion overlay and fills the visible editor with a controlled synthetic text payload. By default this is exactly 100,000 ASCII characters (about 22,000 whitespace-separated words); set TEST_TEXT_LENGTH to test a smaller value.
3. Verifies the editor's actual text length and records the visible N/100000 counter before generating. If the editor did not accept the full requested text, the workflow stops without clicking Generate Speech.
4. Clicks Generate Speech once. It does not manually call the TTS endpoint.
5. Uses Playwright's network response event to observe the page's own POST /api/v2/tts/generate. This captures both Fetch and XMLHttpRequest; it does not depend on replacing window.fetch.
6. Verifies the request body contains the full requested text length, then checks the NoteGPT response for application code 100000 and data.audio_url. UI counter acceptance alone is not treated as successful generation.
7. Watches audio-related network responses and page-player state. A standard HTML audio element is not required for success because NoteGPT may use its own modal player.
8. Saves screenshots plus a privacy-filtered JSON and Markdown report under notegpt/.

## No audio file download

This is a diagnostic workflow, not an audio downloader. It does not save an MP3, WAV, or other generated audio file. If audio bytes are present in a response or Blob, the workflow inspects their size and recognizable media signature temporarily in memory, then discards them. It does not make a second generation request. The 100,000-character test can create a very long audio result, so it records the returned URL and player metadata rather than downloading the whole file.

The report records character count, approximate word count, request field names, and the visible editor counter, but not the submitted synthetic text or the sign field value. The returned audio_url is preserved because it is the requested output. Other incidental request/media URLs have query parameters removed. The report may include short server status/error messages and response field names.

**Quota warning:** running the full 100,000-character test submits one maximum-size generation request. Avoid repeated runs unless you deliberately want to spend more of your available TTS allowance.

## Run it

1. Open the repository's Actions tab.
2. Select NoteGPT Text-to-Speech Diagnostic.
3. Select Run workflow.

The workflow also runs once when its own workflow file, requirements, or capture script changes on main. It has no daily schedule, to avoid generating speech repeatedly or using free-generation quota without an explicit run.

## Outputs

- notegpt/page.png: initial page
- notegpt/before-generate.png: page with the sample text entered (editor is masked)
- notegpt/after-generate.png: post-generation page and player state (sample text preview is masked when detected)
- notegpt/latest.json: structured network and media diagnostic, including the returned audio URL
- notegpt/report.md: readable summary with the audio URL

The workflow uploads a 14-day GitHub Actions artifact and commits diagnostics to main, even when the capture step fails, so failures can be inspected.

## Run locally

Requires Python 3.10 or newer.

    python -m pip install -r requirements.txt
    python -m playwright install chromium
    python scripts/capture_notegpt_tts.py

The sample story can be changed in SAMPLE_TEXT in the Python script. The workflow uses the webpage's own UI and browser session; it does not add an API key or construct a separate TTS request.
