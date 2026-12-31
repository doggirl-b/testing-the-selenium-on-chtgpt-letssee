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
GENERATE_TIMEOUT_MS = 180_000
MEDIA_WAIT_MS = 15_000
MAX_MEDIA_BYTES = 64 * 1024 * 1024

# This is the story excerpt included in the user's observed NoteGPT request.
# Its content is entered in the UI but is never written to the report.
SAMPLE_TEXT = (
    "In a quiet little town, there lived a boy named Leo who did something "
    "very unusual—he collected clouds. Every morning, he would climb to the "
    "top of Windy Hill with his soft, silver net, looking for clouds that had "
    "just floated into town.\n\n"
    "Leo didn't just catch any cloud. He looked for the shy ones that hid "
    "behind tall mountains, the giggling ones that raced across the sky, "
    "and the sleepy ones that drifted slowly over the rooftops. Each cloud "
    "had a personality. Some whispered secrets when he held them close, "
    "while others shimmered like tiny pieces of silver sunlight."
)

# Observe the site's own request at document start. The body is summarized,
# the sign value and submitted text are not stored, and the clone is read async.
FETCH_HOOK = r"""
(() => {
  if (window.__ngDiagInstalled) return;
  window.__ngDiagInstalled = true;
  window.__ngDiagCaptures = [];
  window.__ngDiagBlobs = [];
  const nativeFetch = window.fetch;
  const cleanUrl = v => { try { const u = new URL(v, location.href); return u.origin + u.pathname; } catch (_) { return String(v || '').split('?')[0]; } };
  const summary = (input, init) => {
    const raw = typeof input === 'string' ? input : (input && input.url) || '';
    const body = init && init.body;
    const out = { method: String((init && init.method) || (input && input.method) || 'GET').toUpperCase(), url: cleanUrl(raw), body_keys: [], text_length: null, language: null, lang_code: null, voice_key: null, settings: {}, sign_present: false, timestamp_present: false, credentials: (init && init.credentials) || null };
    if (typeof body === 'string') {
      try {
        const p = JSON.parse(body);
        out.body_keys = Object.keys(p).sort();
        out.text_length = typeof p.text === 'string' ? p.text.length : null;
        out.language = p.language || null; out.lang_code = p.lang_code || null;
        out.voice_key = p.voice_key || null; out.sign_present = Boolean(p.sign); out.timestamp_present = p.t !== undefined;
        for (const k of ['speed','pitch','volume','emotion','voice_model_version']) if (p[k] !== undefined) out.settings[k] = p[k];
      } catch (_) { out.body_keys = ['(non-JSON request body)']; }
    }
    return out;
  };
  window.fetch = function (...args) {
    const input = args[0], init = args[1] || {};
    const raw = typeof input === 'string' ? input : (input && input.url) || '';
    let path = ''; try { path = new URL(raw, location.href).pathname; } catch (_) {}
    const method = String(init.method || (input && input.method) || 'GET').toUpperCase();
    if (path !== '/api/v2/tts/generate' || method !== 'POST') return nativeFetch.apply(this, args);
    const c = { request: summary(input, init), started_at: new Date().toISOString(), status: null, status_text: null, ok: false, content_type: null, content_length: null, body: null, body_bytes: 0, clone_error: null, fetch_error: null, done: false };
    window.__ngDiagCaptures.push(c);
    return nativeFetch.apply(this, args).then(response => {
      c.status = response.status; c.status_text = response.statusText; c.ok = response.ok;
      c.content_type = response.headers.get('content-type'); c.content_length = response.headers.get('content-length');
      c.response_at = new Date().toISOString();
      (async () => { try { c.body = await response.clone().text(); c.body_bytes = new TextEncoder().encode(c.body).length; }
        catch (e) { c.clone_error = String(e); }
        finally { c.finished_at = new Date().toISOString(); c.done = true; } })();
      return response;
    }, error => { c.fetch_error = String(error); c.finished_at = new Date().toISOString(); c.done = true; throw error; });
  };
  const originalCreate = URL.createObjectURL.bind(URL);
  URL.createObjectURL = function (obj) {
    const url = originalCreate(obj);
    if (obj instanceof Blob && /^audio\//i.test(obj.type || '')) {
      const item = { mime_type: obj.type, size: obj.size, created_at: new Date().toISOString(), signature: null, error: null };
      window.__ngDiagBlobs.push(item);
      obj.slice(0, 4096).arrayBuffer().then(b => {
        const x = new Uint8Array(b), ascii = (a,z) => String.fromCharCode(...x.slice(a,z));
        if (x.length >= 12 && ascii(0,4)==='RIFF' && ascii(8,12)==='WAVE') item.signature='WAV/RIFF';
        else if (ascii(0,4)==='fLaC') item.signature='FLAC';
        else if (ascii(0,4)==='OggS') item.signature='Ogg';
        else if (x.length>=8 && ascii(4,8)==='ftyp') item.signature='MP4/M4A';
        else if (ascii(0,3)==='ID3') item.signature='MP3/ID3';
        else if (x.length>=2 && x[0]===255 && (x[1]&224)===224) item.signature='MPEG sync candidate';
        else item.signature='unknown audio signature';
      }).catch(e => item.error=String(e));
    }
    return url;
  };
})();
"""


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
                    candidate=(p,safe_url(value))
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


