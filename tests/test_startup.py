"""Launch the actual app entry point as a separate process."""

from pathlib import Path
import os
import subprocess
import sys


PROJECT = Path(__file__).resolve().parents[1]


def test_offscreen_startup_enters_event_loop_and_exits_cleanly() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "photocropmanager", "--smoke-test"],
        cwd=PROJECT,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert "Qt startup: PASS; platform=offscreen" in result.stdout
