"""Photo list actions with explicit confirmation for changes on disk."""
from functools import partial
import os
from pathlib import Path
from threading import Event
from uuid import uuid4

from PySide6.QtCore import QModelIndex, QSignalBlocker, Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QListWidget, QListWidgetItem, QMenu, QMessageBox, QVBoxLayout

from ..projects.edit_session import PhotoEntry
from ..workers.library_actions import refresh_sources, replace_confirmed, supported_replacement, trash_photo
from .release_ui import EMPTY_MESSAGE


class LibraryActions:
    def library_idle(self):
        if (self.closing or self.library_token or self.scan_token or self.changing_project
                or self.queue.active or self.preflight_token):
            self._message("请等待当前文件或导出任务结束。")
            return False
        return True

    def start_library(self, kind, work, *args):
        self.library_token = token = (kind, next(self.serial))
        self.jobs.start("preflight", token, work, *args)
        self._sync()

    def photo_context_menu(self, point):
        item = self.photo_list.itemAt(point)
        if item is None:
            return
        entry = self.entries[self.photo_list.row(item)]
        menu = QMenu(self.photo_list)
        menu.addAction("删除照片…", partial(self.delete_photo, entry))
        menu.exec(self.photo_list.viewport().mapToGlobal(point))

    def delete_photo(self, entry):
        if entry.key not in self.rows or not self.library_idle():
            return
        if self.ask("删除照片", f"将这张照片从列表移除并移到回收站？若回收站不可用，文件会移到同目录下的可恢复文件夹。\n{entry.path}"):
            self.start_library("library-delete", trash_photo, entry.path, entry.stamp)

    def refresh_library(self):
        if not self.library_idle():
            return
        if not self.folder_roots and not self.entries:
            self._message("请先导入照片或文件夹。")
            return
        self.scan_stop = Event()
        self._message("正在刷新照片列表…")
        self.start_library("library-refresh", refresh_sources, tuple(self.folder_roots),
                           tuple(entry.path for entry in self.entries), self.destination,
                           self.recursive.isChecked(), self.scan_excludes(), self.scan_stop)

    def replace_confirmed_dialog(self):
        if not self.library_idle():
            return
        confirmed = [e for e in self.entries if e.edit is not None and e.confirmed == e.revision
                     and not e.read_error and not e.source_state]
        eligible = [e for e in confirmed if supported_replacement(e.path, e.info)]
        if not eligible:
            self._message("没有可原地替换的已确认照片。支持 JPG、PNG 和 TIFF。")
            return
        dialog = QDialog(self, windowTitle="替换已确认的照片")
        dialog.resize(660, 440)
        layout = QVBoxLayout(dialog)
        label = QLabel("勾选要替换的照片。裁剪结果将使用原文件名保存，原件备份在同目录的 .photocrop-originals-* 文件夹。")
        label.setWordWrap(True)
        layout.addWidget(label)
        if len(confirmed) > len(eligible):
            layout.addWidget(QLabel(f"{len(confirmed) - len(eligible)} 张 RAW 或其他无法按原扩展名保存的照片将跳过。"))
        choices = QListWidget()
        layout.addWidget(choices)
        for entry in eligible:
            item = QListWidgetItem(str(entry.path), choices)
            item.setCheckState(Qt.CheckState.Checked)
        boxes = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        boxes.button(QDialogButtonBox.StandardButton.Ok).setText("备份并替换所选")
        boxes.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        boxes.accepted.connect(dialog.accept)
        boxes.rejected.connect(dialog.reject)
        layout.addWidget(boxes)
        if dialog.exec() != QDialog.DialogCode.Accepted or not self.library_idle():
            return
        chosen = [e for i, e in enumerate(eligible) if choices.item(i).checkState() == Qt.CheckState.Checked
                  and e.key in self.rows and e.confirmed == e.revision and not e.source_state and not e.read_error]
        if chosen:
            jobs = tuple(self.make_job(e, e.path.parent, e.edit.options) for e in chosen)
            self._message(f"正在备份并替换 {len(jobs)} 张照片…")
            self.start_library("library-replace", replace_confirmed, jobs,
                               self.manager.storage.directory("temporary"))

    def remove_library_rows(self, keys):
        if not keys:
            return
        if self.current and self.current.key in keys:
            self.current = self.displayed = self.preview_token = self.pending_preview = self.waiting_display = None
            self.canvas.clear_photo(EMPTY_MESSAGE)
        self.batch.model.beginResetModel()
        with QSignalBlocker(self.photo_list), QSignalBlocker(self.filmstrip):
            for index in sorted((self.rows[key] for key in keys), reverse=True):
                entry = self.entries.pop(index)
                self.path_keys.pop(os.path.normcase(str(entry.path)), None)
                self.items.pop(entry.key)
                self.thumbnails.pop(entry.key, None)
                self.thumbnail_pixmaps.pop(entry.key, None)
                self.photo_list.takeItem(index)
                self.filmstrip.takeItem(index)
        self.rows = {entry.key: index for index, entry in enumerate(self.entries)}
        self.batch.model.endResetModel()
        self.queue.load([task for task in self.queue.tasks if task.job.key not in keys])
        self.project.tasks = self.queue.tasks
        self.batch_last = {key: edit for key, edit in self.batch_last.items() if key not in keys}

    def reset_library_entry(self, entry, info, stamp, read_error="", replaced=False):
        entry.info, entry.stamp, entry.read_error = info, stamp, read_error
        entry.source_state = entry.export_error = ""
        entry.edit = entry.confirmed = entry.exported = entry.output = entry.inflight = None
        entry.revision += 1
        entry.undo.clear()
        entry.redo.clear()
        self.batch_last.pop(entry.key, None)
        if replaced:
            entry.exported, entry.output = entry.revision, entry.path
        self.invalidate_thumb(entry.key)
        self._row_updated(entry)

    def library_finished(self, kind, data, error):
        self.library_token = None
        if self.closing:
            return
        if error:
            self._sync()
            self._message(f"文件操作失败：{error}")
            return
        current = self.current
        current_key = current.key if current else None
        old_row = self.rows.get(current_key, 0)
        updated = set()
        if kind == "library-delete":
            original, fallback = data
            key = self.path_keys.get(os.path.normcase(str(original)))
            self.remove_library_rows({key} if key else set())
            message = f"已移到回收站：{original.name}" if fallback is None else f"已移到可恢复文件夹：{fallback}"
        elif kind == "library-refresh":
            found, missing, warnings = data
            gone = {self.path_keys[os.path.normcase(str(path))] for path in missing
                    if os.path.normcase(str(path)) in self.path_keys}
            self.remove_library_rows(gone)
            added = []
            for record in found:
                key = self.path_keys.get(record.key)
                if key is None:
                    added.append(PhotoEntry(uuid4().hex, record.path, record.root, record.info,
                                            read_error=record.error, stamp=record.stamp))
                    continue
                entry = self.entries[self.rows[key]]
                if record.stamp != entry.stamp or entry.source_state or entry.read_error != record.error:
                    self.reset_library_entry(entry, record.info, record.stamp, record.error)
                    updated.add(key)
            self.append_photos(added)
            message = f"刷新完成：新增 {len(added)}，更新 {len(updated)}，移除 {len(gone)}。"
            if warnings:
                message += f" 有路径未能读取：{warnings[0]}"
        else:
            report = []
            for key, info, stamp, backup, failure in data:
                entry = self.entries[self.rows[key]]
                if failure:
                    report.append(f"{entry.path.name}：{failure}")
                else:
                    self.reset_library_entry(entry, info, stamp, replaced=True)
                    updated.add(key)
            backups = list(dict.fromkeys(str(backup.parent) for _, _, _, backup, _ in data if backup))
            message = f"已替换 {len(updated)} 张，失败 {len(report)} 张。"
            if backups:
                message += f" 原图备份在 {backups[0]}" + (f" 等 {len(backups)} 个文件夹。" if len(backups) > 1 else "。")
            if report:
                box = QMessageBox(QMessageBox.Icon.Warning, "替换结果", message, parent=self)
                box.setDetailedText("\n".join(report))
                box.exec()
        if current_key in updated or self.current is None:
            self.current = None
            if self.entries:
                self.select(self.rows.get(current_key, min(old_row, len(self.entries) - 1)))
        with QSignalBlocker(self.photo_list), QSignalBlocker(self.filmstrip):
            row = self.rows.get(self.current.key, -1) if self.current else -1
            self.photo_list.setCurrentRow(row)
            self.filmstrip.setCurrentRow(row)
        self.batch.refresh_stats()
        self._update_photo_count()
        self.refresh_thumbnails()
        self._sync()
        self.mark_dirty()
        self._message(message)
