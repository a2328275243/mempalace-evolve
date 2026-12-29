"""Paired 0.5.0 vs working-tree benchmark on disposable, identical Chroma stores."""

import argparse
import hashlib
import io
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from .metrics import evaluate
from .run import ROOT, populate

OLD = "56119d5d900fcc381ce9c58d94b199e114fd90db"
WORK = ROOT / "package" / "v0.5.1" / "evaluation"


def setup(data, path):
    from mempalace_evolve import MemPalace
    from mempalace_evolve.core.chroma_helper import close_client

    with MemPalace(path, wing="evaluation", llm_enabled=False) as p:
        populate(p, data["corpus"])
    close_client(str(path / "palace"))


def measure(data, path, methods, restart):
    from mempalace_evolve import MemPalace
    from mempalace_evolve.core.chroma_helper import close_client
    from mempalace_evolve.core.zh_encoder import get_encoder

    if get_encoder() is None:
        raise RuntimeError("Verified BGE bundle required")
    reports = {}
    with MemPalace(path, wing="evaluation", llm_enabled=False) as p:
        assert p._get_collection().count() == len(data["corpus"])
        for mode in methods:
            ranks, latencies, pairs = {}, [], []
            questions = data["queries"][:1] if restart else data["queries"]
            for q in questions:
                start = time.perf_counter()
                hits = p.recall(q["text"], mode=mode, limit=10, threshold=0.8)
                latencies.append((time.perf_counter() - start) * 1000)
                ranks[q["id"]] = [r["drawer_id"] for r in hits]
                details = [r["explanation"]["retrieval"] for r in hits]
                assert not any(r["model"] in ("hash", "unavailable") for r in details)
                if mode == "deep" and details:
                    if not details[0].get("cross_encoder"):
                        raise RuntimeError("Missing actual pair scoring")
                    pairs.append(details[0].get("pair_count", 12))
            result = {"first_ms": round(latencies[0], 1)}
            if not restart:
                result.update(
                    p50_ms=round(statistics.median(latencies[1:]), 1),
                    p95_ms=round(
                        statistics.quantiles(latencies[1:], n=100, method="inclusive")[94], 1
                    ),
                    pairs=round(statistics.mean(pairs), 2) if pairs else 0,
                    metrics=evaluate(questions, ranks),
                    groups={
                        group: evaluate([q for q in questions if q["category"] == group], ranks)
                        for group in sorted({q["category"] for q in questions})
                    },
                    rankings=ranks,
                )
            print(
                mode,
                {k: v for k, v in result.items() if k not in ("rankings", "groups")},
                flush=True,
            )
            reports[mode] = result
    close_client(str(path / "palace"))
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set", choices=("memory", "public", "transfer"), required=True)
    parser.add_argument("--version", choices=("old", "new", "both"), default="both")
    parser.add_argument("--stage", choices=("seed", "quality", "restart"))
    parser.add_argument(
        "--modes", nargs="+", choices=["hybrid", "deep"], default=["hybrid", "deep"]
    )
    parser.add_argument("--work", type=Path)
    args = parser.parse_args()
    raw = (WORK / (args.set + ".json")).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    data = json.loads(raw)
    if not args.stage:
        seed = WORK / ("seed-" + digest)
        versions = ("old", "new") if args.version == "both" else (args.version,)

        def child(stage, dest, version):
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "benchmarks.compare",
                    "--set",
                    args.set,
                    "--version",
                    version,
                    "--stage",
                    stage,
                    "--work",
                    str(dest),
                    "--modes",
                    *args.modes,
                ],
                cwd=ROOT,
                check=True,
            )

        if not (seed / "complete").exists():
            source = Path(tempfile.mkdtemp(prefix="corpus-", dir=WORK))
            child("seed", source, "old")
            (source / "complete").write_text(digest, encoding="ascii")
            source.rename(seed)
        for version in versions:
            target = Path(tempfile.mkdtemp(prefix="paired-", dir=WORK))
            shutil.copytree(seed, target, dirs_exist_ok=True)
            child("quality", target, version)
            child("restart", target, version)
        return
    if (
        args.work is None
        or args.work.resolve().parent != WORK.resolve()
        or not args.work.name.startswith(("corpus-", "paired-"))
    ):
        raise ValueError("Use the parent command to create an isolated benchmark")
    for key in (
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "MEMPALACE_ADAPTIVE_BASELINES_PATH",
        "MEMPALACE_VECTOR_CACHE",
    ):
        os.environ.pop(key, None)
    os.environ["MEMPALACE_EMBEDDING_BACKEND"] = "auto"
    os.environ["MEMPALACE_ROOT"] = os.environ["MEMPALACE_PATH"] = str(args.work)
    os.environ["ANONYMIZED_TELEMETRY"] = "False"
    if args.version == "old":
        src = WORK / "prior"
        archive = subprocess.check_output(["git", "archive", "--format=zip", OLD, "src"], cwd=ROOT)
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            z.extractall(src)
        sys.path.insert(0, str(src / "src"))
    else:
        sys.path.insert(0, str(ROOT / "src"))
    from mempalace_evolve import __version__

    assert __version__ == ("0.5.0" if args.version == "old" else "0.5.1")
    if args.stage == "seed":
        setup(data, args.work)
        return
    results = measure(
        data,
        args.work,
        args.modes[:1] if args.stage == "restart" else args.modes,
        args.stage == "restart",
    )
    results["digest"] = digest
    (WORK / f"{args.set}-{args.version}-{args.stage}.json").write_text(
        json.dumps(results, allow_nan=False), encoding="utf8"
    )


if __name__ == "__main__":
    main()
