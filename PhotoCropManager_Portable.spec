# -*- mode: python ; coding: utf-8 -*-
import sys
from pathlib import Path

sys.path.insert(0, str(Path(SPECPATH).resolve()))
from scripts.package_spec import analyze, exe_options

a = analyze(SPECPATH, Analysis)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="PhotoCropManager",
          **exe_options(SPECPATH))
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="PhotoCropManager_Portable")