def write_reports(data: dict) -> None:
    OUT.mkdir(parents=True,exist_ok=True)
    JSON_REPORT.write_text(json.dumps(data,indent=2)+"\n",encoding="utf-8")
    req=data.get("generation_request",{}); resp=data.get("generation_response",{})
    lines=[
        "# NoteGPT Text-to-Speech diagnostic", "",
        f"- Captured: \x60{data.get('captured_at_utc')}\x60",
        f"- Generation request matched: \x60{req.get('matched',False)}\x60",
        f"- Request: \x60{req.get('method','?')} {req.get('url','')}\x60",
        f"- HTTP status: \x60{resp.get('status','not received')}\x60",
        f"- Response type: \x60{resp.get('content_type','unknown')}\x60",
        f"- Audio URL candidates: \x60{len(resp.get('audio_urls',[]))}\x60",
        f"- Embedded audio candidates: \x60{len(resp.get('embedded_audio',[]))}\x60",
        f"- Follow-up media responses: \x60{len(data.get('media_responses',[]))}\x60",
        f"- Audio player elements: \x60{len(data.get('audio_elements',[]))}\x60", "",
        "## Interpretation", "", data.get("conclusion","No conclusion available."), "", "## Notes", "",
    ]
    lines += [f"- {n}" for n in data.get("notes",[])]
    lines += ["", "## Privacy / capture behavior", "",
        "- Story text and request signature value are not saved.",
        "- No second TTS generation request is made.",
        "- Original page response is returned unchanged.",
        "- Audio bytes are inspected temporarily in memory and are not saved as a file.",
        "- Query parameters are stripped from saved URLs."]
    TEXT_REPORT.write_text("\n".join(lines)+"\n",encoding="utf-8")


