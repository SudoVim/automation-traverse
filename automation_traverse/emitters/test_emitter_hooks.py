import unittest
from typing import Any

from .emitter import Emitter


class TestStartEndFinalize(unittest.TestCase):
    def test_start_task_tracks_instance(self) -> None:
        emitter = Emitter[Any]()
        task = object()
        emitter.start_task(task)
        self.assertIn(task, emitter.tasks)

    def test_end_task_default_noop(self) -> None:
        emitter = Emitter[Any]()
        task = object()
        emitter.start_task(task)
        emitter.end_task(task)
        self.assertIn(task, emitter.tasks)

    def test_drop_task_removes_instance(self) -> None:
        emitter = Emitter[Any]()
        task = object()
        emitter.drop_task(task)
        emitter.start_task(task)
        other = object()
        emitter.start_task(other)
        emitter.drop_task(task)
        self.assertNotIn(task, emitter.tasks)
        self.assertIn(other, emitter.tasks)
        emitter.drop_task(task)

    def test_finalize_default_noop(self) -> None:
        emitter = Emitter[Any]()
        emitter.finalize()

    def test_log_response_default_noop(self) -> None:
        emitter = Emitter[Any]()
        emitter.log_response(object(), {"a": 1})
