"""Small, shared collection policy for the two Windows spec files."""
from pathlib import Path
import os
import sys

from PyInstaller.utils.hooks import copy_metadata
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
)

from photocropmanager import __version__

REQUIRED_PLUGINS = {"qwindows.dll", "qjpeg.dll", "qico.dll", "qsvg.dll"}
OPTIONAL_PLUGINS = {"qsvgicon.dll", "qmodernwindowsstyle.dll", "qwindowsvistastyle.dll"}
QT_DLLS = {"qt6core.dll", "qt6gui.dll", "qt6widgets.dll", "qt6svg.dll"}


def analyze(specpath, cls):
    root = Path(specpath)
    assets = root / "photocropmanager" / "assets"
    datas = [(str(p), "photocropmanager/assets" +
              ("" if p.parent == assets else "/themes"))
             for p in (*assets.glob("*.svg"), *assets.glob("*.ico"), *assets.glob("*.png"),
                       *(assets / "themes").glob("*.json"))]
    for name in ("PySide6", "Pillow", "rawpy", "numpy", "tifffile"):
        for origin, dest in copy_metadata(name):
            # A wheel installed from a local file can include private paths in direct_url.json.
            metadata = Path(origin) / "METADATA"
            if not metadata.is_file():
                raise RuntimeError(f"Missing version metadata for {name}")
            datas.append((str(metadata), dest))
    bundle = os.environ.get("PCM_RELEASE_DOCUMENTS")
    if bundle:
        for p in Path(bundle).rglob("*"):
            if p.is_file():
                dest = Path("photocropmanager/release-docs") / p.parent.relative_to(bundle)
                datas.append((str(p), dest.as_posix()))
    a = cls([str(root / "scripts" / "frozen_main.py")], pathex=[str(root)],
            datas=datas, binaries=[], hiddenimports=["PySide6.QtSvg"],
            excludes=["pytest", "_pytest", "tkinter", "PySide6.QtWebEngineCore", "PySide6.QtQml",
                      "PySide6.QtQuick", "PySide6.QtNetwork", "matplotlib", "IPython", "scipy"],
            noarchive=False)
    kept, found = [], set()
    allowed_binary_roots = (root.resolve(), Path(sys.base_prefix).resolve(),
                            (Path(os.environ["SystemRoot"]) / "System32").resolve())
    for entry in a.binaries:
        dest = entry[0].replace("\\", "/").lower()
        plugin_name = dest.rsplit("/", 1)[-1]
        if "/plugins/" in dest:
            if plugin_name not in REQUIRED_PLUGINS | OPTIONAL_PLUGINS:
                continue
            if plugin_name in REQUIRED_PLUGINS:
                found.add(plugin_name)
        if plugin_name.startswith("qt6") and plugin_name.endswith(".dll") and plugin_name not in QT_DLLS:
            continue
        if plugin_name in {"icu.dll", "icuuc.dll", "icuin.dll"} or plugin_name.startswith("icudt"):
            # Qt uses the Windows ICU C API; do not shadow it with a foreign ICU build.
            continue
        origin = Path(entry[1]).resolve()
        if not any(origin.is_relative_to(folder) for folder in allowed_binary_roots):
            raise RuntimeError(f"Unexpected DLL/extension origin: {origin}")
        kept.append(entry)
    if found != REQUIRED_PLUGINS:
        raise RuntimeError(f"Missing Qt package plugins: {REQUIRED_PLUGINS - found}")
    a.binaries = kept
    a.datas = [entry for entry in a.datas if not
               entry[0].replace(chr(92), "/").casefold().endswith(("/direct_url.json", "/record"))]
    return a


def exe_options(specpath, filename="PhotoCropManager.exe"):
    version = (*map(int, __version__.split(".")), 0)
    info = VSVersionInfo(
        ffi=FixedFileInfo(filevers=version, prodvers=version, fileType=1),
        kids=[
            StringFileInfo([StringTable("080404b0", [
                StringStruct("FileDescription", "照片裁剪助手 (PhotoCropManager)"),
                StringStruct("ProductName", "PhotoCropManager"),
                StringStruct("InternalName", "PhotoCropManager"),
                StringStruct("OriginalFilename", filename),
                StringStruct("FileVersion", __version__),
                StringStruct("ProductVersion", __version__),
            ])]),
            VarFileInfo([VarStruct("Translation", [0x0804, 1200])]),
        ],
    )
    return dict(console=False, debug=False, strip=False, upx=False,
                icon=str(Path(specpath) / "photocropmanager/assets/app.ico"), version=info)

