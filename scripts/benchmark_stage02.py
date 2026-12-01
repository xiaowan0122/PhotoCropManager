"""One isolated Windows engine process per generated RGB JPEG size."""

import argparse
import ctypes
from ctypes import wintypes
from hashlib import file_digest
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

from photocropmanager.imaging.crop_engine import compute_center_crop
from photocropmanager.imaging.export_engine import export_photo
from photocropmanager.imaging.image_loader import generate_preview, open_oriented, read_metadata
from photocropmanager.imaging.size_presets import PRESETS_BY_ID
from .stage02_fixtures import generate

PROJECT = Path(__file__).resolve().parents[1]
SIZES = ((1920, 1080), (4000, 3000), (6000, 4000), (8000, 6000))
PRESET = PRESETS_BY_ID["5inch"]


class ProcessMemory(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD), ("faults", wintypes.DWORD),
        *((name, ctypes.c_size_t) for name in (
            "peak_working", "working", "peak_paged", "paged", "peak_nonpaged", "nonpaged",
            "pagefile", "peak_pagefile", "private")),
    ]


def memory():
    process = ctypes.WinDLL("kernel32", use_last_error=True).GetCurrentProcess
    process.restype = wintypes.HANDLE
    query = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
    query.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessMemory), wintypes.DWORD)
    query.restype = wintypes.BOOL
    data = ProcessMemory()
    data.cb = ctypes.sizeof(data)
    if not query(process(), ctypes.byref(data), data.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return tuple(round(value / 1048576, 2) for value in (data.working, data.peak_working))


def exclusive_read(path):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_file = kernel.CreateFileW
    open_file.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                          wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    open_file.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL
    handle = open_file(str(path), 0x80000000, 0, None, 3, 0x80, None)  # read; no sharing; existing file
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    if not close(handle):
        raise ctypes.WinError(ctypes.get_last_error())


def timed(operation):
    start = perf_counter()
    result = operation()
    return result, round((perf_counter() - start) * 1000, 3)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def worker(source, output):
    workspace = (PROJECT / ".tools").resolve(strict=True)
    source, output = source.resolve(strict=True), output.resolve(strict=True)
    if not source.is_relative_to(workspace) or not output.is_relative_to(workspace):
        raise ValueError("基准输入及输出必须在项目 .tools 隔离目录内。")
    baseline, _ = memory()
    before = digest(source)
    info, header = timed(lambda: read_metadata(source))
    exclusive_read(source)

    def decode():
        with open_oriented(source) as photo:
            return photo.image.getpixel((0, 0))

    _, full_decode = timed(decode)
    exclusive_read(source)
    preview, preview_ms = timed(lambda: generate_preview(source))
    preview_size = preview.image.size
    preview.image.close()
    del preview
    exclusive_read(source)
    _, crop_ms = timed(lambda: compute_center_crop(*info.oriented_size, PRESET.ratio))
    result = export_photo(source, output, preset=PRESET)
    if not result.success:
        raise RuntimeError(result.error_message)
    for path in (source, result.output_path):
        exclusive_read(path)
    if digest(source) != before:
        raise RuntimeError("原图 SHA-256 变化。")
    current, peak = memory()
    print(json.dumps({"input_px": info.oriented_size, "preview_px": preview_size,
                      "export_px": [result.output_width, result.output_height],
                      "metadata_read_ms": header, "full_decode_ms": full_decode,
                      "preview_ms": preview_ms, "crop_ms": crop_ms, "export_ms": result.duration_ms,
                      "baseline_rss_mib": baseline, "end_rss_mib": current, "peak_rss_mib": peak,
                      "exclusive_file_handles_released": True, "sha256_unchanged": True}))


def parent():
    with TemporaryDirectory(dir=PROJECT / ".tools", prefix="stage02-bench-") as path:
        root = Path(path)
        originals, outputs = root / "sources", root / "outputs"
        originals.mkdir()
        outputs.mkdir()
        for width, height in SIZES:
            source = generate(originals / f"bench_{width}.jpg", (width, height), quality=96, subsampling=0)
            run = subprocess.run([sys.executable, "-m", "scripts.benchmark_stage02", "--worker", str(source),
                                  str(outputs)], cwd=PROJECT, text=True, capture_output=True, timeout=90, check=True)
            print(run.stdout.strip(), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", nargs=2, type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    worker(*args.worker) if args.worker else parent()
