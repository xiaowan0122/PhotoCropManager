# -*- mode: python ; coding: utf-8 -*-
import sys
from pathlib import Path

sys.path.insert(0, str(Path(SPECPATH).resolve()))
from scripts.package_spec import analyze, exe_options
from photocropmanager import __version__

a = analyze(SPECPATH, Analysis)
pyz = PYZ(a.pure)
name = f"PhotoCropManager_V{__version__}"
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name=name,
          **exe_options(SPECPATH, name + ".exe"))

