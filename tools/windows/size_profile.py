"""File selection for the two offline Windows distributions.

Only package copies are filtered. Never remove anything from the source runtime.
"""

from pathlib import Path, PurePath

BASE_MODELS = {
    "models/all-MiniLM-L6-v2/onnx/" + name
    for name in (
        "model.onnx",
        "config.json",
        "tokenizer.json",
        "tokenizer_config.json",
        "special_tokens_map.json",
        "vocab.txt",
    )
} | {
    "models/bge-small-zh-v1.5/" + name
    for name in ("model_quantized.onnx", "tokenizer.json", "LICENSE.txt", "SOURCES.txt")
}
RERANKER_FILES = {"model_quint8_avx2.onnx", "tokenizer.json", "LICENSE.txt", "SOURCES.txt"}
DEEP_MODELS = {"models/mmarco/" + name for name in RERANKER_FILES}
ROOT_FILES = {
    "MemPalace.exe",
    "MemPalace-CLI.exe",
    "LICENSE.txt",
    "NSIS-LICENSE.txt",
    "Apache-2.0.txt",
    "QuickStart.txt",
    "THIRD_PARTY_NOTICES.txt",
}
SITE = "runtime/Lib/site-packages/"
# The bundled application uses local Chroma, pinned ONNX files, and WPF.
# Kubernetes deployment, HF cloud transfers and PythonWin IDE are never launched.
OPTIONAL_MODULES = {"kubernetes", "hf_xet", "pythonwin"}
DEV_PATHS = (
    "numpy/f2py/",
    "numpy/_core/include/",
    "onnxruntime/transformers/",
    "onnxruntime/quantization/",
    "onnxruntime/datasets/",
    "onnxruntime/tools/",
    "win32com/HTML/",
    "win32com/makegw/",
    "win32/scripts/",
)


def keep_runtime_file(relative: PurePath) -> bool:
    """Keep runtime code, application files, legal notices, and package metadata."""
    if "__pycache__" in relative.parts:
        return False
    path = relative.as_posix()
    if not path.startswith(SITE):
        return True
    name = path[len(SITE) :]
    module = name.split("/", 1)[0]
    if module == "bin":
        return False  # pip wrappers contain build-time interpreter paths
    if module == "mempalace_evolve" or module.endswith(".dist-info"):
        return True
    if any(word in name.lower() for word in ("licen", "copying", "notice", "copyright")):
        return True
    if module in OPTIONAL_MODULES or name.startswith(DEV_PATHS):
        return False
    if any(p.lower() in {"test", "tests", "demos"} for p in relative.parts):
        return False
    return relative.suffix.lower() not in {".chm", ".ipynb", ".pyi", ".lib", ".h", ".pyx", ".pxd"}


def payload_files(kit: Path, *, lite: bool) -> list[Path]:
    """Return the exact shared ZIP, setup and uninstall manifest."""
    kit = kit.resolve()
    wanted = ROOT_FILES | BASE_MODELS
    if not lite:
        wanted |= DEEP_MODELS
    if not all((kit / f).is_file() for f in wanted):
        raise ValueError("The Windows runtime, license or model bundle is incomplete")
    files = [Path(f) for f in wanted]
    for p in (kit / "runtime").rglob("*"):
        f = p.relative_to(kit)
        if p.is_file() and keep_runtime_file(f):
            files.append(f)
    if any((kit / f).is_symlink() or not (kit / f).resolve().is_relative_to(kit) for f in files):
        raise ValueError("Unexpected symlink or external file in release")
    return sorted(files)
