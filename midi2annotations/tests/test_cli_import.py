"""The CLI must import before optional MIDI dependencies are available."""

import os
from pathlib import Path
import subprocess
import sys

import pytest


def cli_interpreters():
    yield sys.executable
    python39 = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Python/Python39/python.exe"
    if python39.is_file() and str(python39) != sys.executable:
        yield str(python39)


@pytest.mark.parametrize("interpreter", list(cli_interpreters()))
def test_cli_help_imports_without_runtime_annotation_errors(interpreter):
    result = subprocess.run(
        [interpreter, "-B", "-m", "midi2annotations.main", "--help"],
        cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True,
        check=False, timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert "--group-tolerance" in result.stdout
    assert "--time-step" in result.stdout
