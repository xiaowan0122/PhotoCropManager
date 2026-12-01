"""Check the Windows x64 development interpreter and key imports."""

from importlib import import_module, metadata
import platform
import struct
import sys


DEPENDENCIES = {
    "PySide6": ("PySide6.QtCore", "PySide6.QtGui", "PySide6.QtWidgets"),
    "Pillow": ("PIL.Image", "PIL.ImageCms", "PIL.ImageOps"),
    "rawpy": ("rawpy",),
    "numpy": ("numpy",),
    "tifffile": ("tifffile",),
    "pytest": ("pytest",),
    "PyInstaller": ("PyInstaller",),
}


def main() -> int:
    bits = struct.calcsize("P") * 8
    machine = platform.machine()
    print(f"{platform.platform()} | {machine} | Python {platform.python_version()} ({bits}-bit)")
    print(f"Interpreter: {sys.executable}")
    ok = (
        sys.platform == "win32"
        and machine.upper() in {"AMD64", "X86_64"}
        and bits == 64
        and sys.version_info[:2] == (3, 12)
        and sys.prefix != sys.base_prefix
    )
    if not ok:
        print("FAIL: expected a Windows x64 Python 3.12 virtual environment.")
    for distribution, modules in DEPENDENCIES.items():
        try:
            for module in modules:
                import_module(module)
            print(f"PASS: {distribution} {metadata.version(distribution)}")
        except Exception as exc:
            print(f"FAIL: {distribution}: {exc}", file=sys.stderr)
            ok = False
    from photocropmanager.imaging.raw_decoder import RawNotSupportedError, backend_version
    try:
        print(f"PASS: {backend_version()}")
    except RawNotSupportedError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
