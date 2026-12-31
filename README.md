# NoteGPT Text-to-Speech Diagnostic

This workflow generates speech from a narration supplied at run time and captures the exact audio URL returned by NoteGPT.

## Run a narration

1. Open the [Actions workflow page](https://github.com/doggirl-b/testing-the-selenium-on-chtgpt-letssee/actions/workflows/capture-notegpt-tts.yml).
2. Select **Run workflow**.
3. Open the supplied Base64 text file in a text editor, copy its entire one-line contents, and paste them into **script_text_b64**.
4. Start the workflow.
5. The browser opens NoteGPT, decodes the narration in memory, fills the visible text editor, checks the character count, and clicks **Generate Speech** once.
6. Playwright observes NoteGPT's own POST /api/v2/tts/generate response. This captures Fetch and XMLHttpRequest; it does not create a second generation request.
7. The report records character/word counts, NoteGPT's response code, exact audio URL, player metadata, and any sign-in prompt. The narration itself is not written to report files or logs.

The script enforces NoteGPT's displayed 100,000-character ceiling before submitting. A successful run requires NoteGPT's application code 100000 and data.audio_url; the text-box counter alone is not treated as proof of generation.

## Privacy and storage

The narration is passed to the runner as a Base64 workflow input and decoded in memory. It is not committed to the repository or written to diagnostic reports. The screenshots mask the editor text. Do not submit passwords, API keys, or confidential information. This repository is public, so avoid entering sensitive material into workflow inputs.

The workflow does not save the generated WAV/MP3 file. It records the exact returned audio URL and uploads diagnostic screenshots and reports as a GitHub Actions artifact with 14-day retention. Any inspected audio bytes remain in memory and are not saved.

The workflow is manual-only. Editing code does not trigger TTS generation or spend generation quota.

## Run locally

Requires Python 3.10 or newer.

    python -m pip install -r requirements.txt
    python -m playwright install chromium
    NOTEGPT_INPUT_TEXT="Your narration text here" python scripts/capture_notegpt_tts.py

The local fallback uses a small synthetic sample if NOTEGPT_INPUT_TEXT is not set. The webpage's own UI and browser session are used; no API key is added and no separate TTS request is constructed.
