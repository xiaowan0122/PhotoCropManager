"""Coordinate decode memory across previews, thumbnails and exports."""

from contextlib import contextmanager
from threading import Condition

MIB = 1024 ** 2


class DecodeBudget:
    def __init__(self, capacity=512 * MIB):
        self.capacity = capacity
        self.bytes = 0
        self.interactive_waiters = 0
        self.condition = Condition()

    @contextmanager
    def reserve(self, weight, *, interactive=False):
        n = min(self.capacity, max(1, int(weight)))
        with self.condition:
            self.interactive_waiters += int(interactive)
            try:
                self.condition.wait_for(lambda: self.bytes + n <= self.capacity
                                        and (interactive or not self.interactive_waiters))
                self.bytes += n
            finally:
                self.interactive_waiters -= int(interactive)
        try:
            yield
        finally:
            with self.condition:
                self.bytes -= n
                self.condition.notify_all()

    def run(self, weight, function, *args):
        with self.reserve(weight):
            return function(*args)


    def run_interactive(self, weight, function, *args):
        with self.reserve(weight, interactive=True):
            return function(*args)


def preview_weight(size, edge, *, raw=False):
    return size[0] * size[1] * (34 if raw else 12) + min(max(size), edge) ** 2 * 12

