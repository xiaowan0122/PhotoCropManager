"""Explicit photo file changes. The standard exporter still uses no-clobber output."""
from dataclasses import replace
from pathlib import Path
import os
import shutil
import stat
from tempfile import TemporaryDirectory, mkdtemp

from PySide6.QtCore import QFile

from ..imaging.export_engine import ExportFormat, export_photo
from ..imaging.image_loader import read_metadata
from ..projects.file_identity import FileStamp, SourceChanged
from .photo_jobs import scan_paths

BACKUP_PREFIX = ".photocrop-originals-"
FORMATS = {".jpg": ExportFormat.JPEG, ".jpeg": ExportFormat.JPEG, ".png": ExportFormat.PNG,
           ".tif": ExportFormat.TIFF, ".tiff": ExportFormat.TIFF}


def supported_replacement(path, info):
    return info is not None and not info.raw and path.suffix.lower() in FORMATS


def check_source(path, stamp):
    if stamp is None:
        raise SourceChanged("请刷新列表后重试。")
    stamp.check(path)
    data = path.lstat()
    if not stat.S_ISREG(data.st_mode) or data.st_nlink != 1 or (
        getattr(data, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise SourceChanged("不能操作照片链接。")


def trash_photo(path, stamp):
    check_source(path, stamp)
    photo = QFile(str(path))
    if photo.moveToTrash():
        return path, None
    check_source(path, stamp)
    deleted = Path(mkdtemp(prefix=".photocrop-deleted-", dir=path.parent)) / path.name
    # Some volumes and Windows sessions have no accessible system recycle bin.
    # Keep the file recoverable on the same volume.
    path.rename(deleted)
    return path, deleted


def durable_copy(source, stream):
    with source.open("rb") as original:
        shutil.copyfileobj(original, stream)
    stream.flush()
    os.fsync(stream.fileno())


def replace_photo(job, backup_dirs, temporary):
    source = job.path
    check_source(source, job.stamp)
    fmt = FORMATS[source.suffix.lower()]
    edit = job.edit
    from ..projects.recovery import managed
    if temporary is not None:
        temporary = managed(temporary)
        temporary.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="PCM-replace-", dir=temporary) as stage:
        result = export_photo(source, stage, source_dir=job.root, preset=edit.preset,
                              orientation=edit.orientation, crop=job.pixels,
                              options=replace(edit.options, format=fmt))
        if not result.success:
            raise ValueError(result.error_message)
        info = read_metadata(result.output_path)
        check_source(source, job.stamp)
        backup_dir = backup_dirs.get(source.parent)
        if backup_dir is None:
            backup_dir = Path(mkdtemp(prefix=BACKUP_PREFIX, dir=source.parent))
            backup_dirs[source.parent] = backup_dir
        backup = backup_dir / source.name
        with TemporaryDirectory(prefix=".photocrop-staged-", dir=source.parent) as scratch:
            staged = Path(scratch) / "result"
            with staged.open("xb") as stream:
                durable_copy(result.output_path, stream)
            new_stamp = FileStamp.read(staged)
            original_copy = Path(scratch) / "original"
            with original_copy.open("xb") as stream:
                durable_copy(source, stream)
            check_source(source, job.stamp)
            original_copy.rename(backup)
            try:
                os.replace(staged, source)
            except OSError as exc:
                raise OSError(f"{exc} · 原图备份：{backup}") from exc
        return replace(info, path=source, name=source.name), new_stamp, backup


def replace_confirmed(jobs, temporary=None):
    results, backup_dirs = [], {}
    for job in jobs:
        try:
            info, stamp, backup = replace_photo(job, backup_dirs, temporary)
        except (OSError, ValueError) as exc:
            results.append((job.key, None, None, None, str(exc)))
        else:
            results.append((job.key, info, stamp, backup, ""))
    return results


def refresh_sources(roots, previous, destination, recursive, excludes, stop):
    records = []
    candidates = tuple(roots) + tuple(
        path for path in previous if path.parent not in roots and
        not (recursive and any(path.is_relative_to(root) for root in roots)))
    # A missing folder or individual file is expected. Access failures remain visible.
    candidates_set, previous_set = set(candidates), set(previous)
    available, missing, warnings = [], [], []
    for path in dict.fromkeys(candidates + tuple(previous)):
        if stop.is_set():
            return (), (), ()
        try:
            path.stat()
        except FileNotFoundError:
            if path in previous_set:
                missing.append(path)
        except OSError as exc:
            if len(warnings) < 10:
                warnings.append(str(exc))
        else:
            if path in candidates_set:
                available.append(path)
    source_dirs = (*roots, *(p.parent for p in previous))
    def is_output(path):
        return path and not any(root.is_relative_to(path) for root in source_dirs)
    _, scan_warnings = scan_paths(available, destination if is_output(destination) else None,
                                   recursive, stop, lambda batch, _: records.extend(batch),
                                   tuple(path for path in excludes if is_output(path)))
    return records, missing, warnings + scan_warnings
