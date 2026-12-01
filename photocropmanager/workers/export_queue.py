"""A bounded dispatcher sharing the application's existing background workers."""

from collections import deque
from threading import Event
from time import monotonic

from PySide6.QtCore import QObject, QTimer, Signal

from ..imaging.export_engine import expected_output_size
from ..projects.recovery import run_with_receipt
from ..projects.task_model import Task, TaskStatus as S, TERMINAL


class ExportQueue(QObject):
    changed = Signal()
    modified = Signal(object)
    MAX_PENDING = 50_000

    def __init__(self, jobs, recovery_root, runner, parent=None):
        super().__init__(parent)
        self.jobs, self.root, self.runner = jobs, recovery_root, runner
        self.tasks, self.latest = [], {}
        self.pending, self.running = deque(), {}
        self.concurrency, self.paused, self.canceling = 2, False, False
        self.blocked = False
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.dispatch)
        jobs.finished.connect(self.finished)
        jobs.pools["export"].setMaxThreadCount(4)

    def load(self, tasks):
        if self.running:
            raise ValueError("仍有任务正在运行。")
        self.timer.stop()
        self.tasks, self.latest = tasks, {(t.job.key, t.job.revision): t for t in tasks}
        self.pending.clear()
        self.paused = any(t.status == S.RECOVERY for t in tasks)
        self.canceling = False
        self.changed.emit()

    def add(self, jobs):
        jobs = list(jobs)
        if len(self.pending) + len(jobs) > self.MAX_PENDING or len(self.tasks) + len(jobs) > 100_000:
            raise ValueError("等待任务已达到上限。")
        batch = []
        for job, size in jobs:
            old = self.latest.get((job.key, job.revision))
            if old and old.status in (S.WAITING, S.RUNNING, S.RECOVERY):
                continue
            task = Task(job)
            task.details["source_size"] = list(size)
            self.tasks.append(task)
            self.latest[(job.key, job.revision)] = task
            self.pending.append(task)
            batch.append(task)
        self.changed.emit()
        return batch

    @staticmethod
    def weight(task):
        size = task.details.get("source_size") or (6000, 4000)
        try:
            edit = task.job.edit
            result = expected_output_size(tuple(size), task.job.pixels or edit.crop, edit.preset,
                                          edit.orientation, edit.options)
            return (size[0] * size[1] * (34 if edit.raw else 12) + result[0] * result[1] * (18 if edit.raw else 12))
        except (ValueError, TypeError, IndexError, AttributeError):
            return 512 * 1024**2

    def dispatch(self):
        if self.paused or self.canceling or self.blocked:
            return
        while self.pending and len(self.running) < self.concurrency:
            task = self.pending[0]
            if task.resume_after > monotonic():
                self.timer.start(max(1, int((task.resume_after - monotonic()) * 1000)))
                break
            if task.job.edit.raw and any(t.job.edit.raw for t, _, _ in self.running.values()):
                break
            weight = self.weight(task)
            if self.running and weight + sum(w for _, _, w in self.running.values()) > 512 * 1024**2:
                break
            self.pending.popleft()
            from time import time
            task.status, task.started = S.RUNNING, time()
            task.attempts += 1
            stop = Event()
            token = ("queue-export", task.job.task_id)
            self.running[token] = task, stop, weight
            self.jobs.start("export", token, self.jobs.budget.run, weight, run_with_receipt,
                            task.job, self.root, stop, self.runner)
            self.modified.emit(task)
        self.changed.emit()

    def finished(self, token, result, error):
        active = self.running.pop(token, None)
        if active is None:
            return
        task, stop, _ = active
        code = getattr(result, "error_code", "") or ""
        if result is not None and result.success:
            task.complete(S.DONE, output=result.output_path)
            try:
                task.details["output_bytes"] = result.output_path.stat().st_size
            except OSError:
                pass
            for field in ("original_width", "original_height", "cropped_width", "cropped_height",
                          "output_width", "output_height", "duration_ms", "bit_depth", "color_space", "raw_backend"):
                task.details[field] = getattr(result, field, None)
        elif code == "canceled" or (stop.is_set() and not code):
            task.complete(S.CANCELED, "canceled", "导出已取消。")
        elif code == "file_busy" and task.attempts < 3 and not self.canceling:
            task.status, task.category = S.WAITING, code
            task.resume_after = monotonic() + 0.5 * 2 ** (task.attempts - 1)
            self.pending.append(task)
        else:
            task.complete(S.RECOVERY if code in ("source_missing", "source_changed") else S.FAILED,
                          code or "worker", error or getattr(result, "error_message", "") or "导出失败。")
        self.modified.emit(task)
        self.canceling = any(stop.is_set() for _, stop, _ in self.running.values())
        if code == "disk_full":
            self.paused = True
        self.changed.emit()
        self.dispatch()

    def pause(self):
        self.paused = True
        self.changed.emit()

    def resume(self):
        self.paused = False
        for task in self.tasks:
            if task.status == S.RECOVERY and task.category not in ("ambiguous", "source_changed", "source_missing"):
                task.status = S.WAITING
                self.pending.append(task)
        self.dispatch()

    def cancel(self, task_ids=None):
        def selected(task):
            return task_ids is None or task.job.task_id in task_ids
        survivors = deque()
        while self.pending:
            task = self.pending.popleft()
            if selected(task):
                task.complete(S.CANCELED, "canceled", "导出已取消。")
                self.modified.emit(task)
            else:
                survivors.append(task)
        self.pending = survivors
        for task in self.tasks:
            if task.status == S.RECOVERY and selected(task):
                task.complete(S.CANCELED, "canceled", "导出已取消。")
                self.modified.emit(task)
        for task, stop, _ in self.running.values():
            if selected(task):
                stop.set()
        self.canceling = any(stop.is_set() for _, stop, _ in self.running.values())
        self.changed.emit()

    def retry(self, ids=None, *, allow_ambiguous=False, task_ids=None):
        count = 0
        for task in self.tasks:
            if (ids is not None and task.job.key not in ids) or (task_ids is not None and task.job.task_id not in task_ids):
                continue
            if self.latest.get((task.job.key, task.job.revision)) is not task:
                continue
            if task.status == S.FAILED or (allow_ambiguous and task.status == S.RECOVERY and task.category == "ambiguous"):
                task.status, task.attempts, task.resume_after = S.WAITING, 0, 0
                task.error, task.category, task.finished = "", "", None
                self.pending.append(task)
                self.latest[(task.job.key, task.job.revision)] = task
                self.modified.emit(task)
                count += 1
        self.changed.emit()
        return count

    @property
    def active(self):
        return bool(self.running or self.pending)

    @property
    def state(self):
        if self.canceling:
            return "正在取消"
        if self.paused:
            return "正在暂停" if self.running else "已暂停"
        return "导出中" if self.active else "空闲"

