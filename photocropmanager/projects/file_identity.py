"""Source file identity captured at import and checked before publication."""

from dataclasses import dataclass
import stat
from pathlib import Path


@dataclass(frozen=True, slots=True)
class FileStamp:
    device: int
    inode: int
    size: int
    modified_ns: int

    @classmethod
    def read(cls, path):
        path = Path(path)
        value = path.stat()
        if not stat.S_ISREG(value.st_mode):
            raise FileNotFoundError(f"源路径不再是照片文件：{path}")
        return cls(value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns)

    def check(self, path):
        if Path(path).resolve(strict=True) != Path(path) or self != self.read(path):
            raise SourceChanged("源文件已变化，请重新审核。")


class SourceChanged(ValueError):
    error_code = "source_changed"

