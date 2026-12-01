"""Run both real Windows package builds away from the project and compare pixels."""
import argparse
import ctypes
from hashlib import sha256
import json
import os
from pathlib import Path
from shutil import copy2, copytree
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter, sleep
from zipfile import ZipFile

import pefile
from PIL import Image
from PyInstaller.archive.readers import CArchiveReader
from photocropmanager import __version__
from scripts.stage07_release import file_sha

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "docs/stage07-samples"
SHOTS = ROOT / "docs/screenshots/stage07"
DLL_SHA256 = "2c4df36d9011267fd3ffd5c23e80d69d5f42c3d503f03ac02448f5c8a7fe0fa2"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def standalone_environment(sandbox):
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("PYTHON", "QT_", "PYSIDE", "VIRTUAL_ENV", "CONDA", "_PYI_", "PYINSTALLER"))}
    windows = Path(env["SYSTEMROOT"])
    env["PATH"] = os.pathsep.join((str(windows / "System32"), str(windows)))
    for key in ("TEMP", "TMP", "LOCALAPPDATA", "APPDATA"):
        p = sandbox / {"TEMP": "解包", "TMP": "解包"}.get(key, f"用户 {key}")
        p.mkdir(exist_ok=True)
        env[key] = str(p)
    return env


def invoke(exe, args, cwd, env, timeout=240):
    start = perf_counter()
    max_extraction = 0
    root = Path(env["TEMP"])
    boot = subprocess.Popen([str(exe), *map(str,args)], cwd=cwd, env=env)
    try:
        while boot.poll() is None:
            current = 0
            for directory in root.glob("_MEI*"):
                for p in directory.rglob("*"):
                    try:
                        if p.is_file():
                            current += p.stat().st_size
                    except FileNotFoundError:
                        continue
            max_extraction = max(current, max_extraction)
            if perf_counter() - start > timeout:
                raise TimeoutError(f"{exe.name} exceeded {timeout} s")
            sleep(.06)
    except BaseException:
        if boot.poll() is None:
            # Only the isolated process we launched (and its one-file child), never global names.
            subprocess.run([str(Path(env["SYSTEMROOT"]) / "System32/taskkill.exe"),
                            "/PID", str(boot.pid), "/T", "/F"], capture_output=True, timeout=15)
            if boot.poll() is None:
                boot.kill()
            boot.wait(timeout=15)
        raise
    elapsed = perf_counter() - start
    if boot.returncode:
        error = next((p for tag in ("package-result.json","reopen-result.json")
                      if (p := Path(args[1]) / tag).is_file()), None) if args[0].startswith("--validate-package") else None
        raise RuntimeError(f"{exe.name} returned {boot.returncode}: " +
                           (error.read_text(encoding="utf-8") if error else str(args)))
    assert not list(root.glob("_MEI*")), "One-file extraction was left behind after exit"
    return dict(elapsed_s=elapsed, unpacked_peak_bytes=max_extraction, exit_code=boot.returncode)


def pe_info(path):
    pe = pefile.PE(str(path), fast_load=True)
    pe.parse_data_directories(directories=[2])
    strings = {}
    for group in getattr(pe,"FileInfo",[]):
        for entry in group:
            for table in getattr(entry,"StringTable",[]):
                strings.update({k.decode(errors="replace"):v.decode(errors="replace") for k,v in table.entries.items()})
    resources = {entry.id for entry in pe.DIRECTORY_ENTRY_RESOURCE.entries}
    assert pe.OPTIONAL_HEADER.Subsystem == 2 and pe.FILE_HEADER.Machine == 0x8664
    assert {3, 14, 16} <= resources
    assert strings.get("ProductName") == "PhotoCropManager"
    assert strings.get("FileVersion") == __version__
    return dict(machine="AMD64", subsystem="Windows GUI", version=strings, icon_resource=True, sha256=file_sha(path),
                embedded_certificate=bool(pe.OPTIONAL_HEADER.DATA_DIRECTORY[4].Size))


def run_kind(label, exe, base, fixtures):
    sandbox = base / (label + " 隔离用户")
    sandbox.mkdir()
    cwd = sandbox / "不同 工作目录"
    cwd.mkdir()
    env = standalone_environment(sandbox)
    metadata = pe_info(exe)
    warmups = []
    for i in range(3):
        smoke = sandbox / f"startup-{i}.json"
        shot = sandbox / (("02_onefile_startup.png" if label == "onefile" else "03_portable_startup.png")
                        if i == 0 else f"{label}-startup-{i}.png")
        argv = ["--smoke-test", "--smoke-report", smoke]
        if i == 0:
            argv += ["--smoke-screenshot", shot]
        warmups.append(invoke(exe, argv, cwd, env, timeout=90))
        result = read(smoke)
        assert result["frozen"] and result["exposed"] and result["qt"] == "windows"
        assert len(result["builtin_themes"]) == 8 and {"jpeg","ico","svg","png"} <= set(result["formats"])
        assert Path(result["config"]) == Path(env["LOCALAPPDATA"]) / "PhotoCropManager"
        if i == 0:
            copy2(shot, SHOTS / shot.name)
    root = sandbox / "功能 验收"
    root.mkdir()
    copytree(fixtures, root / "input")
    opts = ["--config-dir", root / "configuration"]
    call = invoke(exe, ["--validate-package", root, *opts], cwd, env)
    details = read(root / "package-result.json")
    assert details["frozen"] and details["hashes_unchanged"] and details["reopened_project"]
    restarted = invoke(exe, ["--validate-package-reopen", root, *opts], cwd, env)
    saved = read(root / "reopen-result.json")
    assert all(saved.values())
    for p in (root / "screenshots").glob("*.png"):
        copy2(p, SHOTS / f"{label}-{p.name}")
    out = EVIDENCE / (label + "-outputs")
    out.mkdir(exist_ok=True)
    # The complete suite is represented by digests. Retain a small, actual sample set.
    for row in details["outputs"]:
        path = root / "outputs" / row["output"]
        if path.stat().st_size <= 7 * 1024**2:
            copy2(path, out / path.name)
    result = dict(package=metadata, startups=warmups, gui_run=call, reopen_run=restarted,
                  restart=saved, qt=read(smoke), isolated_environment=True, clean_vm=False,
                  harness_is_admin=bool(ctypes.windll.shell32.IsUserAnAdmin()), functional=details)
    write(EVIDENCE / (label + ".json"), result)
    return details


