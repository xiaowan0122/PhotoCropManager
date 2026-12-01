"""Versioned project snapshots, atomic writes, and source revalidation."""

from dataclasses import asdict, dataclass, field, fields, replace
import csv
import json
import math
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import time
from uuid import UUID, uuid4

from ..imaging.color_manager import ColorPolicy, MetadataPolicy
from ..imaging.crop_engine import Orientation
from ..imaging.crop_model import NormalizedCrop, PixelCrop
from ..imaging.export_engine import ExportOptions, ExportFormat, ExportMode, expected_output_size
from ..imaging.image_loader import read_metadata
from ..imaging.photo_model import PhotoInfo
from ..imaging.raw_decoder import RawMetadata, RawSettings
from ..imaging.size_presets import DEFAULT_PRESETS, SizePreset
from .edit_session import Edit, ExportJob, PhotoEntry
from .file_identity import FileStamp, SourceChanged
from .task_model import Task, TaskStatus

VERSION = 2
MAX_ROWS = 100_000
MAX_BYTES = 96 * 1024**2


def identifier(value):
    if type(value) is not str or len(value) != 32 or UUID(value).hex != value:
        raise ValueError("项目或任务标识无效。")
    return value


def safe_path(value):
    if type(value) is not str or not value or len(value) > 32760 or "\x00" in value:
        raise ValueError("项目路径无效。")
    p = Path(value)
    if not p.is_absolute() or ".." in p.parts:
        raise ValueError("必须使用有效绝对路径。")
    return p


def optional_path(value):
    return safe_path(value) if value is not None else None


def positive(value, optional=False):
    if optional and value is None:
        return None
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError("无效整数。")
    return value


def timestamp(value, optional=False):
    if optional and value is None:
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("无效时间。")
    return value


def as_path(value):
    return str(value) if value is not None else None


def edit_data(edit):
    if edit is None:
        return None
    return {"preset": edit.preset.to_dict(), "orientation": edit.orientation, "crop": edit.crop.to_dict(),
            "options": asdict(edit.options), "raw": asdict(edit.raw) if edit.raw else None}


def options_from(data):
    if type(data) is not dict or data.keys() != {f.name for f in fields(ExportOptions)}:
        raise ValueError("输出参数字段不完整。")
    result = ExportOptions(**{**data, "format": ExportFormat(data["format"]), "mode": ExportMode(data["mode"]),
                              "color": ColorPolicy(data["color"]), "metadata": MetadataPolicy(data["metadata"]),
                              "jpeg_background": tuple(data["jpeg_background"])})
    if (type(result.jpeg_quality) is not int or not 1 <= result.jpeg_quality <= 100
            or result.dpi is not None and (type(result.dpi) is not int or not 1 <= result.dpi <= 9600)
            or type(result.allow_upscale) is not bool or type(result.approximate_ratio) is not bool
            or len(result.jpeg_background) != 3
            or any(type(c) is not int or not 0 <= c <= 255 for c in result.jpeg_background)
            or (result.mode == ExportMode.CUSTOM and any(type(x) is not int or not 1 <= x <= 100000
                                                         for x in (result.width, result.height)))
            or (result.mode != ExportMode.CUSTOM and (result.width is not None or result.height is not None))):
        raise ValueError("输出参数无效。")
    return result


def edit_from(data):
    if data is None:
        return None
    return Edit(SizePreset.from_dict(data["preset"]), Orientation(data["orientation"]),
                NormalizedCrop.from_dict(data["crop"]), options_from(data["options"]),
                RawSettings(**data["raw"]) if data.get("raw") is not None else None)


def stamp_from(data):
    if data is None:
        return None
    values = {f.name: data[f.name] for f in fields(FileStamp)}
    if any(type(value) is not int or abs(value) >= 2**128 for value in values.values()):
        raise ValueError("源文件身份无效。")
    if any(values[name] < 0 for name in ("device", "inode", "size")):
        raise ValueError("源文件身份无效。")
    return FileStamp(**values)


