"""Optional, offline BGE encoder for the Chinese retrieval index.

The original Chroma collection retains its original embedding function and
dimension. A BGE vector must only be compared with another BGE vector.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

logger = logging.getLogger("mempalace.zh_encoder")

REVISION = "75c43b069aac4d136ba6bc1122f995fedcfd2781"
MODEL_FILES = {
    "model_quantized.onnx": "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc",
    "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
}
DIMENSION = 512
QUERY_PREFIX = "为这个句子生成表示以用于检索相关文章："
_LOCK = threading.Lock()


def _verified(directory: Path, filename: str) -> bytes:
    """Load exactly the verified bytes, including when the app is relocated."""
    content = (directory / filename).read_bytes()
    if hashlib.sha256(content).hexdigest() != MODEL_FILES[filename]:
        raise ValueError("Chinese retrieval model integrity check failed")
    return content


class ChineseEncoder:
    """BGE-small-zh-v1.5, dynamic INT8 ONNX, CLS pooling and L2 normalization."""

    name = f"bge-small-zh-v1.5-q8-{REVISION[:12]}-cls-v1"
    dimension = DIMENSION

    def __init__(self, directory: Path):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        tokenizer = Tokenizer.from_str(_verified(directory, "tokenizer.json").decode("utf-8"))
        tokenizer.enable_truncation(max_length=512)
        tokenizer.no_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = min(os.cpu_count() or 1, 2)
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self._session = ort.InferenceSession(
            _verified(directory, "model_quantized.onnx"),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        self._tokenizer = tokenizer

    def encode(self, texts: list[str], query: bool = False) -> np.ndarray:
        """Return one normalized, float32 vector per input in the original order."""
        import numpy as np

        if isinstance(texts, (str, bytes)):
            raise TypeError("Pass a sequence of texts, not a single string")
        vectors = np.empty((len(texts), DIMENSION), dtype=np.float32)
        prefix = QUERY_PREFIX if query else ""
        for index, text in enumerate(texts):
            if not isinstance(text, str):
                raise TypeError("Each text must be a string")
            # Dynamic quantization uses batch-wide ranges. Process each note
            # separately so a cache refresh and an individual edit agree.
            tokens = self._tokenizer.encode(prefix + text)
            inputs = {
                "input_ids": np.asarray([tokens.ids], dtype=np.int64),
                "attention_mask": np.asarray([tokens.attention_mask], dtype=np.int64),
                "token_type_ids": np.asarray([tokens.type_ids], dtype=np.int64),
            }
            hidden = self._session.run(["last_hidden_state"], inputs)[0]
            vector = hidden[0, 0]
            norm = np.linalg.norm(vector)
            if vector.shape != (DIMENSION,) or not np.isfinite(norm) or norm <= 0:
                raise ValueError("Invalid Chinese embedding")
            vectors[index] = vector / norm
        return vectors


@lru_cache(maxsize=1)
def _load(directory: Path, signature: tuple[tuple[int, int], ...]) -> ChineseEncoder | None:
    # The signature changes when a missing/corrupt model is replaced.
    try:
        return ChineseEncoder(directory)
    except Exception as exc:
        # Do not expose local filenames, profile information or original text.
        logger.warning("Chinese retrieval model unavailable (%s)", type(exc).__name__)
        return None


def get_encoder() -> ChineseEncoder | None:
    """Load only an explicitly configured local model, without any network access."""
    if os.getenv("MEMPALACE_EMBEDDING_BACKEND", "auto").strip().lower() == "hash":
        return None
    configured = os.getenv("MEMPALACE_ZH_MODEL_DIR", "").strip()
    if not configured:
        return None
    try:
        directory = Path(configured).expanduser().resolve()
        files = [(directory / name).stat() for name in MODEL_FILES]
    except (OSError, RuntimeError, ValueError):
        return None
    with _LOCK:
        return _load(directory, tuple((f.st_size, f.st_mtime_ns) for f in files))
