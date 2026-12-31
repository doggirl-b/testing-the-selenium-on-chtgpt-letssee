"""Dispatch the next chunk (or assembly) through GitHub workflow_dispatch."""
from __future__ import annotations
import argparse
import json
import os
import subprocess


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["chunk", "assemble"], required=True)
    parser.add_argument("--session-id", required=True)
    parser.add_argument("--chunk-index", type=int, default=1)
    parser.add_argument("--retry-count", type=int, default=0)
    args = parser.parse_args()

    repo = os.environ.get("GITHUB_REPOSITORY")
    if not repo:
        raise RuntimeError("GITHUB_REPOSITORY is missing.")
    if not os.environ.get("GH_TOKEN"):
        raise RuntimeError("GH_TOKEN is missing.")

    payload = {
        "ref": "main",
        "inputs": {
            "mode": args.mode,
            "session_id": args.session_id,
            "chunk_index": str(args.chunk_index),
            "retry_count": str(args.retry_count),
        },
    }
    command = [
        "gh", "api", "--method", "POST",
        f"repos/{repo}/actions/workflows/notegpt-chunk-pipeline.yml/dispatches",
        "--input", "-",
    ]
    completed = subprocess.run(
        command,
        input=json.dumps(payload),
        text=True,
        capture_output=True,
    )
    if completed.returncode:
        raise RuntimeError(
            "GitHub workflow dispatch failed: "
            + (completed.stderr or completed.stdout or "unknown GitHub CLI error").strip()
        )
    print(
        f"Dispatched {args.mode} workflow for session {args.session_id}"
        + (f", chunk {args.chunk_index}" if args.mode == "chunk" else "")
        + "."
    )


if __name__ == "__main__":
    main()
