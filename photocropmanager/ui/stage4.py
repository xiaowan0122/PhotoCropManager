"""Main window actions for batch processing, persistence and recovery."""

from dataclasses import replace
import os
from pathlib import Path
from threading import Event
from uuid import uuid4

from PySide6.QtCore import QTimer, QUrl, Qt
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMenu, QMessageBox

from ..imaging.crop_model import CropError
from ..imaging.export_engine import ExportOptions
from ..imaging.raw_decoder import RAW_SUFFIXES
from ..imaging.size_presets import DEFAULT_PRESETS, SizePreset, Unit
from ..projects.edit_session import ExportJob
from ..projects.project_store import (Project, inspect_relocation, load_project, read_json, relocate, report_rows,
                                      save_project, save_report, source_status, write_json)
from ..projects.recovery import managed
from ..projects.task_model import TaskStatus as S
from ..workers.batch_preflight import preflight
from ..workers.export_queue import ExportQueue
from ..workers.image_cache import DiskThumbnails, MIB
from .batch_manager import settings_dialog, summary_dialog

YES = QMessageBox.StandardButton.Yes
NO = QMessageBox.StandardButton.No


class Stage4:
    raw_suffixes = RAW_SUFFIXES

    def init_stage4(self, runner):
        self.recovery_root = self.manager.storage.directory("recovery")
        self.project = Project(entries=self.entries)
        self.default_options = ExportOptions()
        self.queue = ExportQueue(self.jobs, self.recovery_root, runner, self)
        self.queue.tasks = self.project.tasks
        self.queue.changed.connect(self.queue_changed)
        self.queue.modified.connect(self.task_changed)
        self.thumbnail_pixmaps, self.thumbnail_active = {}, {}
        self.disk_cache = DiskThumbnails(self.manager.storage.directory("cache"))
        self.config_file = self.manager.root / "stage4-settings.json"
        self.settings = {}
        try:
            config = read_json(self.config_file, 65_536)
            if isinstance(config, dict):
                self.settings = config
        except (ValueError, OSError) as exc:
            if self.config_file.exists():
                self.record_event("settings", "read", exc)
        def bounded(key, default, low, high):
            value = self.settings.get(key, default)
            return min(high, max(low, value)) if type(value) is int else default
        self.disk_cache.capacity = bounded("disk_mib", 1024, 0, 4096) * MIB
        self.cache.capacity = bounded("preview_mib", 192, 32, 224) * MIB
        self.queue.concurrency = bounded("concurrency", 2, 1, 4)
        self.pending_checkpoint = None
        self.submit_epoch = 0
        self.formal_dirty = False
        self.changing_project = False
        self.scan_stop = Event()
        self.path_keys = {}
        self.batch_last = {}
        self.preflight_token = None
        self.autosaver = QTimer(self, interval=2000, singleShot=True)
        self.autosaver.timeout.connect(self.autosave)
        self.periodic_saver = QTimer(self, interval=30000)
        self.periodic_saver.timeout.connect(lambda: self.autosave() if self.autosaver.isActive() else None)
        self.periodic_saver.start()
        self.thumb_timer = QTimer(self, interval=35, singleShot=True)
        self.thumb_timer.timeout.connect(self.pump_thumbnails)
        self.source_watch_token = None
        self.source_watcher = QTimer(self, interval=5500)
        self.source_watcher.timeout.connect(self.watch_sources)
        self.source_watcher.start()
        self.queue_paint = QTimer(self, interval=50, singleShot=True)
        self.queue_paint.timeout.connect(self.paint_queue)

    def watch_sources(self):
        if self.closing or self.changing_project or self.source_watch_token:
            return
        keys = set(self.thumbnail_keys())
        if self.current:
            keys.add(self.current.key)
        matches = [self.entries[self.rows[k]] for k in keys if k in self.rows]
        values = [(e.key, e.path, e.stamp) for e in matches if not e.source_state and e.stamp is not None]
        if values:
            self.source_watch_token = ("source-watch", next(self.serial))
            self.jobs.start("preflight", self.source_watch_token, changed_sources, values)
    
    def batch_presets(self):
        presets = {p.id: p for p in (*DEFAULT_PRESETS, *self.custom_presets, self.default_preset)}
        for e in self.entries:
            if e.edit:
                presets.setdefault(e.edit.preset.id, e.edit.preset)
        return tuple(presets.values())

    def ask(self, title, detail):
        return QMessageBox.question(self, title, detail, YES | NO, NO) == YES

    def show_batch(self):
        self.pages.setCurrentWidget(self.batch)
        self.batch.refresh_stats()
        self.paint_queue()
        self.refresh_thumbnails()

    def show_crop(self):
        self.pages.setCurrentWidget(self.crop_page)
        self.refresh_thumbnails()

    def open_batch_photo(self, key):
        if key in self.rows:
            self.show_crop()
            self.select(self.rows[key])

    def batch_scope(self):
        scope = self.batch.scope.currentData()
        if scope in ("selected", "filtered"):
            keys = self.batch.selected() if scope == "selected" else self.batch.filtered()
            return [e for e in self.entries if e.key in keys]
        if scope in ("untouched", "confirmed", "unconfirmed", "failed"):
            keys = self.batch.filtered()
            return [e for e in self.entries if e.key in keys]
        return self.entries[:]

    def apply_size_to_unedited(self):
        preset = self.current.edit.preset if self.current and self.current.edit else self.default_preset
        self.apply_batch([e for e in self.entries if not e.protected], preset=preset, center=True)

    def export_unedited(self):
        self.batch_export([e for e in self.entries if not e.protected], automatic=True)

    def prepare_entries(self, entries):
        for e in entries:
            if e.info is None or e.read_error or e.source_state:
                continue
            if e.edit is None:
                try:
                    self.init_entry(e)
                except CropError:
                    e.initialize(SizePreset("square", "正方形", 1, 1, Unit.RATIO))
                    e.edit = replace(e.edit, options=self.default_options)
            yield e

    def batch_center(self):
        self.apply_batch(self.batch_scope(), center=True)

    def batch_settings(self):
        result = settings_dialog(self, self.batch.mode.currentData() == "auto")
        if result is not None:
            self.apply_batch(self.batch_scope(), *result)

    def batch_raw_settings(self):
        from .raw_panel import batch_raw_dialog

        result = batch_raw_dialog(self)
        if result:
            settings, protected = result
            self.apply_batch(self.batch_scope(), raw=settings, include_protected=protected)

    def apply_batch(self, entries, preset=None, orientation=None, center=False, options=None, include_protected=False,
                    *, raw=None):
        entries = [e for e in self.prepare_entries(entries) if raw is None or e.edit.raw]
        protected = [e for e in entries if e.protected]
        if protected and include_protected and not self.ask("修改受保护照片",
                f"即将修改 {len(protected)} 张已编辑、确认或导出的照片。要继续吗？"):
            return 0
        changed = {}
        failures = 0
        for e in entries:
            if e.protected and not include_protected:
                continue
            old, confirmed = e.edit, e.confirmed == e.revision
            try:
                updated = e.reframed(preset=preset, orientation=orientation, center=center)
                if options:
                    updated = replace(updated, options=replace(updated.options, **options))
                if raw is not None:
                    updated = replace(updated, raw=raw)
                e.commit(updated)
            except CropError:
                failures += 1
            if old != e.edit:
                changed[e.key] = (old, confirmed, e.revision)
                self._row_updated(e)
        if changed:
            self.batch_last = changed
            self._edit_updated()
            self.mark_dirty()
        self._message(f"已修改 {len(changed)} 张 · 已保护 {len(protected) if not include_protected else 0} 张 · 失败 {failures} 张")
        return len(changed)

    def batch_undo(self):
        changed = 0
        for key, (edit, confirmed, expected) in self.batch_last.items():
            e = self.entries[self.rows[key]]
            if e.revision == expected and e.commit(edit):
                if confirmed:
                    e.confirm()
                changed += 1
                self._row_updated(e)
        self.batch_last = {}
        self._edit_updated()
        self.mark_dirty()
        self._message(f"已撤销 {changed} 张照片的本次批量设置。")

    def batch_confirm(self, confirm):
        entries = [e for e in self.prepare_entries(self.batch_scope()) if (e.confirmed == e.revision) != confirm]
        protected = sum(e.protected for e in entries)
        if protected and not confirm and not self.ask("取消确认", f"将取消 {protected} 张照片的确认状态。继续吗？"):
            return
        for e in entries:
            e.confirmed = e.revision if confirm else None
            self._row_updated(e)
        self._sync()
        self.mark_dirty()
        self._message(f"已{'确认' if confirm else '取消确认'} {len(entries)} 张照片。")

    def batch_export(self, entries=None, *, automatic=False):
        if self.library_token:
            self._message("请等待照片操作完成。")
            return
        if self.preflight_token:
            return
        entries = self.batch_scope() if entries is None else entries
        if not entries:
            self._message("当前操作范围没有照片。")
            return
        if not self.destination and not self.choose_destination():
            return
        for _ in self.prepare_entries(entries):
            pass
        records = [(e.key, e.revision, e.path, e.root, e.stamp, e.size if e.info else None,
                    e.pixels if e.edit else None, e.edit, e.confirmed == e.revision,
                    e.read_error or e.source_state) for e in entries]
        self.preflight_token = ("preflight", next(self.serial))
        self.jobs.start("preflight", self.preflight_token, preflight, records, self.destination,
                        automatic or self.batch.mode.currentData() == "auto")
        self._message("正在检查批量导出…")

    def after_preflight(self, data):
        accepted, upscale = summary_dialog(self, data)
        if not accepted:
            return
        jobs = []
        for key, revision in data["eligible"]:
            e = self.entries[self.rows[key]]
            if revision != e.revision or (key in data["low"] and not upscale):
                continue
            options = replace(e.edit.options, allow_upscale=key in data["low"])
            e.confirm()
            jobs.append((self.make_job(e, data["destination"], options), e.size))
            self._row_updated(e)
        self.submit_jobs(jobs)

    def make_job(self, e, destination, options):
        return ExportJob(e.key, e.revision, e.path, e.root, Path(destination), replace(e.edit, options=options),
                         uuid4().hex, e.stamp, e.pixels, self.project.project_id, e.info.raw.backend if e.info.raw else "")

    def submit_jobs(self, jobs):
        if self.library_token:
            self._message("请等待照片操作完成。")
            return False
        if not jobs:
            self._message("没有可提交的照片。")
            return False
        # Never dispatch a job before a durable project snapshot describes it.
        self.queue.blocked = True
        batch = []
        try:
            batch = self.queue.add(jobs)
        except ValueError as exc:
            self._message(str(exc))
        if not batch:
            if self.pending_checkpoint is None:
                self.queue.blocked = False
            return False
        self.formal_dirty = True
        self.submit_epoch += 1
        for task in batch:
            entry = self.entries[self.rows[task.job.key]]
            if entry.revision == task.job.revision:
                entry.export_error = ""
            self._row_updated(entry)
        self.checkpoint()
        self._message(f"已提交 {len(batch)} 项导出。")
        return True

    def queue_changed(self):
        was_busy = self.export_token is not None
        self.export_token = (next(iter(self.queue.running), None)
                             or (("queue-waiting",) if self.queue.pending and not self.queue.paused else None))
        if not self.queue_paint.isActive():
            self.queue_paint.start()  # Throttle paints; continuous completions must not starve the display.
        if was_busy != (self.export_token is not None):
            self._sync()
        self.mark_dirty()

    def paint_queue(self):
        if hasattr(self, "batch"):
            self.batch.refresh_queue()

    def task_changed(self, task):
        if task.error and task.status in (S.FAILED, S.RECOVERY):
            self.record_event("export_queue", task.category, task.error, task.job.task_id)
        e = self.entries[self.rows[task.job.key]]
        if task.status == S.DONE:
            self.result_actions.show()
            if e.revision == task.job.revision:
                e.exported, e.output, e.export_error = e.revision, task.output, ""
            self._message(("已导出" if e.revision == task.job.revision else "旧版本已导出，当前编辑尚未保存")
                          + f"：{task.output}")
        elif task.status in (S.FAILED, S.RECOVERY) and task.error and e.revision == task.job.revision:
            e.export_error = task.error
            if task.category in ("source_missing", "source_changed"):
                e.source_state = "源文件丢失" if task.category == "source_missing" else "源文件发生变化"
            self._message(f"{e.path.name}：{task.error}")
        self._row_updated(e)
        if task.job.task_id == self.advance_after_export and task.status in (S.DONE, S.FAILED, S.CANCELED, S.RECOVERY):
            self.advance_after_export = None
            if task.status == S.DONE and not self.closing and self.current is e and e.revision == task.job.revision:
                self.step(1)

    def pause_queue(self):
        self.queue.pause()
        self.mark_dirty()

    def resume_queue(self):
        if self.library_token:
            return
        if any(t.status == S.RECOVERY for t in self.queue.tasks) and not self.ask(
                "恢复导出任务", "继续后会写入尚未完成的输出。已验证的输出保留。现在继续吗？"):
            return
        if self.queue.blocked and self.pending_checkpoint is None:
            self.checkpoint()
        self.queue.resume()

    def selected_task_ids(self):
        visible = {task.job.task_id for task in self.batch.current_tasks()}
        return {index.data(Qt.ItemDataRole.UserRole)
                for index in self.batch.task_table.selectionModel().selectedRows()} & visible

    def cancel_queue(self, selected=False):
        task_ids = self.selected_task_ids() if selected else None
        if selected and not task_ids:
            self._message("请先在任务表中选中任务。")
            return
        if self.queue.active or any(t.status == S.RECOVERY for t in self.queue.tasks):
            quantity = f"选中的 {len(task_ids)} 项" if task_ids else "全部"
            if self.ask("取消导出", f"取消{quantity}尚未完成的任务？已经提交的输出将保留。"):
                self.queue.cancel(task_ids)
                self.batch.proxy.invalidate()
                self.submit_epoch += 1
                self.checkpoint()

    def retry_queue(self, selected=False, ambiguous=False):
        if self.library_token:
            return
        task_ids = self.selected_task_ids() if selected else set()
        if not task_ids:
            task_ids = {task.job.task_id for task in self.batch.current_tasks()}
        if not task_ids:
            self._message("请先勾选有导出任务的照片。")
            return
        if ambiguous and not self.ask("重试待核查任务", "确认已经检查现有输出？重试可能另存一张照片。"):
            return
        self.queue.blocked = True
        if self.queue.retry(allow_ambiguous=ambiguous, task_ids=task_ids):
            self.submit_epoch += 1
            self.checkpoint()
        elif self.pending_checkpoint is None:
            self.queue.blocked = False

    def set_export_concurrency(self, n):
        self.queue.concurrency = n
        self.settings["concurrency"] = n
        self.prefs["concurrency"] = n
        self.save_settings()
        self.queue.dispatch()

    def save_settings(self):
        try:
            write_json(managed(self.config_file.parent) / self.config_file.name, self.settings)
        except (OSError, ValueError) as exc:
            self.record_event("settings", "write", exc)
            self._message("无法保存设置，请检查配置目录权限或磁盘空间。")
            return False
        return True

    def mark_dirty(self):
        if not self.changing_project and not self.closing:
            self.formal_dirty = True
            if self.prefs["autosave"]:
                self.autosaver.start()

    def snapshot(self, clean=False):
        self.project.current = self.current.key if self.current else None
        self.project.destination = self.destination
        self.project.preset, self.project.default_options = self.default_preset, self.default_options
        self.project.filters = self.batch.snapshot()
        self.project.folder_roots = list(self.folder_roots)
        return self.project.snapshot(clean)

    def autosave(self):
        if self.prefs["autosave"] and self.entries and not self.changing_project and not self.closing:
            self.checkpoint()

    def checkpoint(self, *, clean=False):
        if self.pending_checkpoint:
            return
        try:
            path = managed(self.recovery_root) / (self.project.project_id + ".cropjob")
            data = self.snapshot(clean)
        except (ValueError, OSError) as exc:
            self._message(f"无法写入恢复文件：{exc}")
            return
        self.autosaver.stop()
        token = ("checkpoint", next(self.serial), self.submit_epoch, clean)
        self.pending_checkpoint = token
        self.jobs.start("storage", token, save_project, path, data)

    def checkpoint_done(self, token, error):
        self.pending_checkpoint = None
        if error:
            self.closing = False
            self.queue.pause()
            self._message(f"无法保存恢复状态，导出已暂停：{error}")
            return
        if token[2] != self.submit_epoch:
            self.checkpoint()
            return
        self.queue.blocked = False
        if not self.closing and not self.queue.paused and self.queue.pending:
            self.queue.dispatch()

    def setup_projects(self):
        self.batch.changed.connect(self.mark_dirty)
        self.batch.concurrency.setValue(self.queue.concurrency)
        self.project_menu = QMenu(self)
        self.project_menu.addAction("打开项目…", self.open_project_dialog)
        self.project_menu.addAction("保存项目", self.save_formal)
        self.project_menu.addAction("项目另存为…", lambda: self.save_formal(True))
        self.recent_menu = self.project_menu.addMenu("最近打开")
        self.rebuild_recent()
        self.project_menu.addAction("检查恢复记录…", self.offer_recovery)
        self.project_menu.addAction("重新定位当前照片…", self.relocate_one)
        self.project_menu.addAction("重新定位源目录…", self.relocate_folder)
        self.project_menu.addAction("缓存设置／清理…", self.cache_settings)
        self.project_button.setMenu(self.project_menu)
        for key, fn in (("Ctrl+S", self.save_formal), ("Ctrl+Shift+S", lambda: self.save_formal(True)),
                        ("Ctrl+O", self.open_project_dialog)):
            QShortcut(QKeySequence(key), self, activated=fn)

    def rebuild_recent(self, path=None):
        recent = self.settings.get("recent", [])
        recent = recent if isinstance(recent, list) else []
        if path:
            recent = [str(path)] + [x for x in recent if x != str(path)]
            self.settings["recent"] = recent[:10]
            self.save_settings()
        self.recent_menu.clear()
        for item in (x for x in recent[:10] if isinstance(x, str)):
            self.recent_menu.addAction(item, lambda _checked=False, p=item: self.open_project(Path(p)))

    def save_formal(self, other=False):
        path = None if other else self.project.file
        if path is None:
            name, _ = QFileDialog.getSaveFileName(self, "保存项目", self.storage_suggestion("projects", self.project.name + ".cropjob"), "裁剪项目 (*.cropjob)")
            if not name:
                return False
            path = Path(name)
            if path.suffix.casefold() != ".cropjob":
                path = path.with_suffix(".cropjob")
        if self.recovery_root.resolve() in path.resolve().parents:
            self._message("请选择恢复目录之外的正式项目位置。")
            return False
        previous = self.project.file, self.project.name
        self.project.file, self.project.name = path, path.stem
        token = ("formal", next(self.serial), path, previous, self.project.project_id)
        self.formal_dirty = False
        self.jobs.start("storage", token, save_project, path, self.snapshot())
        return True

    def open_project_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "打开项目", self.storage_suggestion("projects"), "裁剪项目 (*.cropjob)")
        if path:
            self.open_project(Path(path))

    def open_project(self, path, recovery=False):
        if self.queue.active or self.scan_token or self.changing_project or self.pending_checkpoint or self.jobs.tasks:
            self._message("请等待当前后台工作结束，再打开另一个项目。")
            return False
        if self.entries and self.formal_dirty and not self.ask("切换项目", "正式文件有未保存的更改。保存到恢复目录后切换？"):
            return False
        if self.entries and self.formal_dirty:
            self.checkpoint()
        self.changing_project = True
        token = ("open-project", next(self.serial), Path(path), recovery)
        self.jobs.start("storage", token, load_project, path, self.recovery_root)
        return True

    def install_project(self, project):
        self.changing_project = True
        self.pending_preview = self.preview_token = self.displayed = self.waiting_display = None
        self.current = None
        from .release_ui import EMPTY_MESSAGE
        self.canvas.clear_photo(EMPTY_MESSAGE)
        self.cache.items.clear()
        self.cache.bytes = 0
        self.thumbnails.clear()
        self.thumbnail_pixmaps.clear()
        self.batch.model.beginResetModel()
        self.entries.clear()
        self.rows.clear()
        self.items.clear()
        self.path_keys.clear()
        self.photo_list.clear()
        self.filmstrip.clear()
        self.batch.model.endResetModel()
        self.project = project
        loaded = list(project.entries)
        self.folder_roots = dict.fromkeys(project.folder_roots if project.folder_roots is not None
                                          else [entry.root for entry in loaded])
        self.project.entries = self.entries
        self.default_preset, self.default_options = project.preset, project.default_options
        self.destination = project.destination
        self.output_folder_button.setToolTip(str(self.destination or ""))
        self.queue.load(project.tasks)
        self.result_actions.setVisible(any(task.status == S.DONE for task in project.tasks))
        self.batch_last = {}
        self.append_photos(loaded)
        self.batch.refresh_specs()
        self.batch.restore(project.filters)
        if self.entries:
            self.select(self.rows.get(project.current, 0))
        self.changing_project = False
        self.formal_dirty = False
        self._update_photo_count()

    def offer_recovery(self):
        if self.closing or self.entries or self.jobs.tasks:
            return
        token = ("recovery-list", next(self.serial))
        self.jobs.start("storage", token, recovery_candidates, self.recovery_root)

    def select_recovery(self, candidates):
        if not candidates:
            return
        labels = [f"{name} · {path.stem[:8]}" for path, name in candidates]
        choice, ok = QInputDialog.getItem(self, "发现可恢复项目", "选择项目并点击确定恢复，或取消忽略：", labels, editable=False)
        if ok and choice in labels:
            self.open_project(candidates[labels.index(choice)][0], recovery=True)

    def relocate_one(self):
        if not self.current:
            return
        name, _ = QFileDialog.getOpenFileName(self, "重新定位原始照片", str(self.current.path.parent))
        if name:
            self.start_relocation([(self.current, Path(name), None)])

    def relocate_folder(self):
        roots = sorted({str(e.root) for e in self.entries})
        if not roots:
            return
        root, ok = QInputDialog.getItem(self, "重新定位源目录", "原目录：", roots, editable=False)
        if not ok:
            return
        folder = QFileDialog.getExistingDirectory(self, "新目录")
        if folder:
            old, new = Path(root), Path(folder).resolve()
            self.start_relocation([(e, new / e.path.relative_to(old), new) for e in self.entries if e.root == old])

    def start_relocation(self, records):
        if self.queue.active:
            self._message("请先停止正在处理的导出任务。")
            return
        self.jobs.start("preflight", ("relocate", next(self.serial), self.project.project_id), observations, records)

    def apply_relocations(self, records):
        differences = sum(not rec[1][3] for rec in records if rec[1])
        accept = differences and self.ask("确认不同源文件", f"{differences} 张照片的原始身份无法核对。"
                                         "接受后需要重新审核裁剪。确认使用这些文件？")
        count = 0
        current = self.current
        for entry, observed, root in records:
            if not observed or (not observed[3] and not accept):
                continue
            key = os.path.normcase(str(observed[0]))
            if self.path_keys.get(key, entry.key) != entry.key:
                continue
            old = os.path.normcase(str(entry.path))
            try:
                relocate(entry, observed, root, accept_change=bool(accept))
            except (OSError, ValueError):
                continue
            self.path_keys.pop(old, None)
            self.path_keys[key] = entry.key
            if old != key:
                for t in self.queue.tasks:
                    if t.job.key == entry.key and t.status == S.RECOVERY and t.category != "ambiguous":
                        t.complete(S.CANCELED, "relocated", "源路径已更新。请重新提交该照片。")
            self.invalidate_thumb(entry.key)
            self._row_updated(entry)
            count += 1
        if count and current:
            self.current = None
            self.select(self.rows[current.key])
        self.batch.refresh_stats()
        self.mark_dirty()
        self._message(f"已重新定位 {count} 张，未更改 {len(records) - count} 张。")

    def open_output(self):
        if self.destination:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.destination)))

    def locate_output(self, row):
        if 0 <= row < len(self.batch.task_model.tasks):
            task = self.batch.task_model.tasks[row]
            if task.output and task.output.is_file():
                if os.name == "nt":
                    import subprocess
                    subprocess.Popen(["explorer.exe", "/select,", str(task.output)])
                else:
                    QDesktopServices.openUrl(QUrl.fromLocalFile(str(task.output.parent)))
            else:
                self._message(task.error or "此任务还没有可定位的输出。")

    def export_report(self):
        tasks = self.batch.current_tasks()
        if not tasks:
            self._message("请先勾选有导出任务的照片。")
            return
        name, _ = QFileDialog.getSaveFileName(self, "导出处理报告", self.storage_suggestion("reports", "处理报告.csv"), "CSV (*.csv);;JSON (*.json)")
        if name:
            self.jobs.start("storage", ("report", next(self.serial)), save_report, Path(name), report_rows(tasks))

    def cache_settings(self):
        dialog = self.open_settings()
        dialog.tabs.setCurrentIndex(3)

    def stage4_finished(self, token, data, error):
        kind = token[0]
        if kind == "checkpoint":
            self.checkpoint_done(token, error)
        elif kind == "formal":
            if token[4] == self.project.project_id:
                if error:
                    self.project.file, self.project.name = token[3]
                    self.formal_dirty = True
                else:
                    self.rebuild_recent(token[2])
            self._message(f"保存项目失败：{error}" if error else f"项目已保存：{token[2]}")
        elif kind == "open-project":
            self.changing_project = False
            if error:
                self._message(f"打开项目失败：{error}")
            else:
                project, backup, _ = data
                if not token[3]:
                    project.file = token[2]
                    self.rebuild_recent(token[2])
                self.install_project(project)
                self.formal_dirty = bool(backup or token[3])
                self.show_batch()
                self._message("已从有效备份打开项目。" if backup else "项目已打开；历史导出等待明确恢复。")
        elif kind == "recovery-list":
            if data:
                self.select_recovery(data)
            else:
                self._message("没有待恢复项目。" if not error else error)
        elif kind == "preflight":
            self.preflight_token = None
            if not self.closing:
                if error:
                    self._message(f"检查失败：{error}")
                else:
                    self.after_preflight(data)
        elif kind == "relocate" and token[2] == self.project.project_id:
            if error:
                self._message(error)
            else:
                self.apply_relocations(data)
        elif kind in ("cache", "report"):
            self._message(error or ("缓存设置已更新。" if kind == "cache" else "处理报告已保存。"))


def observations(records):
    results = []
    for entry, path, root in records:
        try:
            result = inspect_relocation(entry, path)
        except (OSError, ValueError):
            result = None
        results.append((entry, result, root))
    return results


def recovery_candidates(root):
    root = managed(root)
    found = []
    for p in root.glob("*.cropjob"):
        try:
            project, backup, clean = load_project(p, validate_sources=False)
            if backup or not clean or any(t.status in (S.RECOVERY, S.RUNNING, S.WAITING) for t in project.tasks):
                found.append((p.stat().st_mtime_ns, p, project.name))
        except (OSError, ValueError):
            continue
    return [(path, name) for _, path, name in sorted(found, reverse=True)]


    
def changed_sources(values):
    from types import SimpleNamespace
    return [(key, stamp, state) for key, path, stamp in values
            if (state := source_status(SimpleNamespace(path=path, stamp=stamp)))]
