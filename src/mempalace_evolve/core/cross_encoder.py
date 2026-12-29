"""Optional, offline multilingual mMARCO pair scorer. No network calls on load."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import stat
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path, PureWindowsPath

REPO = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
REVISION = "1427fd652930e4ba29e8149678df786c240d8825"
DIGESTS = {
    "model_quint8_avx2.onnx": "6c2513767fb63d008a4377bef7a7a3555433d9436342bb53e35a3a72ffc52d4b",
    "tokenizer.json": "62c24cdc13d4c9952d63718d6c9fa4c287974249e16b7ade6d5a85e7bbb75626",
}
_LOCK = threading.Lock()
_LOG = logging.getLogger("mempalace.cross_encoder")
_LAUNCHER: ContextVar[str | None] = ContextVar("mempalace_launcher", default=None)


@contextmanager
def launcher_scope(launcher: str | None):
    """Select the requesting bundle for this IPC call, including streamed SDK work."""
    token = _LAUNCHER.set(launcher)
    try:
        yield
    finally:
        _LAUNCHER.reset(token)


def _launcher_path(value: str) -> PureWindowsPath:
    # Reject UNC, device syntax, relative paths and alternate streams before any I/O.
    if not isinstance(value, str) or not re.match(r"^[A-Za-z]:[\\/]", value):
        raise ValueError("Invalid local launcher")
    path = PureWindowsPath(value)
    if path.name.lower() not in {"mempalace.exe", "mempalace-cli.exe"}:
        raise ValueError("Unknown launcher")
    for part in path.parts[1:]:
        if (
            part.endswith((" ", "."))
            or re.search(r'[:<>*?"|\x00-\x1f]', part)
            or re.fullmatch(
                r"(?i)(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³])\s*(?:\..*)?", part
            )
        ):
            raise ValueError("Invalid local launcher")
    return path


def _bundle_dir(value: str) -> Path:
    """Only use the bundled mMARCO files on local drives, never a reparse target."""
    path = _launcher_path(value)
    if os.name != "nt":
        raise ValueError("Windows launcher required")
    import ctypes

    if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3, 6):
        raise ValueError("Local drive required")
    launcher = Path(path)
    models = launcher.parent / "models"
    directory = models / "mmarco"
    # Top-down lstat avoids following a junction in a parent component.
    for entry in (
        *reversed(launcher.parents),
        launcher,
        models,
        directory,
        *(directory / name for name in DIGESTS),
    ):
        if entry.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Model location contains a reparse point")
    return directory


def _read(directory: Path, name: str) -> bytes:
    path = directory / name
    if not path.is_file() or path.is_symlink():
        raise ValueError("Expected a regular reranker file")
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != DIGESTS[name]:
        raise ValueError("Unverified cross-encoder weights or tokenizer")
    return content


class CrossEncoder:
    """CPU-only, dynamically padded XLM-R query/document classification."""

    name = f"mmarco-mMiniLMv2-L12-H384-v1-quint8-{REVISION[:12]}"

    def __init__(self, directory: Path):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        directory = Path(directory)
        tok = Tokenizer.from_str(_read(directory, "tokenizer.json").decode("utf-8"))
        tok.enable_truncation(max_length=512, strategy="longest_first")
        tok.no_padding()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = min(os.cpu_count() or 1, 2)
        opts.inter_op_num_threads = 1
        opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self._model = ort.InferenceSession(
            _read(directory, "model_quint8_avx2.onnx"),
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )
        self._tokenizer = tok

    def score(self, query: str, texts: list[str]) -> list[float]:
        """Return unbounded relevance logits in input order. Higher is more relevant."""
        import numpy as np

        if isinstance(texts, (str, bytes)) or not isinstance(query, str):
            raise TypeError("Expected a query and a list of documents")
        if not query.strip():
            raise ValueError("Query must not be empty")
        if not all(isinstance(t, str) for t in texts):
            raise TypeError("Documents must be strings")
        scores = []
        # The bundled tokenizer creates <s> q </s> </s> d </s>. Right padding
        # uses pad_token_id=1; masked positions are excluded from attention.
        for begin in range(0, len(texts), 8):
            encoded = [self._tokenizer.encode(query, text) for text in texts[begin : begin + 8]]
            width = max(len(e.ids) for e in encoded)
            ids = np.full((len(encoded), width), 1, dtype=np.int64)
            masks = np.zeros_like(ids)
            for i, e in enumerate(encoded):
                n = len(e.ids)
                ids[i, :n] = e.ids
                masks[i, :n] = e.attention_mask
            values = self._model.run(["logits"], {"input_ids": ids, "attention_mask": masks})[0]
            if values.shape != (len(encoded), 1) or not np.isfinite(values).all():
                raise ValueError("Unexpected cross-encoder output")
            scores.extend(float(v) for v in values[:, 0])
        return scores


@lru_cache(maxsize=1)
def _load(directory: Path, signature: tuple[tuple[int, int], ...]) -> CrossEncoder | None:
    try:
        return CrossEncoder(directory)
    except Exception as exc:
        _LOG.warning("Cross-encoder unavailable (%s)", type(exc).__name__)
        return None


def get_reranker() -> CrossEncoder | None:
    """Use only the explicit local reranker directory, with verified file digests."""
    if os.getenv("MEMPALACE_EMBEDDING_BACKEND", "auto").strip().lower() == "hash":
        return None
    launcher = _LAUNCHER.get()
    try:
        if launcher is not None:
            directory = _bundle_dir(launcher)
        else:
            configured = os.getenv("MEMPALACE_RERANKER_DIR", "").strip()
            if not configured:
                return None
            directory = Path(configured).expanduser().resolve()
        files = [(directory / name).stat() for name in DIGESTS]
    except (OSError, RuntimeError, ValueError):
        return None
    with _LOCK:
        return _load(directory, tuple((f.st_size, f.st_mtime_ns) for f in files))


def score(query: str, texts: list[str]) -> list[float]:
    """Score a query with an explicitly configured bundle."""
    model = get_reranker()
    if model is None:
        raise RuntimeError("No verified reranker configured")
    return model.score(query, texts)
