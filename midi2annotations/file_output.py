"""Replace completed exports atomically without truncating existing files."""

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Iterator, TextIO


@contextmanager
def atomic_text_output(path: str | Path) -> Iterator[TextIO]:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=output.parent,
            prefix=f".{output.name}.", suffix=".tmp", delete=False,
        ) as handle:
            temporary = Path(handle.name)
            yield handle
        os.replace(temporary, output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def open_directory(path: str | Path) -> bool:
    """Open a directory in the system file explorer without crashing on failure."""
    target = Path(path).expanduser().resolve()
    if not target.is_dir():
        print(f"Warning: could not open folder (not a directory): {target}", file=sys.stderr)
        return False
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(
                ["open", str(target)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        else:
            if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
                raise OSError("no display environment detected")
            opener = shutil.which("xdg-open")
            if not opener:
                raise OSError("xdg-open is not available")
            subprocess.Popen(
                [opener, str(target)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        return True
    except (OSError, AttributeError, subprocess.SubprocessError) as exc:
        print(f"Warning: could not open annotations folder {target}: {exc}", file=sys.stderr)
        return False
