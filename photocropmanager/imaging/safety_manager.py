"""Read-only source policy and atomic, no-clobber image publication."""

from contextlib import contextmanager
from dataclasses import dataclass
import errno
import os
from pathlib import Path
import re
import shutil
import stat
from tempfile import mkstemp


class SafetyError(ValueError):
    pass


_DEVICES = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³])\Z", re.I)
_FORBIDDEN = frozenset('<>:"/\\|?*')


def _units(name):
    return len(name.encode("utf-16-le")) // 2


def _truncate(name, budget):
    while _units(name) > budget:
        name = name[:-1]
    return name


def validate_filename(name):
    if (type(name) is not str or not name or name.endswith((" ", "."))
            or any(char in _FORBIDDEN or ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in name)
            or _DEVICES.fullmatch(name.partition(".")[0].rstrip(" ")) or _units(name) > 255):
        raise SafetyError("输出文件名不符合 Windows 规则，或包含路径。")
    return name


def _inside(path, root):
    return path == root or root in path.parents


def _identity(path, *, follow=True):
    data = path.stat(follow_symlinks=follow)
    return data.st_dev, data.st_ino


def _within_existing(path, root):
    if _inside(path, root):
        return True
    root_id = _identity(root)
    return any(_identity(item) == root_id for item in (path, *path.parents) if item.is_dir())


@dataclass(frozen=True, slots=True)
class OutputGuard:
    source: Path
    directory: Path
    identity: tuple[int, int]

    def check_directory(self):
        if (self.directory.resolve(strict=True) != self.directory
                or not self.directory.is_dir()
                or _identity(self.directory) != self.identity):
            raise SafetyError("输出目录已变化，已停止导出。")

    @contextmanager
    def temporary_file(self, prefix=".photocrop-"):
        self.check_directory()
        if shutil.disk_usage(self.directory).free == 0:
            raise OSError(errno.ENOSPC, "输出磁盘空间不足")
        descriptor, name = mkstemp(prefix=prefix, suffix=".tmp", dir=self.directory)
        path = Path(name)
        data = os.fstat(descriptor)
        identity = data.st_dev, data.st_ino
        try:
            with os.fdopen(descriptor, "wb") as stream:
                yield stream, TemporaryOutput(self, path, identity)
        finally:
            try:
                if _identity(path, follow=False) == identity:
                    path.unlink()
            except FileNotFoundError:
                pass


@dataclass(frozen=True, slots=True)
class TemporaryOutput:
    guard: OutputGuard
    path: Path
    identity: tuple[int, int]

    def validate_identity(self):
        self.guard.check_directory()
        data = self.path.lstat()
        if not stat.S_ISREG(data.st_mode) or (data.st_dev, data.st_ino) != self.identity:
            raise SafetyError("临时输出文件已变化，已停止提交。")

    def publish(self, filename, before_attempt=None):
        filename = validate_filename(filename)
        suffix = Path(filename).suffix
        stem = filename[:-len(suffix)] if suffix else filename
        for index in range(10_000):
            ending = f"_{index:03d}{suffix}" if index else suffix
            name = _truncate(stem, 255 - _units(ending)) + ending
            target = self.guard.directory / validate_filename(name)
            if os.path.lexists(target):
                continue
            self.validate_identity()
            if before_attempt is not None:
                before_attempt(self, target)
                self.validate_identity()
            try:
                if os.name == "nt":
                    # Windows os.rename refuses replacement even if another writer wins the race.
                    os.rename(self.path, target)
                else:
                    os.link(self.path, target)
                return target
            except FileExistsError:
                continue
            except PermissionError:
                # Windows can report access denied for an existing directory.
                if os.path.lexists(target):
                    continue
                raise
        raise SafetyError("输出同名编号已用尽。")


class SafetyManager:
    @staticmethod
    def prepare(source, output_dir, *, source_dir=None):
        original = Path(source).resolve(strict=True)
        if not original.is_file():
            raise SafetyError("源图片不存在或不是普通文件。")
        root = Path(source_dir).resolve(strict=True) if source_dir is not None else original.parent
        if not root.is_dir() or not _within_existing(original.parent, root):
            raise SafetyError("源图片不在指定的源目录内。")
        requested = Path(os.path.abspath(output_dir))
        output = requested.resolve(strict=True)
        if not output.is_dir():
            raise SafetyError("输出路径必须是已存在的文件夹。")
        if (_within_existing(output, root) or _within_existing(root, output)
                or _within_existing(output, original.parent)):
            raise SafetyError("源目录与输出目录必须分离，不能相同或互相包含。")
        if requested != output:
            raise SafetyError("输出目录不能经由符号链接或目录联接。")
        return OutputGuard(original, output, _identity(output))

    @staticmethod
    def filename(source, extension, *, label="crop", filename=None):
        if filename is not None:
            validate_filename(filename)
            actual = Path(filename).suffix.lower()
            aliases = {".jpg": ".jpeg", ".tiff": ".tif"}
            if actual != extension and actual != aliases.get(extension):
                raise SafetyError("输出扩展名必须与所选编码格式一致。")
            return filename
        ending = f"_{label}{extension}"
        stem = _truncate(Path(source).stem, 255 - _units(ending) - 5)
        return validate_filename(stem + ending)
