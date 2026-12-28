"""Reject private development state and machine-specific data before publishing."""

from __future__ import annotations

import re
import sys
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

PRIVATE = {
    ".codex-project",
    ".codex",
    ".claude",
    ".cursor",
    ".venv",
    ".git",
    ".mempalace_manifest.json",
    ".env",
    "temp_patch.txt",
    "direct_url.json",
    ".test_tmp",
    "__pycache__",
    "endpoint.json",
    "memory-candidates",
    "library.sqlite3",
    "adaptive_baselines.json",
}
PROFILE = re.compile(rb"(?i)(?:[a-z]:[/\\]+users[/\\]+|/(?:users|home)/)[\w.-]+[/\\]")
SECRET = re.compile(
    rb"(?:gh[pousr]_[a-zA-Z0-9_]{26,}|github_pat_[A-Za-z0-9_]{40,}"
    rb"|sk-[a-zA-Z0-9_-]{32,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----)"
)


def check(name: str, data: bytes) -> None:
    parts = PurePosixPath(name.replace("\\", "/")).parts
    if (
        not parts
        or ".." in parts
        or any(
            part.lower() in PRIVATE
            or part.lower().endswith((".sqlite3", ".db", ".log", ".pyc", ".pem", ".key"))
            for part in parts
        )
    ):
        raise ValueError("Private or unexpected build file found. Inspect the local staging area.")
    if PROFILE.search(data) or SECRET.search(data):
        raise ValueError("Possible user path or credential found. Package rejected.")


def verify(path: Path) -> None:
    if path.name.endswith(".tar.gz"):
        with tarfile.open(path) as archive:
            for member in archive:
                if member.isdir():
                    continue
                if not member.isfile():
                    raise ValueError("Links and devices are not permitted in the source release.")
                check(member.name, archive.extractfile(member).read())
    elif path.suffix == ".whl":
        with zipfile.ZipFile(path) as archive:
            for member in archive.infolist():
                check(member.filename, archive.read(member))
    else:
        raise ValueError("Expected a Python source or wheel distribution.")
    print(f"Verified {path.name}")


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    for pattern in ("*.whl", "*.tar.gz"):
        packages = list(directory.glob(pattern))
        if not packages:
            raise SystemExit(f"No {pattern} to verify")
        for package in packages:
            verify(package)
