# NoteGPT Text-to-Speech diagnostic

- Captured: `2026-12-31T10:50:40.188859+00:00`
- Generation request matched: `True`
- Request: `POST https://notegpt.io/api/v2/tts/generate` (xhr)
- HTTP status: `200`
- Response type: `application/json`
- API application code/message: `100000` / `success`
- Returned audio extension: `.wav`
- Conversation ID present: `True` (value omitted)
- Audio URL: https://cdn.ng-resource.com/tmp/resource/notegpt/speech/2026/12/31/815922dd-510f-4dcc-be7f-d8a2cd6ead5b-1798714236.wav
- Audio URL candidates: `1`
- Embedded audio candidates: `0`
- Generated-success notice visible: `True`
- Audio player UI visible: `True`
- Follow-up media responses: `2`
- Audio player elements: `2`

## Interpretation

NoteGPT generation succeeded (code 100000, message success); its generated WAV URL was returned. The audio URL is recorded below. A player/media request is supplementary evidence, not a condition for success.

## Notes

- Speech generation was triggered by filling the visible editor and clicking Generate Speech.
- Playwright observed the page-owned POST /api/v2/tts/generate response at the network layer, capturing either Fetch or XMLHttpRequest without creating a second request.
- The exact story text and sign value were excluded from the report; URL query parameters were removed.
- NoteGPT success envelopes are checked for data.audio_url; code 100000 with an audio_url is sufficient evidence that speech generation succeeded.
- The WAV URL is stored in the diagnostic report so it can be opened directly even when NoteGPT uses a custom modal player or does not expose a standard audio element.
- No audio file was created. Any response/media bytes inspected stayed temporarily in memory.

## Privacy / capture behavior

- Story text and request signature value are not saved.
- No second TTS generation request is made.
- The request was observed at the browser network layer, covering Fetch and XHR.
- No audio file is saved; response/media bytes are inspected temporarily in memory.
- The returned audio URL is included because it is the requested output.
