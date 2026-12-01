"""Pin the official Windows LibRaw security build in the project's own venv."""
import argparse
from base64 import urlsafe_b64encode
import csv
from hashlib import sha256
from importlib import metadata
import io
import os
from pathlib import Path
import platform
import subprocess
import sys
from tempfile import NamedTemporaryFile
from urllib.request import urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
URL = "https://www.libraw.org/data/LibRaw-0.22.3-Win64.zip"
ARCHIVE_HASH = "4e2213a0b10e32199a30b9114a61376cdb40f94df861262b4a6dca659701276b"
DLL_HASH = "2c4df36d9011267fd3ffd5c23e80d69d5f42c3d503f03ac02448f5c8a7fe0fa2"
WHEEL_DLL_HASH = "a3fd9dbe6a86d4e069e897026242b8e1abb5636d7ba651612a9631c92022053d"


def digest(data):
    return sha256(data).hexdigest()


def replace_file(target, data):
    file = None
    try:
        with NamedTemporaryFile(dir=target.parent, prefix=".libraw-", suffix=".tmp", delete=False) as f:
            file = Path(f.name)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(file, target)
    finally:
        if file:
            file.unlink(missing_ok=True)


def run(archive):
    expected = (ROOT / ".venv").resolve()
    if (Path(sys.prefix).resolve() != expected or sys.platform != "win32" or
            platform.machine().upper() not in ("AMD64", "X86_64") or sys.version_info[:2] != (3, 12)):
        raise SystemExit("仅支持本项目 Windows x64 Python 3.12 .venv。")
    package = metadata.distribution("rawpy")
    if package.version != "0.28.0":
        raise SystemExit("请先按锁定依赖安装 rawpy 0.28.0。")
    paths = {p.as_posix(): Path(package.locate_file(p)).absolute() for p in package.files or ()}
    dll = paths["rawpy/raw_r.dll"]
    manifest = paths["rawpy-0.28.0.dist-info/RECORD"]
    if any(not p.is_file() or not p.is_relative_to(expected) or p.resolve() != p or p.stat().st_nlink != 1
           for p in (dll, manifest)):
        raise SystemExit("DLL 或 RECORD 目录身份不符。")
    original = dll.read_bytes()
    if digest(original) not in (WHEEL_DLL_HASH, DLL_HASH):
        raise SystemExit("本地 LibRaw DLL 身份不符，未写入文件。")
    if archive:
        with archive.open("rb") as data:
            payload = data.read(5 * 1024**2 + 1)
    else:
        with urlopen(URL, timeout=30) as data:
            payload = data.read(5 * 1024**2 + 1)
    if digest(payload) != ARCHIVE_HASH:
        raise SystemExit("官方归档与已验收 SHA-256 不匹配。")
    with ZipFile(io.BytesIO(payload)) as z:
        updated = z.read("LibRaw-0.22.3/bin/libraw.dll")
    if digest(updated) != DLL_HASH:
        raise SystemExit("官方 DLL 与已验收 SHA-256 不匹配。")
    manifest_original = manifest.read_bytes()
    rows = list(csv.reader(io.StringIO(manifest_original.decode("utf-8"))))
    row = next(row for row in rows if row[0] == "rawpy/raw_r.dll")
    row[1:] = ["sha256=" + urlsafe_b64encode(sha256(updated).digest()).rstrip(b"=").decode(), str(len(updated))]
    output = io.StringIO(newline="")
    csv.writer(output, lineterminator="\n").writerows(rows)
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    verify = "import rawpy; assert rawpy.libraw_version == (0,22,3); print(rawpy.libraw_version)"
    try:
        if original != updated:
            replace_file(dll, updated)
        subprocess.run([sys.executable, "-I", "-c", verify], check=True, env=env)
        replace_file(manifest, output.getvalue().encode("utf-8"))
    except (OSError, subprocess.CalledProcessError):
        if dll.read_bytes() != original:
            replace_file(dll, original)
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="Use a local copy of the pinned official ZIP.")
    run(parser.parse_args().archive)

