import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"


@pytest.fixture
def example(tmp_path):
    """Copy an example workspace into a temp dir (without its state)."""
    def make(name: str) -> Path:
        dst = tmp_path / name
        shutil.copytree(EXAMPLES / name, dst, ignore=shutil.ignore_patterns(".rule-anything", "__pycache__", "REPORT.md"))
        return dst
    return make
