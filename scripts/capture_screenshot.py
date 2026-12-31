"""Capture ElevenLabs TTS demo, intercept its audio response, and rebuild the MP3."""

from __future__ import annotations

import base64
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


TARGET_URL = os.environ.get("TARGET_URL", "https://elevenlabs.io/")
SCREENSHOT_DIR = Path("screenshots")
AUDIO_DIR = Path("audio")
HOMEPAGE_SCREENSHOT = SCREENSHOT_DIR / "elevenlabs-homepage.png"
TAB_SCREENSHOT = SCREENSHOT_DIR / "elevenlabs-text-to-speech.png"
PLAY_SCREENSHOT = SCREENSHOT_DIR / "elevenlabs-text-to-speech-played.png"
AUDIO_PATH = AUDIO_DIR / "elevenlabs-play.mp3"
METADATA_PATH = SCREENSHOT_DIR / "latest.json"

VIEWPORT = {"width": 1440, "height": 1200}
REQUEST_TIMEOUT_MS = 180_000
ELEVENLABS_API_KEY = os.environ.get("ELEVENLABS_API_KEY", "").strip()
SENTINEL = "You can cut this sentence."
PADDING_MS = 150


def is_tts_stream_url(url: str) -> bool:
    """Match the same TTS stream endpoint identified by the Tampermonkey script."""
    return (
        "/v1/text-to-speech/" in url
        and "/stream/with-timestamps/" in url
    )


def is_tts_stream_response(response) -> bool:
    return is_tts_stream_url(response.url)


def attach_optional_api_key(route) -> None:
    """Use the repository secret only for the matching ElevenLabs TTS request."""
    if is_tts_stream_url(route.request.url):
        headers = dict(route.request.headers)
        headers["xi-api-key"] = ELEVENLABS_API_KEY
        route.continue_(headers=headers)
    else:
        route.continue_()


def sanitized_request_url(url: str) -> str:
    """Keep the host and path, but avoid persisting query-string tokens."""
    parsed = urlsplit(url)
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"


def parse_stream_chunks(payload: bytes) -> list[dict]:
    """Parse concatenated JSON objects, newline-delimited JSON, or a JSON array."""
    text = payload.decode("utf-8-sig").strip()
    if not text:
        raise ValueError("The TTS response body was empty.")

    # Support Server-Sent Events as well as the concatenated JSON used by the
    # Tampermonkey script. Remove SSE 'data:' prefixes without changing JSON.
    if any(line.lstrip().startswith("data:") for line in text.splitlines()):
        text = "\n".join(
            line.lstrip()[5:].lstrip() if line.lstrip().startswith("data:") else line
            for line in text.splitlines()
        )

    try:
        parsed = json.loads(text)
        if isinstance(parsed, list):
            return [item for item in parsed if isinstance(item, dict)]
        if isinstance(parsed, dict):
            return [parsed]
    except json.JSONDecodeError:
        pass

    decoder = json.JSONDecoder()
    chunks: list[dict] = []
    cursor = 0

    while cursor < len(text):
        while cursor < len(text) and (text[cursor].isspace() or text[cursor] == ","):
            cursor += 1
        if cursor >= len(text):
            break

        item, next_cursor = decoder.raw_decode(text, cursor)
        if isinstance(item, dict):
            chunks.append(item)
        elif isinstance(item, list):
            chunks.extend(part for part in item if isinstance(part, dict))
        cursor = next_cursor

    if not chunks:
        raise ValueError("The TTS response did not contain any JSON chunks.")
    return chunks


def merge_audio_chunks(chunks: list[dict]) -> tuple[bytes, int]:
    """Decode and concatenate the audio_base64 payload from every response chunk."""
    audio_parts: list[bytes] = []

    for chunk in chunks:
        encoded = chunk.get("audio_base64")
        if not encoded:
            continue
        if isinstance(encoded, str) and encoded.startswith("data:") and "," in encoded:
            encoded = encoded.split(",", 1)[1]
        if isinstance(encoded, str):
            audio_parts.append(base64.b64decode(encoded))

    if not audio_parts:
        raise ValueError("No audio_base64 fields were found in the TTS response.")

    return b"".join(audio_parts), len(audio_parts)


