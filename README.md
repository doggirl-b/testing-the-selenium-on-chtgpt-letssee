# NoteGPT Text-to-Speech Diagnostic

This workflow generates audio from narration supplied at run time, then captures the exact audio URL returned by NoteGPT.

## Run a narration

1. Open the [Actions tab](https://github.com/doggirl-b/testing-the-selenium-on-chtgpt-letssee/actions/workflows/capture-notegpt-tts.yml).
2. Select **Run workflow**.
3. Paste your narration into the **script_text** input and start the workflow.
4. The browser opens NoteGPT, fills the visible text editor, checks the editor's character count, and clicks **Generate Speech** once.
5. Playwright observes NoteGPT's own POST /api/v2/tts/generate response. This captures Fetch and XMLHttpRequest and does not create a second generation request.
6. The report records the request character count, NoteGPT response code, exact audio URL, player metadata, and any sign-in prompt.

The script enforces the displayed 100,000-character ceiling before submitting. It does not assume the text-box counter proves generation succeeded: a successful run requires NoteGPT's application code 100000 and data.audio_url.

## Privacy and storage

The narration is passed to the runner as a workflow input. The Python script keeps it in memory, masks the editor in screenshots, and does not write the narration into report files or logs. Do not submit passwords, API keys, or other secrets. This repository is public, so avoid entering confidential material into workflow inputs.

The workflow does not save the generated WAV/MP3 file. It records the exact returned audio URL and uploads diagnostic screenshots and reports as a GitHub Actions artifact with 14-day retention. Audio bytes, when inspected, remain in memory and are not saved.

The workflow is manual-only. Editing the code does not trigger a TTS generation and therefore does not spend generation quota.

## Run locally

Requires Python 3.10 or newer.

    python -m pip install -r requirements.txt
    python -m playwright install chromium
    NOTEGPT_INPUT_TEXT="Your narration text here" python scripts/capture_notegpt_tts.py

The local fallback uses a small synthetic sample if NOTEGPT_INPUT_TEXT is not set. The webpage's own UI and browser session are used; no API key is added and no separate TTS request is constructed.
