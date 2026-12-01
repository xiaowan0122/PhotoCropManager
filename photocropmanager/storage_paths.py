"""Resolve application storage independently of the working and extraction directories."""
from dataclasses import dataclass
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

from .projects.project_store import read_json, safe_path, write_json
from .projects.recovery import managed

DIRECTORIES = {
    "config": "config",
    "themes": "themes",
    "logs": "logs",
    "cache": "cache",
    "recovery": "projects/recovery",
    "projects": "projects",
    "reports": "reports",
    "temporary": "temp",
    "output": "output",
}


def writable(path):
    path = managed(path)
    path.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(prefix=".photocrop-probe-", dir=path):
        pass
    return path


def default_location():
    fallback = Path(os.environ["LOCALAPPDATA"]) / "PhotoCropManager-V1"
    if getattr(sys, "frozen", False):
        beside_exe = Path(sys.executable).absolute().parent / "PhotoCropManager_Data"
        try:
            return writable(beside_exe), True
        except (OSError, ValueError, RuntimeError):
            pass
    return fallback, False


@dataclass(frozen=True, slots=True)
class StoragePaths:
    anchor: Path
    portable: bool
    overrides: dict
    explicit: bool = False

    @classmethod
    def load(cls, explicit=None):
        if explicit is not None:
            return cls(Path(explicit).absolute(), False, {}, True)
        anchor, portable = default_location()
        overrides = {}
        try:
            known = read_json(managed(anchor) / "storage-paths.json", 65536)
            if isinstance(known, dict):
                for key, value in known.items():
                    if key not in DIRECTORIES or not isinstance(value, str):
                        continue
                    try:
                        portable_path = value.startswith("./")
                        path = safe_path(str(anchor / value[2:]) if portable_path else value)
                        overrides[key] = managed(path)
                    except (OSError, ValueError, RuntimeError):
                        continue
        except (OSError, ValueError, RuntimeError):
            pass
        return cls(anchor, portable, overrides)

    def default(self, key):
        if key == "config" and not self.portable:
            return self.anchor
        return self.anchor / DIRECTORIES[key]

    def directory(self, key):
        return self.overrides.get(key, self.default(key))

    def save(self, entries):
        overrides = {}
        for key in DIRECTORIES:
            text = entries.get(key, "").strip()
            if text:
                path = managed(safe_path(text))
                if path != self.default(key):
                    overrides[key] = path
        if overrides == self.overrides:
            return False
        for path in set(overrides.values()):
            writable(path)
        portable = {
            key: "./" + path.relative_to(self.anchor).as_posix()
            if path != self.anchor and path.is_relative_to(self.anchor) else str(path)
            for key, path in overrides.items()
        }
        write_json(writable(self.anchor) / "storage-paths.json", portable)
        return True
