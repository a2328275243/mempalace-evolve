"""Paired contrast questions and an unseen CMRC slice for retrieval validation."""

from __future__ import annotations

import hashlib
from pathlib import Path

from . import prepare

INPUT = Path(__file__).with_name("contrast_cases.txt")
WORK = prepare.ROOT / "package" / "retrieval-quality" / "evaluation"


def _id(text: str) -> str:
    return hashlib.sha256(("contrast-v1/" + text).encode()).hexdigest()[:20]


def build_contrast() -> dict:
    documents = []
    queries = []
    absent = []
    team = ""
    for number, line in enumerate(INPUT.read_text(encoding="utf-8-sig").splitlines(), 1):
        if line.startswith("# "):
            team = line[2:].strip()
            continue
        if not line.strip():
            continue
        cells = line.split("|")
        if len(cells) == 2 and cells[0] == "缺失" and team in cells[1]:
            absent.append({"id": "q-" + _id(cells[1]), "text": cells[1]})
            continue
        if (
            len(cells) != 6
            or not team
            or cells[1] not in ("A", "B")
            or not all(team in part for part in cells[2:])
        ):
            raise ValueError(f"Invalid contrast pair on line {number}")
        category, first, a, b, x, y = cells
        pair = [{"id": "c-" + _id(text), "text": text} for text in (x, y)]
        documents.extend(pair)
        for question, target in zip((a, b), pair if first == "A" else pair[::-1]):
            queries.append(
                {
                    "id": "q-" + _id(question),
                    "text": question,
                    "category": category,
                    "relevant": [target["id"]],
                }
            )
    if (len(documents), len(queries), len(absent)) != (48, 48, 8):
        raise ValueError("Expected 24 pairs and eight absent questions")
    if len({row["id"] for row in queries + documents + absent}) != 104:
        raise ValueError("Duplicate contrast ID")
    return {
        "corpus": sorted(documents, key=lambda d: d["id"]),
        "queries": sorted(queries, key=lambda q: q["id"]),
        "absent": sorted(absent, key=lambda q: q["id"]),
    }


def main():
    WORK.mkdir(exist_ok=True, parents=True)
    prepare.save(build_contrast(), WORK / "contrast.json")
    articles = prepare.load_source(prepare.OUTPUT / "cmrc2018_dev.json")
    public = prepare.build_public(articles)
    unseen = prepare.build_public(articles, skip_questions=prepare.PUBLIC_QUERIES)
    assert public["corpus"] == unseen["corpus"]
    for key in ("id", "text"):
        original = {q[key] for q in public["queries"]}
        assert original.isdisjoint(q[key] for q in unseen["queries"])
    prepare.save(unseen, WORK / "unseen.json")


if __name__ == "__main__":
    main()
