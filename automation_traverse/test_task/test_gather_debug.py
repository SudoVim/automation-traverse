import unittest
from typing import List

from ..task import Task, gather_debug


class DebugTask(Task):
    calls: List[str]

    def __init__(self, args=None) -> None:
        super().__init__(args)
        self.calls = []

    @gather_debug
    def collect(self) -> None:
        self.calls.append("collect")


class TestGatherDebug(unittest.TestCase):
    def test_descriptor_on_class(self) -> None:
        self.assertIsInstance(DebugTask.collect, gather_debug)

    def test_bound_on_instance(self) -> None:
        task = DebugTask()
        task.collect()
        self.assertEqual(["collect"], task.calls)

    def test_call_via_descriptor(self) -> None:
        task = DebugTask()
        descriptor = DebugTask.collect
        assert isinstance(descriptor, gather_debug)
        descriptor(task)
        self.assertEqual(["collect"], task.calls)

    def test_registered_on_class(self) -> None:
        self.assertEqual(1, len(DebugTask.DEBUG_FCNS))
        self.assertIs(DebugTask.collect, next(iter(DebugTask.DEBUG_FCNS)))
