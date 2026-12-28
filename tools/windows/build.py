"""Build Windows x64 artifacts in a dedicated staging directory."""

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PYTHON_SHA = "9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38"
MODEL_SHA = "913d7300ceae3b2dbc2c50d1de4baacab4be7b9380491c27fab7418616a16ec3"
NSIS_SHA = "ba63dffc4410ee89193e1cb5a41989991bd77c61068da17e3156d136b7b0b3d8"


def verify(path, digest):
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f"Unexpected archive digest: {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path)
    parser.add_argument("--wheel", required=True, type=Path)
    parser.add_argument("--model", type=Path, required=True)
    args = parser.parse_args()
    stage = args.stage.resolve()
    kit = stage / "MemPalace-Evolve"
    runtime = kit / "runtime"
    site = runtime / "Lib/site-packages"
    out = stage / "release"
    out.mkdir(parents=True, exist_ok=True)
    version = args.wheel.name.split("-")[1]
    name = f"MemPalace-Evolve-{version}-Windows-x64"
    verify(stage / "embed.zip", PYTHON_SHA)
    verify(stage / "nsis.zip", NSIS_SHA)
    verify(args.model, MODEL_SHA)
    subprocess.run(
        [sys.executable, ROOT / "tools/verify_dist.py", args.wheel.resolve().parent],
        check=True,
    )
    if any(
        p.name != f"mempalace_evolve-{version}.dist-info"
        for p in site.glob("mempalace_evolve-*.dist-info")
    ):
        raise ValueError("A different MemPalace version is staged. Use a fresh directory.")
    if not runtime.exists():
        with zipfile.ZipFile(stage / "embed.zip") as z:
            z.extractall(runtime)
        (runtime / "python313._pth").write_text(
            "python313.zip\n.\nLib\\site-packages\nLib\\site-packages\\win32\n"
            "Lib\\site-packages\\win32\\lib\nLib\\site-packages\\Pythonwin\n",
            encoding="ascii",
        )
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "--python",
                runtime / "python.exe",
                "install",
                "--target",
                site,
                "--ignore-installed",
                "--only-binary=:all:",
                "--no-compile",
                "-r",
                HERE / "requirements.txt",
            ],
            check=True,
        )
    with zipfile.ZipFile(stage / "nsis.zip") as z:
        z.extractall(stage)
    with zipfile.ZipFile(args.wheel) as z:
        z.extractall(site)
    model_dir = kit / "models/all-MiniLM-L6-v2"
    with tarfile.open(args.model) as model:
        model.extractall(model_dir, filter="data")
    zh_dir = stage / "zh-model"
    subprocess.run(
        [sys.executable, ROOT / "tools/fetch_zh.py", "--output", zh_dir, "--verify-only"],
        check=True,
    )
    bundle_zh = kit / "models/bge-small-zh-v1.5"
    bundle_zh.mkdir(parents=True, exist_ok=True)
    for file in ("model_quantized.onnx", "tokenizer.json", "LICENSE.txt", "SOURCES.txt"):
        shutil.copyfile(zh_dir / file, bundle_zh / file)
    ce_dir = stage / "ce-model"
    subprocess.run(
        [sys.executable, ROOT / "tools/fetch_reranker.py", "--output", ce_dir, "--verify-only"],
        check=True,
    )
    bundle_ce = kit / "models/mmarco"
    bundle_ce.mkdir(parents=True, exist_ok=True)
    ce_files = {"model_quint8_avx2.onnx", "tokenizer.json", "LICENSE.txt", "SOURCES.txt"}
    for file in ce_files:
        shutil.copyfile(ce_dir / file, bundle_ce / file)
    shutil.copyfile(ROOT / "LICENSE", kit / "LICENSE.txt")
    shutil.copyfile(stage / "nsis-3.13/COPYING", kit / "NSIS-LICENSE.txt")
    shutil.copyfile(
        next(site.glob("chromadb-*.dist-info/licenses/LICENSE")), kit / "Apache-2.0.txt"
    )
    (kit / "QuickStart.txt").write_text(
        (HERE / "QuickStart.txt").read_text(encoding="utf-8"), encoding="utf-8-sig"
    )
    sources = []
    for line in (HERE / "requirements.txt").read_text(encoding="ascii").splitlines():
        if line:
            package, release = line.split("==")
            sources.append(f"{line}    https://pypi.org/project/{package}/{release}/#files")
    (kit / "THIRD_PARTY_NOTICES.txt").write_text(
        "CPython 3.13.17 x64, https://www.python.org/downloads/release/python-31317/\n"
        "See runtime/LICENSE.txt. Only the interpreter search paths in python313._pth "
        "are configured for this application. NSIS 3.13 is used for the installer.\n\n"
        "MiniLM model and tokenizer, distributed unchanged from Chroma's ONNX archive.\n"
        "https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2\n"
        "https://github.com/chroma-core/onnx-embedding\n"
        "See Apache-2.0.txt.\n"
        "BGE-small-zh-v1.5 (BAAI), MIT, quantized ONNX conversion by Xenova. "
        "See models/bge-small-zh-v1.5/LICENSE.txt and SOURCES.txt.\n"
        "mMARCO mMiniLMv2-L12-H384-v1, Apache-2.0. See models/mmarco/LICENSE.txt and SOURCES.txt.\n"
        "Original third-party notices are retained under "
        "runtime/Lib/site-packages, including onnxruntime/ThirdPartyNotices.txt.\n\n"
        "Bundled Python packages and corresponding upstream source downloads:\n"
        + "\n".join(sources)
        + "\n",
        encoding="utf-8",
    )
    powershell = shutil.which("pwsh.exe") or (
        Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    subprocess.run(
        [
            powershell,
            "-NoProfile",
            "-NonInteractive",
            "-File",
            HERE / "compile.ps1",
            "-Kit",
            kit,
        ],
        check=True,
    )
    for filename in ("MemPalace.exe", "MemPalace-CLI.exe"):
        actual = subprocess.check_output([kit / filename, "--version"], text=True).strip()
        if actual != f"mempalace {version}":
            raise ValueError(f"Wheel version does not match {filename}")
    subprocess.run([kit / "MemPalace-CLI.exe", "doctor"], check=True)

    # Keep developer tools (e.g. a GUI smoke-test host) out of both distributions.
    root_files = {
        "MemPalace.exe",
        "MemPalace-CLI.exe",
        "LICENSE.txt",
        "NSIS-LICENSE.txt",
        "Apache-2.0.txt",
        "QuickStart.txt",
        "THIRD_PARTY_NOTICES.txt",
    }
    files = sorted(
        p.relative_to(kit)
        for p in kit.rglob("*")
        if p.is_file()
        and (
            p.is_relative_to(runtime)
            or p.is_relative_to(model_dir)
            or (p.parent == bundle_ce and p.name in ce_files)
            or (
                p.parent == bundle_zh
                and p.name
                in {"model_quantized.onnx", "tokenizer.json", "LICENSE.txt", "SOURCES.txt"}
            )
            or (p.parent == kit and p.name in root_files)
        )
        and not p.is_relative_to(site / "bin")
        and "__pycache__" not in p.parts
    )
    if any(
        f.suffix.lower() in {".pyc", ".sqlite3", ".db", ".log"}
        or f.name in {"direct_url.json", ".env", ".mempalace_manifest.json", "endpoint.json"}
        for f in files
    ):
        raise ValueError("Unexpected local files in package")
    local_paths = {str(Path.home()), str(ROOT), str(stage), sys.executable}
    needles = {
        path.lower().replace("\\", "/").encode(encoding)
        for path in local_paths
        for encoding in ("utf-8", "utf-16le")
    }
    for f in files:
        raw = (kit / f).read_bytes().lower().replace(b"\\", b"/")
        if any(needle in raw for needle in needles):
            raise ValueError("Package contains a build machine path. Inspect staging locally.")
    with zipfile.ZipFile(
        out / f"{name}-Portable.zip", "w", zipfile.ZIP_DEFLATED, compresslevel=5
    ) as z:
        for f in files:
            z.write(kit / f, Path(kit.name) / f)

    # Delete only the installed files. User-created files and data stay untouched.
    install, remove, directories = [], [], set()
    current = None
    for f in files:
        if "$" in str(f) or '"' in str(f):
            raise ValueError(f"Unsupported NSIS path: {f}")
        if f.parent != current:
            current = f.parent
            install.append(f'SetOutPath "$INSTDIR\\{current}"')
        install.append(f'File "{kit / f}"')
        remove.append(f'Delete "$INSTDIR\\{f}"')
        directories.update(f.parents)
    for d in sorted(directories, key=lambda d: (-len(d.parts), str(d))):
        if d.parts:
            remove.append(f'RMDir "$INSTDIR\\{d}"')
    for key, rows in (("files", install), ("remove", remove)):
        (stage / f"{key}.nsh").write_text("\n".join(rows) + "\n", encoding="utf-8-sig")
    subprocess.run(
        [
            stage / "nsis-3.13/makensis.exe",
            "/V2",
            f"/DVERSION={version}",
            f"/DFILES={stage / 'files.nsh'}",
            f"/DREMOVE={stage / 'remove.nsh'}",
            f"/DOUTFILE={out / (name + '-Setup.exe')}",
            HERE / "Setup.nsi",
        ],
        check=True,
    )


if __name__ == "__main__":
    main()
