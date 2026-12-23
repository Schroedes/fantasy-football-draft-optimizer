import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    import data  # noqa: E402
except ImportError:  # the app's own environment has no pandas/numba: leave these files out of its test run
    data, collect_ignore_glob = None, ["test_*.py"]


def pytest_collection_modifyitems(items):
    """The archive is git-ignored; without it these tests cannot run (see README)."""
    if not (data.RAW / "manifest.jsonl").exists():
        for i in items:
            i.add_marker(pytest.mark.skip(reason="run scripts/research/archive.py all first"))