def photo_data(entry):
    info = asdict(entry.info) if entry.info else None
    if info:
        info["path"] = str(entry.path)
    relative = str(entry.path.relative_to(entry.root)) if entry.path.is_relative_to(entry.root) else None
    return {"id": entry.key, "path": str(entry.path), "root": str(entry.root), "relative": relative,
            "info": info, "stamp": asdict(entry.stamp) if entry.stamp else None, "edit": edit_data(entry.edit),
            "revision": entry.revision, "confirmed": entry.confirmed, "exported": entry.exported,
            "output": as_path(entry.output), "read_error": entry.read_error, "export_error": entry.export_error,
            "source_state": entry.source_state}


def photo_from(data):
    path, root = safe_path(data["path"]), safe_path(data["root"])
    if not path.is_relative_to(root) or data["relative"] != str(path.relative_to(root)):
        raise ValueError("项目照片相对路径不匹配。")
    info = data["info"]
    if info:
        raw = info.get("raw")
        if raw is not None:
            raw = RawMetadata(**{**raw, "sensor_size": tuple(raw["sensor_size"]), "active_size": tuple(raw["active_size"]),
                                 "embedded_size": tuple(raw["embedded_size"]) if raw["embedded_size"] else None,
                                 "white_balance": tuple(raw["white_balance"])})
        info = PhotoInfo(**{**info, "raw": raw, "path": path, "name": path.name, "bits_per_sample": tuple(info["bits_per_sample"])})
        if (any(type(n) is not int or not 1 <= n <= 100000 for n in (*info.original_size, *info.oriented_size))
                or info.exif_orientation not in range(1, 9)):
            raise ValueError("项目照片尺寸或方向无效。")
    edit = edit_from(data["edit"])
    revision = positive(data["revision"])
    confirmed, exported = positive(data["confirmed"], True), positive(data["exported"], True)
    if any(n is not None and n > revision for n in (confirmed, exported)) or (edit is not None and info is None):
        raise ValueError("照片版本不一致。")
    if edit:
        if bool(edit.raw) != bool(info.raw):
            raise ValueError("RAW 编辑参数与照片不匹配。")
        edit.crop.pixels(*info.oriented_size)
    key = data["id"]
    if type(key) is not str or not key or len(key) > 32760:
        raise ValueError("照片 ID 无效。")
    return PhotoEntry(key, path, root, info, edit, str(data["read_error"])[:4096], str(data["export_error"])[:4096],
                      revision, confirmed, exported, stamp=stamp_from(data["stamp"]),
                      source_state=str(data.get("source_state", ""))[:128], output=optional_path(data["output"]))


def job_data(job):
    return {"id": job.task_id, "photo": job.key, "revision": job.revision, "path": str(job.path),
            "root": str(job.root), "destination": str(job.destination), "edit": edit_data(job.edit),
            "stamp": asdict(job.stamp) if job.stamp else None, "pixels": job.pixels.to_dict() if job.pixels else None,
            "project": job.project_id, "raw_backend": job.raw_backend}


def job_from(data):
    source, root = safe_path(data["path"]), safe_path(data["root"])
    edit = edit_from(data["edit"])
    if not source.is_relative_to(root) or edit is None:
        raise ValueError("任务缺少有效照片或裁剪。")
    return ExportJob(str(data["photo"]), positive(data["revision"]), source, root, safe_path(data["destination"]),
                     edit, identifier(data["id"]), stamp_from(data["stamp"]),
                     PixelCrop.from_dict(data["pixels"]) if data["pixels"] else None, identifier(data["project"]), str(data.get("raw_backend", ""))[:256])


def task_data(task):
    return {"job": job_data(task.job), "status": task.status, "submitted": task.submitted,
            "started": task.started, "finished": task.finished, "error": task.error, "category": task.category,
            "output": as_path(task.output), "attempts": task.attempts, "details": dict(task.details)}


def task_from(data):
    return Task(job_from(data["job"]), TaskStatus(data["status"]), timestamp(data["submitted"]),
                timestamp(data["started"], True), timestamp(data["finished"], True), str(data["error"])[:4096],
                str(data["category"])[:100], optional_path(data["output"]), positive(data["attempts"]),
                details=data.get("details", {}) if isinstance(data.get("details", {}), dict) else {})


