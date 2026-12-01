"""Bounded background work. Workers return QImage data and never touch widgets."""

from collections import OrderedDict
from dataclasses import dataclass
import os
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot
from PySide6.QtGui import QColorSpace, QImage
from PIL import Image

from .decode_budget import DecodeBudget
from ..projects.file_identity import FileStamp
from ..projects.recovery import CONTROL
from ..imaging.export_engine import ExportResult, export_photo
from ..imaging.image_loader import UnsupportedImageError, generate_preview, read_metadata
from ..imaging.raw_decoder import RAW_SUFFIXES, RawNotSupportedError, backend_version, embedded_thumbnail

RASTER_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".tif", ".tiff", ".mpo"})
SUFFIXES = RASTER_SUFFIXES | RAW_SUFFIXES


@dataclass(frozen=True, slots=True)
class Discovered:
    key: str
    path: Path
    root: Path
    info: object = None
    error: str = ""
    stamp: FileStamp | None = None


def scan_paths(paths, destination=None, recursive=True, stop=None, emit=None, excludes=()):
    found, warnings, seen = [], [], set()
    last_report = 0
    excluded = tuple(Path(p).resolve() for p in (destination, *excludes) if p)
    counters = dict(scanned=0, repeated=0, unsupported=0, unreadable=0, inaccessible=0)

    def blocked(path):
        return any(path.is_relative_to(root) for root in excluded)

    def report(message):
        counters["inaccessible"] += 1
        if len(warnings) < 10:
            warnings.append(str(message))

    def add(candidate, root=None):
        counters["scanned"] += 1
        if candidate.name.startswith((".photocrop-", ".cropjob-")):
            return
        if candidate.suffix.lower() not in SUFFIXES:
            counters["unsupported"] += 1
            return
        try:
            if candidate.is_symlink() or candidate.is_junction():
                return
            path = candidate.resolve(strict=True)
            if not path.is_file() or blocked(path):
                return
            key = os.path.normcase(str(path))
            if key in seen:
                counters["repeated"] += 1
                return
            seen.add(key)
            root = root if root and path.is_relative_to(root) else path.parent
            stamp = FileStamp.read(path)
            info, error = None, ""
            try:
                info = read_metadata(path)
            except (ValueError, OSError, NotImplementedError) as exc:
                error = str(exc)
                if isinstance(exc, (UnsupportedImageError, NotImplementedError)):
                    counters["unsupported"] += 1
                elif isinstance(exc, PermissionError) or isinstance(exc.__cause__, PermissionError):
                    report(exc)
                else:
                    counters["unreadable"] += 1
            found.append(Discovered(key, path, root, info, error, stamp))
        except (OSError, RuntimeError) as exc:
            report(exc)
    def consume(candidate, root=None):
        nonlocal last_report
        add(candidate, root)
        if emit and (len(found) >= 96 or counters["scanned"] - last_report >= 256):
            emit(tuple(found), counters.copy())
            last_report = counters["scanned"]
            found.clear()

    for item in paths:
        if stop and stop.is_set():
            break
        try:
            item = Path(item)
            path = item.resolve(strict=True)
            if path != item.absolute() or blocked(path):
                continue
            if path.is_dir():
                for current, dirs, files in os.walk(path, onerror=report):
                    if stop and stop.is_set():
                        break
                    root = Path(current)
                    dirs[:] = sorted((d for d in dirs if recursive and not blocked(root / d)
                                      and not d.startswith(".photocrop-")
                                      and not (root / d).is_junction() and not (root / d).is_symlink()),
                                     key=str.casefold)
                    for name in sorted(files, key=str.casefold):
                        if stop and stop.is_set():
                            break
                        consume(root / name, path)
            else:
                consume(path)
        except (OSError, RuntimeError) as exc:
            report(exc)
    if emit:
        if found:
            emit(tuple(found), counters.copy())
        return counters, warnings
    return found, warnings


@dataclass(frozen=True, slots=True)
class Preview:
    info: object
    mapping: object
    image: QImage
    thumbnail: QImage
    warnings: tuple[str, ...] = ()


def _qimage(image):
    with image.convert("RGBA") as rgba:
        display = QImage(rgba.tobytes(), rgba.width, rgba.height, rgba.width * 4,
                         QImage.Format.Format_RGBA8888).copy()
        display.setColorSpace(QColorSpace(QColorSpace.NamedColorSpace.SRgb))
        return display


def decode(path, edge, *, thumbnail_only=False, raw_settings=None):
    if thumbnail_only and raw_settings is not None:
        image = embedded_thumbnail(path, edge)
        if image is not None:
            with image:
                return _qimage(image)
    source = generate_preview(path, edge) if raw_settings is None else generate_preview(path, edge, raw_settings)
    with source.image as image:
        if thumbnail_only:
            return _qimage(image)
        with image.copy() as thumb:
            thumb.thumbnail((120, 78), Image.Resampling.LANCZOS)
            return Preview(source.info, source.mapping, _qimage(image), _qimage(thumb), source.warnings)


def run_export(job):
    edit = job.edit
    if edit.raw and job.raw_backend:
        try:
            current = backend_version()
        except RawNotSupportedError as exc:
            return ExportResult(error_code=exc.error_code, error_message=str(exc))
        if job.raw_backend != current:
            return ExportResult(error_code="raw_backend_changed", error_message="RAW 后端版本已变化；请重新预览、确认并提交。")
    return export_photo(job.path, job.destination, source_dir=job.root, preset=edit.preset,
                        orientation=edit.orientation, crop=job.pixels or edit.crop, options=edit.options, control=CONTROL.get(), raw_settings=edit.raw)


class _Reply(QObject):
    done = Signal(object, object, str)


class _Task(QRunnable):
    def __init__(self, token, function, args):
        super().__init__()
        self.reply = _Reply()
        self.token, self.function, self.args = token, function, args

    def run(self):
        try:
            value = self.function(*self.args)
        except Exception as exc:
            self.reply.done.emit(self.token, None, str(exc) or type(exc).__name__)
        else:
            self.reply.done.emit(self.token, value, "")


class PhotoJobs(QObject):
    finished = Signal(object, object, str)
    progressed = Signal(object, object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.budget = DecodeBudget()
        self.pools = {name: QThreadPool(self) for name in ("scan", "decode", "export", "thumbnail", "storage", "preflight")}
        for pool in self.pools.values():
            pool.setMaxThreadCount(1)
        self.pools["thumbnail"].setMaxThreadCount(2)
        self.tasks = {}

    def start(self, lane, token, function, *args):
        task = _Task(token, function, args)
        task.reply.done.connect(self._done)
        self.tasks[token] = task
        self.pools[lane].start(task)

    @Slot(object, object, str)
    def _done(self, token, value, error):
        self.tasks.pop(token, None)
        self.finished.emit(token, value, error)


class PreviewCache:
    def __init__(self, count=5, capacity=64 * 1024**2):
        self.count, self.capacity = count, capacity
        self.items = OrderedDict()
        self.bytes = 0

    @staticmethod
    def cost(value):
        return value.image.sizeInBytes() + value.thumbnail.sizeInBytes()

    def get(self, key):
        value = self.items.get(key)
        if value is not None:
            self.items.move_to_end(key)
        return value

    def put(self, key, value):
        previous = self.items.pop(key, None)
        if previous is not None:
            self.bytes -= self.cost(previous)
        cost = self.cost(value)
        if cost <= self.capacity:
            self.items[key] = value
            self.bytes += cost
        self.trim()

    def trim(self):
        while len(self.items) > self.count or self.bytes > self.capacity:
            self.bytes -= self.cost(self.items.popitem(last=False)[1])

