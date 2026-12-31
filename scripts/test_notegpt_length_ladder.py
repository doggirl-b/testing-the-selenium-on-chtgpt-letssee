"""Sequential NoteGPT character ladder; abort as soon as the sign-in gate appears."""
from __future__ import annotations
import base64, json, os, re, sys, time
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright
from capture_notegpt_tts import (
    MAX_TEXT_CHARACTERS, build_test_text, dismiss_promotion, inspect_json,
    read_character_counter, summarize_tts_request, utc_now,
)

TARGET_URL = os.getenv("TARGET_URL", "https://notegpt.io/text-to-speech")
MAX_CHARS = int(os.getenv("MAX_CHARS", "5000"))
STEP = 500
START = 500
WAIT_SECONDS = 60
OUT = Path("notegpt/length-ladder")
SCRIPT_B64 = os.getenv("NOTEGPT_INPUT_TEXT_B64", "")
if not SCRIPT_B64:
    raise ValueError("Supply the provided narration as NOTEGPT_INPUT_TEXT_B64.")
try:
    SOURCE_TEXT = base64.b64decode(SCRIPT_B64, validate=True).decode("utf-8")
except (ValueError, UnicodeDecodeError) as exc:
    raise ValueError("NOTEGPT_INPUT_TEXT_B64 must be valid base64 UTF-8.") from exc
if len(SOURCE_TEXT) < MAX_CHARS:
    raise ValueError(
        f"Source narration has {len(SOURCE_TEXT)} characters, below the selected test maximum {MAX_CHARS}."
    )
if MAX_CHARS < START or MAX_CHARS > 5000 or MAX_CHARS % STEP:
    raise ValueError("MAX_CHARS must be a multiple of 500 between 500 and 5000.")
LENGTHS = list(range(START, MAX_CHARS + 1, STEP))

def sign_in_visible(page) -> bool:
    prompt = page.get_by_text(
        re.compile(r"Sign\s*In\s+to\s+get\s+\d+\s+free\s+quotas\s+per\s+month", re.I)
    ).first
    try:
        return prompt.count() > 0 and prompt.is_visible()
    except Exception:
        return False

def get_editor(page):
    editor = page.locator('[contenteditable="true"][data-placeholder="Input or paste text to generate a speech."]').first
    try:
        editor.wait_for(state="visible", timeout=20000)
        return editor
    except PlaywrightTimeoutError:
        tab = page.get_by_role("tab", name=re.compile(r"^Text$", re.I)).first
        if tab.count() and tab.is_visible():
            tab.click(timeout=5000)
        editor = page.locator('[contenteditable="true"][data-placeholder*="paste text"]').first
        editor.wait_for(state="visible", timeout=20000)
        return editor

def get_button(page):
    button = page.locator("button").filter(has_text=re.compile(r"Generate\s*Speech", re.I)).first
    button.wait_for(state="visible", timeout=20000)
    return button

