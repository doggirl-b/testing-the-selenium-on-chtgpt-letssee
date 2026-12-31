"""Prepare one chunk and detect whether it was already completed."""
from __future__ import annotations
import argparse
import hashlib
import json
import re
from pathlib import Path
from split_notegpt_script import split_text


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--session-id", required=True)
    parser.add_argument("--chunk-index", type=int, required=True)
    parser.add_argument("--max-chars", type=int, default=1200)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--github-output", required=True)
    args = parser.parse_args()

    if not re.fullmatch(r"[A-Za-z0-9._-]{1,60}", args.session_id):
        raise ValueError("session_id may contain only letters, numbers, dot, underscore, and hyphen (max 60).")
    if args.chunk_index < 1:
        raise ValueError("chunk-index must be at least 1.")

    source_path = Path(args.source)
    source_text = source_path.read_text(encoding="utf-8")
    source_hash = hashlib.sha256(source_text.encode("utf-8")).hexdigest()
    chunks = split_text(source_text, args.max_chars)
    if args.chunk_index > len(chunks):
        raise ValueError(f"chunk-index {args.chunk_index} is greater than the {len(chunks)} available chunks.")

    manifest_path = Path("notegpt") / "pipelines" / args.session_id / "manifest.json"
    manifest = None
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("source_sha256") != source_hash:
            raise RuntimeError("The source script changed during this session. Start a new session_id.")
        if manifest.get("chunk_count") != len(chunks):
            raise RuntimeError("The chunk count changed during this session. Start a new session_id.")

    already_done = bool(
        manifest
        and manifest.get("chunks", {}).get(str(args.chunk_index), {}).get("status") == "success"
    )
    chunk_dir = Path(args.output_dir)
    chunk_dir.mkdir(parents=True, exist_ok=True)
    chunk_path = chunk_dir / f"chunk-{args.chunk_index:04d}.txt"
    if not already_done:
        chunk_path.write_text(chunks[args.chunk_index - 1], encoding="utf-8")

    artifact_name = f"notegpt-{args.session_id}-chunk-{args.chunk_index:04d}"
    lines = [
        f"session_id={args.session_id}",
        f"chunk_index={args.chunk_index}",
        f"total_chunks={len(chunks)}",
        f"already_done={'true' if already_done else 'false'}",
        f"chunk_file={chunk_path.as_posix()}",
        f"artifact_name={artifact_name}",
        f"manifest_path={manifest_path.as_posix()}",
        f"source_sha256={source_hash}",
    ]
    with Path(args.github_output).open("a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    print(f"Session {args.session_id}: chunk {args.chunk_index}/{len(chunks)}; already_done={already_done}.")


if __name__ == "__main__":
    main()
