"""Recheck a checkout against v0.5.1 in isolated processes. No personal data is used."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

from . import compare, contrast, prepare
from .compare_report import SHA256
from .memory import build_memory
from .transfer import build_transfer

BASE = "9aa9bf9bfa2d8cd6e654515c7d9e223a49f9d4ee"
WORK = contrast.WORK
DIGESTS = {
    **SHA256,
    "contrast": "88a27c3148bcaf2c731084be6710430ad9595724df3f8a231c1521840edcab9e",
    "unseen": "59449806664223437891b730fd29a1392f0164a386d736de361164c0661cf9e7",
}


def read(name):
    raw = (WORK / f"{name}.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != DIGESTS[name]:
        raise ValueError("Input drift: " + name)
    return json.loads(raw)


def prepare_inputs():
    contrast.main()
    articles = prepare.load_source(prepare.OUTPUT / "cmrc2018_dev.json")
    for name, data in (
        ("memory", build_memory()),
        ("transfer", build_transfer()),
        ("public", prepare.build_public(articles)),
    ):
        prepare.save(data, WORK / f"{name}.json")
    for name in DIGESTS:
        read(name)


def activate(path, version):
    """Prepend the chosen source snapshot before importing any SDK modules."""
    revision = BASE if version == "baseline" else "2b49318b7c26331e91e0d4021283b364b3c425f4"
    root = path / revision
    if not root.is_dir():
        code = subprocess.check_output(
            ["git", "archive", "--format=zip", revision, "src"], cwd=prepare.ROOT
        )
        with zipfile.ZipFile(io.BytesIO(code)) as archive:
            archive.extractall(root)
    for key in (
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "ANTHROPIC_API_KEY",
        "MEMPALACE_VECTOR_CACHE",
        "MEMPALACE_ADAPTIVE_BASELINES_PATH",
        "MEMPALACE_LAUNCHER",
    ):
        os.environ.pop(key, None)
    os.environ.update(
        ANONYMIZED_TELEMETRY="False",
        MEMPALACE_EMBEDDING_BACKEND="auto",
        MEMPALACE_ROOT=str(path),
        MEMPALACE_PATH=str(path),
    )
    sys.path.insert(0, str(root / "src"))
    import mempalace_evolve as sdk

    assert Path(sdk.__file__).resolve().is_relative_to((root / "src").resolve())
    return sdk.MemPalace


def execute(name, version, stage, path):
    if not path or not path.name.startswith("run-") or path.resolve().parent != WORK.resolve():
        raise ValueError("Expected a fresh evaluation directory")
    palace_cls = activate(path, version)
    data = read(name)
    if stage == "seed":
        compare.setup(data, path)
        return
    modes = ["hybrid"] if stage == "restart" else ["hybrid", "deep"]
    result = compare.measure(data, path, modes, stage == "restart")
    result["digest"] = DIGESTS[name]
    if stage == "quality" and "absent" in data:
        with palace_cls(path, wing="evaluation", llm_enabled=False) as p:
            empty = [p.context_for(q["text"]) for q in data["absent"]]
            docs = {d["id"]: d["text"] for d in data["corpus"]}
            confirmed = hinted = 0
            for q in data["queries"]:
                context = p.context_for(q["text"])
                target = docs[q["relevant"][0]]
                for line in context.splitlines():
                    if target in line:
                        if "[相关线索，不能据此确认答案]" in line:
                            hinted += 1
                        else:
                            confirmed += 1
                        break
            result["context"] = {
                "empty_when_absent": sum(not answer for answer in empty),
                "absent": len(data["absent"]),
                "target_in_context": confirmed + hinted,
                "target_as_hint": hinted,
            }
    (WORK / f"{name}-{version}-{stage}.json").write_text(
        json.dumps(result, allow_nan=False), encoding="utf8"
    )


def run(name, versions):
    digest = DIGESTS[name]
    seed = WORK / ("seed-" + digest)

    def child(stage, path, version):
        subprocess.run(
            [
                sys.executable,
                "-m",
                "benchmarks.quality",
                "--sets",
                name,
                "--version",
                version,
                "--stage",
                stage,
                "--work",
                str(path),
            ],
            cwd=prepare.ROOT,
            check=True,
        )

    if not (seed / "complete").exists():
        path = Path(tempfile.mkdtemp(prefix="run-", dir=WORK))
        child("seed", path, "baseline")
        (path / "complete").write_text(digest, encoding="ascii")
        path.rename(seed)
    for version in versions:
        print(name, version, flush=True)
        with tempfile.TemporaryDirectory(prefix="run-", dir=WORK) as tmp:
            path = Path(tmp)
            shutil.copytree(seed, path, dirs_exist_ok=True)
            child("quality", path, version)
            if name == "memory":
                child("restart", path, version)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--sets", nargs="+", choices=tuple(DIGESTS), default=list(DIGESTS))
    parser.add_argument("--version", choices=("baseline", "current", "both"), default="both")
    parser.add_argument("--stage", choices=("seed", "quality", "restart"))
    parser.add_argument("--work", type=Path)
    args = parser.parse_args()
    if args.prepare:
        prepare_inputs()
        return
    if args.stage:
        execute(args.sets[0], args.version, args.stage, args.work)
        return
    for name in args.sets:
        read(name)
        run(name, ["baseline", "current"] if args.version == "both" else [args.version])


if __name__ == "__main__":
    main()
