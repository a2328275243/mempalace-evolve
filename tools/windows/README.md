# Rebuilding the Windows x64 release

Use Windows x64 with Python 3.11.9 or later, pip, the .NET Framework 4 compiler
and a clean, short staging path. Build the wheel with `python -m build`.
Place these two verified inputs in the staging directory.

- [CPython 3.13.17 embeddable x64](https://www.python.org/ftp/python/3.13.17/python-3.13.17-embed-amd64.zip) as `embed.zip`
- [NSIS 3.13](https://downloads.sourceforge.net/project/nsis/NSIS%203/3.13/nsis-3.13.zip) as `nsis.zip`

Run `mempalace doctor` once with the default backend to cache the Chroma model.
The builder checks the input archives and uses the pinned Windows dependencies.
Always start with an empty staging directory except for the two archives.

```powershell
python tools/windows/build.py package/v0.2.0 --wheel dist/mempalace_evolve-0.2.0-py3-none-any.whl --model "$HOME\.cache\chroma\onnx_models\all-MiniLM-L6-v2\onnx.tar.gz"
```

The `release` subdirectory contains the ZIP and installer. Extract both into
independent directories before publishing. The installer accepts
`/S /PORTABLE /D=C:\test-path` for extraction without creating registry entries
or shortcuts. Verify the version, doctor checks, interactive recall after
restart, and MCP configuration. Sign the executables before generating final
checksums if a signing identity is available.
