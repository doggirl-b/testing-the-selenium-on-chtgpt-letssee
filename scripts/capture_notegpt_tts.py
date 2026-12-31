"""Generate NoteGPT speech through its UI and inspect the page-owned audio flow.

No second TTS API request is created. The original fetch Response is returned
untouched; only a clone is read. Audio bytes are inspected in memory and never
written to an audio file.
"""
from __future__ import annotations

import base64
import binascii
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

TARGET_URL = os.getenv("TARGET_URL", "https://notegpt.io/text-to-speech")
OUT = Path("notegpt")
PAGE_SHOT = OUT / "page.png"
INPUT_SHOT = OUT / "before-generate.png"
RESULT_SHOT = OUT / "after-generate.png"
JSON_REPORT = OUT / "latest.json"
TEXT_REPORT = OUT / "report.md"
GENERATE_TIMEOUT_MS = 60_000
MEDIA_WAIT_MS = 15_000
MAX_MEDIA_BYTES = 64 * 1024 * 1024

# A script can be supplied through NOTEGPT_INPUT_TEXT. It is kept in memory
# only and is never written into diagnostic reports or screenshots.
MAX_TEXT_CHARACTERS = 100_000
CUSTOM_INPUT_TEXT_B64 = os.getenv("NOTEGPT_INPUT_TEXT_B64")
if CUSTOM_INPUT_TEXT_B64 is not None:
    try:
        CUSTOM_INPUT_TEXT = base64.b64decode(CUSTOM_INPUT_TEXT_B64, validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError("NOTEGPT_INPUT_TEXT_B64 must be valid base64-encoded UTF-8 text.") from exc
else:
    CUSTOM_INPUT_TEXT = os.getenv("NOTEGPT_INPUT_TEXT")
TEST_TEXT_LENGTH = int(os.getenv("TEST_TEXT_LENGTH", "572"))

if not 1 <= TEST_TEXT_LENGTH <= MAX_TEXT_CHARACTERS:
    raise ValueError(f"TEST_TEXT_LENGTH must be between 1 and {MAX_TEXT_CHARACTERS}")

TEST_SENTENCE = (
    "A calm day begins. The sun is warm, the sky is blue, and the town "
    "wakes as birds sing by the trees. "
)
if len(TEST_SENTENCE) != 100:
    raise RuntimeError("The controlled test sentence must be exactly 100 characters.")


def build_test_text(target: int) -> str:
    repeats, remainder = divmod(target, len(TEST_SENTENCE))
    return TEST_SENTENCE * repeats + TEST_SENTENCE[:remainder]


SAMPLE_TEXT = CUSTOM_INPUT_TEXT if CUSTOM_INPUT_TEXT is not None else build_test_text(TEST_TEXT_LENGTH)
if not SAMPLE_TEXT.strip():
    raise ValueError("The narration text is empty.")
if len(SAMPLE_TEXT) > MAX_TEXT_CHARACTERS:
    raise ValueError(
        f"Input has {len(SAMPLE_TEXT)} characters; NoteGPT's displayed limit is "
        f"{MAX_TEXT_CHARACTERS}."
    )
IS_CUSTOM_INPUT = CUSTOM_INPUT_TEXT is not None

# Observe the site's own request at document start. The body is summarized,
# the sign value and submitted text are not stored, and the clone is read async.

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def safe_url(value: str | None) -> str | None:
    if not value:
        return None
    if str(value).startswith("blob:"):
        return "blob:[browser-local-object-url]"
    if str(value).startswith("data:"):
        return "data:[inline-data-omitted]"
    p = urlsplit(str(value))
    return f"{p.scheme}://{p.netloc}{p.path}" if p.scheme else p.path


def audio_signature(data: bytes) -> dict:
    r = {"format": "unknown", "signature": "No recognized media signature in inspected bytes.", "mp3_frames": 0, "duration_seconds": None, "sample_rate_hz": None}
    if len(data) < 4:
        return r
    if data.startswith(b"RIFF") and data[8:12] == b"WAVE":
        r.update(format="WAV", signature="RIFF/WAVE header detected")
        if len(data) >= 44:
            rate = int.from_bytes(data[28:32], "little")
            size = int.from_bytes(data[40:44], "little")
            if rate:
                r["sample_rate_hz"] = rate
                r["duration_seconds"] = round(size / rate, 3)
        return r
    for magic, name in [(b"fLaC", "FLAC"), (b"OggS", "Ogg"), (b"\x1a\x45\xdf\xa3", "WebM/Matroska")]:
        if data.startswith(magic):
            r.update(format=name, signature=f"{name} container signature detected")
            return r
    if len(data) >= 8 and data[4:8] == b"ftyp":
        r.update(format="MP4/M4A", signature="ISO media ftyp box detected")
        return r
    if data.startswith(b"ID3"):
        r.update(format="MP3 candidate", signature="ID3 metadata tag detected")
        start = 10 if len(data) >= 10 else 0
        if start == 10:
            n = ((data[6]&127)<<21)|((data[7]&127)<<14)|((data[8]&127)<<7)|(data[9]&127)
            start = min(len(data), 10+n)
    else:
        start = 0
    rates = {3:[44100,48000,32000], 2:[22050,24000,16000], 0:[11025,12000,8000]}
    b1 = [0,32,40,48,56,64,80,96,112,128,160,192,224,256,320,0]
    b2 = [0,8,16,24,32,40,48,56,64,80,96,112,128,144,160,0]
    def hdr(i):
        if i+4>len(data) or data[i]!=255 or (data[i+1]&224)!=224: return None
        v=(data[i+1]>>3)&3; layer=(data[i+1]>>1)&3; bi=(data[i+2]>>4)&15; si=(data[i+2]>>2)&3; pad=(data[i+2]>>1)&1
        if v==1 or layer!=1 or bi in (0,15) or si==3: return None
        rate=rates.get(v,[])[si]; br=(b1 if v==3 else b2)[bi]
        if not rate or not br: return None
        mpeg1=v==3
        return rate, br, int((144000 if mpeg1 else 72000)*br/rate)+pad, (1152 if mpeg1 else 576)
    first=None
    for i in range(start,min(len(data)-4,start+65536)):
        if hdr(i): first=i; break
    if first is None: return r
    h=hdr(first); pos=first; frames=0; duration=0.0
    while pos+4<=len(data) and frames<200000:
        item=hdr(pos)
        if not item:
            nxt=next((j for j in range(pos+1,min(len(data)-4,pos+2048)) if hdr(j)),None)
            if nxt is None: break
            pos=nxt; item=hdr(pos)
        if not item or pos+item[2]>len(data): break
        frames+=1; duration+=item[3]/item[0]; pos+=item[2]
    r.update(format="MP3", signature="MPEG Layer III frame sync detected", mp3_frames=frames, duration_seconds=round(duration,3), sample_rate_hz=h[0])
    return r


def inspect_json(text: str) -> dict:
    result = {"format": "unknown", "schema": [], "status_fields": {}, "audio_urls": [], "embedded_audio": [], "parse_error": None}
    try:
        payload = json.loads(text)
    except Exception as exc:
        result.update(format="non-JSON/invalid JSON", parse_error=str(exc))
        return result
    result["format"] = "JSON array" if isinstance(payload,list) else "JSON object/value"
    result["api_code"] = payload.get("code") if isinstance(payload, dict) else None
    result["api_message"] = payload.get("message") if isinstance(payload, dict) else None
    data_object = payload.get("data") if isinstance(payload, dict) else None
    result["conversation_id_present"] = bool(
        isinstance(data_object, dict) and data_object.get("conversation_id")
    )
    result["audio_file_extension"] = None
    result["audio_url"] = None
    if isinstance(data_object, dict) and isinstance(data_object.get("audio_url"), str):
        result["audio_url"] = data_object["audio_url"]
        result["audio_file_extension"] = Path(urlsplit(data_object["audio_url"]).path).suffix.lower() or None
    urls, embedded = set(), set()
    def walk(node, path="", depth=0):
        if depth>8: return
        entries = enumerate(node[:12]) if isinstance(node,list) else node.items() if isinstance(node,dict) else []
        for key,value in entries:
            key=str(key); p=f"{path}.{key}" if path else key
            if len(result["schema"])<150:
                if isinstance(value,dict): typ="object"
                elif isinstance(value,list): typ=f"array[{len(value)}]"
                elif value is None: typ="null"
                elif isinstance(value,bool): typ="boolean"
                elif isinstance(value,(int,float)): typ="number"
                elif isinstance(value,str): typ=f"string[{len(value)}]"
                else: typ=type(value).__name__
                result["schema"].append({"path":p,"type":typ})
            if isinstance(value,str):
                kl=key.lower()
                if kl in {"code","status","success","message","msg","error","task_id","job_id","duration"} and len(result["status_fields"])<40:
                    result["status_fields"][p]=value[:240]
                if re.match(r"^(https?:)?//|^/",value) and re.search(r"audio|mp3|wav|m4a|media|file|download|url|src|path|speech",kl):
                    candidate=(p,value if key.lower()=="audio_url" else safe_url(value))
                    if candidate not in urls: urls.add(candidate); result["audio_urls"].append({"path":p,"url":candidate[1]})
                if re.search(r"audio|base64|mp3|wav|media|content|binary|data",kl) and len(value)>128 and p not in embedded:
                    try:
                        enc=value.split(",",1)[1] if value.startswith("data:") and "," in value else value
                        raw=base64.b64decode(enc,validate=False)
                        if len(raw)>=128:
                            embedded.add(p); result["embedded_audio"].append({"path":p,"bytes":len(raw),"inspection":audio_signature(raw[:MAX_MEDIA_BYTES])})
                    except (ValueError,binascii.Error): pass
            elif isinstance(value,(dict,list)): walk(value,p,depth+1)
    walk(payload)
    return result



def summarize_tts_request(request) -> dict:
    """Summarize the POST body without retaining the story or signature."""
    result = {
        "method": request.method,
        "url": safe_url(request.url),
        "resource_type": request.resource_type,
        "body_keys": [],
        "text_length": None,
        "language": None,
        "lang_code": None,
        "voice_key": None,
        "settings": {},
        "sign_present": False,
        "timestamp_present": False,
    }
    try:
        body = request.post_data
        payload = json.loads(body) if body else {}
        if isinstance(payload, dict):
            result["body_keys"] = sorted(payload.keys())
            result["text_length"] = len(payload["text"]) if isinstance(payload.get("text"), str) else None
            result["language"] = payload.get("language")
            result["lang_code"] = payload.get("lang_code")
            result["voice_key"] = payload.get("voice_key")
            result["sign_present"] = bool(payload.get("sign"))
            result["timestamp_present"] = "t" in payload
            for key in ("speed", "pitch", "volume", "emotion", "voice_model_version"):
                if key in payload:
                    result["settings"][key] = payload[key]
    except Exception as exc:
        result["body_summary_error"] = str(exc)[:200]
    return result


def inspect_media_responses(responses: list) -> list[dict]:
    results=[]
    for response in responses:
        try:
            headers=response.headers; length=headers.get("content-length")
            base={"url":safe_url(response.url),"status":response.status,"content_type":headers.get("content-type"),"resource_type":response.request.resource_type}
            if length and int(length)>MAX_MEDIA_BYTES:
                results.append({**base,"bytes":int(length),"body_inspected":False,"inspection":"Skipped: content length exceeds safety cap."}); continue
            body=response.body()
            if len(body)>MAX_MEDIA_BYTES:
                results.append({**base,"bytes":len(body),"body_inspected":False,"inspection":"Skipped: body exceeds safety cap."}); continue
            results.append({**base,"bytes":len(body),"body_inspected":bool(body),"inspection":audio_signature(body[:MAX_MEDIA_BYTES])})
        except Exception as exc:
            results.append({"url":safe_url(getattr(response,"url","")),"body_inspected":False,"error":str(exc)[:240]})
    return results



def read_character_counter(page) -> str | None:
    """Read the visible N/100000-style editor counter without collecting user text."""
    return page.evaluate("""() => {
      const flat = (document.body.innerText || "").replaceAll(" ", "").replaceAll(String.fromCharCode(10), "");
      const matches = flat.match(/[0-9,]+[/][0-9,]+/g) || [];
      return matches.find(value => {
        const parts = value.replaceAll(",", "").split("/");
        return Number(parts[1]) === 100000;
      }) || matches[0] || null;
    }""")


def sign_in_prompt_visible(page) -> bool:
    """Treat NoteGPT's free-quota sign-in gate as an immediate hard failure."""
    prompt = page.get_by_text(
        re.compile(r"Sign\s*In\s+to\s+get\s+\d+\s+free\s+quotas\s+per\s+month", re.I)
    ).first
    try:
        return prompt.count() > 0 and prompt.is_visible()
    except Exception:
        return False


def visible_controls(page) -> list[dict]:
    """Return a privacy-safe inventory of visible buttons and editable controls."""
    return page.evaluate("""() => {
      const nodes = [...document.querySelectorAll('button,[role="button"],[contenteditable="true"],input,textarea')];
      return nodes.map((el, index) => {
        const r = el.getBoundingClientRect();
        const st = getComputedStyle(el);
        const visible = r.width > 0 && r.height > 0 && st.visibility !== 'hidden' && st.display !== 'none';
        return {
          index,
          tag: el.tagName.toLowerCase(),
          role: el.getAttribute('role'),
          text: el.getAttribute('contenteditable') === 'true' ? '(editable text intentionally omitted)' : (el.innerText || el.getAttribute('aria-label') || el.getAttribute('placeholder') || '').trim().slice(0, 100),
          aria_label: el.getAttribute('aria-label'),
          title: el.getAttribute('title'),
          placeholder: el.getAttribute('data-placeholder') || el.getAttribute('placeholder'),
          visible,
          disabled: Boolean(el.disabled),
          x: Math.round(r.x), y: Math.round(r.y),
          width: Math.round(r.width), height: Math.round(r.height)
        };
      }).filter(x => x.visible).slice(0, 100);
    }""")


def dismiss_promotion(page) -> dict:
    """Try accessible close controls, then the small close button on the centered promo."""
    result = {"attempted": True, "dismissed": False, "method": None, "controls_before": []}
    result["controls_before"] = visible_controls(page)

    selectors = [
        'button[aria-label*="close" i]',
        '[role="button"][aria-label*="close" i]',
        'button[title*="close" i]',
        '[data-slot*="close" i]',
        '[role="dialog"] button[aria-label]',
    ]
    for selector in selectors:
        locator = page.locator(selector)
        try:
            count = min(locator.count(), 5)
        except Exception:
            count = 0
        for index in range(count):
            candidate = locator.nth(index)
            try:
                if candidate.is_visible():
                    candidate.click(timeout=2500, force=True)
                    page.wait_for_timeout(500)
                    result["dismissed"] = True
                    result["method"] = f"selector:{selector}"
                    return result
            except Exception:
                continue

    # The observed NoteGPT promotion has a small round X at the top-right
    # corner of a centered dialog. Find a small visible button in that region.
    candidates = page.evaluate("""() => {
      const nodes = [...document.querySelectorAll('button,[role="button"]')];
      return nodes.map((el, index) => {
        const r = el.getBoundingClientRect();
        const s = getComputedStyle(el);
        return {index, x:r.x, y:r.y, w:r.width, h:r.height,
                visible:r.width>0 && r.height>0 && s.visibility!=='hidden' && s.display!=='none',
                text:(el.innerText || '').trim(),
                aria:el.getAttribute('aria-label'),
                title:el.getAttribute('title')};
      }).filter(x => x.visible && x.w <= 70 && x.h <= 70 &&
                     x.x > innerWidth * 0.58 && x.x < innerWidth * 0.82 &&
                     x.y > 100 && x.y < innerHeight * 0.65);
    }""")
    if candidates:
        target = min(
            candidates,
            key=lambda x: abs(x["x"] - page.viewport_size["width"] * 0.685)
                          + abs(x["y"] - page.viewport_size["height"] * 0.30),
        )
        try:
            page.locator('button,[role="button"]').nth(target["index"]).click(
                timeout=3000, force=True
            )
            page.wait_for_timeout(500)
            result["dismissed"] = True
            result["method"] = "centered-promo-small-close-button"
            return result
        except Exception:
            pass

    try:
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
        result["method"] = "Escape"
        # Mark as dismissed only if the promo dialog/overlay visibly changed.
        result["dismissed"] = len(visible_controls(page)) != len(result["controls_before"])
    except Exception:
        pass

    return result


def write_reports(data: dict) -> None:
    OUT.mkdir(parents=True,exist_ok=True)
    JSON_REPORT.write_text(json.dumps(data,indent=2)+"\n",encoding="utf-8")
    req=data.get("generation_request",{})
    resp=data.get("generation_response",{})
    audio_url=resp.get("audio_url")
    lines=[
        "# NoteGPT Text-to-Speech diagnostic", "",
        f"- Captured: \x60{data.get('captured_at_utc')}\x60",
        f"- Submitted input: {data.get('sample_text_length', 0)} characters / {data.get('sample_word_count', 0)} whitespace-separated words",
        f"- UI counter after fill: {data.get('input_preflight', {}).get('character_counter') or 'not detected'}",
        f"- Generation request matched: \x60{req.get('matched',False)}\x60",
        f"- Request: \x60{req.get('method','?')} {req.get('url','')}\x60 ({req.get('resource_type','unknown')})",
        f"- HTTP status: \x60{resp.get('status','not received')}\x60",
        f"- Response type: \x60{resp.get('content_type','unknown')}\x60",
        f"- API application code/message: \x60{resp.get('api_code','n/a')}\x60 / \x60{resp.get('api_message','n/a')}\x60",
        f"- Returned audio extension: \x60{resp.get('audio_file_extension','unknown')}\x60",
        f"- Conversation ID present: \x60{resp.get('conversation_id_present',False)}\x60 (value omitted)",
        f"- Audio URL: {audio_url or 'not present in response'}",
        f"- Audio URL candidates: \x60{len(resp.get('audio_urls',[]))}\x60",
        f"- Embedded audio candidates: \x60{len(resp.get('embedded_audio',[]))}\x60",
        f"- Generated-success notice visible: \x60{data.get('generated_success_notice_visible','not checked')}\x60",
        f"- Audio player UI visible: \x60{data.get('audio_player_ui_visible','not checked')}\x60",
        f"- Follow-up media responses: \x60{len(data.get('media_responses',[]))}\x60",
        f"- Audio player elements: \x60{len(data.get('audio_elements',[]))}\x60", "",
        "## Interpretation", "", data.get("conclusion","No conclusion available."), "", "## Notes", "",
    ]
    lines += [f"- {n}" for n in data.get("notes",[])]
    lines += ["", "## Privacy / capture behavior", "",
        "- Story text and request signature value are not saved.",
        "- No second TTS generation request is made.",
        "- The request was observed at the browser network layer, covering Fetch and XHR.",
        "- No audio file is saved; response/media bytes are inspected temporarily in memory.",
        "- The returned audio URL is included because it is the requested output."]
    TEXT_REPORT.write_text("\n".join(lines)+"\n",encoding="utf-8")


def main() -> int:
    OUT.mkdir(parents=True,exist_ok=True)
    data={
        "report_version":"1.1.0", "requested_url":TARGET_URL,
        "browser":"Chromium (headless)",
        "capture_method":"UI action + Playwright network response event for POST /api/v2/tts/generate + media response/player inspection",
        "captured_at_utc":utc_now(), "sample_text_length":len(SAMPLE_TEXT), "sample_word_count":len(SAMPLE_TEXT.split()), "declared_ui_limit":MAX_TEXT_CHARACTERS, "input_source":"manual workflow input" if IS_CUSTOM_INPUT else "synthetic local sample",
        "privacy":{"text_saved":False,"sign_value_saved":False,"query_parameters_saved":False,"audio_file_saved":False},
        "screenshots":{"page":str(PAGE_SHOT),"before_generate":str(INPUT_SHOT),"after_generate":str(RESULT_SHOT)}, "notes":[],
    }
    media_responses=[]; failed_media=[]; tts_api_responses=[]
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        page=browser.new_page(viewport={"width":1440,"height":1200},locale="en-US",color_scheme="light")
        def on_response(response):
            try:
                ct=response.headers.get("content-type","").lower(); path=urlsplit(response.url).path.lower()
                if path == "/api/v2/tts/generate" and response.request.method.upper() == "POST":
                    tts_api_responses.append(response)
                if ct.startswith("audio/") or response.request.resource_type=="media" or re.search(r"\.(mp3|wav|m4a|aac|ogg|opus|flac)$",path):
                    media_responses.append(response)
            except Exception: pass
        def on_failed(request):
            try:
                path=urlsplit(request.url).path.lower()
                if request.resource_type=="media" or re.search(r"\.(mp3|wav|m4a|aac|ogg|opus|flac)$",path):
                    failed_media.append({"url":safe_url(request.url),"resource_type":request.resource_type,"failure":request.failure})
            except Exception: pass
        page.on("response",on_response); page.on("requestfailed",on_failed)
        try:
            print(f"Opening {TARGET_URL}")
            page_response=page.goto(TARGET_URL,wait_until="domcontentloaded",timeout=60_000)
            data["page"]={"final_url":safe_url(page.url),"title":page.title(),"http_status":page_response.status if page_response else None}
            page.wait_for_timeout(2000)
            page.screenshot(path=str(PAGE_SHOT),full_page=False,animations="disabled")
            data["promotion_overlay"] = dismiss_promotion(page)
            page.wait_for_timeout(1000)
            page.screenshot(path=str(PAGE_SHOT),full_page=False,animations="disabled")

            editor=page.locator('[contenteditable="true"][data-placeholder="Input or paste text to generate a speech."]').first
            try:
                editor.wait_for(state="visible",timeout=30_000)
            except PlaywrightTimeoutError:
                text_tab = page.get_by_role("tab", name=re.compile(r"^Text$", re.I)).first
                if text_tab.count() and text_tab.is_visible():
                    text_tab.click(timeout=5000)
                editor = page.locator('[contenteditable="true"][data-placeholder*="paste text"]').first
                editor.wait_for(state="visible",timeout=30_000)

            editor.scroll_into_view_if_needed(timeout=10_000)
            editor.fill(SAMPLE_TEXT)
            page.wait_for_timeout(1200)
            actual_editor_length = editor.evaluate("(el) => (el.textContent || '').length")
            counter_text = read_character_counter(page)
            data["input_preflight"] = {
                "target_characters": len(SAMPLE_TEXT),
                "editor_text_characters": actual_editor_length,
                "whitespace_separated_word_count": len(SAMPLE_TEXT.split()),
                "character_counter": counter_text,
                "ascii_only": SAMPLE_TEXT.isascii(),
                "matches_requested_length": actual_editor_length == len(SAMPLE_TEXT),
            }
            print(
                f"Editor preflight: {actual_editor_length}/{MAX_TEXT_CHARACTERS} characters; "
                f"{len(SAMPLE_TEXT.split())} whitespace-separated words; counter={counter_text!r}"
            )
            if actual_editor_length != len(SAMPLE_TEXT):
                raise RuntimeError(
                    f"Editor accepted {actual_editor_length} characters, not the requested {len(SAMPLE_TEXT)}; "
                    "generation was not submitted."
                )
            page.screenshot(path=str(INPUT_SHOT),full_page=False,animations="disabled",mask=[editor])

            button=page.locator("button").filter(has_text=re.compile(r"Generate\s*Speech", re.I)).first
            try:
                button.wait_for(state="visible",timeout=20_000)
            except PlaywrightTimeoutError:
                label = page.get_by_text(re.compile(r"Generate\s*Speech", re.I)).first
                if label.count():
                    button = label.locator("xpath=ancestor::button[1]")
                    button.wait_for(state="visible",timeout=10_000)
                else:
                    data["visible_controls_at_failure"] = visible_controls(page)
                    raise RuntimeError(
                        "Generate Speech control was not visible after dismissing the promotion and filling the editor. "
                        + json.dumps(data["visible_controls_at_failure"][:30])
                    )

            button.scroll_into_view_if_needed(timeout=10_000)
            if not button.is_enabled():
                data["visible_controls_at_failure"] = visible_controls(page)
                raise RuntimeError(
                    "Generate Speech is disabled after text entry. Visible controls: "
                    + json.dumps(data["visible_controls_at_failure"][:30])
                )
            print("Clicking Generate Speech; waiting for the browser POST response (Fetch or XHR)…")
            response_start = len(tts_api_responses)
            button.click(timeout=20_000)
            deadline = time.monotonic() + 60
            api_response = None
            while time.monotonic() < deadline:
                if sign_in_prompt_visible(page):
                    data["sign_in_prompt_visible"] = True
                    data["conclusion"] = (
                        "NoteGPT displayed its sign-in/free-quota prompt immediately after Generate Speech. "
                        "This attempt is a failure; the workflow stopped without waiting for an API timeout."
                    )
                    raise RuntimeError("NoteGPT sign-in/free-quota prompt appeared; stopping immediately.")
                if len(tts_api_responses) > response_start:
                    api_response = tts_api_responses[response_start]
                    break
                page.wait_for_timeout(200)
            if api_response is None:
                raise TimeoutError(
                    "No NoteGPT generation response arrived within 60 seconds, and no sign-in prompt was visible."
                )
            response_bytes = api_response.body()
            raw_body = response_bytes.decode("utf-8-sig", errors="replace")

            capture = {
                "request": summarize_tts_request(api_response.request),
                "started_at": None,
                "response_at": utc_now(),
                "finished_at": utc_now(),
                "status": api_response.status,
                "status_text": api_response.status_text,
                "ok": api_response.ok,
                "content_type": api_response.headers.get("content-type"),
                "content_length": api_response.headers.get("content-length"),
                "body": raw_body,
                "body_bytes": len(response_bytes),
                "done": True,
                "observer": "Playwright network response event (captures Fetch and XHR)",
            }
            if capture["request"].get("text_length") != len(SAMPLE_TEXT):
                data["notes"].append(
                    f"Request body text length was {capture['request'].get('text_length')}, "
                    f"expected {len(SAMPLE_TEXT)}."
                )

            # The API response is the primary success signal. NoteGPT may use
            # a custom modal player without a standard <audio> element.
            success_notice = page.get_by_text(
                re.compile(r"Generated\s+Successfully", re.I)
            ).first
            try:
                success_notice.wait_for(state="visible", timeout=8_000)
                data["generated_success_notice_visible"] = True
            except PlaywrightTimeoutError:
                data["generated_success_notice_visible"] = False
                data["notes"].append(
                    "The API response arrived, but no visible 'Generated Successfully' notice was found."
                )

            data["audio_player_ui_visible"] = bool(
                page.get_by_text(re.compile(r"Download\s+now", re.I)).count()
                or page.locator("audio,video").count()
            )
            page.wait_for_timeout(2500)
            result_masks = [editor]
            try:
                preview_text = page.get_by_text(re.compile(re.escape(SAMPLE_TEXT[:48]), re.I)).first
                if preview_text.is_visible():
                    result_masks.append(preview_text)
            except Exception:
                pass
            page.screenshot(path=str(RESULT_SHOT),full_page=False,animations="disabled",mask=result_masks)

            raw=capture.get("body") or ""
            ct=(capture.get("content_type") or "").lower()
            response={"status":capture.get("status"),"status_text":capture.get("status_text"),"ok":capture.get("ok"),"content_type":capture.get("content_type"),"content_length_header":capture.get("content_length"),"body_bytes":capture.get("body_bytes",len(raw.encode())),"clone_error":capture.get("clone_error"),"fetch_error":capture.get("fetch_error"),"audio_urls":[],"embedded_audio":[],"schema":[],"status_fields":{},"parse_error":None}
            if ct.startswith("audio/"):
                response.update(format="direct media response",embedded_audio=[{"path":"(generation response body)","bytes":len(raw.encode()),"inspection":audio_signature(raw.encode()[:MAX_MEDIA_BYTES])}])
            elif raw:
                body_sig=audio_signature(raw.encode("utf-8")[:MAX_MEDIA_BYTES])
                if body_sig["format"]!="unknown":
                    response.update(format="direct media response",embedded_audio=[{"path":"(generation response body)","bytes":len(raw.encode("utf-8")),"inspection":body_sig}])
                else:
                    response.update(inspect_json(raw))
            else: response["format"]="empty response body"
            capture.pop("body",None)  # never persist raw response content
            audio_elements=page.evaluate("""() => [...document.querySelectorAll('audio,video')].map((e,i)=>({index:i,tag:e.tagName.toLowerCase(),src:e.getAttribute('src'),current_src:e.currentSrc||null,ready_state:e.readyState,network_state:e.networkState,duration_seconds:Number.isFinite(e.duration)?Number(e.duration.toFixed(3)):null,current_time_seconds:Number.isFinite(e.currentTime)?Number(e.currentTime.toFixed(3)):null,paused:e.paused,ended:e.ended,error_code:e.error?e.error.code:null}))""")
            for e in audio_elements: e["src"]=safe_url(e.get("src")); e["current_src"]=safe_url(e.get("current_src"))
            blobs=page.evaluate("() => (window.__ngDiagBlobs||[]).map(x=>({...x}))")
            resources=page.evaluate("""() => performance.getEntriesByType('resource').filter(e=>/audio|media|mp3|wav|m4a|aac|ogg|opus|flac|speech|tts/i.test(e.name)||e.initiatorType==='media').slice(-50).map(e=>({url:(()=>{try{const u=new URL(e.name);return u.origin+u.pathname}catch(_){return e.name.split('?')[0]}})(),initiator:e.initiatorType||null,transfer_bytes:e.transferSize||e.encodedBodySize||0,duration_ms:Number(e.duration.toFixed(1))}))""")
            checked_media=inspect_media_responses(media_responses)
            data["generation_request"]={"matched":True,**(capture.get("request") or {}),"started_at":capture.get("started_at"),"response_at":capture.get("response_at"),"finished_at":capture.get("finished_at"),"done":capture.get("done")}
            data["generation_response"]=response; data["audio_elements"]=audio_elements; data["audio_blobs"]=blobs
            data["visible_controls_after_generation"] = visible_controls(page)
            data["media_responses"]=checked_media; data["media_resource_entries"]=resources; data["failed_media_requests"]=failed_media
            data["notes"] += [
                "Speech generation was triggered by filling the visible editor and clicking Generate Speech.",
                "Playwright observed the page-owned POST /api/v2/tts/generate response at the network layer, capturing either Fetch or XMLHttpRequest without creating a second request.",
                "The exact story text and sign value were excluded from the report; URL query parameters were removed.",
                "NoteGPT success envelopes are checked for data.audio_url; code 100000 with an audio_url is sufficient evidence that speech generation succeeded.",
                "The WAV URL is stored in the diagnostic report so it can be opened directly even when NoteGPT uses a custom modal player or does not expose a standard audio element.",
                "No audio file was created. Any response/media bytes inspected stayed temporarily in memory.",
            ]
            audio_evidence=bool((str(response.get("api_code")) == "100000" and response.get("audio_url")) or response["embedded_audio"] or checked_media or blobs or any(x.get("src") or x.get("current_src") or x.get("duration_seconds") is not None for x in audio_elements))
            if capture.get("fetch_error"): conclusion=f"The page-owned generation fetch failed before an HTTP response: {capture['fetch_error']}"
            elif not capture.get("ok"): conclusion=f"NoteGPT's generation endpoint returned HTTP {capture.get('status')}; generation did not report success."
            elif response.get("api_code") == 100000 and response.get("audio_url"): conclusion=f"NoteGPT generation succeeded (code {response.get('api_code')}, message {response.get('api_message')}); its generated WAV URL was returned. The audio URL is recorded below. A player/media request is supplementary evidence, not a condition for success."
            elif response["embedded_audio"]: conclusion="Audio-like bytes or base64 audio were found in the generation response itself; their structure was inspected in memory."
            elif response["audio_urls"] and checked_media: conclusion="NoteGPT returned an audio URL in its generation JSON and the browser subsequently fetched a media response. The media body was inspected in memory; no audio file was saved."
            elif response["audio_urls"] and audio_elements: conclusion="NoteGPT returned an audio URL and the page exposed an audio player/source. The generation-to-player path is established, though a media response body may not have been captured in this run."
            elif response["audio_urls"]: conclusion=f"NoteGPT returned an audio URL in the generation JSON (application code {response.get('api_code')}, message {response.get('api_message')}, file type {response.get('audio_file_extension')}). The service-side audio address is established; this run did not yet confirm a corresponding browser media fetch or assigned player source."
            elif checked_media or blobs: conclusion="Follow-up audio media or an audio Blob was observed after generation. Its MIME type, size, and recognizable signature were inspected in memory."
            elif any(x.get("src") or x.get("current_src") or x.get("duration_seconds") is not None for x in audio_elements): conclusion="The page's audio player has a source or duration, confirming that NoteGPT associated media with its player; no media body was available for signature inspection."
            else: conclusion="The generation endpoint responded successfully, but this run did not establish how the resulting audio is delivered to the player."
            data["conclusion"]=conclusion
            if response.get("parse_error"): data["notes"].append("The generation response was not valid JSON; see the recorded content type and parse error.")
            if not audio_evidence: data["notes"].append("No embedded audio, audio URL, audio Blob, media response, or player source was detected in the observation window.")
            data["captured_at_utc"]=utc_now(); write_reports(data); print(json.dumps(data,indent=2))
            if not capture.get("ok"):
                raise RuntimeError(f"NoteGPT generation returned HTTP {capture.get('status')}")
            if str(response.get("api_code")) != "100000" or not response.get("audio_url"):
                raise RuntimeError(
                    "The submitted narration did not receive NoteGPT's success code "
                    "100000 together with data.audio_url. Check the recorded API code/message; "
                    "the UI accepting the text alone is not proof of successful generation."
                )
            if capture["request"].get("text_length") != len(SAMPLE_TEXT):
                raise RuntimeError("The browser request did not contain the full requested test text.")
            return 0
        except Exception as exc:
            data["error"]=str(exc); data["captured_at_utc"]=utc_now()
            try:
                data["sign_in_prompt_visible"] = bool(
                    page.get_by_text(re.compile(r"Sign In to get", re.I)).count()
                ) if page.url and page.url != "about:blank" else False
            except Exception:
                data["sign_in_prompt_visible"] = False
            if data.get("sign_in_prompt_visible"):
                data["conclusion"] = (
                    "NoteGPT displayed a sign-in prompt before the generation request was sent. "
                    "No audio URL was returned in this run; sign-in is required for this input/session."
                )
            try:
                if page.url and page.url!="about:blank":
                    exception_masks = []
                    try:
                        exception_editor = page.locator('[contenteditable="true"]').first
                        if exception_editor.count():
                            exception_masks.append(exception_editor)
                        preview = page.get_by_text(re.compile(re.escape(SAMPLE_TEXT[:48]), re.I)).first
                        if preview.count() and preview.is_visible():
                            exception_masks.append(preview)
                    except Exception:
                        pass
                    page.screenshot(
                        path=str(RESULT_SHOT), full_page=False,
                        animations="disabled", mask=exception_masks
                    )
                if tts_api_responses and "generation_request" not in data:
                    last_response = tts_api_responses[-1]
                    data["generation_request"] = {"matched": True, **summarize_tts_request(last_response.request)}
                    data["generation_response"] = {"status": last_response.status, "ok": last_response.ok, "content_type": last_response.headers.get("content-type"), "response_observer": "Playwright network response event", "raw_body_saved": False}
                data.setdefault("conclusion","Workflow stopped before a complete diagnostic report was produced.")
                write_reports(data)
            except Exception as save_error: print(f"Could not save partial report: {save_error}",file=sys.stderr)
            print(f"NoteGPT capture failed: {exc}",file=sys.stderr); raise
        finally:
            browser.close()


if __name__ == "__main__":
    raise SystemExit(main())
