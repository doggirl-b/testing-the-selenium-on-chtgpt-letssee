# NoteGPT Text-to-Speech Diagnostic

A GitHub Actions workflow that opens NoteGPT Text to Speech in headless Chromium, enters a sample story in the page's text editor, clicks Generate Speech, and reports how the generation response and resulting audio are delivered.

## What the workflow does

1. Opens https://notegpt.io/text-to-speech in Chromium.
2. Fills the visible contenteditable text editor with the short story excerpt used in the observed request.
3. Clicks the page's Generate Speech button. It does not manually call the TTS endpoint.
4. Observes the page's own POST /api/v2/tts/generate fetch at document start. It clones and reads the response in the background, then returns the original response untouched to NoteGPT.
5. Inspects the response structure for audio URLs or embedded audio, watches audio-related network responses and audio Blob URLs, and records the page's audio-player state.
6. Saves screenshots plus a privacy-filtered JSON and Markdown report under notegpt/.

## No audio download

This is a diagnostic workflow, not an audio downloader. It does not save an MP3, WAV, or other generated audio file. If audio bytes are present in a response or Blob, the workflow inspects their size and recognizable media signature temporarily in memory, then discards them. It does not make a second generation request.

The report records request field names and text length, but not the actual submitted story text or the sign field value. Query parameters are removed from recorded URLs. The report may include short server status/error messages and response field names.

## Run it

1. Open the repository's Actions tab.
2. Select NoteGPT Text-to-Speech Diagnostic.
3. Select Run workflow.

The workflow also runs once when its own workflow file, requirements, or capture script changes on main. It has no daily schedule, to avoid generating speech repeatedly or using free-generation quota without an explicit run.

## Outputs

- notegpt/page.png: initial page
- notegpt/before-generate.png: page with the sample text entered
- notegpt/after-generate.png: post-generation page and player state
- notegpt/latest.json: structured network and media diagnostic
- notegpt/report.md: readable summary

The workflow uploads a 14-day GitHub Actions artifact and commits diagnostics to main, even when the capture step fails, so failures can be inspected.

## Run locally

Requires Python 3.10 or newer.

    python -m pip install -r requirements.txt
    python -m playwright install chromium
    python scripts/capture_notegpt_tts.py

The sample story can be changed in SAMPLE_TEXT in the Python script. The workflow uses the webpage's own UI and browser session; it does not add an API key or construct a separate TTS request.
