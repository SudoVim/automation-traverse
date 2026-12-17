import datetime
import unittest
from typing import Any, List, Optional
from unittest.mock import MagicMock, patch

from ..emitters.memory import MemoryEmitter
from ..task import RUN_FAIL, Task, TraceEntry, gather_debug


class _Collecting(Task):
    calls: List[Optional[str]]

    def __init__(self, args: Optional[dict] = None) -> None:
        super().__init__(args)
        self.calls = []

    @gather_debug
    def collect(self) -> None:
        self.calls.append(self.checkpoint_name)

    def run(self) -> None:
        self.checkpoint("confirm")
        self.during = list(self.calls)


class TestCheckpoint(unittest.TestCase):
    def test_records_the_name_and_collects_before_the_run_ends(self) -> None:
        task = _Collecting()
        task.execute_run()

        self.assertEqual(["confirm"], task.during)
        self.assertEqual(["confirm"], task.calls)
        self.assertIsNone(task.status)
        self.assertIsNone(task.checkpoint_name)
        self.assertEqual(1, len(task.trace))
        entry = task.trace[0]
        self.assertIsInstance(entry, TraceEntry)
        self.assertEqual("confirm", entry.name)
        self.assertIsNone(entry.events)
        self.assertEqual({}, entry.detail)
        self.assertIsInstance(entry.when, datetime.datetime)

    def test_failure_after_a_checkpoint_collects_again(self) -> None:
        class Failing(_Collecting):
            def run(self) -> None:
                self.checkpoint("confirm")
                raise AssertionError("later")

        task = Failing()
        task.execute_run()

        self.assertEqual(["confirm", None], task.calls)
        self.assertEqual(RUN_FAIL, task.status)
        self.assertEqual("confirm", task.trace[0].name)

    def test_record_does_not_collect(self) -> None:
        class Recording(_Collecting):
            def run(self) -> None:
                self.record("saw", url="/confirm")

        task = Recording()
        task.execute_run()

        self.assertEqual([], task.calls)
        self.assertEqual("saw", task.trace[0].name)
        self.assertEqual({"url": "/confirm"}, task.trace[0].detail)
        self.assertIsNone(task.trace[0].events)

    def test_browser_screenshot_and_events(self) -> None:
        shots: List[str] = []

        class Browser:
            def screenshot(self, name: str) -> bytes:
                shots.append(name)
                return b"png"

            def recorded_events(self) -> List[dict]:  # type: ignore[type-arg]
                return [{"type": "pushState", "url": "/confirm", "time": 1}]

        class Quiet(Task):
            def run(self) -> None:
                browser = Browser()
                self.checkpoint("confirm", browser)
                self.without_events = self.trace[-1]
                self.checkpoint("confirm", browser, events=True)
                self.with_events = self.trace[-1]

        task = Quiet()
        task.execute_run()
        self.assertEqual(["confirm", "confirm"], shots)
        self.assertIsNone(task.without_events.events)
        self.assertEqual(
            [{"type": "pushState", "url": "/confirm", "time": 1}],
            task.with_events.events,
        )

    def test_checkpoint_does_not_enter_pdb(self) -> None:
        class Boom(Task):
            @gather_debug
            def collect(self) -> None:
                raise RuntimeError("dump failed")

            def run(self) -> None:
                self.checkpoint("now")

        task = Boom()
        with patch("automation_traverse.task.pdb.post_mortem") as post_mortem:
            task.execute_run(debug=True)

        post_mortem.assert_not_called()
        self.assertIsNone(task.status)
        self.assertEqual("now", task.trace[0].name)

    def test_clone_starts_a_fresh_trace(self) -> None:
        task = _Collecting()
        _ = task.record("kept")
        clone = task.clone()

        self.assertEqual(["kept"], [entry.name for entry in task.trace])
        self.assertEqual([], clone.trace)
        self.assertIsNone(clone.checkpoint_name)

    def test_gather_writes_a_screenshot_through_log_file(self) -> None:
        class Shot(Task):
            @gather_debug
            def collect(self) -> None:
                with self.context.log_file("page", "png", "wb") as handle:
                    _ = handle.write(b"\x89PNG")

            def run(self) -> None:
                self.checkpoint("confirm")

        task = Shot()
        memory: MemoryEmitter[Any] = MemoryEmitter()
        task.add_emitter(memory)
        memory.start_task(task)
        task.execute_run()

        self.assertEqual(b"\x89PNG", memory.get("page", "png", task=task))
        self.assertEqual("confirm", task.trace[0].name)


class TestCheckpointNameInTheLog(unittest.TestCase):
    def test_subcontext_names_the_checkpoint(self) -> None:
        seen: List[str] = []

        class Named(Task):
            @gather_debug
            def collect(self) -> None:
                return None

            def run(self) -> None:
                self.checkpoint("confirm")

        task = Named()
        original = task.context.subcontext

        def spy(message: str, *args: Any, **kwargs: Any) -> Any:
            seen.append(message)
            return original(message, *args, **kwargs)

        task.context.subcontext = spy  # type: ignore[method-assign]
        task.execute_run()
        self.assertTrue(any("at confirm" in message for message in seen))
