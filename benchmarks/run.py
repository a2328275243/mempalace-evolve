"""Execute the real SDK against isolated Chroma libraries. No user memory is read."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from .metrics import evaluate

ROOT = Path(__file__).resolve().parents[1]
BASE = "90c8d04d5fa1dc668039ad31947273b8aaa600f4"
WORK = ROOT / "package" / "v0.5.0" / "evaluation"


def sdk(baseline):
    revision = BASE if baseline else "56119d5d900fcc381ce9c58d94b199e114fd90db"
    target = WORK / revision
    code = subprocess.check_output(["git", "archive", "--format=zip", revision, "src"], cwd=ROOT)
    with zipfile.ZipFile(io.BytesIO(code)) as z:
        z.extractall(target)
    sys.path.insert(0, str(target / "src"))
    from mempalace_evolve import MemPalace, __version__

    assert __version__ == ("0.4.0" if baseline else "0.5.0")
    return MemPalace


def populate(palace, corpus):
    """Index every candidate, preserving its evaluation ID and equal initial priors."""
    collection = palace._get_collection()
    stamp = datetime.now(timezone.utc).isoformat()
    meta = {
        "room": "benchmark",
        "wing": "evaluation",
        "filed_at": stamp,
        "last_accessed": stamp,
        "memory_type": "semantic",
        "importance": 0.5,
    }
    for i in range(0, len(corpus), 64):
        rows = corpus[i : i + 64]
        collection.add(
            ids=[r["id"] for r in rows],
            documents=[r["text"] for r in rows],
            metadatas=[meta.copy() for _ in rows],
        )
        if i % 512 == 0:
            print("Indexed", i + len(rows), flush=True)
    assert collection.count() == len(corpus)
    from mempalace_evolve.core.embeddings import get_ef_status

    assert not get_ef_status()["fallback"], "A real MiniLM index is required."


def run(palace, queries, method):
    results = {}
    ms = []
    models = set()
    for i, q in enumerate(queries):
        start = time.perf_counter()
        kwargs = {} if method == "v0.4.0" else {"mode": method}
        hits = palace.recall(q["text"], limit=10, threshold=0.8, **kwargs)
        ms.append(1000 * (time.perf_counter() - start))
        results[q["id"]] = [hit["drawer_id"] for hit in hits]
        if method != "v0.4.0":
            for hit in hits:
                info = hit["explanation"]["retrieval"]
                models.add(info["model"])
                if method == "deep":
                    if not info.get("cross_encoder"):
                        raise RuntimeError("Cross-encoder was not active")
                    models.add(info["cross_encoder"])
        if i % 50 == 0:
            print(method, "queries", i + 1, flush=True)
    if "unavailable" in models or "hash" in models:
        raise RuntimeError("Unexpected backend fallback")
    metrics = evaluate(queries, results)
    categories = {}
    for name in sorted({q["category"] for q in queries}):
        subset = [q for q in queries if q["category"] == name]
        categories[name] = {"n": len(subset), **evaluate(subset, results)}
    return {
        "metrics": metrics,
        "by_category": categories,
        "models": sorted(models),
        "latency_ms": {
            "first": round(ms[0], 2),
            "p50": round(statistics.median(ms[1:]), 2),
            "p95": round(statistics.quantiles(ms[1:], n=100, method="inclusive")[94], 2),
        },
        "empty": sum(not x for x in results.values()),
        "rankings": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set", choices=["public", "memory"], required=True)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument(
        "--modes",
        nargs="+",
        choices=["semantic", "bm25", "fusion", "hybrid", "deep"],
        default=["semantic", "bm25", "fusion", "hybrid", "deep"],
    )
    args = parser.parse_args()
    dataset = (WORK / (args.set + ".json")).read_bytes()
    contents = json.loads(dataset)
    corpus, queries = contents["corpus"], contents["queries"]
    identifiers = {r["id"] for r in corpus}
    assert len(identifiers) == len(corpus)
    assert all(set(q["relevant"]) <= identifiers for q in queries)
    for key in (
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "MEMPALACE_ADAPTIVE_BASELINES_PATH",
    ):
        os.environ.pop(key, None)
    os.environ["ANONYMIZED_TELEMETRY"] = "False"
    os.environ["MEMPALACE_EMBEDDING_BACKEND"] = "auto"
    root = Path(tempfile.mkdtemp(prefix="library-", dir=WORK))
    os.environ["MEMPALACE_PATH"] = os.environ["MEMPALACE_ROOT"] = str(root)
    MemPalace = sdk(args.baseline)
    if not args.baseline:
        from mempalace_evolve.core.zh_encoder import get_encoder

        assert get_encoder() is not None, "Install the pinned Chinese model before evaluation"
        if "deep" in args.modes:
            from mempalace_evolve.core.cross_encoder import get_reranker

            assert get_reranker() is not None, "Install the pinned reranker before evaluation"
    with MemPalace(root, wing="evaluation", llm_enabled=False) as mem:
        populate(mem, corpus)
        for mode in ["v0.4.0"] if args.baseline else args.modes:
            report = run(mem, queries, mode)
            report.update(
                dataset=args.set,
                corpus=len(corpus),
                queries=len(queries),
                mode=mode,
                dataset_sha256=hashlib.sha256(dataset).hexdigest(),
            )
            (WORK / f"{args.set}-{mode}.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
            )
            print(mode, report["metrics"], report["latency_ms"], report["models"], flush=True)
    from mempalace_evolve.core.chroma_helper import close_client

    close_client(str(root / "palace"))


if __name__ == "__main__":
    main()
