# NoteGPT Text-to-Speech Diagnostic

A GitHub Actions workflow that opens NoteGPT Text to Speech in headless Chromium, enters a sample story in the page's text editor, clicks Generate Speech, and reports how the generation response and resulting audio are delivered.

## What the workflow does

1. Opens https://notegpt.io/text-to-speech in Chromium.
2. Dismisses an optional promotion overlay and fills the visible contenteditable text editor with the short story excerpt used in the observed request.
3. Clicks the page's Generate Speech button. It does not manually call the TTS endpoint.
4. Uses Playwright's network response event to observe the page's own POST /api/v2/tts/generate. This captures both Fetch and XMLHttpRequest; it does not depend on replacing window.fetch.
5. Reads the API response body through the browser automation network observer, checks the NoteGPT success envelope (code 100000, message success, data.audio_url), and records the exact returned audio URL.
6. Watches audio-related network responses and page-player state. A standard HTML audio element is not required for success because NoteGPT may use its own modal player.
7. Saves screenshots plus a privacy-filtered JSON and Markdown report under notegpt/.

## No audio file download

This is a diagnostic workflow, not an audio downloader. It does not save an MP3, WAV, or other generated audio file. If audio bytes are present in a response or Blob, the workflow inspects their size and recognizable media signature temporarily in memory, then discards them. It does not make a second generation request.

The report records request field names and text length, but not the actual submitted story text or the sign field value. The returned audio_url is preserved because it is the requested output. Other incidental request/media URLs have query parameters removed. The report may include short server status/error messages and response field names.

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

## End-to-end chunked audio generation

The full Schopenhauer voiceover is stored in `notegpt/source_script.txt`. The **NoteGPT Chunked TTS Pipeline** divides it into sentence-aligned chunks of at most 1,200 characters. Each chunk is generated in its own GitHub Actions workflow run through NoteGPT's visible UI.

For every chunk run, the pipeline:

1. Enters only that chunk in NoteGPT and clicks **Generate Speech**.
2. Observes the page-owned `POST /api/v2/tts/generate` response through Playwright, so both XHR and Fetch are captured.
3. Downloads the exact `data.audio_url` returned by NoteGPT immediately, before its temporary CDN URL expires.
4. Uploads that WAV as a run-specific artifact and records the successful run ID in `notegpt/pipelines/<session-id>/manifest.json`.
5. Dispatches the next chunk only after the current WAV and manifest entry are saved.

A failed chunk is automatically retried up to two times. The retry targets only that chunk. Successful chunks are recorded in the manifest and are skipped on duplicate dispatches or recovery runs, so they are not generated again.

When the final chunk succeeds, the pipeline dispatches an assembly run. It downloads the successful chunk artifacts in numeric order, combines them with FFmpeg, and publishes one `complete-audio.wav` file as a GitHub Release asset. The final report and direct release download URL are saved in the session manifest, and the assembled WAV is also uploaded as a workflow artifact.

### Starting or resuming a session

A push that changes `notegpt/source_script.txt` on `main` starts a fresh session. Workflow code changes do not start generation automatically. You can also start a fresh run at any time from **Actions → NoteGPT Chunked TTS Pipeline → Run workflow**, select `chunk`, and leave `session_id` blank. The workflow creates a new session ID and carries it through every subsequent run. To start a fresh run later, open **Actions → NoteGPT Chunked TTS Pipeline → Run workflow**, select `chunk`, and leave `session_id` blank. The workflow creates a new session ID and carries it through every subsequent run.

To resume after the automatic retries are exhausted, open the same workflow and use `mode=chunk`, the existing session ID, the failed chunk number, and `retry_count=0`. The manifest preserves earlier successes. To repeat only the final assembly, use `mode=assemble` with the existing session ID.

The pipeline serializes runs so only one NoteGPT chunk request is active at a time. Each chunk WAV artifact is retained for 90 days, and the final Release asset remains available until the Release is deleted.

