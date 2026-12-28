"""Opt-in download or local verification of the multilingual mMARCO reranker."""

from __future__ import annotations

import argparse
import hashlib
from http.client import HTTPException
from pathlib import Path
import runpy
import tempfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
# Read the constants from this checkout. The encoder has no import-time ML dependencies.
encoder = runpy.run_path(str(ROOT / "src/mempalace_evolve/core/cross_encoder.py"))
REVISION = encoder["REVISION"]
REPO = encoder["REPO"]
BASE = f"https://huggingface.co/{REPO}/resolve/{REVISION}"
URLS = {
    "model_quint8_avx2.onnx": f"{BASE}/onnx/model_quint8_avx2.onnx",
    "tokenizer.json": f"{BASE}/tokenizer.json",
    "LICENSE.txt": "https://www.apache.org/licenses/LICENSE-2.0.txt",
}
DIGESTS = {
    **encoder["DIGESTS"],
    "LICENSE.txt": "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30",
}
SOURCES = (
    f"{REPO}, Apache License 2.0. See LICENSE.txt.\n"
    f"Model card: https://huggingface.co/{REPO}/tree/{REVISION}\n"
    "Original quantized ONNX weights and tokenizer, redistributed unchanged.\n"
    "Training dataset: unicamp-dl/mmarco. Base: nreimers/mMiniLMv2-L12-H384-distilled-from-XLMR-Large.\n"
    + "".join(f"{URLS[name]}\nSHA-256  {digest}\n" for name, digest in DIGESTS.items())
).encode("utf-8")
DIGESTS["SOURCES.txt"] = hashlib.sha256(SOURCES).hexdigest()


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def _fetch(name: str, path: Path) -> None:
    for attempt in range(3):
        try:
            with urllib.request.urlopen(URLS[name], timeout=90) as src, path.open("wb") as out:
                while block := src.read(1024 * 1024):
                    out.write(block)
                    if out.tell() > 120_000_000:
                        raise ValueError("Reranker file exceeds expected size")
            if _hash(path) == DIGESTS[name]:
                return
        except (OSError, HTTPException):
            pass
        if attempt < 2:
            time.sleep(attempt + 1)
    raise ValueError(f"Could not download a verified copy of {name}")


def prepare(directory: Path, verify_only: bool) -> None:
    """Only publish verified files. Verification mode never writes or downloads."""
    if not verify_only:
        directory.mkdir(parents=True, exist_ok=True)
    for name, digest in DIGESTS.items():
        target = directory / name
        if target.is_symlink():
            raise ValueError(f"Refusing symbolic link: {name}")
        if target.is_file() and _hash(target) == digest:
            continue
        if verify_only:
            raise ValueError(f"Missing file or incorrect SHA-256: {name}")
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            staged = Path(tmp) / name
            if name == "SOURCES.txt":
                staged.write_bytes(SOURCES)
            else:
                _fetch(name, staged)
            staged.replace(target)
    print(f"Verified {REPO} revision {REVISION}, {len(DIGESTS)} files.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "package/v0.5.0/ce-model")
    parser.add_argument("--verify-only", action="store_true", help="Do not download or write files")
    args = parser.parse_args()
    try:
        prepare(args.output, args.verify_only)
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")
    except OSError as exc:
        parser.exit(1, f"Could not access reranker files ({type(exc).__name__})\n")


if __name__ == "__main__":
    main()
