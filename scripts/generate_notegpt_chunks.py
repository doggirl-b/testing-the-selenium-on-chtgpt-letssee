from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

SOURCE = Path("notegpt/source_script.txt")
OUT = Path("notegpt/chunked")
CAPTURE_SCRIPT = Path("scripts/capture_notegpt_tts.py")
CHUNK_LIMIT = int(os.getenv("NOTEGPT_CHUNK_LIMIT", "520"))
MAX_ATTEMPTS = int(os.getenv("NOTEGPT_MAX_ATTEMPTS", "3"))
RETRY_DELAYS = (15, 30)
TOTAL_CHUNKS = 0


def normalize_text(text: str) -> str:
    # The source contains visual line wraps, not intentional pauses.
    return " ".join(text.split())


def split_into_chunks(text: str, limit: int) -> list[str]:
    if limit < 100:
        raise ValueError("NOTEGPT_CHUNK_LIMIT must be at least 100 characters.")

    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    chunks: list[str] = []
    current = ""

    for sentence in sentences:
        if len(sentence) > limit:
            # A long sentence is broken only at word boundaries.
            for word in sentence.split():
                candidate = f"{current} {word}".strip()
                if len(candidate) <= limit:
                    current = candidate
                else:
                    if current:
                        chunks.append(current)
                    if len(word) > limit:
                        raise ValueError("A single token exceeds the configured chunk limit.")
                    current = word
            continue

        candidate = f"{current} {sentence}".strip()
        if len(candidate) <= limit:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = sentence

    if current:
        chunks.append(current)

    if not chunks or "".join(chunks).replace(" ", "") == "":
        raise ValueError("The source script produced no text chunks.")
    if any(len(chunk) > limit for chunk in chunks):
        raise RuntimeError("Chunker produced a chunk above the configured limit.")
    return chunks


def run_json_command(args: list[str]) -> dict[str, Any]:
    proc = subprocess.run(args, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"Command failed ({proc.returncode}): {' '.join(args)}\n"
            f"{proc.stderr[-3000:]}"
        )
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Command returned invalid JSON: {' '.join(args)}") from exc


def probe_audio(path: Path) -> dict[str, Any]:
    result = run_json_command([
        "ffprobe", "-v", "error", "-select_streams", "a:0",
        "-show_entries", "stream=codec_name,sample_rate,channels:format=duration,format_name",
        "-of", "json", str(path),
    ])
    streams = result.get("streams") or []
    if not streams:
        raise RuntimeError(f"No audio stream detected in {path.name}.")
    stream = streams[0]
    fmt = result.get("format") or {}
    try:
        duration = float(fmt.get("duration"))
    except (TypeError, ValueError):
        duration = None
    return {
        "codec": stream.get("codec_name"),
        "sample_rate": stream.get("sample_rate"),
        "channels": stream.get("channels"),
        "duration_seconds": round(duration, 3) if duration is not None else None,
        "format": fmt.get("format_name"),
        "size_bytes": path.stat().st_size,
    }


def download_audio(url: str, destination: Path) -> dict[str, Any]:
    if not url.startswith("https://"):
        raise RuntimeError("The generated audio URL was not HTTPS.")

    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; NoteGPTAudioWorkflow/1.0)",
            "Accept": "audio/wav,audio/*,*/*",
            "Referer": "https://notegpt.io/",
        },
    )
    last_error: Exception | None = None

    for attempt in range(1, 4):
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                status = response.status
                if status not in (200, 206):
                    raise RuntimeError(f"Audio download returned HTTP {status}.")
                data = response.read(150 * 1024 * 1024 + 1)
                if not data:
                    raise RuntimeError("Audio download returned an empty file.")
                if len(data) > 150 * 1024 * 1024:
                    raise RuntimeError("Downloaded audio exceeded the 150 MB safety cap.")

                temporary = destination.with_suffix(destination.suffix + ".part")
                temporary.parent.mkdir(parents=True, exist_ok=True)
                temporary.write_bytes(data)
                try:
                    details = probe_audio(temporary)
                except Exception:
                    temporary.unlink(missing_ok=True)
                    raise
                temporary.replace(destination)
                details["http_status"] = status
                details["content_type"] = response.headers.get("Content-Type")
                return details

        except urllib.error.HTTPError as exc:
            last_error = exc
            # Do not retry access, quota, or rate-limit responses.
            if exc.code in (401, 403, 404, 408, 429):
                raise RuntimeError(f"Audio download was denied with HTTP {exc.code}; not retrying.") from exc
            if not 500 <= exc.code < 600:
                raise RuntimeError(f"Audio download returned HTTP {exc.code}; not retrying.") from exc
        except (urllib.error.URLError, TimeoutError, OSError, RuntimeError) as exc:
            last_error = exc
            message = str(exc).lower()
            if any(code in message for code in ("http 401", "http 403", "http 404", "http 429", "safety cap")):
                raise
        if attempt < 3:
            time.sleep(5 * attempt)

    raise RuntimeError(f"Could not download/validate generated audio after 3 tries: {last_error}")


