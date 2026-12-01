"""Immutable job parameters and independently evolving queue status."""

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from time import time

from .edit_session import ExportJob


class TaskStatus(StrEnum):
    WAITING = "等待中"
    RUNNING = "处理中"
    DONE = "已完成"
    FAILED = "失败"
    CANCELED = "已取消"
    RECOVERY = "待恢复"


TERMINAL = frozenset({TaskStatus.DONE, TaskStatus.FAILED, TaskStatus.CANCELED})


@dataclass(slots=True)
class Task:
    job: ExportJob
    status: TaskStatus = TaskStatus.WAITING
    submitted: float = 0
    started: float | None = None
    finished: float | None = None
    error: str = ""
    category: str = ""
    output: Path | None = None
    attempts: int = 0
    resume_after: float = 0
    details: dict = field(default_factory=dict)

    def __post_init__(self):
        if not self.submitted:
            self.submitted = time()

    def complete(self, status, category="", error="", output=None):
        self.status, self.category, self.error, self.output = status, category, error, output
        self.finished = time()

