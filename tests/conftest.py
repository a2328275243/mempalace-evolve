"""Pytest configuration — shared fixtures for all tests."""

import atexit
import os
import shutil
import tempfile
from pathlib import Path

import pytest

# Isolate simultaneous pytest runs and never touch a configured user palace.
_TEST_ROOT = Path(tempfile.mkdtemp(prefix="mempalace_tests_")).resolve()
os.environ["MEMPALACE_ROOT"] = str(_TEST_ROOT / "global_mempalace")
os.environ["MEMPALACE_PATH"] = str(_TEST_ROOT / "default_palace")
os.environ.setdefault("MEMPALACE_EMBEDDING_BACKEND", "hash")
os.environ["MEMPALACE_ADAPTIVE_BASELINES_PATH"] = str(_TEST_ROOT / "adaptive_baselines.json")


def _cleanup_test_root():
    """Only remove this process's test data."""
    shutil.rmtree(_TEST_ROOT, ignore_errors=True)


# Register cleanup
atexit.register(_cleanup_test_root)


@pytest.fixture(scope="session")
def test_root():
    """Session-scoped temporary test root. Cleaned at exit."""
    return _TEST_ROOT


@pytest.fixture
def tmp_palace():
    """Release Chroma threads and file handles before removing each test palace."""
    from mempalace_evolve.core.chroma_helper import close_client

    palace_dir = Path(tempfile.mkdtemp(dir=_TEST_ROOT))
    try:
        yield str(palace_dir)
    finally:
        close_client(str(palace_dir / "palace"))
        close_client(str(palace_dir))
        shutil.rmtree(palace_dir, ignore_errors=True)


@pytest.fixture
def palace(tmp_palace):
    """Create a MemPalace instance with a temporary directory."""
    from mempalace_evolve.sdk import MemPalace

    with MemPalace(tmp_palace, wing="test") as instance:
        yield instance


@pytest.fixture
def palace_with_kg(tmp_palace):
    """Create a MemPalace instance with sample knowledge graph data."""
    from mempalace_evolve.sdk import MemPalace

    p = MemPalace(tmp_palace, wing="test")
    p.add_fact("Python", "is_a", "programming_language")
    p.add_fact("Flask", "uses", "Python")
    p.add_fact("JWT", "is_a", "auth_standard")
    with p:
        yield p
