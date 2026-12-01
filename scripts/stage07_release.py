"""Prepare the offline package notices and stage local release artifacts."""
import argparse
from hashlib import file_digest
from html import escape
import json
from pathlib import Path
from shutil import copy2, copytree
import sys
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image
from photocropmanager import __version__

ROOT = Path(__file__).resolve().parents[1]
TITLE = f"PhotoCropManager_V{__version__}"


def file_sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def prepare(work):
    docs = work / "package-docs"
    docs.mkdir(exist_ok=False)
    lic = docs / "LICENSES"
    copytree(ROOT / "docs/third-party", lic)
    prefix = Path(sys.base_prefix)
    python_license = prefix / "LICENSE.txt"
    if not python_license.is_file():
        raise RuntimeError("The actual bundled Python license file could not be found")
    copy2(python_license, lic / "Python-LICENSE.txt")
    site = ROOT / ".venv/Lib/site-packages"
    for package in ("numpy", "pyside6_essentials", "shiboken6", "pillow", "rawpy", "tifffile"):
        matches = list(site.glob(f"{package}-*.dist-info/licenses"))
        if len(matches) != 1:
            raise RuntimeError(f"License files not located for {package}")
        copytree(matches[0], lic / package)
    copy2(ROOT / "docs/DEPENDENCY_LICENSES.md", lic / "COMPONENTS.md")
    copy2(ROOT / "docs/KNOWN_LIMITATIONS.md", docs / "KNOWN_LIMITATIONS.txt")
    copy2(ROOT / "docs/RELEASE_NOTES.md", docs / "CHANGELOG.txt")
    guide = (ROOT / "docs/USER_GUIDE.md").read_text(encoding="utf-8")
    guide = "".join("<p>" + escape(line).replace("`", "") + "</p>" for line in guide.splitlines() if line.strip())
    extra = """<h2>启动与版本</h2>
<p>目录版：解压整个 ZIP，运行文件夹内 PhotoCropManager.exe，保留 _internal。单文件版启动时需解包到 Windows 临时目录；公开分发条件见 LICENSES/COMPONENTS.md。此版本未签名；请检查来源和 SHA-256，遇到安全警告先核对来源和检测结果。</p>
<p>原始像素模式保留裁剪区域像素；标准冲印模式按规格及 DPI 计算输出尺寸；两者不等同。RAW 使用 LibRaw 和本软件的白平衡、色调及色彩配置，结果可以与 Lightroom 不同。原图保护采用只读输入、不覆盖既有输出、先验证再安全提交。</p>
<p>用户数据默认保存在 EXE 同级 PhotoCropManager_Data，可通过设置中的存储路径调整。请通过软件设置清理缓存，不要删除源照片或输出。Windows 10、真实镜像 RAW 及干净 Windows 的验证范围见同目录 KNOWN_LIMITATIONS.txt。</p>"""
    html = ("<!doctype html><html lang='zh-CN'><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<title>照片裁剪助手 · 使用说明</title>"
            "<style>body{font:16px/1.65 system-ui,sans-serif;max-width:860px;margin:2em auto;padding:0 1em;color:#152436}img{max-width:100%;border-radius:10px}p{margin:.7em 0}</style>"
            f"<h1>照片裁剪助手 V{__version__}</h1>{extra}"
            "" + guide + "</html>")
    (docs / "使用说明.html").write_text(html, encoding="utf-8")
    with Image.open(ROOT / "photocropmanager/assets/app.ico") as ico:
        if not {(n,n) for n in (16,24,32,48,64,128,256)} <= ico.ico.sizes():
            raise RuntimeError("ICO missing a required size")


def checksums(folder):
    sums = folder / "SHA256SUMS.txt"
    rows = [f"{file_sha(p)}  {p.relative_to(folder).as_posix()}" for p in sorted(folder.rglob("*"))
            if p.is_file() and p != sums]
    info = "\n".join(rows) + "\n"
    tmp = sums.with_suffix(".tmp")
    with tmp.open("x", encoding="utf-8") as stream:
        stream.write(info)
    tmp.replace(sums)


def stage(work, dest):
    dest.mkdir(parents=True, exist_ok=False)
    docs = work / "package-docs"
    for p in docs.iterdir():
        if p.is_dir():
            copytree(p, dest / p.name)
        else:
            copy2(p, dest / p.name)
    dist = work / "dist"
    sizes = {}
    of = dist / (TITLE + ".exe")
    if of.is_file():
        name = TITLE + ".exe"
        copy2(of, dest / name)
        sizes[name] = of.stat().st_size
    portable = dist / "PhotoCropManager_Portable"
    if portable.is_dir():
        target = dest / (TITLE + "_Portable")
        copytree(portable, target)
        if any(target.rglob("direct_url.json")):
            raise RuntimeError("Build contains installation metadata with host paths. Rebuild both spec files.")
        for name in ("使用说明.html", "CHANGELOG.txt", "KNOWN_LIMITATIONS.txt", "LICENSES"):
            p = docs / name
            if p.is_dir():
                copytree(p, target / name)
            else:
                copy2(p, target / name)
        sizes[target.name] = sum(p.stat().st_size for p in target.rglob("*") if p.is_file())
        archive = dest / (target.name + ".zip")
        with ZipFile(archive, "x", compression=ZIP_DEFLATED, compresslevel=4) as zip_file:
            for p in sorted(target.rglob("*")):
                if p.is_file():
                    zip_file.write(p, p.relative_to(dest).as_posix())
        sizes[archive.name] = archive.stat().st_size
    if not sizes:
        raise RuntimeError("No package built")
    body = ("PhotoCropManager V" + __version__ + "，Windows x64，未签名。\n"
            "运行及分发核查见使用说明、KNOWN_LIMITATIONS.txt 和 LICENSES/COMPONENTS.md。\n\n"
            + "\n".join(f"{n}: {v:,} bytes" for n,v in sizes.items()) + "\n")
    (dest / "RELEASE_REPORT.txt").write_text(body, encoding="utf-8")
    checksums(dest)
    print(json.dumps(sizes, ensure_ascii=False))


def main():
    argv = argparse.ArgumentParser(description=__doc__)
    argv.add_argument("action", choices=("prepare", "stage", "hash"))
    argv.add_argument("work", type=Path)
    argv.add_argument("destination", nargs="?", type=Path)
    args = argv.parse_args()
    if args.action == "prepare":
        prepare(args.work)
    elif args.action == "stage" and args.destination is not None:
        stage(args.work, args.destination)
    elif args.action == "hash":
        checksums(args.work)
    else:
        argv.error("stage requires a unique destination")


if __name__ == "__main__":
    main()

