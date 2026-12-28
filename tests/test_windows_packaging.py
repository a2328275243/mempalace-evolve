"""Verify the shared NSIS and ZIP inputs without Windows or model downloads."""

from pathlib import Path

import pytest

from tools.windows.size_profile import (
    BASE_MODELS,
    DEEP_MODELS,
    ROOT_FILES,
    SITE,
    keep_runtime_file,
    payload_files,
)


def test_only_runtime_files_and_notices_are_included():
    omitted = [
        "kubernetes/client/models/v1_node.py",
        "kubernetes/aio/client/models/v1_node.py",
        "chromadb/test/test_ef.py",
        "hf_xet/hf_xet.pyd",
        "pythonwin/Pythonwin.exe",
        "PyWin32.chm",
        "numpy/typing/tests/data.py",
        "numpy/_core/__pycache__/module.pyc",
        "numpy/__init__.pyi",
        "onnxruntime/quantization/quantize.py",
        "bin/python-wrapper.exe",
    ]
    required = [
        "mempalace_evolve/core/cross_encoder.py",
        "chromadb_rust_bindings/chromadb_rust_bindings.pyd",
        "onnxruntime/capi/onnxruntime.dll",
        "onnxruntime/capi/onnxruntime_pybind11_state.pyd",
        "numpy.libs/libscipy_openblas.dll",
        "fastmcp/__init__.py",
        "kubernetes-1.0.dist-info/licenses/LICENSE",
        "pythonwin/Scintilla-License.txt",
        "hf_xet/NOTICE.md",
        "numpy/f2py/COPYING",
        "onnxruntime/ThirdPartyNotices.txt",
        "python_multipart/__init__.py",
        "olefile/olefile.py",
        "win32com/client/__init__.py",
    ]
    for name in omitted:
        assert not keep_runtime_file(Path(SITE + name)), name
    for name in required:
        assert keep_runtime_file(Path(SITE + name)), name


def test_profile_switch_reuses_kit_without_leaking_addons(tmp_path):
    def add(name):
        file = tmp_path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"fixture")

    required = ROOT_FILES | BASE_MODELS | {"runtime/python.exe"}
    extras = {"models/mmarco/custom.onnx", "Smoke.exe", "models/all-MiniLM-L6-v2/notes.txt"}
    for path in required | extras:
        add(path)

    def manifest(lite):
        return {f.as_posix() for f in payload_files(tmp_path, lite=lite)}

    assert manifest(True) == required
    with pytest.raises(ValueError, match="incomplete"):
        manifest(False)
    for path in DEEP_MODELS:
        add(path)
    assert manifest(False) == required | DEEP_MODELS
    assert manifest(True) == required
    assert all((tmp_path / name).is_file() for name in DEEP_MODELS | extras)


def test_chinese_model_bundle_is_required_for_both_editions(tmp_path):
    for path in ROOT_FILES | BASE_MODELS | DEEP_MODELS:
        if not path.endswith("model_quantized.onnx"):
            file = tmp_path / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.touch()
    for lite in (True, False):
        with pytest.raises(ValueError, match="incomplete"):
            payload_files(tmp_path, lite=lite)
