"""Catalog, runtime theme state and atomic storage."""

from dataclasses import replace
from datetime import datetime
import json
import logging
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from PySide6.QtCore import QObject, Signal

from .theme_model import ThemeModel
from .theme_validator import BUILTIN_IDS, USER_ID, ThemeError, ThemeValidator, read_json

from ..resources import ASSETS as PACKAGE_ASSETS
from ..storage_paths import StoragePaths

ASSETS = PACKAGE_ASSETS / "themes"
DEFAULT_ID = BUILTIN_IDS[0]
MAX_RECENT = 12


def config_root() -> Path:
    return StoragePaths.load().directory("config")


def atomic_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                prefix=".theme-", suffix=".tmp", delete=False) as stream:
            temp = Path(stream.name)
            json.dump(payload, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


class ThemeManager(QObject):
    theme_changed = Signal(object)  # effective theme, including a temporary preview
    catalog_changed = Signal()

    def __init__(self, root: Path | None = None):
        super().__init__()
        self.storage = StoragePaths.load(root)
        self.root = self.storage.directory("config")
        self._builtin = {key: ThemeValidator.validate(read_json(ASSETS / f"{key}.json"))
                         for key in BUILTIN_IDS}
        if any(key != theme.id for key, theme in self._builtin.items()):
            raise ThemeError("内置主题 ID 不匹配。")
        self._custom = {}
        self.recent: tuple[str, ...] = ()
        self._load_custom()
        self.applied = self._load_settings()
        self.current = self.applied

    @property
    def default(self) -> ThemeModel:
        return self._builtin[DEFAULT_ID]

    @property
    def builtins(self) -> tuple[ThemeModel, ...]:
        return tuple(self._builtin.values())

    @property
    def custom(self) -> tuple[ThemeModel, ...]:
        return tuple(sorted(self._custom.values(), key=lambda item: (item.name.casefold(), item.id)))

    def _managed(self, *parts: str) -> Path:
        if parts and parts[0] in ("themes", "logs"):
            path, parts = self.storage.directory(parts[0]), parts[1:]
        else:
            path = self.root
        for entry in (None, *parts):
            if entry is not None:
                path /= entry
            if path.is_symlink() or path.is_junction() or path.resolve() != path:
                raise ThemeError("配置路径不得经过符号链接或目录联接。")
        return path

    def _log(self, reason: str) -> None:
        # Avoid untrusted control characters in the log and keep the log bounded.
        message = " ".join(reason.split())[:400]
        logging.getLogger(__name__).warning("%s", message)
        try:
            path = self._managed("logs", "themes.log")
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists():
                info = path.stat()
                if info.st_nlink > 1 or not path.is_file():
                    return
                if info.st_size > 64 * 1024:
                    path.replace(self._managed("logs", "themes.previous.log"))
            with path.open("a", encoding="utf-8") as stream:
                stream.write(f"{datetime.now().isoformat(timespec='seconds')} {message}\n")
        except (OSError, ThemeError, RuntimeError):
            pass  # A damaged or unwritable config must never block startup.

    def _load_custom(self) -> None:
        try:
            paths = sorted(self._managed("themes").glob("*.json"))
        except (OSError, ThemeError, RuntimeError) as exc:
            self._log(f"无法读取自定义主题目录：{exc}")
            return
        for file in paths:
            try:
                if not USER_ID.fullmatch(file.stem):
                    raise ThemeError("自定义文件名无效。")
                item = ThemeValidator.validate(read_json(self._managed("themes", file.name)))
                if item.id != file.stem:
                    raise ThemeError("主题 ID 和文件名不一致。")
                self._custom[item.id] = item
            except (OSError, ThemeError, RuntimeError) as exc:
                self._log(f"跳过损坏的自定义主题 {file.name}：{exc}")

    def _load_settings(self) -> ThemeModel:
        try:
            path = self._managed("settings.json")
            if not path.exists():
                return self.default
            data = read_json(path)
            if (type(data) is not dict or set(data) != {"schema_version", "active_theme", "recent_colors"}
                    or type(data["schema_version"]) is not int or data["schema_version"] != 1):
                raise ThemeError("设置格式无效。")
            theme = ThemeValidator.validate(data["active_theme"])
            colors = data["recent_colors"]
            if type(colors) is not list or len(colors) > MAX_RECENT:
                raise ThemeError("最近颜色列表无效。")
            recent = tuple(dict.fromkeys(ThemeValidator.color(color) for color in colors))
            if theme.id in self._builtin:
                theme = self._builtin[theme.id]
            elif theme.id not in self._custom:
                raise ThemeError("已应用的自定义主题不存在或已损坏。")
            self.recent = recent
            return theme
        except (OSError, ThemeError, RuntimeError) as exc:
            self._log(f"应用设置不可用，恢复薄荷森林：{exc}")
            return self.default

    def preview(self, theme: ThemeModel) -> None:
        if self.current != theme:
            self.current = theme
            self.theme_changed.emit(theme)

    def cancel_preview(self) -> None:
        self.preview(self.applied)

    def apply(self, theme: ThemeModel, colors=()) -> None:
        theme = ThemeValidator.validate(theme.to_dict())
        if theme.id in self._builtin:
            if theme != self._builtin[theme.id]:
                raise ThemeError("请先把修改后的内置主题保存为自定义主题。")
        elif theme.id not in self._custom:
            raise ThemeError("请先保存自定义主题。")
        # Apply an exact snapshot without overwriting the library entry.
        recent = tuple(dict.fromkeys([*(ThemeValidator.color(c) for c in colors), *self.recent]))[:MAX_RECENT]
        atomic_json(self._managed("settings.json"), {
            "schema_version": 1, "active_theme": theme.to_dict(), "recent_colors": list(recent),
        })
        self.recent = recent
        self.applied = theme
        self.preview(theme)

    def _unique_name(self, name: str, exclude: str = "") -> str:
        name = ThemeValidator.label(name, "主题名称", 40)
        occupied = {item.name.casefold() for item in (*self.builtins, *self.custom) if item.id != exclude}
        if name.casefold() not in occupied:
            return name
        for index in range(2, len(occupied) + 3):
            suffix = f" ({index})"
            candidate = name[:40 - len(suffix)].rstrip() + suffix
            if candidate.casefold() not in occupied:
                return candidate
        raise ThemeError("无法生成独立名称。")

    def save(self, theme: ThemeModel, *, new: bool = False, name: str | None = None) -> ThemeModel:
        if not new and theme.id not in self._custom:
            raise ThemeError("只能覆盖已存在的自定义主题。")
        key = "custom_" + uuid4().hex if new else theme.id
        named = self._unique_name(theme.name if name is None else name, key)
        item = ThemeValidator.validate(replace(theme, id=key, name=named).to_dict())
        atomic_json(self._managed("themes", f"{key}.json"), item.to_dict())
        self._custom[key] = item
        self.catalog_changed.emit()
        return item

    def delete(self, key: str) -> None:
        if key not in self._custom:
            raise ThemeError("只能删除自定义主题。")
        if self.applied.id == key:
            self.apply(self.default)
        self._managed("themes", f"{key}.json").unlink()
        del self._custom[key]
        if self.current.id == key:
            self.cancel_preview()
        self.catalog_changed.emit()

    def import_theme(self, path: Path) -> ThemeModel:
        if path.suffix.lower() != ".json":
            raise ThemeError("主题文件必须使用 .json 扩展名。")
        return self.save(ThemeValidator.validate(read_json(path)), new=True)

    def export_theme(self, theme: ThemeModel, path: Path) -> None:
        if path.suffix.lower() != ".json":
            raise ThemeError("主题文件必须使用 .json 扩展名。")
        actual = path.resolve()
        if actual.is_relative_to(self.root.resolve()) or actual.is_relative_to(ASSETS.parent.resolve()):
            raise ThemeError("请选择配置目录和软件资源目录之外的导出位置。")
        if path.is_symlink() or path.is_junction():
            raise ThemeError("导出目标不得是链接。")
        atomic_json(path, ThemeValidator.validate(theme.to_dict()).to_dict())