def compare(source, details, source_outputs):
    fields = ("source", "crop", "size", "format", "depth", "pixel_sha256", "jpeg_sampling")
    runs = {"source": source, **details}
    rows = {name: [[row[k] for k in fields] for row in run["outputs"]]
            for name, run in runs.items()}
    assert rows["source"] == rows["portable"] == rows["onefile"]
    profiles = {}
    for name, run in runs.items():
        # All seven profile digests in this process must be the same actual ICC
        # read independently from the corresponding retained PNG.
        probe = run["outputs"][0]
        parent = source_outputs if name == "source" else EVIDENCE / (name + "-outputs")
        with Image.open(parent / probe["output"]) as image:
            icc = image.info["icc_profile"]
        assert len(icc) >= 128 and icc[36:40] == b"acsp"
        assert int.from_bytes(icc[:4], "big") == len(icc)
        actual = sha256(icc).hexdigest()
        assert {row["icc_sha256"] for row in run["outputs"]} == {actual}
        profiles[name] = icc
    different = {i for i, items in enumerate(zip(*profiles.values())) if len(set(items)) != 1}
    assert len({len(x) for x in profiles.values()}) == 1 and different <= set(range(24, 36))
    corrected = {sha256(p[:24] + bytes(12) + p[36:]).hexdigest() for p in profiles.values()}
    assert len(corrected) == 1
    write(EVIDENCE / "pixel-comparison.json", dict(matches=True, compared=list(fields),
          rows=rows["source"], normalized_icc_sha256=next(iter(corrected)),
          icc_created_at_offsets_differing=sorted(different), icc_entire_payload_matches_except_creation_time=True,
          portable_libraw_sha256=DLL_SHA256, onefile_libraw_sha256=DLL_SHA256,
          zip_crc_ok=True, zip_no_test_assets=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path)
    parser.add_argument("fixtures", type=Path)
    parser.add_argument("source", type=Path, help="source package-result.json for the same fixture set")
    parser.add_argument("--source-outputs", type=Path, required=True)
    parser.add_argument("--evidence-only", action="store_true", help="Recheck retained output digests without reopening either EXE")
    args = parser.parse_args()
    candidates = args.release.resolve()
    single = next(candidates.glob("PhotoCropManager_V*.exe"))
    portable = next(p for p in candidates.glob("*_Portable") if p.is_dir())
    archive = next(candidates.glob("*_Portable.zip"))
    EVIDENCE.mkdir(exist_ok=True)
    SHOTS.mkdir(parents=True, exist_ok=True)
    with ZipFile(archive) as z:
        forbidden = {".venv", ".git", "__pycache__", "tests", "pytest", "fixtures", "raw-samples", ".tools", "direct_url.json"}
        paths = [name.casefold().split("/") for name in z.namelist()]
        assert not any(forbidden.intersection(path) or path[-1].endswith((".arw", ".dng", ".log", ".cropjob")) for path in paths)
        assert z.testzip() is None
    onefile = CArchiveReader(str(single))
    archive_files = {k.casefold().replace(chr(92), "/"): k for k in onefile.toc}
    assert not any(Path(k).name in {"direct_url.json", "icuuc.dll", "icudt78.dll"} for k in archive_files)
    onefile_raw = next(k for k in archive_files if k.endswith("/raw_r.dll"))
    assert sha256(onefile.extract(archive_files[onefile_raw])).hexdigest() == DLL_SHA256
    assert not any(p.name.lower() in {"icuuc.dll", "icudt78.dll", "direct_url.json"} for p in portable.rglob("*"))
    d = next(portable.rglob("raw_r.dll"))
    assert file_sha(d) == DLL_SHA256
    source = read(args.source)
    if args.evidence_only:
        reports = {label: read(EVIDENCE / (label + ".json")) for label in ("portable", "onefile")}
        assert reports["portable"]["package"]["sha256"] == file_sha(portable / "PhotoCropManager.exe")
        assert reports["onefile"]["package"]["sha256"] == file_sha(single)
        details = {label: report["functional"] for label, report in reports.items()}
    else:
        with TemporaryDirectory(prefix="PCM7 standalone 中文 ", ignore_cleanup_errors=True) as tmp:
            base = Path(tmp)
            s = base / single.name
            copy2(single, s)
            folder = base / "便携 文件夹"
            copytree(portable, folder)
            details = {label: run_kind(label, executable, base, args.fixtures.resolve())
                       for label, executable in (("portable", folder / "PhotoCropManager.exe"), ("onefile", s))}
    compare(source, details, args.source_outputs)
    print("Both Windows packages passed and matched source-decoded pixels.")


if __name__ == "__main__":
    main()