@dataclass(slots=True)
class Project:
    project_id: str = field(default_factory=lambda: uuid4().hex)
    name: str = "未命名项目"
    created: float = field(default_factory=time)
    destination: Path | None = None
    preset: SizePreset = DEFAULT_PRESETS[0]
    default_options: ExportOptions = ExportOptions()
    entries: list[PhotoEntry] = field(default_factory=list)
    tasks: list[Task] = field(default_factory=list)
    current: str | None = None
    filters: dict = field(default_factory=dict)
    file: Path | None = None
    folder_roots: list[Path] | None = None

    def snapshot(self, clean=False):
        return {"schema_version": VERSION, "project_id": self.project_id, "name": self.name,
                "created": self.created, "modified": time(), "clean_shutdown": clean, "file": as_path(self.file),
                "destination": as_path(self.destination), "sources": list(dict.fromkeys(str(e.root) for e in self.entries)),
                "default_preset": self.preset.to_dict(), "default_options": asdict(self.default_options),
                "photos": [photo_data(e) for e in self.entries], "tasks": [task_data(t) for t in self.tasks],
                "current": self.current, "filters": dict(self.filters),
                "refresh_folders": [str(path) for path in self.folder_roots] if self.folder_roots is not None else None}


def migrate(data):
    if type(data) is not dict or type(data.get("schema_version")) is not int or data["schema_version"] not in (1, VERSION):
        raise ValueError("不支持此项目文件版本。")
    # v1 contains raster edits; absent RAW configuration has the same meaning as null.
    return {**data, "schema_version": VERSION} if data["schema_version"] == 1 else data


def parse(data):
    data = migrate(data)
    if any(type(data[k]) is not list or len(data[k]) > MAX_ROWS for k in ("photos", "tasks")):
        raise ValueError("项目超过行数上限或结构无效。")
    project_id = identifier(data["project_id"])
    entries = [photo_from(row) for row in data["photos"]]
    tasks = [task_from(row) for row in data["tasks"]]
    ids = {e.key for e in entries}
    if (len(ids) != len(entries) or len({t.job.task_id for t in tasks}) != len(tasks)
            or any(t.job.key not in ids or t.job.project_id != project_id for t in tasks)):
        raise ValueError("项目含有重复或与项目不符的 ID。")
    filters = data["filters"]
    if type(filters) is not dict:
        raise ValueError("筛选设置无效。")
    filters = {k: v for k, v in filters.items() if type(v) in (str, int, bool) and len(str(v)) <= 512}
    folders = data.get("refresh_folders")
    if folders is not None:
        if type(folders) is not list or len(folders) > MAX_ROWS:
            raise ValueError("刷新目录列表无效。")
        folders = [path for item in folders if (path := optional_path(item)) is not None]
    return Project(project_id, str(data["name"])[:200], timestamp(data["created"]),
                   optional_path(data["destination"]), SizePreset.from_dict(data["default_preset"]),
                   options_from(data["default_options"]), entries, tasks, data["current"] if data["current"] in ids else None,
                   filters, optional_path(data["file"]), folders)


def read_json(path, limit=MAX_BYTES):
    if path.is_symlink() or path.is_junction():
        raise ValueError("不读取链接项目。")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError("JSON 文件过大。")
        return json.loads(data)