def find_sentinel_end_ms(chunks: list[dict]) -> int:
    """Find the sentinel end time using the alignment fields from the userscript."""
    all_chars: list[dict] = []

    for chunk in chunks:
        alignment = chunk.get("alignment") or chunk.get("normalized_alignment")
        if not isinstance(alignment, dict):
            continue

        chars = alignment.get("characters") or alignment.get("chars") or []
        end_times = (
            alignment.get("character_end_times_seconds")
            or alignment.get("char_end_times_seconds")
            or []
        )

        for index, char in enumerate(chars):
            end_time = end_times[index] if index < len(end_times) else 0
            all_chars.append({"char": str(char), "end_time": end_time or 0})

    if not all_chars:
        print("No alignment data found; keeping the complete MP3.")
        return 0

    full_text = "".join(item["char"] for item in all_chars)
    sentinel_start = full_text.lower().find(SENTINEL.lower())

    if sentinel_start < 0:
        print(f'Sentinel phrase "{SENTINEL}" was not present; keeping the complete MP3.')
        return 0

    sentinel_end_index = sentinel_start + len(SENTINEL) - 1
    end_seconds = float(all_chars[sentinel_end_index]["end_time"])
    cut_ms = round(end_seconds * 1000) + PADDING_MS
    print(f"Sentinel end found at {cut_ms} ms (including {PADDING_MS} ms padding).")
    return cut_ms


def trim_mp3_at_ms(audio: bytes, trim_ms: int) -> bytes:
    """Apply the same approximate MP3 frame trim used by the Tampermonkey script."""
    if trim_ms <= 0 or not audio:
        return audio

    bytes_per_ms = 16
    byte_offset = int(trim_ms * bytes_per_ms)
    max_offset = int(len(audio) * 0.30)
    byte_offset = min(byte_offset, max_offset)

    sync_offset = byte_offset
    search_limit = min(byte_offset + 2000, len(audio) - 1)

    while sync_offset < search_limit:
        if (
            audio[sync_offset] == 0xFF
            and sync_offset + 1 < len(audio)
            and (audio[sync_offset + 1] & 0xE0) == 0xE0
        ):
            break
        sync_offset += 1

    if sync_offset >= search_limit:
        sync_offset = byte_offset

    print(f"MP3 frame sync located at byte {sync_offset}.")
    return audio[sync_offset:]


def write_metadata(metadata: dict) -> None:
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    METADATA_PATH.write_text(
        json.dumps(metadata, indent=2) + "\n",
        encoding="utf-8",
    )


