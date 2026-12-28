"""Explicitly download or verify the BGE bundle. No runtime auto-download."""

from __future__ import annotations

import argparse
import hashlib
import runpy
import tempfile
import time
import urllib.request
from pathlib import Path

# Import only the dependency-free definitions from this checkout, not an
# unrelated installed version or any user-specific configuration.
ROOT = Path(__file__).resolve().parents[1]
encoder = runpy.run_path(str(ROOT / "src/mempalace_evolve/core/zh_encoder.py"))
REVISION = encoder["REVISION"]
LICENSE_REVISION = "897baa67c0ffddbfccf4e6776ff55310d67809d4"
BASE = f"https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/{REVISION}"
URLS = {
    "model_quantized.onnx": f"{BASE}/onnx/model_quantized.onnx",
    "tokenizer.json": f"{BASE}/tokenizer.json",
    "LICENSE.txt": (
        f"https://raw.githubusercontent.com/FlagOpen/FlagEmbedding/{LICENSE_REVISION}/LICENSE"
    ),
}
DIGESTS = {
    **encoder["MODEL_FILES"],
    "LICENSE.txt": "587a673933425dbc36ec61268d3b954051b2d3ef3c9b322ede357976055ffdd5",
}
SOURCES = (
    "BGE-small-zh-v1.5 (BAAI / FlagEmbedding), MIT license. See LICENSE.txt.\n"
    "https://huggingface.co/BAAI/bge-small-zh-v1.5/tree/7999e1d3359715c523056ef9478215996d62a620\n"
    "Xenova's quantized ONNX conversion and original tokenizer are distributed unchanged.\n"
    + "".join(f"{URLS[name]}\nSHA-256  {digest}\n" for name, digest in DIGESTS.items())
).encode("utf-8")
DIGESTS["SOURCES.txt"] = hashlib.sha256(SOURCES).hexdigest()


def _fetch(name: str) -> bytes:
    for attempt in range(3):
        try:
            with urllib.request.urlopen(URLS[name], timeout=90) as response:
                data = response.read(25_000_000)
            if hashlib.sha256(data).hexdigest() == DIGESTS[name]:
                return data
        except OSError:
            pass
        if attempt < 2:
            time.sleep(attempt + 1)
    raise ValueError(f"Could not download a verified copy of {name}")


def prepare(directory: Path, verify_only: bool) -> None:
    """Write verified artifacts atomically or check a supplied bundle offline."""
    if not verify_only:
        directory.mkdir(parents=True, exist_ok=True)
    for name, digest in DIGESTS.items():
        destination = directory / name
        if destination.is_symlink():
            raise ValueError(f"Refusing symbolic link: {name}")
        if destination.is_file() and hashlib.sha256(destination.read_bytes()).hexdigest() == digest:
            continue
        if verify_only:
            raise ValueError(f"Missing file or incorrect SHA-256: {name}")
        data = SOURCES if name == "SOURCES.txt" else _fetch(name)
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            staged = Path(tmp) / name
            staged.write_bytes(data)
            staged.replace(destination)
    print(f"Verified BGE-small-zh-v1.5 revision {REVISION}, {len(DIGESTS)} files.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "package/v0.5.0/zh-model")
    parser.add_argument("--verify-only", action="store_true", help="Do not download or write files")
    args = parser.parse_args()
    try:
        prepare(args.output, args.verify_only)
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")
    except OSError as exc:
        parser.exit(1, f"Could not access BGE model files ({type(exc).__name__})\n")


if __name__ == "__main__":
    main()