def write_reports(report):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "latest.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    rows = [
        "# NoteGPT character ladder", "",
        f"- Highest confirmed success: **{report.get('highest_successful_characters') or 'none'} characters**",
        f"- Stop reason: {report.get('stop_reason')}",
        "- Method: one sequential runner and one browser context; no IP rotation.", "",
        "| Characters | UI counter | API text length | HTTP | API code | Result | Audio URL |",
        "|---:|---:|---:|---:|---:|---|---|",
    ]
    for a in report["attempts"]:
        rows.append(
            f"| {a['characters']} | {a.get('counter') or 'n/a'} | {a.get('request_chars') or 'n/a'} "
            f"| {a.get('http') or 'n/a'} | {a.get('api_code') or 'n/a'} | {a['result']} "
            f"| {a.get('audio_url') or ''} |"
        )
    rows += ["", report.get("interpretation", ""), "", "Each successful generation may consume TTS quota. No audio files or source narration text are saved.", ""]
    (OUT / "report.md").write_text("\n".join(rows), encoding="utf-8")

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    report = {
        "started_at_utc": utc_now(), "tested_lengths": LENGTHS, "attempts": [], "input_source":"provided narration prefixes",
        "highest_successful_characters": None, "sign_in_prompt_visible": False,
        "ip_rotation": False, "audio_files_saved": False, "stop_reason": None,
    }
    api_responses = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 1200}, locale="en-US")
        page = context.new_page()
        def on_response(response):
            try:
                if urlsplit(response.url).path == "/api/v2/tts/generate" and response.request.method.upper() == "POST":
                    api_responses.append(response)
            except Exception:
                pass
        page.on("response", on_response)
        try:
            page.goto(TARGET_URL, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(800)
            if sign_in_visible(page):
                report["sign_in_prompt_visible"] = True
                report["stop_reason"] = "Sign-in/quota prompt appeared before the first attempt."
                page.screenshot(path=str(OUT / "sign-in-gate.png"), animations="disabled")
            else:
                dismiss_promotion(page)
                for n in LENGTHS:
                    if sign_in_visible(page):
                        report["sign_in_prompt_visible"] = True
                        report["stop_reason"] = f"Sign-in/quota prompt appeared before {n} characters."
                        break
                    text = SOURCE_TEXT[:n]
                    editor = get_editor(page)
                    editor.fill(text)
                    page.wait_for_timeout(250)
                    actual = editor.evaluate("(el) => (el.textContent || '').length")
                    counter = read_character_counter(page)
                    attempt = {"characters": n, "editor_chars": actual, "counter": counter, "request_chars": None, "http": None, "api_code": None, "audio_url": None, "result": "not-submitted"}
                    if actual != n:
                        attempt["result"] = "editor-length-mismatch"
                        report["attempts"].append(attempt)
                        report["stop_reason"] = f"Editor accepted {actual}, not {n} characters."
                        break
                    page.screenshot(path=str(OUT / f"{n}-before.png"), animations="disabled", mask=[editor])
                    button = get_button(page)
                    if not button.is_enabled():
                        attempt["result"] = "generate-disabled"
                        report["attempts"].append(attempt)
                        report["stop_reason"] = f"Generate Speech disabled at {n} characters."
                        break
                    before = len(api_responses)
                    print(f"Submitting {n} characters (counter {counter!r})")
                    button.click(timeout=15000)
                    deadline = time.monotonic() + WAIT_SECONDS
                    response = None
                    while time.monotonic() < deadline:
                        if sign_in_visible(page):
                            report["sign_in_prompt_visible"] = True
                            attempt["result"] = "sign-in-required"
                            report["attempts"].append(attempt)
                            report["stop_reason"] = f"Sign-in/quota prompt appeared immediately at {n} characters."
                            page.screenshot(path=str(OUT / "sign-in-gate.png"), animations="disabled", mask=[editor])
                            break
                        if len(api_responses) > before:
                            response = api_responses[before]
                            break
                        page.wait_for_timeout(200)
                    if attempt["result"] == "sign-in-required":
                        break
                    if response is None:
                        attempt["result"] = "no-api-response"
                        report["attempts"].append(attempt)
                        report["stop_reason"] = f"No API response within {WAIT_SECONDS}s at {n} characters."
                        break
                    attempt["http"] = response.status
                    request = summarize_tts_request(response.request)
                    attempt["request_chars"] = request.get("text_length")
                    try:
                        parsed = inspect_json(response.body().decode("utf-8-sig", errors="replace"))
                    except Exception as exc:
                        parsed = {"parse_error": str(exc)[:200]}
                    attempt["api_code"] = parsed.get("api_code")
                    attempt["api_message"] = parsed.get("api_message")
                    attempt["audio_url"] = parsed.get("audio_url")
                    if attempt["request_chars"] != n:
                        attempt["result"] = "request-length-mismatch"
                    elif not (200 <= response.status < 300):
                        attempt["result"] = "http-error"
                    elif str(attempt["api_code"]) != "100000" or not attempt["audio_url"]:
                        attempt["result"] = "generation-rejected"
                    else:
                        attempt["result"] = "success"
                        report["highest_successful_characters"] = n
                    report["attempts"].append(attempt)
                    page.screenshot(path=str(OUT / f"{n}-after.png"), animations="disabled", mask=[editor])
                    if attempt["result"] != "success":
                        report["stop_reason"] = f"Generation failed at {n} characters ({attempt['result']})."
                        break
                    if n != LENGTHS[-1]:
                        # Reload inside the same browser context and same runner route.
                        page.goto(TARGET_URL, wait_until="domcontentloaded", timeout=60000)
                        page.wait_for_timeout(600)
                        if sign_in_visible(page):
                            report["sign_in_prompt_visible"] = True
                            report["stop_reason"] = f"Sign-in prompt appeared before the next attempt after {n} succeeded."
                            break
                        dismiss_promotion(page)
            if report["stop_reason"] is None:
                report["stop_reason"] = f"All configured attempts through {MAX_CHARS} characters succeeded."
            if report["sign_in_prompt_visible"]:
                report["interpretation"] = (
                    f"Highest confirmed successful size: {report['highest_successful_characters']}. "
                    "The next attempted size hit NoteGPT's sign-in/quota gate."
                )
            elif report["highest_successful_characters"]:
                report["interpretation"] = (
                    f"All attempted sizes through {report['highest_successful_characters']} succeeded. "
                    "This is the tested guest range, not proof of the absolute service limit."
                )
            else:
                report["interpretation"] = "No successful generation was confirmed."
        except Exception as exc:
            report["stop_reason"] = f"Automation error: {type(exc).__name__}: {str(exc)[:250]}"
            report["interpretation"] = "The ladder stopped on an automation/page error; no further sizes were attempted."
            try:
                if page.url and page.url != "about:blank":
                    page.screenshot(path=str(OUT / "error.png"), animations="disabled")
            except Exception:
                pass
        finally:
            report["finished_at_utc"] = utc_now()
            write_reports(report)
            browser.close()
    print(json.dumps(report, indent=2))
    return 1 if report["sign_in_prompt_visible"] or not report["highest_successful_characters"] or any(x["result"] != "success" for x in report["attempts"]) else 0

if __name__ == "__main__":
    raise SystemExit(main())