def load_capture_report(output_dir: Path) -> dict[str, Any]:
    report_path = output_dir / "latest.json"
    if not report_path.exists():
        return {}
    try:
        return json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def is_non_retryable(report: dict[str, Any]) -> tuple[bool, str]:
    if report.get("sign_in_prompt_visible"):
        return True, "NoteGPT displayed a sign-in or quota prompt."

    response = report.get("generation_response") or {}
    status = response.get("status")
    status_fields = response.get("status_fields") or {}
    message = " ".join(
        str(value or "")
        for value in (
            response.get("api_message"),
            status_fields.get("message"),
            report.get("conclusion"),
        )
    ).lower()
    error = str(report.get("error") or "").lower()

    if status in (401, 403, 402, 429):
        return True, f"NoteGPT returned HTTP {status}; access/quota/rate-limit responses are not retried."
    if any(term in message or term in error for term in (
        "quota", "sign in", "sign-in", "please login", "please log in", "login in and try again",
        "unusual activity", "too many requests", "forbidden", "unauthorized", "not allowed",
    )):
        return True, "The response indicates an access, quota, or anti-abuse gate."
    if status is not None and 400 <= int(status) < 500:
        return True, f"NoteGPT returned a non-retryable HTTP {status} response."
    if status is not None and int(status) >= 500:
        return False, f"Temporary server response HTTP {status}."
    if not status:
        return False, str(report.get("error") or "No generation response; retrying transient browser/network failure.")
    if str(response.get("api_code")) != "100000" or not response.get("audio_url"):
        return True, (
            "The request returned no successful NoteGPT code/audio URL. "
            f"Application message: {response.get('api_message') or 'not provided'}."
        )
    return False, "Transient capture/download failure."