def main() -> int:
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)

    request_events: list[dict] = []
    tts_response = None
    response_body = None
    base_metadata = {
        "requested_url": TARGET_URL,
        "browser": "Chromium (headless)",
        "viewport": VIEWPORT,
        "captured_at_utc": datetime.now(timezone.utc).isoformat(),
        "homepage_screenshot": str(HOMEPAGE_SCREENSHOT),
        "text_to_speech_screenshot": str(TAB_SCREENSHOT),
        "play_screenshot": str(PLAY_SCREENSHOT),
        "audio_file": str(AUDIO_PATH),
    }

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(
            viewport=VIEWPORT,
            device_scale_factor=1,
            locale="en-US",
            color_scheme="light",
        )

        if ELEVENLABS_API_KEY:
            page.route("https://api.elevenlabs.io/**", attach_optional_api_key)

        page.on(
            "request",
            lambda request: request_events.append({
                "method": request.method,
                "url": sanitized_request_url(request.url),
            }) if (
                "/v1/text-to-speech/" in request.url
                and "/stream/with-timestamps/" in request.url
            ) else None,
        )

        try:
            response = page.goto(
                TARGET_URL,
                wait_until="domcontentloaded",
                timeout=60_000,
            )

            try:
                page.wait_for_load_state("networkidle", timeout=15_000)
            except PlaywrightTimeoutError:
                print("Network did not become idle; continuing with the rendered page.")

            try:
                page.evaluate("() => document.fonts.ready.then(() => true)")
            except Exception as exc:  # noqa: BLE001
                print(f"Font readiness check was skipped: {exc}")

            page.wait_for_timeout(2_500)
            page.screenshot(
                path=str(HOMEPAGE_SCREENSHOT),
                full_page=False,
                animations="disabled",
            )

            tab = page.get_by_role("tab", name="Text to Speech", exact=True)
            tab.wait_for(state="visible", timeout=30_000)
            tab.click(timeout=15_000)

            page.wait_for_function(
                """() => Array.from(document.querySelectorAll('[role="tab"]'))
                    .some((element) =>
                        element.innerText.trim() === "Text to Speech" &&
                        element.getAttribute("aria-selected") === "true"
                    )""",
                timeout=15_000,
            )
            page.wait_for_timeout(1_000)
            page.screenshot(
                path=str(TAB_SCREENSHOT),
                full_page=False,
                animations="disabled",
            )

            # Arm the response waiter BEFORE clicking Play. The endpoint can
            # respond quickly or take considerably longer while ElevenLabs
            # generates the audio, so we wait up to three minutes.
            play_button = page.locator('button[aria-label="Play"]:visible').first
            play_button.wait_for(state="visible", timeout=30_000)
            if not play_button.is_enabled():
                raise RuntimeError("The Text to Speech Play button is visible but disabled.")

            print("Clicking Play and waiting for the ElevenLabs TTS stream response…")
            with page.expect_response(
                is_tts_stream_response,
                timeout=REQUEST_TIMEOUT_MS,
            ) as response_info:
                play_button.click(timeout=15_000)

            tts_response = response_info.value

            # Capture the visible state after Play has been pressed.
            page.screenshot(
                path=str(PLAY_SCREENSHOT),
                full_page=False,
                animations="disabled",
            )

            print(
                "Matched TTS response:",
                tts_response.status,
                sanitized_request_url(tts_response.url),
            )

            # body() waits for the streamed response to finish, including error
            # payloads, so diagnostics can distinguish missing credentials,
            # invalid voice IDs, and other API-side failures.
            response_body = tts_response.body()
            if not tts_response.ok:
                error_body = response_body.decode("utf-8", errors="replace")[:2000]
                raise RuntimeError(
                    f"The TTS stream returned HTTP {tts_response.status}: {error_body}"
                )
            chunks = parse_stream_chunks(response_body)
            merged_audio, audio_chunk_count = merge_audio_chunks(chunks)
            cut_ms = find_sentinel_end_ms(chunks)
            final_audio = trim_mp3_at_ms(merged_audio, cut_ms)
            AUDIO_PATH.write_bytes(final_audio)

            status_code = response.status if response is not None else None
            metadata = {
                **base_metadata,
                "final_url": page.url,
                "page_title": page.title(),
                "http_status": status_code,
                "interaction": {
                    "tab": "Text to Speech",
                    "tab_selected": True,
                    "play_clicked": True,
                },
                "network_capture": {
                    "matched": True,
                    "method": tts_response.request.method,
                    "url": sanitized_request_url(tts_response.url),
                    "http_status": tts_response.status,
                    "content_type": tts_response.headers.get("content-type"),
                    "response_bytes": len(response_body),
                    "request_count": len(request_events),
                    "request_header_presence": {
                        name: name in tts_response.request.headers
                        for name in ("authorization", "xi-api-key", "cookie", "origin", "referer")
                    },
                },
                "audio": {
                    "response_chunks": len(chunks),
                    "audio_chunks": audio_chunk_count,
                    "raw_mp3_bytes": len(merged_audio),
                    "final_mp3_bytes": len(final_audio),
                    "sentinel": SENTINEL,
                    "sentinel_trim_ms": cut_ms,
                    "sentinel_found": cut_ms > 0,
                    "file": str(AUDIO_PATH),
                },
                "observed_tts_requests": request_events,
            }
            write_metadata(metadata)
            print(json.dumps(metadata, indent=2))

            if status_code is not None and status_code >= 400:
                print(f"WARNING: Homepage returned HTTP {status_code}.")

        except Exception as exc:
            error_metadata = {
                **base_metadata,
                "error": str(exc),
                "observed_tts_requests": request_events,
                "captured_at_utc": datetime.now(timezone.utc).isoformat(),
            }
            if tts_response is not None:
                request_headers = tts_response.request.headers
                error_metadata["network_capture"] = {
                    "matched": True,
                    "method": tts_response.request.method,
                    "url": sanitized_request_url(tts_response.url),
                    "http_status": tts_response.status,
                    "content_type": tts_response.headers.get("content-type"),
                    "request_header_presence": {
                        name: name in request_headers
                        for name in ("authorization", "xi-api-key", "cookie", "origin", "referer")
                    },
                    "response_error_body": (
                        response_body.decode("utf-8", errors="replace")[:2000]
                        if response_body is not None else None
                    ),
                }
            try:
                if page.url and page.url != "about:blank":
                    page.screenshot(
                        path=str(PLAY_SCREENSHOT),
                        full_page=False,
                        animations="disabled",
                    )
                write_metadata(error_metadata)
            except Exception as diagnostic_error:  # noqa: BLE001
                print(f"Could not save failure diagnostics: {diagnostic_error}")
            print(f"Screenshot/audio capture failed: {exc}", file=sys.stderr)
            raise
        finally:
            browser.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
