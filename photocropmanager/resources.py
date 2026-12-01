"""Read-only paths shared by source, portable and one-file layouts."""
from pathlib import Path

_PACKAGE = Path(__file__).resolve().parent
ASSETS = _PACKAGE / "assets"


def documentation(name):
    """Return an optional packaged guide/license file, independent of working directory."""
    return _PACKAGE / "release-docs" / name