def main() -> int:
    OUT.mkdir(parents=True,exist_ok=True)
    data={
        "report_version":"1.0.0", "requested_url":TARGET_URL,
        "browser":"Chromium (headless)",
        "capture_method":"UI action + document-start fetch clone observer + media response/player inspection",
        "captured_at_utc":utc_now(), "sample_text_length":len(SAMPLE_TEXT),
        "privacy":{"text_saved":False,"sign_value_saved":False,"query_parameters_saved":False,"audio_file_saved":False},
        "screenshots":{"page":str(PAGE_SHOT),"before_generate":str(INPUT_SHOT),"after_generate":str(RESULT_SHOT)}, "notes":[],
    }
    media_responses=[]; failed_media=[]
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        page=browser.new_page(viewport={"width":1440,"height":1200},locale="en-US",color_scheme="light")
        page.add_init_script(script=FETCH_HOOK)
        def on_response(response):
            try:
                ct=response.headers.get("content-type","").lower(); path=urlsplit(response.url).path.lower()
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
            page.screenshot(path=str(PAGE_SHOT),full_page=True,animations="disabled")
            editor=page.locator('[contenteditable="true"][data-placeholder="Input or paste text to generate a speech."]').first
            editor.wait_for(state="visible",timeout=60_000)
            editor.fill(SAMPLE_TEXT)
            page.wait_for_timeout(500)
            page.screenshot(path=str(INPUT_SHOT),full_page=True,animations="disabled")
            button=page.get_by_role("button",name="Generate Speech",exact=True).first
            button.wait_for(state="visible",timeout=30_000)
            if not button.is_enabled(): raise RuntimeError("Generate Speech is disabled after text entry.")
            prior=page.evaluate("() => (window.__ngDiagCaptures || []).length")
            print("Clicking Generate Speech in NoteGPT UI…")
            button.click(timeout=20_000)
            page.wait_for_function("""n => { const a=window.__ngDiagCaptures||[]; return a.length>n && a[a.length-1].done===true; }""",arg=prior,timeout=GENERATE_TIMEOUT_MS)
            capture=page.evaluate("""() => { const a=window.__ngDiagCaptures||[]; if(!a.length)return null; const c=a[a.length-1]; return {request:c.request,started_at:c.started_at,response_at:c.response_at,finished_at:c.finished_at,status:c.status,status_text:c.status_text,ok:c.ok,content_type:c.content_type,content_length:c.content_length,body:c.body,body_bytes:c.body_bytes,clone_error:c.clone_error,fetch_error:c.fetch_error,done:c.done}; }""")
            if not capture: raise RuntimeError("No matching POST /api/v2/tts/generate was captured.")
            try:
                page.wait_for_function("""() => [...document.querySelectorAll('audio,video')].some(e => Boolean(e.currentSrc||e.getAttribute('src')) || e.readyState>=1)""",timeout=MEDIA_WAIT_MS)
            except PlaywrightTimeoutError:
                data["notes"].append("No audio player source or loaded media metadata appeared during the media-settle window.")
            page.wait_for_timeout(1500)
            page.screenshot(path=str(RESULT_SHOT),full_page=True,animations="disabled")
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
            data["media_responses"]=checked_media; data["media_resource_entries"]=resources; data["failed_media_requests"]=failed_media
            data["notes"] += [
                "Speech generation was triggered by filling the visible editor and clicking Generate Speech.",
                "The page-owned POST /api/v2/tts/generate response was cloned and read in the background; its original Response was returned unchanged.",
                "The exact story text and sign value were excluded from the report; URL query parameters were removed.",
                "No audio file was created. Any response/media bytes inspected stayed temporarily in memory.",
            ]
            audio_evidence=bool(response["embedded_audio"] or checked_media or blobs or any(x.get("src") or x.get("current_src") or x.get("duration_seconds") is not None for x in audio_elements))
            if capture.get("fetch_error"): conclusion=f"The page-owned generation fetch failed before an HTTP response: {capture['fetch_error']}"
            elif not capture.get("ok"): conclusion=f"NoteGPT's generation endpoint returned HTTP {capture.get('status')}; generation did not report success."
            elif response["embedded_audio"]: conclusion="Audio-like bytes or base64 audio were found in the generation response itself; their structure was inspected in memory."
            elif response["audio_urls"] and (checked_media or audio_elements): conclusion="The JSON response contains an audio URL candidate and follow-up media/player evidence was observed. The audio delivery path is established."
            elif response["audio_urls"]: conclusion="The generation JSON exposed a candidate audio URL, but no follow-up media request or player source confirmed that the page consumed it. The delivery path is not yet fully established."
            elif checked_media or blobs: conclusion="Follow-up audio media or an audio Blob was observed after generation. Its MIME type, size, and recognizable signature were inspected in memory."
            elif any(x.get("src") or x.get("current_src") or x.get("duration_seconds") is not None for x in audio_elements): conclusion="The page's audio player has a source or duration, confirming that NoteGPT associated media with its player; no media body was available for signature inspection."
            else: conclusion="The generation endpoint responded successfully, but this run did not establish how the resulting audio is delivered to the player."
            data["conclusion"]=conclusion
            if response.get("parse_error"): data["notes"].append("The generation response was not valid JSON; see the recorded content type and parse error.")
            if not audio_evidence: data["notes"].append("No embedded audio, audio URL, audio Blob, media response, or player source was detected in the observation window.")
            data["captured_at_utc"]=utc_now(); write_reports(data); print(json.dumps(data,indent=2))
            if not capture.get("ok"): raise RuntimeError(f"NoteGPT generation returned HTTP {capture.get('status')}")
            return 0 if audio_evidence else 2
        except Exception as exc:
            data["error"]=str(exc); data["captured_at_utc"]=utc_now()
            try:
                if page.url and page.url!="about:blank": page.screenshot(path=str(RESULT_SHOT),full_page=True,animations="disabled")
                if "generation_request" not in data:
                    found=page.evaluate("() => window.__ngDiagCaptures||[]")
                    if found:
                        c=found[-1]; data["generation_request"]={"matched":True,**(c.get("request") or {}),"done":c.get("done")}
                        data["generation_response"]={"status":c.get("status"),"ok":c.get("ok"),"content_type":c.get("content_type"),"body_bytes":c.get("body_bytes"),"clone_error":c.get("clone_error"),"fetch_error":c.get("fetch_error"),"raw_body_saved":False}
                data.setdefault("conclusion","Workflow stopped before a complete diagnostic report was produced.")
                write_reports(data)
            except Exception as save_error: print(f"Could not save partial report: {save_error}",file=sys.stderr)
            print(f"NoteGPT capture failed: {exc}",file=sys.stderr); raise
        finally:
            browser.close()


if __name__ == "__main__":
    raise SystemExit(main())
