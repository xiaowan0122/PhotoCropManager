from pathlib import Path

import pytest
from PIL import Image

from photocropmanager.app import main
from photocropmanager.resources import ASSETS
from scripts.stage07_release import checksums, file_sha


def test_package_asset_location_is_independent_of_current_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert ASSETS.is_absolute() and len(list((ASSETS / "themes").glob("*.json"))) == 8
    assert (ASSETS / "app.svg").read_text(encoding="utf-8").lstrip().startswith("<svg")
    with Image.open(ASSETS / "app.ico") as im:
        assert {(n, n) for n in [16, 24, 32, 48, 64, 128, 256]} <= im.ico.sizes()
    with Image.open(ASSETS / "app.png") as im:
        assert im.size == (256, 256)


def test_package_diagnostic_rejects_an_existing_user_configuration_before_qt_start(tmp_path):
    root = tmp_path / "隔离检查"
    root.mkdir()
    existing_config = tmp_path / "用户配置"
    existing_config.mkdir()
    file = existing_config / "settings.json"
    file.write_text("keep", encoding="utf-8")
    with pytest.raises(SystemExit) as exit_info:
        main(["--validate-package", str(root), "--config-dir", str(existing_config)])
    assert exit_info.value.code == 2
    assert file.read_text(encoding="utf-8") == "keep"
    assert not (root / "package-result.json").exists()


def test_release_sha256_manifest_has_relative_paths_and_no_self_reference(tmp_path):
    package = tmp_path / "测试 文件.zip"
    package.write_bytes(b"test bytes")
    checksums(tmp_path)
    manifest = tmp_path / "SHA256SUMS.txt"
    expected = f"{file_sha(package)}  {package.name}\n"
    assert manifest.read_text(encoding="utf-8") == expected
    checksums(tmp_path)
    assert manifest.read_text(encoding="utf-8") == expected



def test_release_profile_ignores_legacy_recoveries_but_supports_its_own(tmp_path, monkeypatch):
    from photocropmanager.projects.project_store import Project, save_project
    from photocropmanager.themes.theme_manager import config_root
    from photocropmanager.ui.stage4 import recovery_candidates

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    project = Project()
    old = tmp_path / "PhotoCropManager" / "projects" / "recovery"
    old.mkdir(parents=True)
    old_record = old / (project.project_id + ".cropjob")
    save_project(old_record, project.snapshot())
    before = old_record.read_bytes()
    assert recovery_candidates(old)
    new = config_root() / "projects" / "recovery"
    assert new == tmp_path / "PhotoCropManager-V1" / "projects" / "recovery"
    assert recovery_candidates(new) == []
    after_release = new / (project.project_id + ".cropjob")
    save_project(after_release, project.snapshot())
    assert recovery_candidates(new) == [(after_release, project.name)]
    assert old_record.read_bytes() == before


def test_portable_storage_paths_are_relative_to_exe_and_accept_overrides(tmp_path, monkeypatch):
    import sys
    from photocropmanager.storage_paths import StoragePaths
    from photocropmanager.themes.theme_manager import ThemeManager
    from photocropmanager.diagnostics import record

    bundle = tmp_path / "发布目录"
    exe = bundle / "PhotoCropManager_V1.0.0.exe"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "用户配置"))
    storage = StoragePaths.load()
    assert storage.anchor == bundle / "PhotoCropManager_Data"
    assert storage.anchor.is_dir()
    assert storage.directory("config") == storage.anchor / "config"
    external_logs = tmp_path / "专用日志"
    cache = storage.anchor / "自定义缓存"
    assert storage.save({"logs": str(external_logs), "cache": str(cache)})
    moved_bundle = tmp_path / "移动后"
    bundle.rename(moved_bundle)
    monkeypatch.setattr(sys, "executable", str(moved_bundle / exe.name))
    manager = ThemeManager()
    assert manager.storage.directory("cache") == moved_bundle / "PhotoCropManager_Data" / "自定义缓存"
    assert manager.storage.directory("logs") == external_logs
    record(manager.root, "test", "portable", logs=manager.storage.directory("logs"))
    assert (external_logs / "application.log").is_file()
    with pytest.raises(ValueError):
        manager.storage.save({"cache": "relative-folder"})
