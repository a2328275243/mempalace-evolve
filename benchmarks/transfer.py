"""Independent Chinese transfer queries. Only synthetic text enters this fixture."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "package/v0.5.1/evaluation/transfer.json"
SOURCE = Path(__file__).with_name("transfer_cases.txt")
CATEGORIES = ("decision", "paraphrase")


def _digest(text: str) -> str:
    return hashlib.sha256(("mempalace-transfer-1/" + text).encode("utf-8")).hexdigest()


def build_transfer() -> dict:
    """Keep distractors and targets unmarked in one deterministic corpus."""
    docs, queries = [], []
    teams = set()
    slots = Counter()
    balance = Counter()
    team = None
    for number, line in enumerate(SOURCE.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        if line.startswith("# "):
            team = line[2:].strip()
            if not team or team in teams:
                raise ValueError(f"Invalid scenario at line {number}")
            teams.add(team)
            continue
        fields = [field.strip() for field in line.split("|")]
        if len(fields) != 5:
            raise ValueError(f"Invalid record at line {number}")
        category, label, question, a, b = fields
        if category not in CATEGORIES or label not in ("A", "B"):
            raise ValueError(f"Invalid annotation at line {number}")
        if not team or not all(team in text for text in (question, a, b)):
            raise ValueError(f"Missing project context at line {number}")
        slots[team, category] += 1
        balance[category, label] += 1
        pair = [{"id": "t-" + _digest(text)[:20], "text": text} for text in (a, b)]
        docs.extend(pair)
        queries.append(
            {
                "id": "q-" + _digest(question)[:20],
                "text": question,
                "relevant": [pair[0 if label == "A" else 1]["id"]],
                "category": category,
            }
        )
    if len(teams) != 16 or any(slots[t, c] != 2 for t in teams for c in CATEGORIES):
        raise ValueError("Each of the 16 scenarios requires two queries per category")
    if any(balance[c, label] != 16 for c in CATEGORIES for label in ("A", "B")):
        raise ValueError("Answer labels must be balanced in each category")
    if len({row["id"] for row in docs + queries}) != len(docs) + len(queries):
        raise ValueError("Duplicate document, duplicate query, or ID collision")
    return {
        "corpus": sorted(docs, key=lambda d: d["id"]),
        "queries": sorted(queries, key=lambda q: q["id"]),
        "metadata": {
            "name": "Chinese memory transfer v1",
            "scenarios": len(teams),
            "categories": list(CATEGORIES),
            "paired_hard_negatives": len(queries),
        },
    }


def serialize(data: dict) -> bytes:
    return (json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def main() -> None:
    """Materialize only the benchmark-owned artifact, with no SDK dependency."""
    content = build_transfer()
    blob = serialize(content)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_bytes(blob)
    print(
        f"transfer.json: {len(content['corpus'])} docs, {len(content['queries'])} queries, "
        f"sha256={hashlib.sha256(blob).hexdigest()}"
    )


if __name__ == "__main__":
    main()
