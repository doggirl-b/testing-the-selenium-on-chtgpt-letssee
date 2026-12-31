"""Split a long voiceover into sentence-aligned chunks."""
from __future__ import annotations
import argparse
import json
import re
from pathlib import Path


def split_text(text: str, max_chars: int) -> list[str]:
    paragraphs = [
        re.sub(r"\s+", " ", part).strip()
        for part in re.split(r"\n\s*\n", text)
        if part.strip()
    ]
    pieces: list[tuple[str, str]] = []
    for paragraph in paragraphs:
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", paragraph) if s.strip()]
        for sentence in sentences:
            if len(sentence) <= max_chars:
                pieces.append((sentence, " "))
                continue
            words = sentence.split()
            current = ""
            for word in words:
                candidate = f"{current} {word}".strip()
                if len(candidate) <= max_chars:
                    current = candidate
                else:
                    if current:
                        pieces.append((current, " "))
                    if len(word) > max_chars:
                        for offset in range(0, len(word), max_chars):
                            pieces.append((word[offset:offset + max_chars], " "))
                        current = ""
                    else:
                        current = word
            if current:
                pieces.append((current, " "))

    chunks: list[str] = []
    current = ""
    for piece, separator in pieces:
        candidate = f"{current}{separator if current else ''}{piece}".strip()
        if current and len(candidate) > max_chars:
            chunks.append(current.strip())
            current = piece
        else:
            current = candidate
    if current.strip():
        chunks.append(current.strip())

    if not chunks:
        raise ValueError("The source script is empty.")
    for index, chunk in enumerate(chunks, 1):
        if len(chunk) > max_chars:
            raise AssertionError(f"Chunk {index} exceeds {max_chars} characters.")
    return chunks


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--max-chars", type=int, default=1200)
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()
    source = Path(args.source).read_text(encoding="utf-8")
    chunks = split_text(source, args.max_chars)
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("chunk-*.txt"):
        old.unlink()
    for index, chunk in enumerate(chunks, 1):
        (out / f"chunk-{index:04d}.txt").write_text(chunk, encoding="utf-8")
    (out / "index.json").write_text(
        json.dumps(
            {"chunk_count": len(chunks), "max_chars": args.max_chars,
             "chunks": [{"index": i, "characters": len(chunk)} for i, chunk in enumerate(chunks, 1)]},
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    print(f"Split {len(source)} characters into {len(chunks)} chunks (max {args.max_chars} characters each).")


if __name__ == "__main__":
    main()
