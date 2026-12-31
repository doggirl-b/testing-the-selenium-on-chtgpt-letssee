"""Download the successful per-run WAV artifacts and assemble one final file."""
from __future__ import annotations
import argparse
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path


def run(command: list[str], *, capture: bool = False) -> subprocess.CompletedProcess:
    print("$ " + " ".join(command))
    return subprocess.run(command, check=True, text=True, capture_output=capture)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--session-id", required=True)
    parser.add_argument("--github-output", required=True)
    args = parser.parse_args()

    repo = os.environ.get("GITHUB_REPOSITORY")
    if not repo or not os.environ.get("GH_TOKEN"):
        raise RuntimeError("GITHUB_REPOSITORY and GH_TOKEN are required.")

    session_dir = Path("notegpt") / "pipelines" / args.session_id
    manifest_path = session_dir / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"Pipeline manifest not found: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    total = int(manifest["chunk_count"])
    entries = manifest.get("chunks", {})
    missing = [i for i in range(1, total + 1) if entries.get(str(i), {}).get("status") != "success"]
    if missing:
        raise RuntimeError(f"Cannot assemble yet; chunks not marked successful: {missing}")

    download_root = Path("build") / "downloaded_chunks"
    download_root.mkdir(parents=True, exist_ok=True)
    wav_files: list[Path] = []
    ordered: list[dict] = []

    for index in range(1, total + 1):
        item = entries[str(index)]
        run_id = str(item["run_id"])
        artifact = item["artifact_name"]
        destination = download_root / f"chunk-{index:04d}"
        destination.mkdir(parents=True, exist_ok=True)
        run([
            "gh", "run", "download", run_id,
            "--repo", repo,
            "--name", artifact,
            "--dir", str(destination),
        ])
        wav = destination / "chunk.wav"
        if not wav.is_file() or wav.stat().st_size < 44:
            raise RuntimeError(f"Downloaded artifact for chunk {index} does not contain a valid chunk.wav.")
        header = wav.read_bytes()[:12]
        if not (header[:4] == b"RIFF" and header[8:12] == b"WAVE"):
            raise RuntimeError(f"Chunk {index} is not a RIFF/WAVE file.")
        wav_files.append(wav.resolve())
        ordered.append({
            "index": index,
            "run_id": int(run_id),
            "artifact_name": artifact,
            "input_bytes": wav.stat().st_size,
            "recorded_duration_seconds": item.get("duration_seconds"),
        })

    output_dir = Path("build") / "final"
    output_dir.mkdir(parents=True, exist_ok=True)
    final_wav = output_dir / "complete-audio.wav"

    command = ["ffmpeg", "-hide_banner", "-y"]
    for wav in wav_files:
        command += ["-i", str(wav)]

    filter_parts = []
    labels = []
    for index in range(len(wav_files)):
        label = f"a{index}"
        filter_parts.append(
            f"[{index}:a]aresample=44100,aformat=sample_fmts=s16:channel_layouts=mono[{label}]"
        )
        labels.append(f"[{label}]")
    filter_parts.append(
        "".join(labels) + f"concat=n={len(wav_files)}:v=0:a=1[outa]"
    )
    filter_graph = ";".join(filter_parts)
    command += [
        "-filter_complex", filter_graph,
        "-map", "[outa]",
        "-c:a", "pcm_s16le",
        "-ar", "44100",
        "-ac", "1",
        str(final_wav),
    ]
    run(command)

    probe = run([
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration,size:stream=codec_name,sample_rate,channels",
        "-of", "json", str(final_wav),
    ], capture=True)
    probe_data = json.loads(probe.stdout or "{}")
    fmt = probe_data.get("format", {})
    duration = float(fmt.get("duration", 0))
    size = int(fmt.get("size", final_wav.stat().st_size))
    if duration <= 0 or size < 44:
        raise RuntimeError("FFmpeg produced an empty or unreadable final WAV.")

    tag = f"notegpt-audio-{args.session_id}"
    release_url = f"https://github.com/{repo}/releases/download/{tag}/complete-audio.wav"
    existing = subprocess.run(
        ["gh", "release", "view", tag, "--repo", repo],
        text=True, capture_output=True,
    )
    if existing.returncode == 0:
        run([
            "gh", "release", "upload", tag, str(final_wav),
            "--repo", repo, "--clobber",
        ])
    else:
        notes = (
            f"Complete NoteGPT voiceover assembled from {total} successful chunks. "
            "The chunks were generated in order and concatenated into one WAV file."
        )
        run([
            "gh", "release", "create", tag, str(final_wav),
            "--repo", repo,
            "--title", f"NoteGPT complete audio ({args.session_id})",
            "--notes", notes,
        ])

    report = {
        "session_id": args.session_id,
        "status": "complete",
        "chunk_count": total,
        "chunks": ordered,
        "final_audio": {
            "file": "complete-audio.wav",
            "url": release_url,
            "bytes": size,
            "duration_seconds": round(duration, 3),
            "streams": probe_data.get("streams", []),
            "sample_rate_hz": 44100,
            "channels": 1,
            "codec": "pcm_s16le",
        },
        "assembled_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    report_path = session_dir / "final_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    manifest["status"] = "complete"
    manifest["completed_at_utc"] = report["assembled_at_utc"]
    manifest["final_audio"] = report["final_audio"]
    manifest["assembly"] = {
        "method": "FFmpeg concat filter; 44.1 kHz mono PCM WAV",
        "chunk_order": list(range(1, total + 1)),
    }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    with Path(args.github_output).open("a", encoding="utf-8") as handle:
        handle.write(f"audio_url={release_url}\n")
        handle.write(f"duration_seconds={round(duration, 3)}\n")
        handle.write(f"audio_bytes={size}\n")
        handle.write(f"chunk_count={total}\n")

    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
