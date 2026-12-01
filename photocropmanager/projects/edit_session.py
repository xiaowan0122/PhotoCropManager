"""In-memory, per-photo edit state. All mutations belong to the UI thread."""

from dataclasses import dataclass, field, replace
from pathlib import Path

from ..imaging.crop_engine import Orientation, clamp_crop, plan_center_crop
from ..imaging.crop_model import NormalizedCrop
from ..imaging.export_engine import ExportOptions
from ..imaging.photo_model import PhotoInfo
from ..imaging.raw_decoder import DEFAULT_RAW, RawSettings
from ..imaging.size_presets import SizePreset
from .file_identity import FileStamp
from ..imaging.crop_model import PixelCrop


@dataclass(frozen=True, slots=True)
class Edit:
    preset: SizePreset
    orientation: Orientation
    crop: NormalizedCrop
    options: ExportOptions = ExportOptions()
    raw: RawSettings | None = None


@dataclass(frozen=True, slots=True)
class ExportJob:
    key: str
    revision: int
    path: Path
    root: Path
    destination: Path
    edit: Edit
    task_id: str = ""
    stamp: FileStamp | None = None
    pixels: PixelCrop | None = None
    project_id: str = ""
    raw_backend: str = ""


@dataclass(slots=True)
class PhotoEntry:
    key: str
    path: Path
    root: Path
    info: PhotoInfo | None = None
    edit: Edit | None = None
    read_error: str = ""
    export_error: str = ""
    revision: int = 0
    confirmed: int | None = None
    exported: int | None = None
    inflight: int | None = None
    undo: list[Edit] = field(default_factory=list)
    redo: list[Edit] = field(default_factory=list)
    stamp: FileStamp | None = None
    source_state: str = ""
    output: Path | None = None

    @property
    def size(self):
        return self.info.oriented_size

    @property
    def pixels(self):
        return self.edit.crop.pixels(*self.size)

    @property
    def status(self):
        if self.source_state:
            return self.source_state
        if self.read_error or self.export_error:
            return "失败"
        if self.exported == self.revision:
            return "已导出"
        if self.confirmed == self.revision:
            return "已确认"
        return "已编辑" if self.revision else "待确认"

    @property
    def unsaved(self):
        return (self.revision > 0 or self.confirmed is not None) and self.exported != self.revision

    @property
    def edit_status(self):
        if self.source_state:
            return self.source_state
        if self.confirmed == self.revision:
            return "已确认"
        return "已编辑" if self.revision else "待编辑"

    @property
    def protected(self):
        return self.revision > 0 or self.confirmed is not None or self.exported is not None

    def initialize(self, preset, options=ExportOptions(), direction=Orientation.AUTO, raw=DEFAULT_RAW):
        if self.edit is None:
            rect = plan_center_crop(*self.size, preset.ratio, direction).crop
            self.edit = Edit(preset, direction, rect.normalized(*self.size), options=options, raw=raw if self.info.raw else None)

    def _apply(self, edit):
        self.edit = edit
        self.revision += 1
        self.confirmed = None
        self.export_error = ""

    def commit(self, edit):
        if edit == self.edit:
            return False
        self.undo.append(self.edit)
        del self.undo[:-100]
        self.redo.clear()
        self._apply(edit)
        return True

    def history(self, redo=False):
        source, target = (self.redo, self.undo) if redo else (self.undo, self.redo)
        if not source:
            return False
        target.append(self.edit)
        self._apply(source.pop())
        return True

    def set_crop(self, crop):
        return self.commit(replace(self.edit, crop=crop.normalized(*self.size)))

    def reframed(self, *, preset=None, orientation=None, center=False):
        preset = preset or self.edit.preset
        orientation = orientation or self.edit.orientation
        if not center and (preset, orientation) == (self.edit.preset, self.edit.orientation):
            return self.edit
        fresh = plan_center_crop(*self.size, preset.ratio, orientation).crop
        if not center:
            old = self.pixels
            fresh = clamp_crop(fresh, *self.size, left=(old.left + old.right - fresh.crop_width) / 2,
                               top=(old.top + old.bottom - fresh.crop_height) / 2)
        return replace(self.edit, preset=preset, orientation=orientation, crop=fresh.normalized(*self.size))

    def reframe(self, *, preset=None, orientation=None, center=False):
        return self.commit(self.reframed(preset=preset, orientation=orientation, center=center))

    def confirm(self):
        self.confirmed = self.revision

    def job(self, destination, options=None):
        self.confirm()
        self.inflight = self.revision
        return ExportJob(self.key, self.revision, self.path, self.root, destination,
                         self.edit if options is None else replace(self.edit, options=options))

    def finish(self, revision, result=None, failure=""):
        self.inflight = None
        if revision != self.revision:
            return False
        if result is not None and result.success:
            self.exported = revision
            self.output = result.output_path
            self.export_error = ""
        else:
            self.export_error = failure or (result.error_message if result is not None else "") or "无法保存照片。"
        return True

