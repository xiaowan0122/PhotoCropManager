from concurrent.futures import ThreadPoolExecutor
import errno
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys
from threading import Barrier

import pytest
from PIL import Image

from photocropmanager.imaging.export_engine import export_photo
from photocropmanager.imaging.safety_manager import SafetyError, TemporaryOutput, validate_filename
from scripts.stage02_fixtures import generate


@pytest.fixture
def scene(tmp_path):
    source, output = tmp_path / "Source", tmp_path / "Output"
    source.mkdir()
    output.mkdir()
    path = generate(source / "DSC00128.jpg", (180, 120))
    return path, output


@pytest.mark.parametrize("name", ["..\\secret.jpg", "../../secret.jpg", "C:test.jpg", "CON.jpg",
                                 "COM¹.jpg", "NUL.foo.jpg", "bad?.jpg", "bad.jpg.", "a.jpg "])
def test_windows_filename_guard(name):
    with pytest.raises(SafetyError):
        validate_filename(name)


def test_relative_case_and_nested_output_rejected(scene, tmp_path, monkeypatch):
    source, output = scene
    child = source.parent / "nested"
    child.mkdir()
    monkeypatch.chdir(tmp_path)
    for invalid in (source.parent, Path("Source/../Source"), child, tmp_path):
        result = export_photo(source, invalid, filename=source.name)
        assert not result.success and "分离" in result.error_message
    if os.name == "nt":
        assert "分离" in export_photo(source, Path("source")).error_message
    wrong_root = export_photo(source, output, source_dir=output)
    assert not wrong_root.success and "不在" in wrong_root.error_message
    assert not export_photo(source, output, filename="a.png").success
    assert not list(output.iterdir())


@pytest.mark.skipif(os.name != "nt", reason="Windows junction protection")
def test_actual_directory_junction(scene, tmp_path):
    from _winapi import CreateJunction

    source, output = scene
    alias = tmp_path / "Junction"
    try:
        CreateJunction(str(source.parent), str(alias))
    except PermissionError as exc:
        pytest.skip(f"Windows denied creating the fixture junction: {exc}")
    assert alias.is_junction()
    before = sha256(source.read_bytes()).digest()
    result = export_photo(source, alias, filename=source.name)
    assert not result.success and "分离" in result.error_message
    assert sha256(source.read_bytes()).digest() == before
    linked_output = tmp_path / "Output Alias"
    CreateJunction(str(output), str(linked_output))
    result = export_photo(source, linked_output)
    assert not result.success and "联接" in result.error_message


def test_hardlinks_and_case_fold_do_not_clobber_existing_content(scene):
    source, output = scene
    existing = output / "SHOT.JPG"
    os.link(source, existing)
    before = sha256(source.read_bytes()).digest()
    name = "shot.jpg" if os.name == "nt" else existing.name
    exported = export_photo(source, output, filename=name)
    assert exported.success, exported.error_message
    assert exported.output_path.stem.casefold() == "shot_001"
    assert existing.samefile(source) and sha256(existing.read_bytes()).digest() == before


def test_same_stem_across_input_formats(scene):
    source, output = scene
    second = source.with_suffix(".png")
    Image.new("RGB", (33, 21), (75, 120, 205)).save(second)
    first_result = export_photo(source, output)
    second_result = export_photo(second, output)
    assert first_result.success and second_result.success
    assert first_result.output_path.name == "DSC00128_crop.jpg"
    assert second_result.output_path.name == "DSC00128_crop_001.jpg"
    with Image.open(first_result.output_path) as first, Image.open(second_result.output_path) as second:
        assert first.size == (180, 120) and second.size == (33, 21)
        assert second.getpixel((10, 10)) == pytest.approx((75, 120, 205), abs=2)


@pytest.mark.parametrize("simulate", ["encoder", "verification", "disk_full", "permission"])
def test_failure_only_removes_own_temporary_file(scene, monkeypatch, simulate):
    source, output = scene
    before = sha256(source.read_bytes()).digest()
    sentinel = output / ".photocrop-someone-else.tmp"
    sentinel.write_bytes(b"another task")
    save = Image.Image.save
    if simulate == "encoder":
        def fail(self, stream, *args, **kwargs):
            stream.write(b"partial output")
            raise OSError("encoder failure")
        monkeypatch.setattr(Image.Image, "save", fail)
    elif simulate == "verification":
        def wrong_size(self, stream, *args, **kwargs):
            save(self.crop((0, 0, 50, 50)), stream, *args, **kwargs)
        monkeypatch.setattr(Image.Image, "save", wrong_size)
    elif simulate == "permission":
        def deny(*args, **kwargs):
            raise PermissionError("denied")
        monkeypatch.setattr("photocropmanager.imaging.safety_manager.mkstemp", deny)
    else:
        def full(self, stream, *args, **kwargs):
            stream.write(b"partial output")
            raise OSError(errno.ENOSPC, "full")
        monkeypatch.setattr(Image.Image, "save", full)
    result = export_photo(source, output)
    intended = {"encoder": "encoder failure", "verification": "验证", "disk_full": "空间不足", "permission": "不可写"}
    assert not result.success and intended[simulate] in result.error_message
    assert list(output.iterdir()) == [sentinel] and sentinel.read_bytes() == b"another task"
    assert sha256(source.read_bytes()).digest() == before


def test_concurrent_publish_never_replaces_files(scene, monkeypatch):
    source, output = scene
    before = sha256(source.read_bytes()).digest()
    first = output / "DSC00128_crop.jpg"
    first.write_bytes(b"already here")
    publish = TemporaryOutput.publish
    wait = Barrier(6, timeout=10)

    def synchronized(self, filename):
        wait.wait()
        return publish(self, filename)

    monkeypatch.setattr(TemporaryOutput, "publish", synchronized)
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: export_photo(source, output), range(6)))
    assert all(r.success for r in results), [r.error_message for r in results]
    assert {r.output_path.name for r in results} == {f"DSC00128_crop_{n:03}.jpg" for n in range(1, 7)}
    for item in results:
        with Image.open(item.output_path) as image:
            assert image.size == (180, 120)
            image.verify()
    assert first.read_bytes() == b"already here"
    assert not list(output.glob("*.tmp")) and sha256(source.read_bytes()).digest() == before


def test_core_exports_without_loading_any_qt_or_theme(scene):
    source, output = scene
    script = """
import sys
from photocropmanager.imaging.export_engine import export_photo
from photocropmanager.imaging.image_loader import generate_preview
preview = generate_preview(sys.argv[1], 64)
assert max(preview.image.size) == 64
result = export_photo(sys.argv[1], sys.argv[2])
assert result.success, result.error_message
assert not any(name.startswith(('PySide6', 'photocropmanager.themes', 'photocropmanager.ui')) for name in sys.modules)
"""
    completed = subprocess.run([sys.executable, "-c", script, str(source), str(output)],
                               cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=15)
    assert completed.returncode == 0, completed.stderr
