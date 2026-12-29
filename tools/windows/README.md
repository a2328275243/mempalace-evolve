# Rebuilding the Windows x64 release

Use Windows x64, Python 3.11.9 or later, pip, PowerShell, the .NET Framework
4.8 compiler and WPF assemblies. The build uses PowerShell 7 when available
and otherwise tries Windows PowerShell. It must be able to run local scripts.
Build the wheel with `python -m build`. Choose a short, clean staging path.
Place these two verified inputs in the staging directory.

- [CPython 3.13.17 embeddable x64](https://www.python.org/ftp/python/3.13.17/python-3.13.17-embed-amd64.zip) as `embed.zip`
- [NSIS 3.13](https://downloads.sourceforge.net/project/nsis/NSIS%203/3.13/nsis-3.13.zip) as `nsis.zip`

Run `mempalace doctor` once with the default backend to cache the Chroma model.
The builder checks the input archives and uses the pinned Windows dependencies.
Start with an empty staging directory except for the two archives. You can
reuse that same stage to build the two editions in sequence for one version.

```powershell
python tools/fetch_zh.py --output package/v0.5.1/zh-model
python tools/fetch_reranker.py --output package/v0.5.1/ce-model
python tools/windows/build.py package/v0.5.1 --wheel dist/mempalace_evolve-0.5.1-py3-none-any.whl --model "$HOME\.cache\chroma\onnx_models\all-MiniLM-L6-v2\onnx.tar.gz"
```

## Full and Lite

The default command produces the full offline edition. Add `--lite` to the
build command to also produce `Windows-x64-Lite-Setup.exe` and
`Windows-x64-Lite-Portable.zip` as distinct files. Their ZIP root, install
directory, shortcuts and uninstall registration use the Lite name. For a
Lite-only build, skip `fetch_reranker.py` above. The wheel, MiniLM archive and
Chinese BGE files remain required.

Both editions have the same application functionality and data directory.
Lite uses hybrid search when mMARCO is absent. To enable deep reranking, exit
the application and clients, copy `models/mmarco` from the matching full ZIP
to the same relative location inside Lite, and restart. Keep its license and
source notices with the model. The Lite uninstaller leaves that directory in place.

The installer uses solid LZMA with an 8 MiB dictionary. ZIP files use
standard DEFLATE at level 9 for compatibility with Windows Explorer. The two
formats derive their files from a single allowlist per edition. It excludes
developer files, test fixtures, the optional Kubernetes and HF Xet modules
for distributed or cloud use, and the PythonWin IDE. Runtime package metadata
and third-party licenses are kept. Always validate the extracted outputs, as
the shared staging tree can contain optional files from a previous build.

## Verification

The builder runs `compile.ps1` to create `MemPalace.exe` (desktop) and
`MemPalace-CLI.exe` (console). It checks both launchers against the wheel
version and runs the console health check. To rebuild only the launchers in
an existing development kit, run the following command.

```powershell
.\tools\windows\compile.ps1 -Kit .\package\v0.5.1\MemPalace-Evolve
```

Append `-SmokeTest` to exercise the WPF controls with a temporary library
and a second session that verifies persistence. The test harness is excluded
from the installer and portable archive.

The `release` subdirectory contains the ZIP and installer. Extract both into
independent directories before publishing. The installer accepts
`/S /PORTABLE /D=<absolute-test-directory>` for extraction without creating registry entries
or shortcuts. Set `MEMPALACE_PATH` to an empty test directory before launching.
Open the desktop app, save a note, search, edit and star it. Reopen the app
to verify persistence. Check import and export in a separate directory.
Close the app and test `MemPalace-CLI.exe doctor` and `MemPalace-CLI.exe mcp-config`.
Sign executables before generating final checksums if a signing identity is available.