def update_manifest(manifest: dict[str, Any]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    rows = [
        "# Chunked NoteGPT narration",
        "",
        f"- Script characters: **{manifest['source_characters']}**",
        f"- Script words: **{manifest['source_words']}**",
        f"- Chunk limit: **{manifest['chunk_limit']} characters**",
        f"- Chunks: **{manifest['chunk_count']}**",
        f"- Overall status: **{manifest['status']}**",
        "",
        "| Chunk | Characters | Status | Attempts | Duration |",
        "|---:|---:|---|---:|---:|",
    ]
    for item in manifest["chunks"]:
        audio = item.get("audio") or {}
        duration = audio.get("duration_seconds")
        rows.append(
            f"| {item['index']} | {item['characters']} | {item['status']} "
            f"| {item['attempts']} | {duration if duration is not None else 'n/a'} |"
        )
    rows += ["", "## Generated chunk URLs", ""]
    for item in manifest["chunks"]:
        if item.get("audio_url"):
            rows.append(f"- Chunk {item['index']:02d}: {item['audio_url']}")
    if manifest.get("combined_audio"):
        rows += [
            "",
            "## Combined audio",
            "",
            f"- File: {manifest['combined_audio']['file']}",
            f"- Duration: {manifest['combined_audio'].get('duration_seconds')} seconds",
            f"- Size: {manifest['combined_audio'].get('size_bytes')} bytes",
        ]
    if manifest.get("failure"):
        rows += ["", "## Failure", "", manifest["failure"]]
    (OUT / "report.md").write_text("\n".join(rows) + "\n", encoding="utf-8")


def reusable_chunk(index: int, chunk: str, previous_manifest: dict[str, Any]) -> dict[str, Any] | None:
    previous_chunks = previous_manifest.get("chunks") or []
    chunk_hash = hashlib.sha256(chunk.encode("utf-8")).hexdigest()
    previous = next(
        (
            item for item in previous_chunks
            if item.get("index") == index
            and item.get("sha256") == chunk_hash
            and item.get("status") == "success"
        ),
        None,
    )
    if not previous:
        return None

    audio_file = previous.get("audio_file")
    if not audio_file:
        return None
    path = Path(audio_file)
    if not path.exists():
        return None
    try:
        audio_info = probe_audio(path)
    except Exception:
        return None

    print(f"Reusing previously validated chunk {index}; no new NoteGPT request needed.")
    return {
        **previous,
        "status": "success",
        "attempts": 0,
        "audio": audio_info,
        "audio_file": str(path),
    }


def run_one_chunk(index: int, chunk: str) -> dict[str, Any]:
    chunk_dir = OUT / f"chunk_{index:03d}"
    result: dict[str, Any] = {
        "index": index,
        "characters": len(chunk),
        "words": len(chunk.split()),
        "sha256": hashlib.sha256(chunk.encode("utf-8")).hexdigest(),
        "status": "pending",
        "attempts": 0,
        "audio_url": None,
        "audio": None,
        "failure": None,
    }

    for attempt in range(1, MAX_ATTEMPTS + 1):
        attempt_dir = chunk_dir / f"attempt_{attempt:02d}"
        attempt_dir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["NOTEGPT_INPUT_TEXT_B64"] = base64.b64encode(chunk.encode("utf-8")).decode("ascii")
        env.pop("NOTEGPT_INPUT_TEXT", None)
        env["NOTEGPT_OUTPUT_DIR"] = str(attempt_dir)
        env.setdefault("TARGET_URL", "https://notegpt.io/text-to-speech")
        env["TEST_TEXT_LENGTH"] = str(len(chunk))

        print(f"Chunk {index}/{TOTAL_CHUNKS}: attempt {attempt}/{MAX_ATTEMPTS} ({len(chunk)} characters)")
        try:
            proc = subprocess.run(
                [sys.executable, str(CAPTURE_SCRIPT)],
                env=env,
                capture_output=True,
                text=True,
                timeout=210,
                check=False,
            )
            report = load_capture_report(attempt_dir)
            response = report.get("generation_response") or {}
            audio_url = response.get("audio_url")
            result["attempts"] = attempt
            result["last_http_status"] = response.get("status")
            result["last_api_code"] = response.get("api_code")
            result["last_api_message"] = response.get("api_message")

            if proc.returncode == 0 and str(response.get("api_code")) == "100000" and audio_url:
                wav_path = chunk_dir / f"chunk_{index:03d}.audio"
                audio_info = download_audio(audio_url, wav_path)
                extension = ".wav" if str(response.get("audio_file_extension") or "").lower() == ".wav" else ".audio"
                final_path = chunk_dir / f"chunk_{index:03d}{extension}"
                wav_path.replace(final_path)
                result.update(
                    status="success",
                    audio_url=audio_url,
                    audio_file=str(final_path),
                    audio=audio_info,
                )
                print(
                    f"Chunk {index} succeeded: HTTP {response.get('status')}, "
                    f"API {response.get('api_code')}, {audio_info.get('duration_seconds')} seconds."
                )
                return result

            non_retryable, reason = is_non_retryable(report)
            detail = report.get("error") or proc.stderr[-1200:] or proc.stdout[-1200:] or reason
            result["failure"] = str(detail).strip()[-2000:]

            if non_retryable:
                result["status"] = "failed"
                result["stop_reason"] = reason
                print(f"Chunk {index} stopped without retry: {reason}", file=sys.stderr)
                return result

            if attempt < MAX_ATTEMPTS:
                delay = RETRY_DELAYS[min(attempt - 1, len(RETRY_DELAYS) - 1)]
                print(f"Chunk {index} transient failure; retrying this chunk after {delay}s.")
                time.sleep(delay)
            else:
                result["status"] = "failed"
                result["stop_reason"] = f"Transient failure persisted after {MAX_ATTEMPTS} attempts."
                print(f"Chunk {index} failed after {MAX_ATTEMPTS} attempts.", file=sys.stderr)
                return result

        except subprocess.TimeoutExpired:
            result["attempts"] = attempt
            result["failure"] = "Browser generation subprocess exceeded 210 seconds."
            if attempt < MAX_ATTEMPTS:
                time.sleep(RETRY_DELAYS[min(attempt - 1, len(RETRY_DELAYS) - 1)])
            else:
                result["status"] = "failed"
                result["stop_reason"] = "Browser timeout persisted after all attempts."
                return result
        except Exception as exc:
            result["attempts"] = attempt
            result["failure"] = str(exc)
            # Do not repeat a denial/quota gate or a deterministic invalid-audio result.
            message = str(exc).lower()
            if any(term in message for term in ("http 401", "http 403", "http 404", "http 429", "quota", "sign-in", "unusual activity")):
                result["status"] = "failed"
                result["stop_reason"] = "Audio access/quota gate; not retrying."
                return result
            if attempt < MAX_ATTEMPTS:
                time.sleep(RETRY_DELAYS[min(attempt - 1, len(RETRY_DELAYS) - 1)])
            else:
                result["status"] = "failed"
                result["stop_reason"] = f"Chunk failed after {MAX_ATTEMPTS} attempts."
                return result

    result["status"] = "failed"
    result["stop_reason"] = "Unexpected retry loop exit."
    return result


def combine_audio(manifest: dict[str, Any]) -> dict[str, Any]:
    files = [Path(item["audio_file"]) for item in manifest["chunks"]]
    if any(not path.exists() for path in files):
        raise RuntimeError("One or more validated chunk audio files are missing.")

    output = OUT / "full_audio.mp3"
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    for path in files:
        cmd += ["-i", str(path)]
    inputs = "".join(f"[{i}:a:0]" for i in range(len(files)))
    filter_graph = f"{inputs}concat=n={len(files)}:v=0:a=1[outa]"
    cmd += [
        "-filter_complex", filter_graph,
        "-map", "[outa]",
        "-ar", "44100",
        "-ac", "2",
        "-c:a", "libmp3lame",
        "-q:a", "2",
        "-metadata", "title=Schopenhauer narration",
        "-metadata", "comment=Ordered NoteGPT narration chunks",
        str(output),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg concatenation failed:\n{proc.stderr[-5000:]}")
    details = probe_audio(output)
    return {
        "file": str(output),
        "duration_seconds": details.get("duration_seconds"),
        "size_bytes": details.get("size_bytes"),
        "codec": details.get("codec"),
        "sample_rate": details.get("sample_rate"),
        "channels": details.get("channels"),
    }


def main() -> int:
    if not SOURCE.exists():
        raise FileNotFoundError(f"Missing source narration: {SOURCE}")
    if not CAPTURE_SCRIPT.exists():
        raise FileNotFoundError(f"Missing capture script: {CAPTURE_SCRIPT}")

    text = normalize_text(SOURCE.read_text(encoding="utf-8"))
    chunks = split_into_chunks(text, CHUNK_LIMIT)
    global TOTAL_CHUNKS
    TOTAL_CHUNKS = len(chunks)

    previous_manifest: dict[str, Any] = {}
    previous_manifest_path = OUT / "manifest.json"
    if previous_manifest_path.exists():
        try:
            previous_manifest = json.loads(previous_manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            previous_manifest = {}

    manifest: dict[str, Any] = {
        "status": "running",
        "source_file": str(SOURCE),
        "source_characters": len(text),
        "source_words": len(text.split()),
        "source_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "chunk_limit": CHUNK_LIMIT,
        "chunk_count": len(chunks),
        "max_attempts_per_chunk": MAX_ATTEMPTS,
        "retry_policy": "Transient browser/network and HTTP 5xx failures only; sign-in, quota, access-denied, and HTTP 4xx gates are not retried.",
        "ip_rotation": False,
        "chunks": [],
        "combined_audio": None,
        "failure": None,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    update_manifest(manifest)
    print(
        f"Prepared {len(chunks)} sentence-aware chunks from "
        f"{len(text)} characters. Maximum chunk size: {max(map(len, chunks))}."
    )

    for index, chunk in enumerate(chunks, start=1):
        result = reusable_chunk(index, chunk, previous_manifest)
        if result is None:
            result = run_one_chunk(index, chunk)
        manifest["chunks"].append(result)
        update_manifest(manifest)

        if result["status"] != "success":
            remaining = len(chunks) - index
            manifest["status"] = "failed"
            manifest["failure"] = (
                f"Chunk {index} failed after {result.get('attempts')} attempt(s). "
                f"{result.get('stop_reason') or result.get('failure') or 'No further detail.'} "
                f"{remaining} later chunk(s) were not started."
            )
            manifest["chunks"].extend(
                {
                    "index": later,
                    "characters": len(chunks[later - 1]),
                    "status": "not_started",
                    "attempts": 0,
                }
                for later in range(index + 1, len(chunks) + 1)
            )
            update_manifest(manifest)
            print(manifest["failure"], file=sys.stderr)
            return 2

    try:
        manifest["combined_audio"] = combine_audio(manifest)
        manifest["status"] = "success"
        update_manifest(manifest)
        print(json.dumps(manifest["combined_audio"], indent=2))
        return 0
    except Exception as exc:
        manifest["status"] = "combine_failed"
        manifest["failure"] = str(exc)
        update_manifest(manifest)
        print(f"Audio combination failed: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
