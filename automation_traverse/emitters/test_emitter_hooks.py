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

    def test_finalize_default_noop(self) -> None:
        emitter = Emitter[Any]()
        emitter.finalize()

    def test_log_response_default_noop(self) -> None:
        emitter = Emitter[Any]()
        emitter.log_response(object(), {"a": 1})
