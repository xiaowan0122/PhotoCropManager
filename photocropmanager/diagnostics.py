"""Bounded local operational log; no network or pixel data."""
from datetime import datetime
import json
from pathlib import Path
from threading import RLock

from . import __version__
from .projects.recovery import managed

_LOCK = RLock()
LIMIT = 256 * 1024
NAMES = ("application.log", "application.previous.log")


def _plain(text, limit):
    return " ".join(str(text).split())[:limit]


def _checked(root, name, logs=None):
    path = managed(logs if logs is not None else Path(root) / "logs") / name
    if path.is_symlink() or path.is_junction() or (path.exists() and
            (not path.is_file() or path.stat().st_nlink != 1)):
        raise ValueError("日志文件必须是普通文件。")
    return path


def record(root, module, category, details="", task_id="", *, logs=None):
    payload = dict(time=datetime.now().astimezone().isoformat(timespec="seconds"), version=__version__,
                   module=_plain(module, 64), category=_plain(category, 64), task_id=_plain(task_id, 64),
                   detail=_plain(details, 600))
    data = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
    with _LOCK:
        try:
            path = _checked(root, NAMES[0], logs)
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size + len(data) > LIMIT:
                path.replace(_checked(root, NAMES[1], logs))
            with path.open("ab") as stream:
                stream.write(data)
        except (OSError, ValueError, RuntimeError):
            pass


def contents(root, *, logs=None):
    with _LOCK:
        blocks = []
        for name in reversed(NAMES):
            try:
                with _checked(root, name, logs).open("rb") as stream:
                    blocks.append(stream.read(LIMIT).decode("utf-8", errors="replace"))
            except (OSError, ValueError, RuntimeError):
                continue
        return "".join(blocks)

