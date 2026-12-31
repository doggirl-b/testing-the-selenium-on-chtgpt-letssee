"""Generate and download one NoteGPT TTS chunk through the site's UI."""
from __future__ import annotations
import argparse
import hashlib
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

# Reuse the proven promotion-dismissal and privacy-safe request summary.
from capture_notegpt_tts import dismiss_promotion, summarize_tts_request

TARGET_URL = "https://notegpt.io/text-to-speech"
GENERATE_TIMEOUT_MS = 240_000
DOWNLOAD_TIMEOUT_MS = 180_000


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def dismiss_blocking_dialogs(page) -> bool:
    """Dismiss NoteGPT promo dialogs that can cover the Generate Speech button."""
    for _ in range(4):
        dialogs = page.locator('[role="dialog"]:visible')
        try:
            count = dialogs.count()
        except Exception:
            count = 0
        if not count:
            return True

        dialog = dialogs.last
        try:
            # The promotion is a dismissable modal. Escape is the least invasive path.
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)
            if not dialog.is_visible():
                continue
        except Exception:
            pass

        try:
            candidates = dialog.locator('button,[role="button"]')
            metadata = candidates.evaluate_all("""els => els.map((el, index) => {
              const r = el.getBoundingClientRect();
              const d = el.closest('[role="dialog"]')?.getBoundingClientRect();
              const s = getComputedStyle(el);
              return {
                index,
                x: r.x, y: r.y, width: r.width, height: r.height,
                relX: d ? r.x - d.x : 0,
                relY: d ? r.y - d.y : 0,
                dialogWidth: d ? d.width : 0,
                dialogHeight: d ? d.height : 0,
                visible: r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none',
                label: (el.innerText || el.getAttribute('aria-label') || el.getAttribute('title') || '').trim().toLowerCase(),
                aria: (el.getAttribute('aria-label') || '').toLowerCase(),
                title: (el.getAttribute('title') || '').toLowerCase(),
                html: el.innerHTML.slice(0, 500)
              };
            })""")
            close = [
                item for item in metadata
                if item["visible"] and (
                    any(word in item["label"] for word in ("close", "dismiss", "cancel", "no thanks"))
                    or any(word in item["aria"] + " " + item["title"] for word in ("close", "dismiss", "cancel"))
                )
            ]
            if not close:
                # NoteGPT's promo has used a small, icon-only button at the dialog's
                # upper-right edge without an accessible label.
                close = [
                    item for item in metadata
                    if item["visible"]
                    and item["width"] <= 80 and item["height"] <= 80
                    and item["relX"] >= item["dialogWidth"] * 0.68
                    and item["relY"] <= item["dialogHeight"] * 0.38
                    and not item["label"]
                ]
            if close:
                target = min(
                    close,
                    key=lambda item: (
                        abs((item["relX"] + item["width"] / 2) - item["dialogWidth"] * 0.92)
                        + abs((item["relY"] + item["height"] / 2) - item["dialogHeight"] * 0.08)
                    ),
                )
                candidates.nth(target["index"]).click(timeout=4000, force=True)
                page.wait_for_timeout(600)
                continue
        except Exception:
            pass

        # Last resort: click a visible point outside the dialog's content, then Esc.
        try:
            page.keyboard.press("Escape")
            page.wait_for_timeout(600)
        except Exception:
            pass

    return page.locator('[role="dialog"]:visible').count() == 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--text-file", required=True)
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()

    text = Path(args.text_file).read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError("The chunk text file is empty.")

    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    wav_path = out / "chunk.wav"
    report_path = out / "report.json"
    screenshot_path = out / "after-generate.png"

    report = {
        "captured_at_utc": utc_now(),
        "target_url": TARGET_URL,
        "text_length": len(text),
        "api_status": None,
        "api_code": None,
        "api_message": None,
        "audio_url": None,
        "audio_file": wav_path.name,
        "audio_bytes": None,
        "audio_sha256": None,
        "duration_seconds": None,
        "request": None,
        "player": None,
        "error": None,
    }

    browser = None
    page = None
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            context = browser.new_context(
                viewport={"width": 1440, "height": 1200},
                locale="en-US",
                color_scheme="light",
            )
            page = context.new_page()
            page.goto(TARGET_URL, wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(1800)
            dismiss_promotion(page)
            page.wait_for_timeout(700)
            if not dismiss_blocking_dialogs(page):
                raise RuntimeError("A blocking NoteGPT promotion dialog remained open after dismissal attempts.")

            editor = page.locator(
                '[contenteditable="true"][data-placeholder="Input or paste text to generate a speech."]'
            ).first
            try:
                editor.wait_for(state="visible", timeout=25_000)
            except PlaywrightTimeoutError:
                text_tab = page.get_by_role("tab", name=re.compile(r"^Text$", re.I)).first
                if text_tab.count() and text_tab.is_visible():
                    text_tab.click(timeout=5000)
                editor = page.locator('[contenteditable="true"][data-placeholder*="paste text"]').first
                editor.wait_for(state="visible", timeout=25_000)

            editor.scroll_into_view_if_needed(timeout=10_000)
            editor.fill(text)
            page.wait_for_timeout(500)

            button = page.locator("button").filter(
                has_text=re.compile(r"Generate\s*Speech", re.I)
            ).first
            try:
                button.wait_for(state="visible", timeout=20_000)
            except PlaywrightTimeoutError:
                label = page.get_by_text(re.compile(r"Generate\s*Speech", re.I)).first
                if not label.count():
                    raise RuntimeError("The Generate Speech button was not found.")
                button = label.locator("xpath=ancestor::button[1]")
                button.wait_for(state="visible", timeout=10_000)

            if not button.is_enabled():
                raise RuntimeError("Generate Speech stayed disabled after the chunk was entered.")

            print(f"Generating one NoteGPT chunk ({len(text)} characters).")
            # Re-check immediately before clicking, because NoteGPT can inject
            # its discounted-plan modal after the editor is filled.
            if not dismiss_blocking_dialogs(page):
                raise RuntimeError("A NoteGPT promotion dialog is still intercepting Generate Speech.")

            with page.expect_response(
                lambda response: (
                    urlsplit(response.url).path == "/api/v2/tts/generate"
                    and response.request.method.upper() == "POST"
                ),
                timeout=GENERATE_TIMEOUT_MS,
            ) as response_info:
                try:
                    button.click(timeout=20_000)
                except PlaywrightTimeoutError:
                    # A late promo can appear between the final check and the click.
                    if dismiss_blocking_dialogs(page):
                        button.click(timeout=20_000)
                    else:
                        raise

            api_response = response_info.value
            report["api_status"] = api_response.status
            report["request"] = summarize_tts_request(api_response.request)
            if not api_response.ok:
                raise RuntimeError(f"NoteGPT returned HTTP {api_response.status}.")

            try:
                payload = api_response.json()
            except Exception as exc:
                raise RuntimeError(f"NoteGPT response was not valid JSON: {exc}") from exc

            report["api_code"] = payload.get("code") if isinstance(payload, dict) else None
            report["api_message"] = payload.get("message") if isinstance(payload, dict) else None
            data = payload.get("data") if isinstance(payload, dict) else None
            audio_url = data.get("audio_url") if isinstance(data, dict) else None
            if report["api_code"] != 100000 or not isinstance(audio_url, str) or not audio_url.startswith("https://"):
                raise RuntimeError(
                    "NoteGPT did not return its success envelope (code 100000 with data.audio_url). "
                    f"Observed code={report['api_code']!r}, message={report['api_message']!r}."
                )
            report["audio_url"] = audio_url

            try:
                notice = page.get_by_text(re.compile(r"Generated\s+Successfully", re.I)).first
                notice.wait_for(state="visible", timeout=10_000)
                report["success_notice_visible"] = True
            except PlaywrightTimeoutError:
                report["success_notice_visible"] = False

            page.wait_for_timeout(1000)
            report["player"] = page.evaluate(
                """() => [...document.querySelectorAll('audio,video')].map(el => ({
                    tag: el.tagName.toLowerCase(),
                    src: el.getAttribute('src'),
                    current_src: el.currentSrc || null,
                    ready_state: el.readyState,
                    duration_seconds: Number.isFinite(el.duration) ? Number(el.duration.toFixed(3)) : null,
                    paused: el.paused
                }))"""
            )
            page.screenshot(path=str(screenshot_path), full_page=False, animations="disabled")

            print("Downloading the exact audio_url returned by NoteGPT.")
            media_response = context.request.get(audio_url, timeout=DOWNLOAD_TIMEOUT_MS)
            if not media_response.ok:
                raise RuntimeError(f"Audio CDN download returned HTTP {media_response.status}.")
            audio_bytes = media_response.body()
            if len(audio_bytes) < 44 or not (audio_bytes.startswith(b"RIFF") and audio_bytes[8:12] == b"WAVE"):
                raise RuntimeError(
                    "The CDN response did not contain a complete RIFF/WAVE file "
                    f"(content-type={media_response.headers.get('content-type')!r}, bytes={len(audio_bytes)})."
                )
            wav_path.write_bytes(audio_bytes)
            report["audio_bytes"] = len(audio_bytes)
            report["audio_sha256"] = hashlib.sha256(audio_bytes).hexdigest()

            # WAV metadata is verified again during the final FFmpeg assembly.
            try:
                import wave
                with wave.open(str(wav_path), "rb") as wav:
                    frames = wav.getnframes()
                    rate = wav.getframerate()
                    report["duration_seconds"] = round(frames / rate, 3) if rate else None
                    report["sample_rate_hz"] = rate
                    report["channels"] = wav.getnchannels()
            except Exception as exc:
                report["wave_metadata_note"] = str(exc)[:240]

            report["download_status"] = media_response.status
            report["download_content_type"] = media_response.headers.get("content-type")
            report["completed_at_utc"] = utc_now()
            report["success"] = True
            report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            print(json.dumps({k: v for k, v in report.items() if k not in {"request", "player"}}, indent=2))
            return 0

    except Exception as exc:
        report["error"] = str(exc)[:1000]
        report["completed_at_utc"] = utc_now()
        try:
            if page and not page.is_closed():
                page.screenshot(path=str(screenshot_path), full_page=False, animations="disabled")
        except Exception:
            pass
        report["success"] = False
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"Chunk generation failed: {exc}", file=sys.stderr)
        raise

if __name__ == "__main__":
    raise SystemExit(main())
