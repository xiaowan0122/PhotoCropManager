"""On-demand images keyed by original identity and decode configuration."""

import hashlib
import os
from pathlib import Path
from threading import RLock

from PySide6.QtGui import QImageReader

from ..projects.project_store import atomic_bytes
from ..projects.recovery import managed

MIB = 1024 ** 2


class DiskThumbnails:
    def __init__(self, root, capacity=1024 * MIB):
        self.root = Path(root) / "thumbnails-v1"
        self.capacity = capacity
        self.lock = RLock()
        self.index = None
        self.bytes = 0

    @staticmethod
    def key(path, stamp, orientation, edge):
        return hashlib.sha256(repr((str(path), stamp, orientation, edge, "EXIF-color-v1")).encode()).hexdigest()

    def _load(self):
        managed(self.root)
        if self.index is not None:
            return
        entries = []
        for file in self.root.glob("*.png"):
            if len(file.stem) == 64 and all(c in "0123456789abcdef" for c in file.stem):
                try:
                    if not file.is_symlink() and not file.is_junction():
                        stamp = file.stat()
                        if stamp.st_nlink == 1:
                            entries.append((stamp.st_mtime_ns, file, stamp.st_size))
                except OSError:
                    continue
        self.index = {file: size for _, file, size in sorted(entries)}
        self.bytes = sum(self.index.values())
        while self.bytes > self.capacity and self.index:
            self._remove(next(iter(self.index)))

    def _remove(self, path):
        managed(self.root)
        if not path.is_symlink() and not path.is_junction():
            if path.exists() and path.stat().st_nlink == 1:
                path.unlink(missing_ok=True)
        self.bytes -= self.index.pop(path)

    def trim(self, capacity=None):
        with self.lock:
            self._load()
            if capacity is not None:
                self.capacity = capacity
            while self.bytes > self.capacity and self.index:
                self._remove(next(iter(self.index)))
            return self.bytes

    def clear(self):
        with self.lock:
            self._load()
            for path in tuple(self.index):
                self._remove(path)
            return self.bytes

    def load(self, path, stamp, orientation, edge, decoder):
        if stamp:
            stamp.check(path)
        file = self.root / (self.key(path, stamp, orientation, edge) + ".png")
        try:
            with self.lock:
                self._load()
                if (file in self.index and file.is_file() and not file.is_symlink()
                        and not file.is_junction() and file.stat().st_nlink == 1):
                    reader = QImageReader(str(file), b"png")
                    dimensions = reader.size()
                    if dimensions.isValid() and max(dimensions.width(), dimensions.height()) <= edge:
                        image = reader.read()
                        if not image.isNull():
                            self.index[file] = self.index.pop(file)
                            os.utime(file, None)
                            return image
                    self._remove(file)
        except (ValueError, OSError):
            return decoder(path, edge, thumbnail_only=True)
        image = decoder(path, edge, thumbnail_only=True)
        if stamp:
            stamp.check(path)
        from PySide6.QtCore import QByteArray, QBuffer, QIODevice
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if image.save(buffer, "PNG"):
            payload = bytes(data)
            try:
                with self.lock:
                    if len(payload) <= self.capacity and file not in self.index:
                        managed(self.root)
                        atomic_bytes(file, payload)
                        self.index[file] = len(payload)
                        self.bytes += len(payload)
                        self.trim()
            except (OSError, ValueError):
                pass
        return image

