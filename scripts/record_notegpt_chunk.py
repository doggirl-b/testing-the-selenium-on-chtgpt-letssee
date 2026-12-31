"""Add a successful chunk run to the durable pipeline manifest."""
from __future__ import annotations
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--report", required=True)
    parser.add_argument("--session-id", required=True)
    parser.add_argument("--chunk-index", type=int, required=True)
    parser.add_argument("--total-chunks", type=int, required=True)
    parser.add_argument("--source-sha256", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--artifact-name", required=True)
    parser.add_argument("--github-output", required=True)
    args = parser.parse_args()

    manifest_path = Path(args.manifest)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    else:
        manifest = {
            "pipeline": "notegpt-chunked-tts",
            "session_id": args.session_id,
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "source_sha256": args.source_sha256,
            "chunk_count": args.total_chunks,
            "chunk_char_limit": 1200,
            "chunks": {},
            "status": "running",
        }

    if manifest.get("source_sha256") != args.source_sha256 or manifest.get("chunk_count") != args.total_chunks:
        raise RuntimeError("Manifest/source mismatch; refusing to mix chunks from different script versions.")

    report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    if report.get("api_code") != 100000 or not report.get("audio_url"):
        raise RuntimeError("Chunk report does not contain a successful NoteGPT audio URL.")

    key = str(args.chunk_index)
    existing = manifest.setdefault("chunks", {}).get(key)
    if existing and existing.get("status") == "success":
        print(f"Chunk {args.chunk_index} was already recorded; leaving the original successful run untouched.")
    else:
        manifest["chunks"][key] = {
            "status": "success",
            "chunk_index": args.chunk_index,
            "run_id": int(args.run_id),
            "artifact_name": args.artifact_name,
            "audio_file": "chunk.wav",
            "audio_url": report["audio_url"],
            "audio_bytes": report["audio_bytes"],
            "audio_sha256": report["audio_sha256"],
            "duration_seconds": report.get("duration_seconds"),
            "completed_at_utc": datetime.now(timezone.utc).isoformat(),
        }
    manifest["status"] = "running"
    manifest["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    with Path(args.github_output).open("a", encoding="utf-8") as handle:
        handle.write("recorded=true\n")
    print(f"Recorded successful chunk {args.chunk_index}/{args.total_chunks} from run {args.run_id}.")


if __name__ == "__main__":
    main()
