"""Generate two independent Chinese retrieval evaluations with no user data."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "package" / "v0.5.0" / "evaluation"
COMMIT = "c0eb1b6ba219847457e6af3180da722bbeb656af"
SOURCE = (
    f"https://raw.githubusercontent.com/ymcui/cmrc2018/{COMMIT}/squad-style-data/cmrc2018_dev.json"
)
SHA256 = "e9ff74231f05c230c6fa88b84441ee334d97234cbb610991cd94b82db00c7f1f"
MAX_CHARS = 150
PUBLIC_QUERIES = 200


def stable_order(value: str) -> str:
    """Hash order is independent of line endings, OS locale and Python RNG version."""
    return hashlib.sha256(("mempalace-eval-v1/" + value).encode()).hexdigest()


def load_source(cache: Path) -> list[dict]:
    """Download a pin-verified, publicly licensed development split once."""
    if cache.exists():
        raw = cache.read_bytes()
    else:
        for attempt in range(4):
            try:
                with urllib.request.urlopen(SOURCE, timeout=60) as response:
                    raw = response.read(5_000_000)
                break
            except OSError:
                if attempt == 3:
                    raise RuntimeError("CMRC download failed. Retry with a local copy.") from None
                time.sleep(2**attempt)
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError("The CMRC data file does not match the pinned SHA-256 digest.")
    if not cache.exists():
        cache.write_bytes(raw)
    return json.loads(raw)["data"]


def spans(text: str):
    """Slice by punctuation independently of the questions and annotations."""
    start = 0
    while start < len(text):
        end = min(len(text), start + MAX_CHARS)
        if end < len(text):
            # Prefer the last sentence boundary in the latter half of a window.
            lower = start + MAX_CHARS // 2
            for pattern in (r"[。？！!?\n]", r"[；;，,]"):
                cuts = list(re.finditer(pattern, text[lower:end]))
                if cuts:
                    end = lower + cuts[-1].end()
                    break
        yield start, end
        start = end


def build_public(articles: list[dict], *, skip_questions: int = 0) -> dict:
    """Find one unambiguous labelled question per article before fixed sampling."""
    if skip_questions < 0:
        raise ValueError("Negative offset")
    docs: dict[str, str] = {}
    by_article: dict[str, list] = {}
    for article in articles:
        for passage in article["paragraphs"]:
            text = passage["context"]
            pieces = []
            for a, b in spans(text):
                body = text[a:b].strip()
                if not body:
                    continue
                doc_id = docs.setdefault(body, "p-" + stable_order(body)[:20])
                pieces.append((a, b, doc_id))
            for qa in passage["qas"]:
                question = qa["question"].strip()
                labels = set()
                for answer in qa["answers"]:
                    pos, answer_text = answer["answer_start"], answer["text"]
                    stop = pos + len(answer_text)
                    if not answer_text.strip() or pos < 0 or text[pos:stop] != answer_text:
                        continue
                    labels.update(doc for a, b, doc in pieces if a <= pos and stop <= b)
                # Exclude missing and conflicting evidence. Never use the ranking in selection.
                if not question or len(labels) != 1:
                    continue
                by_article.setdefault(str(article["id"]), []).append(
                    {
                        "id": str(qa["id"]),
                        "text": question,
                        "relevant": sorted(labels),
                        "category": "cmrc2018_dev",
                    }
                )
    queries = []
    seen_questions = set()
    for article_id in sorted(by_article, key=stable_order):
        for qa in sorted(by_article[article_id], key=lambda x: stable_order(x["id"])):
            if qa["text"] not in seen_questions:
                queries.append(qa)
                seen_questions.add(qa["text"])
                break
        if len(queries) == PUBLIC_QUERIES + skip_questions:
            break
    queries = queries[skip_questions:]
    if len(queries) != PUBLIC_QUERIES:
        raise ValueError("Insufficient labelled questions in the source.")
    corpus = sorted(
        ({"id": key, "text": value} for value, key in docs.items()), key=lambda d: d["id"]
    )
    return {
        "corpus": corpus,
        "queries": queries,
        "metadata": {
            "name": "CMRC 2018 development passages / MemPalace retrieval adaptation v1",
            "source": SOURCE,
            "sha256": SHA256,
            "license": "CC BY-SA 4.0",
            "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
            "credit": "Cui et al., 2019, https://aclanthology.org/D19-1600/",
            "adaptation": "Non-overlapping passage segmentation and question sampling.",
            "eligible_articles": len(by_article),
            **({"skip_questions": skip_questions} if skip_questions else {}),
            "max_chars": MAX_CHARS,
        },
    }


def save(data: dict, destination: Path) -> None:
    corpus, queries = data["corpus"], data["queries"]
    ids = {d["id"] for d in corpus}
    if len(ids) != len(corpus) or len({d["text"] for d in corpus}) != len(corpus):
        raise ValueError("Duplicate document in evaluation.")
    if len({q["id"] for q in queries}) != len(queries):
        raise ValueError("Duplicate query ID.")
    if not all(q["relevant"] and set(q["relevant"]) <= ids for q in queries):
        raise ValueError("Missing evidence document.")
    raw = (json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
    destination.write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    print(f"{destination.name}: {len(corpus)} docs, {len(queries)} queries, sha256={digest}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--public-only", action="store_true")
    group.add_argument("--memory-only", action="store_true")
    args = parser.parse_args()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    if not args.memory_only:
        data = build_public(load_source(OUTPUT / "cmrc2018_dev.json"))
        save(data, OUTPUT / "public.json")
    if not args.public_only:
        from .memory import build_memory

        save(build_memory(), OUTPUT / "memory.json")


if __name__ == "__main__":
    main()
