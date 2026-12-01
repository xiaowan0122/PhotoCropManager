"""Write-ahead receipts for publication of validated outputs."""

from contextvars import ContextVar
import hashlib
import os
from pathlib import Path
from PIL import Image
from time import time

from .file_identity import FileStamp
from .project_store import identifier, read_json, safe_path, write_json
from .task_model import TaskStatus

CONTROL = ContextVar("export_control", default=None)


class Cancelled(ValueError):
    error_code = "canceled"


class MissingSource(FileNotFoundError):
    error_code = "source_missing"


def managed(path):
    path = Path(path).absolute()
    if path.resolve() != path or path.is_symlink() or path.is_junction():
        raise ValueError(f"软件数据目录不能使用链接：{path}")
    return path


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def receipt_path(root, job):
    return managed(Path(root) / "journals" / identifier(job.project_id)) / (identifier(job.task_id) + ".json")


class Receipt:
    def __init__(self, root, job, canceled):
        self.job, self.canceled = job, canceled
        self.file = receipt_path(root, job)
        self.prefix = ".photocrop-" + job.task_id + "-"
        self.record = {}
        self.signature = None

    def check(self):
        if self.canceled.is_set():
            raise Cancelled("导出已取消。")
        if self.job.stamp is not None:
            try:
                self.job.stamp.check(self.job.path)
            except FileNotFoundError as exc:
                raise MissingSource("源文件丢失。") from exc

    def allocated(self, temp):
        self.record = {"temp": str(temp.path), "identity": list(temp.identity),
                       "candidate": None, "directory_identity": list(temp.guard.identity), "started": time()}
        write_json(self.file, self.record)

    def before_publish(self, temp, target):
        self.check()
        temp.validate_identity()
        if self.signature is None:
            self.signature = (temp.path.stat().st_size, digest(temp.path))
        self.record.update(candidate=str(target), size=self.signature[0], sha256=self.signature[1])
        write_json(self.file, self.record)
        self.check()


def run_with_receipt(job, root, canceled, runner):
    control = Receipt(root, job, canceled)
    token = CONTROL.set(control)
    try:
        result = runner(job)
        code = getattr(result, "error_code", None)
        # File lock failures still have normal scheduler backoff. The successful path is
        # recoverable via the prepublication receipt and needs no second durable write.
        if result is not None and not result.success and code != "file_busy":
            status = (TaskStatus.CANCELED if code == "canceled" else
                      TaskStatus.RECOVERY if code in ("source_changed", "source_missing") else TaskStatus.FAILED)
            try:
                write_json(control.file, {**control.record, "terminal": str(status),
                                          "category": code or "worker", "error": result.error_message or ""})
            except (OSError, ValueError):
                pass   # A publication was never attempted without a durable receipt.
        return result
    finally:
        CONTROL.reset(token)


def _member(value, directory):
    path = safe_path(value)
    if path.parent != directory or path.parent.resolve() != directory:
        raise ValueError("任务输出不在已登记的目录。")
    return path


def _plain(path):
    return not path.is_symlink() and not path.is_junction()


def _inspect(task, root):
    try:
        receipt = read_json(receipt_path(root, task.job), 32_768)
    except FileNotFoundError:
        return
    was_done = task.status == TaskStatus.DONE
    if receipt.get("temp"):
        directory = managed(task.job.destination)
        directory_stamp = directory.stat()
        if tuple(receipt.get("directory_identity", ())) != (directory_stamp.st_dev, directory_stamp.st_ino):
            raise ValueError("输出文件夹身份不能核对。")
        temp = _member(receipt["temp"], directory)
        ident = tuple(receipt["identity"])
        if len(ident) != 2 or not temp.name.startswith(".photocrop-" + task.job.task_id + "-"):
            raise ValueError("临时文件记录不合法。")
        if receipt.get("candidate"):
            candidate = _member(receipt["candidate"], directory)
            if os.path.lexists(candidate):
                stamp = FileStamp.read(candidate) if _plain(candidate) else None
                if (stamp and (stamp.device, stamp.inode) == ident and stamp.size == receipt["size"]
                        and digest(candidate) == receipt["sha256"]):
                    if not was_done:
                        with Image.open(candidate) as image:
                            width, height = image.size
                        task.complete(TaskStatus.DONE, output=candidate)
                        task.details.update(output_bytes=stamp.size, output_width=width, output_height=height,
                                            cropped_width=task.job.pixels.crop_width,
                                            cropped_height=task.job.pixels.crop_height, recovered=True)
                else:
                    task.complete(TaskStatus.RECOVERY, "ambiguous", "输出已存在，但无法核对任务归属。请人工检查。")
            elif was_done:
                task.complete(TaskStatus.RECOVERY, "ambiguous", "历史输出文件不在原路径。请人工检查。")
        if os.path.lexists(temp) and _plain(temp):
            stamp = FileStamp.read(temp)
            if (stamp.device, stamp.inode) == ident and managed(directory) == directory:
                temp.unlink()
    if task.status != TaskStatus.DONE and task.category != "ambiguous" and receipt.get("terminal"):
        state = TaskStatus(receipt["terminal"])
        if state not in (TaskStatus.CANCELED, TaskStatus.FAILED, TaskStatus.RECOVERY):
            raise ValueError("任务收据状态不合法。")
        task.complete(state, str(receipt.get("category", "")), str(receipt.get("error", "")))


def reconcile(project, root):
    entries = {entry.key: entry for entry in project.entries}
    for task in project.tasks:
        if task.status in (TaskStatus.RUNNING, TaskStatus.WAITING, TaskStatus.RECOVERY, TaskStatus.DONE):
            if task.status != TaskStatus.DONE:
                task.status = TaskStatus.RECOVERY
            try:
                _inspect(task, root)
            except (KeyError, OSError, ValueError, TypeError) as exc:
                task.complete(TaskStatus.RECOVERY, "ambiguous", f"无法核对输出记录：{exc}")
        if task.status == TaskStatus.DONE:
            entry = entries[task.job.key]
            if entry.revision == task.job.revision:
                entry.output, entry.exported = task.output, entry.revision
    verified = {(t.job.key, t.job.revision) for t in project.tasks if t.status == TaskStatus.DONE}
    for task in project.tasks:
        if task.category == "ambiguous" and (task.job.key, task.job.revision) not in verified:
            entry = entries[task.job.key]
            if entry.exported == task.job.revision:
                entry.exported = None