def atomic_bytes(path, payload):
    if path.is_symlink() or path.is_junction():
        raise ValueError("不写入链接路径。")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".cropjob-", suffix=".tmp", delete=False) as stream:
            temp = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def write_json(path, data):
    atomic_bytes(path, json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8"))


def save_project(path, data):
    path = Path(path).absolute()
    if path.suffix.lower() != ".cropjob" or path.is_symlink() or path.is_junction():
        raise ValueError("请选择普通 .cropjob 项目文件。")
    if path.exists():
        try:
            previous = read_json(path)
            parse(previous)
        except (ValueError, OSError, TypeError, KeyError, RecursionError):
            previous = None
        if previous is not None:
            write_json(path.with_suffix(".cropjob.bak"), previous)
    write_json(path, data)


def source_status(entry):
    try:
        if entry.stamp is not None:
            entry.stamp.check(entry.path)
        elif not entry.path.is_file():
            raise FileNotFoundError
    except FileNotFoundError:
        return "源文件丢失"
    except (OSError, SourceChanged):
        return "源文件发生变化"
    return ""


def load_project(path, recovery_root=None, *, validate_sources=True):
    path = Path(path).absolute()
    if path.suffix.lower() != ".cropjob":
        raise ValueError("只支持 .cropjob 项目。")
    try:
        raw = read_json(path)
        project = parse(raw)
        backup = False
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as original:
        try:
            raw = read_json(path.with_suffix(".cropjob.bak"))
            project = parse(raw)
            backup = True
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            raise ValueError(f"项目及备份无法读取：{original}") from original
    if validate_sources:
        for entry in project.entries:
            entry.source_state = source_status(entry)
    if recovery_root is not None:
        from .recovery import reconcile
        reconcile(project, recovery_root)
    return project, backup, bool(raw.get("clean_shutdown", False))


def inspect_relocation(entry, path):
    path = Path(path).resolve(strict=True)
    stamp = FileStamp.read(path)
    info = read_metadata(path)
    previous = entry.info
    same_geometry = previous is not None and (
        previous.original_size, previous.oriented_size, previous.exif_orientation
    ) == (info.original_size, info.oriented_size, info.exif_orientation)
    same = stamp == entry.stamp and same_geometry
    return path, stamp, info, same, same_geometry


def relocate(entry, observation, root=None, *, accept_change=False):
    path, stamp, info, same, geometry = observation
    stamp.check(path)
    if not same and not accept_change:
        raise ValueError("源文件身份不同，需要明确确认。")
    entry.path, entry.stamp, entry.info = path, stamp, info
    entry.root = root if root and path.is_relative_to(root) else path.parent
    entry.source_state = entry.read_error = ""
    if not same:
        if entry.edit and not geometry:
            old = entry.edit
            entry.edit = None
            try:
                entry.initialize(old.preset)
                entry.reframe(orientation=old.orientation, center=True)
            except ValueError:
                entry.initialize(SizePreset("square", "正方形", 1, 1, "ratio"))
            entry.edit = replace(entry.edit, options=old.options, raw=(old.raw or entry.edit.raw) if info.raw else None)
        elif entry.edit and bool(entry.edit.raw) != bool(info.raw):
            from ..imaging.raw_decoder import DEFAULT_RAW
            entry.edit = replace(entry.edit, raw=DEFAULT_RAW if info.raw else None)
        entry.revision += 1
        entry.confirmed = None
        entry.export_error = ""
        entry.undo.clear()
        entry.redo.clear()


def report_rows(tasks):
    report_fields = {"bit_depth", "color_space", "raw_backend", "source_size", "original_width", "original_height", "cropped_width", "cropped_height",
                     "output_width", "output_height", "duration_ms", "output_bytes", "recovered"}
    return [{"task_id": t.job.task_id, "source": t.job.path.name,
             "output_name": t.output.name if t.output else "", "output": as_path(t.output),
             "size": t.job.edit.preset.name, "format": t.job.edit.options.format, "revision": t.job.revision,
             "status": t.status, "category": t.category, "reason": t.error,
             **{k: v for k, v in t.details.items() if k in report_fields}} for t in tasks]


def save_report(path, rows):
    path = Path(path)
    if path.suffix.casefold() == ".json":
        payload = json.dumps(rows, ensure_ascii=False, indent=2).encode("utf-8")
    elif path.suffix.casefold() == ".csv":
        from io import StringIO
        stream = StringIO(newline="")
        keys = list(dict.fromkeys(k for row in rows for k in row))
        writer = csv.DictWriter(stream, fieldnames=keys)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: ("'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@", "\t", "\r"))
                                 else v) for k, v in row.items()})
        payload = stream.getvalue().encode("utf-8-sig")
    else:
        raise ValueError("报告扩展名必须为 .csv 或 .json。")
    atomic_bytes(path, payload)

