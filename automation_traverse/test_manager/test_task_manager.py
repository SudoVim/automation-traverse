import asyncio
import builtins
import threading
import unittest
from contextlib import suppress
from typing import Any
from unittest import mock
from unittest.mock import MagicMock

from ..emitters.emitter import Emitter
from ..manager import TaskManager, TaskTracker


async def timeout_immediately(awaitable: Any, timeout: float | None = None) -> None:
    """
    Stand in for ``asyncio.wait_for`` and time out without sleeping.

    Yield once so the rest of the event loop can run. A timeout that
    never awaits would busy-loop inside ``start_runner``.
    """
    close = getattr(awaitable, "close", None)
    if close is not None:
        close()

    await asyncio.sleep(0)
    raise asyncio.TimeoutError()


def assert_callback_errors(
    case: unittest.TestCase, exc: BaseException, messages: list[str]
) -> None:
    """
    *exc* is the single error, or an ExceptionGroup of *messages* on 3.11+.
    """
    group = getattr(builtins, "ExceptionGroup", None)
    if group is not None and len(messages) > 1:
        case.assertIsInstance(exc, group)
        case.assertEqual(messages, [str(item) for item in exc.exceptions])
        return

    case.assertEqual(messages[0], str(exc))


from ..runner import RunOptions
from ..task import RUN_ERROR, RUN_FAIL, RUN_SUCCESS, Task


class SimpleTask(Task):
    DISCOVER = True

    def run(self) -> None:
        pass


def graph_tasks(manager: TaskManager) -> list[Task]:
    assert manager.root is not None
    return [node.task for node in manager.root]


class TestTaskManagerInit(unittest.TestCase):
    def test_starts_empty(self) -> None:
        manager = TaskManager()
        self.assertIsNone(manager.on_done)
        self.assertIsNone(manager.source)
        self.assertEqual(1.0, manager.idle_poll)
        self.assertEqual({}, manager.trackers)
        self.assertIsNone(manager.root)
        self.assertEqual({}, manager.all_nodes)
        self.assertTrue(manager.queue.empty())

    def test_task_source_is_exported(self) -> None:
        from automation_traverse import TaskSource
        from automation_traverse.manager import TaskSource as manager_alias

        self.assertIs(TaskSource, manager_alias)

    def test_idle_poll_must_be_positive(self) -> None:
        with self.assertRaises(ValueError):
            TaskManager(idle_poll=0)
        with self.assertRaises(ValueError):
            TaskManager(idle_poll=-0.5)


class TestQueueTask(unittest.TestCase):
    def test_creates_tracker_and_enqueues(self) -> None:
        manager = TaskManager()
        task = SimpleTask()
        tracker = manager.queue_task(task)

        self.assertIsInstance(tracker, TaskTracker)
        self.assertIs(task, tracker.task)
        self.assertIsNone(tracker.meta)
        self.assertEqual([], tracker.response)
        self.assertIn(tracker.task_uuid, manager.trackers)
        self.assertIs(tracker, manager.trackers[tracker.task_uuid])
        self.assertFalse(tracker.done.is_set())
        self.assertFalse(manager.queue.empty())
        self.assertIs(task, manager.queue.get_nowait())


class TestFindAvailableTasks(unittest.TestCase):
    def test_drains_queue_into_graph(self) -> None:
        manager = TaskManager()
        task = SimpleTask()
        manager.queue.put_nowait(task)
        manager.find_available_tasks()
        self.assertTrue(manager.queue.empty())
        self.assertIsNotNone(manager.root)
        found = [t for t in graph_tasks(manager) if isinstance(t, SimpleTask)]
        self.assertEqual([task], found)


class TestBetweenTasks(unittest.TestCase):
    def test_prunes_and_admits_queued_work(self) -> None:
        manager = TaskManager()
        task = SimpleTask()
        manager.queue_task(task)
        manager.between_tasks()
        self.assertTrue(manager.queue.empty())
        self.assertIn(task, graph_tasks(manager))


class TestOnDone(unittest.TestCase):
    def test_notifies_each_submission_once_after_it_is_done(self) -> None:
        notified: list[TaskTracker] = []

        def on_done(tracker: TaskTracker) -> None:
            self.assertTrue(tracker.done.is_set())
            self.assertEqual(RUN_SUCCESS, tracker.task.status)
            self.assertNotIn(tracker.task_uuid, manager.trackers)
            notified.append(tracker)

        manager = TaskManager(on_done=on_done)
        first = manager.queue_task(SimpleTask())
        second = manager.queue_task(SimpleTask())

        async def run() -> None:
            await manager.run_until_idle()

        asyncio.run(run())
        self.assertEqual([first, second], notified)
        self.assertNotIn(first.task_uuid, manager.trackers)
        self.assertNotIn(second.task_uuid, manager.trackers)
        manager.prune_tasks()
        self.assertEqual([first, second], notified)

    def test_notifies_a_failed_submission(self) -> None:
        class FailTask(Task):
            DISCOVER = True

            def run(self) -> None:
                raise AssertionError("nope")

        notified: list[TaskTracker] = []
        manager = TaskManager(on_done=notified.append)
        tracker = manager.queue_task(FailTask())

        async def run() -> None:
            await manager.run_until_idle()

        asyncio.run(run())
        self.assertEqual([tracker], notified)
        self.assertTrue(tracker.done.is_set())
        self.assertEqual(RUN_FAIL, tracker.task.status)

    def test_parent_node_is_not_a_separate_notification(self) -> None:
        notified: list[TaskTracker] = []

        class Parent(Task):
            DISCOVER = False

            def setup(self) -> None:
                pass

        class Child(Parent):
            DISCOVER = True

            def run(self) -> None:
                pass

        manager = TaskManager(on_done=notified.append)
        tracker = manager.queue_task(Child())

        async def run() -> None:
            await manager.run_until_idle()

        asyncio.run(run())
        self.assertEqual([tracker], notified)

    def test_skips_a_finished_node_that_has_no_tracker(self) -> None:
        notified: list[TaskTracker] = []
        manager = TaskManager(on_done=notified.append)
        manager.queue.put_nowait(SimpleTask())
        manager.find_available_tasks()
        self.assertTrue(manager.run())
        manager.prune_tasks()
        self.assertEqual([], notified)

    def test_idle_prune_does_not_call_the_callback(self) -> None:
        notified: list[TaskTracker] = []
        manager = TaskManager(on_done=notified.append)
        manager.prune_tasks()
        self.assertEqual([], notified)

    def test_raising_callbacks_all_run_and_are_raised_together(self) -> None:
        notified: list[TaskTracker] = []

        def on_done(tracker: TaskTracker) -> None:
            notified.append(tracker)
            raise RuntimeError(str(tracker.meta))

        manager = TaskManager(on_done=on_done)
        first = manager.queue_task(SimpleTask(), meta="first")
        second = manager.queue_task(SimpleTask(), meta="second")
        manager.find_available_tasks()
        self.assertTrue(manager.run())

        with self.assertRaises(Exception) as caught:
            manager.prune_tasks()

        self.assertEqual([first, second], notified)
        assert_callback_errors(self, caught.exception, ["first", "second"])
        self.assertTrue(first.done.is_set())
        self.assertTrue(second.done.is_set())
        self.assertNotIn(first.task_uuid, manager.trackers)
        self.assertNotIn(second.task_uuid, manager.trackers)
        self.assertEqual(RUN_SUCCESS, first.task.status)
        self.assertEqual(RUN_SUCCESS, second.task.status)
        self.assertEqual(0, manager.queue.unfinished_tasks)

    def test_requeue_during_a_raising_callback_keeps_the_new_tracker(self) -> None:
        follow: list[TaskTracker] = []

        def on_done(tracker: TaskTracker) -> None:
            if tracker.meta == "first":
                follow.append(manager.queue_task(tracker.task, meta="again"))
            raise RuntimeError(str(tracker.meta))

        manager = TaskManager(on_done=on_done)
        original = SimpleTask()
        first = manager.queue_task(original, meta="first")
        second = manager.queue_task(SimpleTask(), meta="second")
        manager.find_available_tasks()
        self.assertTrue(manager.run())

        with self.assertRaises(Exception) as caught:
            manager.prune_tasks()

        assert_callback_errors(self, caught.exception, ["first", "second"])
        self.assertEqual(1, len(follow))
        self.assertNotIn(first.task_uuid, manager.trackers)
        self.assertNotIn(second.task_uuid, manager.trackers)
        self.assertIn(follow[0].task_uuid, manager.trackers)
        self.assertIs(original, follow[0].task)
        self.assertEqual("again", follow[0].meta)
        self.assertFalse(follow[0].done.is_set())

    def test_raising_callback_propagates_from_run_until_idle(self) -> None:
        def on_done(_tracker: TaskTracker) -> None:
            raise RuntimeError("nope")

        manager = TaskManager(on_done=on_done)
        tracker = manager.queue_task(SimpleTask())

        async def run() -> None:
            with self.assertRaises(RuntimeError) as caught:
                await manager.run_until_idle()
            self.assertEqual("nope", str(caught.exception))

        asyncio.run(run())
        self.assertTrue(tracker.done.is_set())
        self.assertEqual(RUN_SUCCESS, tracker.task.status)

    def test_callback_can_queue_follow_up_work(self) -> None:
        manager = TaskManager()
        follow: list[TaskTracker] = []

        class First(Task):
            DISCOVER = True

            def run(self) -> None:
                pass

        class Second(Task):
            DISCOVER = True

            def run(self) -> None:
                pass

        def on_done(tracker: TaskTracker) -> None:
            if isinstance(tracker.task, First):
                follow.append(manager.queue_task(Second()))

        manager.on_done = on_done
        first = manager.queue_task(First())

        async def run() -> None:
            await manager.run_until_idle()

        asyncio.run(run())
        self.assertEqual(1, len(follow))
        self.assertTrue(first.done.is_set())
        self.assertTrue(follow[0].done.is_set())
        self.assertEqual(RUN_SUCCESS, follow[0].task.status)
        self.assertIsNone(manager.root)

    def test_on_done_runs_on_the_graph_worker(self) -> None:
        callback_ident: list[int] = []
        saw_done: list[bool] = []

        def on_done(tracker: TaskTracker) -> None:
            callback_ident.append(threading.get_ident())
            saw_done.append(tracker.done.is_set())
            self.assertEqual(RUN_SUCCESS, tracker.task.status)

        manager = TaskManager(on_done=on_done)
        _ = manager.queue_task(SimpleTask())

        async def run() -> None:
            await manager.run_until_idle()
            self.assertNotEqual(threading.get_ident(), callback_ident[0])

        asyncio.run(run())
        self.assertEqual([True], saw_done)


class TestTrackerMeta(unittest.TestCase):
    def test_meta_reaches_on_done(self) -> None:
        seen: list[Any] = []

        def on_done(tracker: TaskTracker) -> None:
            self.assertTrue(tracker.done.is_set())
            self.assertNotIn(tracker.task_uuid, manager.trackers)
            seen.append(tracker.meta)

        manager = TaskManager(on_done=on_done)
        tracker = manager.queue_task(SimpleTask(), {"req": 7})

        async def run() -> None:
            await manager.run_until_idle()

        asyncio.run(run())
        self.assertEqual([{"req": 7}], seen)
        self.assertEqual({"req": 7}, tracker.meta)
        self.assertNotIn(tracker.task_uuid, manager.trackers)

    def test_raising_callback_still_forgets_the_tracker(self) -> None:
        seen: list[Any] = []

        def on_done(tracker: TaskTracker) -> None:
            self.assertNotIn(tracker.task_uuid, manager.trackers)
            seen.append(tracker.meta)
            if tracker.meta == {"id": 1}:
                raise RuntimeError("reply failed")

        manager = TaskManager(on_done=on_done)
        first = manager.queue_task(SimpleTask(), {"id": 1})
        second = manager.queue_task(SimpleTask(), meta={"id": 2})
        manager.find_available_tasks()
        self.assertTrue(manager.run())

        with self.assertRaises(RuntimeError) as caught:
            manager.prune_tasks()

        self.assertEqual("reply failed", str(caught.exception))
        self.assertEqual([{"id": 1}, {"id": 2}], seen)
        self.assertTrue(first.done.is_set())
        self.assertTrue(second.done.is_set())
        self.assertNotIn(first.task_uuid, manager.trackers)
        self.assertNotIn(second.task_uuid, manager.trackers)
        self.assertEqual({"id": 1}, first.meta)
        self.assertEqual({"id": 2}, second.meta)
        self.assertEqual(0, manager.queue.unfinished_tasks)


class TestTrackerResponse(unittest.TestCase):
    def test_exposes_every_logged_dict(self) -> None:
        class Respond(Task):
            DISCOVER = True

            def run(self) -> None:
                self.log_response({"ok": True})
                self.log_response({"n": 2})

        manager = TaskManager()
        tracker = manager.queue_task(Respond())
        emitter = MagicMock()

        async def run() -> None:
            await manager.run_until_idle(RunOptions(emitters=[emitter]))

        asyncio.run(run())
        self.assertEqual([{"ok": True}, {"n": 2}], tracker.response)
        self.assertIs(tracker.task.responses, tracker.response)
        self.assertEqual(2, emitter.log_response.call_count)
        emitter.log_response.assert_any_call(tracker.task, {"ok": True})
        emitter.log_response.assert_any_call(tracker.task, {"n": 2})

    def test_reset_clone_is_the_instance_that_ran(self) -> None:
        class Respond(Task):
            DISCOVER = True

            def run(self) -> None:
                self.log_response({"id": id(self)})

        seen: list[TaskTracker] = []
        manager = TaskManager(on_done=seen.append)
        queued = Respond()
        queued.responses.append({"before": True})
        tracker = manager.queue_task(queued, meta="flaky")
        emitter = Emitter()
        manager.find_available_tasks()
        assert manager.root is not None
        node = next(n for n in manager.root if n.task is queued)
        node.reset()
        ran = node.task
        self.assertIsNot(queued, ran)
        self.assertIs(queued, ran._cloned_from)

        self.assertTrue(manager.run(RunOptions(emitters=[emitter])))
        manager.prune_tasks()

        self.assertEqual([tracker], seen)
        self.assertIs(ran, tracker.task)
        self.assertEqual([{"before": True}], queued.responses)
        self.assertIsNone(queued.status)
        self.assertEqual([{"id": id(ran)}], tracker.response)
        self.assertEqual(RUN_SUCCESS, tracker.task.status)
        self.assertEqual("flaky", tracker.meta)
        self.assertTrue(tracker.done.is_set())
        self.assertNotIn(tracker.task_uuid, manager.trackers)
        self.assertEqual(0, manager.queue.unfinished_tasks)
        self.assertNotIn(queued, emitter.tasks)
        self.assertNotIn(ran, emitter.tasks)

    def test_clone_override_still_keeps_the_tracker(self) -> None:
        class Fresh(Task):
            DISCOVER = True

            def clone(self) -> "Fresh":
                return self.__class__(self.args)

            def run(self) -> None:
                self.log_response({"id": id(self)})

        manager = TaskManager()
        queued = Fresh()
        tracker = manager.queue_task(queued, meta="fresh")
        manager.find_available_tasks()
        assert manager.root is not None
        node = next(n for n in manager.root if n.task is queued)
        node.reset()
        ran = node.task
        self.assertIsNot(queued, ran)
        self.assertIsNone(queued.clone()._cloned_from)
        self.assertIs(queued, ran._cloned_from)

        self.assertTrue(manager.run())
        manager.prune_tasks()

        self.assertIs(ran, tracker.task)
        self.assertEqual([{"id": id(ran)}], tracker.response)
        self.assertEqual(RUN_SUCCESS, tracker.task.status)
        self.assertEqual("fresh", tracker.meta)
        self.assertTrue(tracker.done.is_set())
        self.assertNotIn(tracker.task_uuid, manager.trackers)
        self.assertEqual(0, manager.queue.unfinished_tasks)


class _OrderingManager(TaskManager):
    def __init__(self, order: list[str], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.order = order

    def prune_tasks(self) -> None:
        self.order.append("prune")
        super().prune_tasks()

    def find_available_tasks(self) -> None:
        self.order.append("admit")
        super().find_available_tasks()


class TestTaskSource(unittest.TestCase):
    def test_between_tasks_queues_source_pairs_before_admitting(self) -> None:
        order: list[str] = []
        incoming = SimpleTask()
        handed = SimpleTask()
        pending: list[tuple[Task, Any]] = [(incoming, {"id": "m"})]

        def source() -> list[tuple[Task, Any]]:
            order.append("source")
            batch = list(pending)
            pending.clear()
            return batch

        manager = _OrderingManager(order, source=source)
        already = manager.queue_task(handed, meta="hand")
        manager.between_tasks()

        self.assertEqual(["prune", "source", "admit"], order)
        self.assertTrue(manager.queue.empty())
        self.assertIn(handed, graph_tasks(manager))
        self.assertIn(incoming, graph_tasks(manager))
        self.assertEqual("hand", already.meta)
        sourced = next(
            tracker for tracker in manager.trackers.values() if tracker.task is incoming
        )
        self.assertEqual({"id": "m"}, sourced.meta)

        order.clear()
        manager.between_tasks()
        self.assertEqual(["prune", "source", "admit"], order)
        self.assertEqual(2, len(manager.trackers))

    def test_start_runner_admits_source_work_before_idle_wait(self) -> None:
        calls = {"n": 0}

        def source() -> list[tuple[Task, Any]]:
            calls["n"] += 1
            if calls["n"] == 1:
                return [(SimpleTask(), {"ready": True})]

            return []

        seen: list[TaskTracker] = []
        manager = TaskManager(source=source, on_done=seen.append, idle_poll=30)

        async def run() -> None:
            runner = asyncio.create_task(manager.start_runner())
            try:
                for _ in range(100):
                    if seen:
                        break
                    await asyncio.sleep(0.02)
                else:
                    self.fail("source task was not finished")
            finally:
                runner.cancel()
                with suppress(asyncio.CancelledError):
                    await runner

        asyncio.run(run())
        self.assertEqual([{"ready": True}], [tracker.meta for tracker in seen])
        self.assertTrue(seen[0].done.is_set())
        self.assertEqual(RUN_SUCCESS, seen[0].task.status)
        self.assertGreaterEqual(calls["n"], 1)

    def test_start_runner_polls_while_idle(self) -> None:
        calls = {"n": 0}
        produced = False
        timeouts: list[float | None] = []

        def source() -> list[tuple[Task, Any]]:
            nonlocal produced
            calls["n"] += 1
            if calls["n"] < 3 or produced:
                return []

            produced = True
            return [(SimpleTask(), {"n": calls["n"]})]

        async def record_timeout(awaitable: Any, timeout: float | None = None) -> None:
            timeouts.append(timeout)
            await timeout_immediately(awaitable, timeout)

        seen: list[Any] = []
        manager = TaskManager(source=source, on_done=seen.append, idle_poll=0.05)

        async def run() -> None:
            runner = asyncio.create_task(manager.start_runner())
            try:
                for _ in range(100):
                    if seen:
                        break
                    await asyncio.sleep(0.02)
                else:
                    self.fail("source task was not finished")
            finally:
                runner.cancel()
                with suppress(asyncio.CancelledError):
                    await runner

        with mock.patch("automation_traverse.manager.asyncio.wait_for", record_timeout):
            asyncio.run(run())

        self.assertGreaterEqual(calls["n"], 3)
        self.assertGreaterEqual(timeouts.count(0.05), 2)
        self.assertEqual([{"n": 3}], [tracker.meta for tracker in seen])
        self.assertTrue(seen[0].done.is_set())
        self.assertEqual(RUN_SUCCESS, seen[0].task.status)
        self.assertNotIn(seen[0].task_uuid, manager.trackers)

    def test_between_tasks_keeps_pairs_queued_before_a_source_error(self) -> None:
        kept = SimpleTask()

        def source() -> Any:
            def pairs():
                yield kept, {"kept": True}
                raise RuntimeError("redis down")

            return pairs()

        manager = TaskManager(source=source)
        with self.assertLogs("automation_traverse.manager", level="ERROR") as logs:
            manager.between_tasks()

        self.assertTrue(any("redis down" in line for line in logs.output))
        self.assertIn(kept, graph_tasks(manager))
        self.assertTrue(manager.queue.empty())
        tracker = next(item for item in manager.trackers.values() if item.task is kept)
        self.assertEqual({"kept": True}, tracker.meta)

    def test_raising_source_keeps_queued_pairs_and_retries(self) -> None:
        calls = {"n": 0}
        kept = SimpleTask()
        produced = False

        def source() -> Any:
            nonlocal produced
            calls["n"] += 1
            if calls["n"] == 1:

                def pairs():
                    yield kept, {"kept": True}
                    raise RuntimeError("redis down")

                return pairs()

            if calls["n"] < 3:
                raise RuntimeError("still down")

            if produced:
                return []

            produced = True
            return [(SimpleTask(), {"later": True})]

        seen: list[Any] = []
        manager = TaskManager(source=source, on_done=seen.append, idle_poll=30)

        async def run() -> None:
            runner = asyncio.create_task(manager.start_runner())
            try:
                for _ in range(100):
                    if len(seen) >= 2:
                        break
                    await asyncio.sleep(0.02)
                else:
                    self.fail("source did not recover")
            finally:
                runner.cancel()
                with suppress(asyncio.CancelledError):
                    await runner

        with self.assertLogs("automation_traverse.manager", level="ERROR") as logs:
            with mock.patch(
                "automation_traverse.manager.asyncio.wait_for", timeout_immediately
            ):
                asyncio.run(run())

        self.assertTrue(any("redis down" in line for line in logs.output))
        self.assertTrue(any("still down" in line for line in logs.output))
        self.assertEqual(
            [{"kept": True}, {"later": True}], [tracker.meta for tracker in seen]
        )
        self.assertTrue(all(tracker.done.is_set() for tracker in seen))
        self.assertEqual(RUN_SUCCESS, seen[0].task.status)
        self.assertIs(kept, seen[0].task)

    def test_queue_task_runs_while_a_source_is_idle(self) -> None:
        def source() -> list[tuple[Task, Any]]:
            return []

        manager = TaskManager(source=source, idle_poll=0.05)

        async def run() -> TaskTracker:
            runner = asyncio.create_task(manager.start_runner())
            try:
                await asyncio.sleep(0.02)
                tracker = manager.queue_task(SimpleTask(), meta="hand")
                await asyncio.wait_for(tracker, timeout=2)
                return tracker
            finally:
                runner.cancel()
                with suppress(asyncio.CancelledError):
                    await runner

        tracker = asyncio.run(run())
        self.assertEqual("hand", tracker.meta)
        self.assertEqual(RUN_SUCCESS, tracker.task.status)
        self.assertTrue(tracker.done.is_set())

    def test_run_until_idle_does_not_poll_an_empty_source(self) -> None:
        calls = {"n": 0}

        def source() -> list[tuple[Task, Any]]:
            calls["n"] += 1
            return []

        manager = TaskManager(source=source, idle_poll=30)

        async def run() -> None:
            await asyncio.wait_for(manager.run_until_idle(), timeout=1)

        asyncio.run(run())
        self.assertEqual(0, calls["n"])
        self.assertIsNone(manager.root)


class TestPruneTasks(unittest.TestCase):
    def test_prune_without_finished_work_is_noop(self) -> None:
        manager = TaskManager()
        manager.prune_tasks()
        manager.prune_tasks()

    def test_marks_finished_queue_item_done(self) -> None:
        manager = TaskManager()
        tracker = manager.queue_task(SimpleTask())

        async def run() -> None:
            await manager.find_task()
            self.assertTrue(manager.run())
            manager.prune_tasks()
            self.assertTrue(tracker.done.is_set())
            self.assertEqual(RUN_SUCCESS, tracker.task.status)
            self.assertEqual(0, manager.queue.unfinished_tasks)
            manager.prune_tasks()

        asyncio.run(run())
        self.assertIsNone(manager.root)

    def test_forgets_finished_trackers(self) -> None:
        manager = TaskManager()
        finished = [manager.queue_task(SimpleTask()) for _ in range(3)]

        class Boom(Task):
            DISCOVER = True

            def run(self) -> None:
                raise RuntimeError("boom")

        failed = manager.queue_task(Boom())
        submitted = finished + [failed]
        expected = {tracker.task_uuid: tracker for tracker in submitted}

        async def run() -> None:
            manager.prune_tasks()
            self.assertEqual(expected, manager.trackers)
            await manager.find_task()
            self.assertEqual(expected, manager.trackers)
            await manager.run_until_idle()

        asyncio.run(run())
        self.assertEqual({}, manager.trackers)
        for tracker in finished:
            self.assertTrue(tracker.done.is_set())
            self.assertEqual(RUN_SUCCESS, tracker.task.status)
        self.assertTrue(failed.done.is_set())
        self.assertEqual(RUN_ERROR, failed.task.status)
        self.assertIsInstance(failed.task.error, RuntimeError)


class _RecordingEmitter(Emitter[Task]):
    def __init__(self) -> None:
        super().__init__()
        self.present_at_end: list[bool] = []
        self.ended: list[Task] = []

    def end_task(self, instance: Task) -> None:
        self.present_at_end.append(instance in self.tasks)
        self.ended.append(instance)


class TestPruneDropsEmitterTasks(unittest.TestCase):
    def test_run_keeps_tasks_until_prune(self) -> None:
        manager = TaskManager()
        emitter = Emitter()
        tracker = manager.queue_task(SimpleTask())

        async def run() -> None:
            await manager.find_task()
            self.assertTrue(manager.run(RunOptions(emitters=[emitter])))

        asyncio.run(run())
        self.assertIn(tracker.task, emitter.tasks)
        manager.prune_tasks()
        self.assertNotIn(tracker.task, emitter.tasks)
        self.assertEqual(0, len(emitter.tasks))

    def test_idle_run_drops_children_and_parents(self) -> None:
        emitter = _RecordingEmitter()
        other = Emitter()
        manager = TaskManager()

        class Session(Task):
            DISCOVER = False
            ARGUMENTS = {"n": 0}

            def setup(self) -> None:
                pass

        class Work(Session):
            DISCOVER = True

            def run(self) -> None:
                self.assertIn(self, emitter.tasks)

        for n in range(4):
            manager.queue_task(Work({"n": n}))

        async def run() -> None:
            await manager.run_until_idle(RunOptions(emitters=[emitter, other]))

        asyncio.run(run())
        self.assertEqual(8, len(emitter.ended))
        self.assertTrue(all(emitter.present_at_end))
        self.assertEqual(4, sum(type(task) is Work for task in emitter.ended))
        self.assertEqual(4, sum(type(task) is Session for task in emitter.ended))
        self.assertEqual([], list(emitter.tasks))
        self.assertEqual([], list(other.tasks))

    def test_on_done_sees_tasks_already_dropped(self) -> None:
        emitter = Emitter()
        seen: list[bool] = []

        def on_done(tracker: TaskTracker) -> None:
            seen.append(tracker.task not in emitter.tasks)
            if len(seen) == 1:
                raise RuntimeError("stop")

        manager = TaskManager(on_done=on_done)
        first = manager.queue_task(SimpleTask())
        second = manager.queue_task(SimpleTask())
        manager.find_available_tasks()
        self.assertTrue(manager.run(RunOptions(emitters=[emitter])))

        with self.assertRaises(RuntimeError):
            manager.prune_tasks()

        self.assertEqual([True, True], seen)
        self.assertNotIn(first.task, emitter.tasks)
        self.assertNotIn(second.task, emitter.tasks)
        self.assertTrue(first.done.is_set())
        self.assertTrue(second.done.is_set())
        self.assertNotIn(first.task_uuid, manager.trackers)
        self.assertNotIn(second.task_uuid, manager.trackers)


class TestFindTask(unittest.TestCase):
    def test_waits_until_a_task_is_queued(self) -> None:
        manager = TaskManager()
        task = SimpleTask()

        async def run() -> None:
            started = asyncio.create_task(manager.find_task())
            await asyncio.sleep(0)
            self.assertFalse(started.done())
            manager.queue_task(task)
            await asyncio.wait_for(started, timeout=1)

        asyncio.run(run())
        self.assertIn(task, graph_tasks(manager))

    def test_admits_a_waiting_task(self) -> None:
        manager = TaskManager()
        task = SimpleTask()
        manager.queue.put_nowait(task)

        async def run() -> None:
            await manager.find_task()

        asyncio.run(run())
        self.assertIn(task, graph_tasks(manager))
        self.assertTrue(manager.queue.empty())


class _Browser:
    def __init__(self, context: object) -> None:
        self.context = context
        self.opened_on = context
        self.quits = 0

    def quit(self) -> None:
        self.quits += 1


class TestRunUntilIdle(unittest.TestCase):
    def test_returns_immediately_when_nothing_is_queued(self) -> None:
        manager = TaskManager()

        async def run() -> None:
            await asyncio.wait_for(manager.run_until_idle(), timeout=1)

        asyncio.run(run())
        self.assertIsNone(manager.root)

    def test_runs_a_queued_batch_and_can_be_awaited(self) -> None:
        manager = TaskManager()
        tracker = manager.queue_task(SimpleTask())
        emitter = MagicMock()

        async def run() -> None:
            await manager.run_until_idle(RunOptions(emitters=[emitter]))
            await tracker

        asyncio.run(run())
        self.assertTrue(tracker.done.is_set())
        self.assertEqual(RUN_SUCCESS, tracker.task.status)
        self.assertIsNone(manager.root)
        start_tasks = [c.args[0] for c in emitter.start_task.call_args_list]
        self.assertIn(tracker.task, start_tasks)
        emitter.finalize.assert_called_once_with()

    def test_finishes_work_queued_from_a_running_task(self) -> None:
        manager = TaskManager()
        seen: list[str] = []
        follow: list[TaskTracker] = []

        class First(Task):
            DISCOVER = True

            def run(self) -> None:
                seen.append("first")
                follow.append(manager.queue_task(Second()))

        class Second(Task):
            DISCOVER = True

            def run(self) -> None:
                seen.append("second")

        first = manager.queue_task(First())

        async def run() -> None:
            await manager.run_until_idle()

        asyncio.run(run())
        self.assertEqual(["first", "second"], seen)
        self.assertTrue(first.done.is_set())
        self.assertTrue(follow[0].done.is_set())
        self.assertEqual(RUN_SUCCESS, first.task.status)
        self.assertEqual(RUN_SUCCESS, follow[0].task.status)
        self.assertIsNone(manager.root)

    def test_same_store_shares_one_browser_whatever_argument_order(self) -> None:
        opened: list[_Browser] = []

        class Store(Task):
            DISCOVER = False
            ARGUMENTS = {"postal_code": "", "store_name": ""}
            PRESENTED_ATTRS = ["browser"]

            def setup(self) -> None:
                self.browser = _Browser(self.context)
                opened.append(self.browser)
                self.add_teardown(self.browser.quit)

        class Search(Store):
            DISCOVER = True
            ARGUMENTS = {"query": ""}

            def run(self) -> None:
                self.seen = self.browser

        manager = TaskManager()
        milk = manager.queue_task(
            Search(
                {
                    "query": "milk",
                    "store_name": "Main",
                    "postal_code": "00000",
                }
            )
        )
        eggs = manager.queue_task(
            Search(
                {
                    "postal_code": "00000",
                    "store_name": "Main",
                    "query": "eggs",
                }
            )
        )

        async def run() -> None:
            await manager.run_until_idle()

        asyncio.run(run())
        self.assertEqual(1, len(opened))
        browser = opened[0]
        self.assertEqual(1, browser.quits)
        self.assertIs(browser.context, browser.opened_on)
        self.assertIs(milk.task.browser, browser)
        self.assertIs(eggs.task.browser, browser)
        self.assertIs(milk.task.context.shared_context, browser.opened_on)
        self.assertIs(eggs.task.context.shared_context, browser.opened_on)
        self.assertIs(milk.task.context.emitters, browser.opened_on.emitters)
        self.assertIsNot(milk.task.context.config, browser.opened_on.config)
        self.assertIsNot(milk.task.context.config, eggs.task.context.config)
        self.assertEqual(RUN_SUCCESS, milk.task.status)
        self.assertEqual(RUN_SUCCESS, eggs.task.status)

    def test_different_store_arguments_open_two_browsers(self) -> None:
        opened: list[_Browser] = []

        class Store(Task):
            DISCOVER = False
            ARGUMENTS = {"postal_code": "", "store_name": ""}
            PRESENTED_ATTRS = ["browser"]

            def setup(self) -> None:
                self.browser = _Browser(self.context)
                opened.append(self.browser)
                self.add_teardown(self.browser.quit)

        class Search(Store):
            DISCOVER = True
            ARGUMENTS = {"query": ""}

            def run(self) -> None:
                pass

        manager = TaskManager()
        first = manager.queue_task(
            Search(
                {
                    "store_name": "Main",
                    "postal_code": "00000",
                    "query": "milk",
                }
            )
        )
        second = manager.queue_task(
            Search(
                {
                    "postal_code": "11111",
                    "store_name": "Main",
                    "query": "milk",
                }
            )
        )

        async def run() -> None:
            await manager.run_until_idle()

        asyncio.run(run())
        self.assertEqual(2, len(opened))
        self.assertIsNot(first.task.browser, second.task.browser)
        self.assertIs(first.task.browser.context, first.task.browser.opened_on)
        self.assertIs(second.task.browser.context, second.task.browser.opened_on)
        self.assertIs(first.task.context.shared_context, first.task.browser.opened_on)
        self.assertIs(second.task.context.shared_context, second.task.browser.opened_on)
        self.assertIsNot(
            first.task.context.shared_context, second.task.context.shared_context
        )
        self.assertIsNot(first.task.context, second.task.context)

    def test_chains_caller_between_tasks_on_a_copy(self) -> None:
        order: list[str] = []
        follow: list[TaskTracker] = []

        class RecordingManager(TaskManager):
            def between_tasks(self) -> None:
                order.append("manager")
                had_waiting = not self.queue.empty()
                super().between_tasks()
                if had_waiting:
                    order.append("admitted" if self.queue.empty() else "waiting")

        manager = RecordingManager()

        class First(Task):
            DISCOVER = True

            def run(self) -> None:
                order.append("first")

        class Second(Task):
            DISCOVER = True

            def run(self) -> None:
                order.append("second")

        def user_hook() -> None:
            order.append("user")
            if not follow:
                follow.append(manager.queue_task(Second()))
                order.append("queued")

        emitter = Emitter()
        first = manager.queue_task(First())
        opts = RunOptions(between_tasks=user_hook, debug=True, emitters=[emitter])

        async def run() -> None:
            await manager.run_until_idle(opts)

        asyncio.run(run())
        self.assertIs(user_hook, opts.between_tasks)
        self.assertTrue(opts.debug)
        self.assertEqual([], list(emitter.tasks))
        self.assertTrue(first.done.is_set())
        self.assertEqual(1, len(follow))
        self.assertTrue(follow[0].done.is_set())
        self.assertEqual(RUN_SUCCESS, first.task.status)
        self.assertEqual(RUN_SUCCESS, follow[0].task.status)
        self.assertIn("second", order)
        triples = list(zip(order, order[1:], order[2:]))
        self.assertIn(("queued", "manager", "admitted"), triples)
        self.assertNotIn("waiting", order)


class TestStartRunner(unittest.TestCase):
    def test_runs_a_task_queued_while_another_is_running(self) -> None:
        manager = TaskManager()
        seen: list[str] = []
        follow: list[TaskTracker] = []

        class First(Task):
            DISCOVER = True

            def run(self) -> None:
                seen.append("first")
                follow.append(manager.queue_task(Second()))

        class Second(Task):
            DISCOVER = True

            def run(self) -> None:
                seen.append("second")

        first = manager.queue_task(First())

        async def run() -> None:
            runner = asyncio.create_task(manager.start_runner())
            await asyncio.wait_for(first.done.wait(), timeout=2)
            self.assertEqual(1, len(follow))
            await asyncio.wait_for(follow[0].done.wait(), timeout=2)
            runner.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await runner

        asyncio.run(run())
        self.assertEqual(["first", "second"], seen)
        self.assertEqual(RUN_SUCCESS, first.task.status)
        self.assertEqual(RUN_SUCCESS, follow[0].task.status)
        self.assertIsNone(manager.root)

    def test_passes_emitters_through(self) -> None:
        manager = TaskManager()
        tracker = manager.queue_task(SimpleTask())
        opts = RunOptions()
        emitter = MagicMock()
        opts.emitters = [emitter]

        async def run() -> None:
            runner = asyncio.create_task(manager.start_runner(opts))
            await asyncio.wait_for(tracker.done.wait(), timeout=2)
            runner.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await runner

        asyncio.run(run())
        start_tasks = [c.args[0] for c in emitter.start_task.call_args_list]
        self.assertIn(tracker.task, start_tasks)
        self.assertIsNone(opts.between_tasks)

    def test_chains_caller_between_tasks_on_a_copy(self) -> None:
        order: list[str] = []
        follow: list[TaskTracker] = []

        class RecordingManager(TaskManager):
            def between_tasks(self) -> None:
                order.append("manager")
                had_waiting = not self.queue.empty()
                super().between_tasks()
                if had_waiting:
                    order.append("admitted" if self.queue.empty() else "waiting")

        manager = RecordingManager()

        class First(Task):
            DISCOVER = True

            def run(self) -> None:
                order.append("first")

        class Second(Task):
            DISCOVER = True

            def run(self) -> None:
                order.append("second")

        def user_hook() -> None:
            order.append("user")
            if not follow:
                follow.append(manager.queue_task(Second()))
                order.append("queued")

        emitter = Emitter()
        first = manager.queue_task(First())
        opts = RunOptions(between_tasks=user_hook, debug=True, emitters=[emitter])

        async def run() -> None:
            runner = asyncio.create_task(manager.start_runner(opts))
            await asyncio.wait_for(first.done.wait(), timeout=2)
            self.assertEqual(1, len(follow))
            await asyncio.wait_for(follow[0].done.wait(), timeout=2)
            runner.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await runner

        asyncio.run(run())
        self.assertIs(user_hook, opts.between_tasks)
        self.assertTrue(opts.debug)
        self.assertEqual([], list(emitter.tasks))
        self.assertEqual(RUN_SUCCESS, first.task.status)
        self.assertEqual(RUN_SUCCESS, follow[0].task.status)
        self.assertIn("second", order)
        triples = list(zip(order, order[1:], order[2:]))
        self.assertIn(("queued", "manager", "admitted"), triples)
        self.assertNotIn("waiting", order)

    def test_runs_duplicate_tasks(self) -> None:
        manager = TaskManager()
        seen: list[Task] = []

        class Work(Task):
            DISCOVER = True

            def run(self) -> None:
                seen.append(self)

        first = manager.queue_task(Work())
        second = manager.queue_task(Work())

        async def run() -> None:
            runner = asyncio.create_task(manager.start_runner())
            await asyncio.wait_for(first.done.wait(), timeout=2)
            await asyncio.wait_for(second.done.wait(), timeout=2)
            runner.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await runner

        asyncio.run(run())
        self.assertEqual([first.task, second.task], seen)
        self.assertEqual(RUN_SUCCESS, first.task.status)
        self.assertEqual(RUN_SUCCESS, second.task.status)


def _run(coro: object) -> None:
    """
    Run *coro* on a fresh loop.

    ``asyncio.run`` waits out every leftover task during shutdown. A
    cross-thread ``Event.set`` can finish the waiter's future and still
    leave the task unscheduled, and that shutdown then never returns.
    Closing the loop here lets that failure surface as the worker error.
    """
    loop = asyncio.new_event_loop()
    try:
        loop.set_debug(True)
        loop.run_until_complete(coro)  # type: ignore[arg-type]
    finally:
        try:
            loop.run_until_complete(loop.shutdown_default_executor())
        except Exception:
            pass
        loop.close()


def _block_until_released(entered: threading.Event, release: threading.Event) -> None:
    entered.set()
    _ = release.wait(timeout=5)


async def _loop_runs_while_blocked(
    entered: threading.Event, release: threading.Event
) -> bool:
    """
    True when the event loop runs after *entered* is set and before *release*.

    The wait itself runs on a thread. If the loop is blocked inside the graph,
    the wait times out and unblocks the graph so the test can finish.
    """
    progress = threading.Event()

    async def heartbeat() -> None:
        while not release.is_set():
            if entered.is_set():
                progress.set()
                return

            await asyncio.sleep(0.01)

    heartbeat_task = asyncio.create_task(heartbeat())

    def wait_for_progress() -> bool:
        if progress.wait(timeout=2):
            return True

        release.set()
        return False

    try:
        return await asyncio.to_thread(wait_for_progress)
    finally:
        release.set()
        heartbeat_task.cancel()
        with suppress(asyncio.CancelledError):
            await heartbeat_task


class TestRunnerDoesNotBlockTheLoop(unittest.TestCase):
    def test_start_runner_lets_the_loop_run_during_a_task(self) -> None:
        manager = TaskManager()
        entered = threading.Event()
        release = threading.Event()

        class Block(Task):
            DISCOVER = True

            def run(self) -> None:
                _block_until_released(entered, release)

        tracker = manager.queue_task(Block())

        async def run() -> None:
            runner = asyncio.create_task(manager.start_runner())
            try:
                self.assertTrue(await _loop_runs_while_blocked(entered, release))
                await asyncio.wait_for(tracker, timeout=2)
            finally:
                release.set()
                runner.cancel()
                with suppress(asyncio.CancelledError):
                    await runner

        asyncio.run(run())
        self.assertEqual(RUN_SUCCESS, tracker.task.status)
        self.assertTrue(tracker.done.is_set())

    def test_run_until_idle_lets_the_loop_run_during_a_task(self) -> None:
        manager = TaskManager()
        entered = threading.Event()
        release = threading.Event()

        class Block(Task):
            DISCOVER = True

            def run(self) -> None:
                _block_until_released(entered, release)

        tracker = manager.queue_task(Block())

        async def run() -> None:
            finished = asyncio.create_task(manager.run_until_idle())
            try:
                self.assertTrue(await _loop_runs_while_blocked(entered, release))
                await asyncio.wait_for(finished, timeout=2)
            finally:
                release.set()
                if not finished.done():
                    finished.cancel()
                    with suppress(asyncio.CancelledError):
                        await finished

        asyncio.run(run())
        self.assertEqual(RUN_SUCCESS, tracker.task.status)
        self.assertTrue(tracker.done.is_set())

    def test_cancel_during_a_run_finishes_that_run(self) -> None:
        manager = TaskManager()
        entered = threading.Event()
        release = threading.Event()
        finished = threading.Event()

        class Block(Task):
            DISCOVER = True

            def run(self) -> None:
                entered.set()
                _ = release.wait(timeout=5)
                finished.set()

        tracker = manager.queue_task(Block())

        async def run() -> None:
            runner = asyncio.create_task(manager.start_runner())
            while not entered.is_set():
                await asyncio.sleep(0.01)

            runner.cancel()
            pulse = asyncio.Event()

            async def mark() -> None:
                pulse.set()

            _ = asyncio.create_task(mark())
            await asyncio.wait_for(pulse.wait(), timeout=1)
            self.assertFalse(finished.is_set())
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(runner, timeout=2)

        asyncio.run(run())
        self.assertTrue(finished.is_set())
        self.assertTrue(tracker.done.is_set())
        self.assertEqual(RUN_SUCCESS, tracker.task.status)


class TestTaskTrackerDoneIsThreadSafe(unittest.TestCase):
    def test_prune_on_another_thread_wakes_a_loop_waiter(self) -> None:
        manager = TaskManager()

        async def run() -> None:
            asyncio.get_running_loop().set_debug(True)
            tracker = manager.queue_task(SimpleTask())
            await manager.find_task()
            self.assertTrue(manager.run())
            waiting = asyncio.create_task(tracker.done.wait())
            await asyncio.sleep(0)
            self.assertFalse(waiting.done())

            await asyncio.wait_for(asyncio.to_thread(manager.prune_tasks), timeout=2)
            await asyncio.wait_for(waiting, timeout=1)
            self.assertTrue(tracker.done.is_set())
            self.assertEqual(RUN_SUCCESS, tracker.task.status)

        _run(run())

    def test_await_during_run_until_idle_wakes_under_debug(self) -> None:
        manager = TaskManager()
        entered = threading.Event()
        release = threading.Event()

        class Block(Task):
            DISCOVER = True

            def run(self) -> None:
                _block_until_released(entered, release)

        # Submitted before a loop exists. The runner loop has to own done.
        tracker = manager.queue_task(Block())

        async def run() -> None:
            asyncio.get_running_loop().set_debug(True)
            finished = asyncio.create_task(manager.run_until_idle())
            while not entered.is_set():
                await asyncio.sleep(0.01)

            waiting = asyncio.create_task(tracker.done.wait())
            await asyncio.sleep(0)
            release.set()
            await asyncio.wait_for(waiting, timeout=2)
            await asyncio.wait_for(finished, timeout=2)

        _run(run())
        self.assertTrue(tracker.done.is_set())
        self.assertEqual(RUN_SUCCESS, tracker.task.status)

    def test_tracker_queued_from_the_graph_thread_wakes_the_loop(self) -> None:
        manager = TaskManager()
        entered = threading.Event()
        release = threading.Event()
        follow: list[TaskTracker] = []

        class Second(Task):
            DISCOVER = True

            def run(self) -> None:
                _block_until_released(entered, release)

        class First(Task):
            DISCOVER = True

            def run(self) -> None:
                follow.append(manager.queue_task(Second()))

        first = manager.queue_task(First())

        async def run() -> None:
            asyncio.get_running_loop().set_debug(True)
            finished = asyncio.create_task(manager.run_until_idle())
            while not follow or not entered.is_set():
                await asyncio.sleep(0.01)

            waiting = asyncio.create_task(follow[0].done.wait())
            await asyncio.sleep(0)
            release.set()
            await asyncio.wait_for(waiting, timeout=2)
            await asyncio.wait_for(first.done.wait(), timeout=2)
            await asyncio.wait_for(finished, timeout=2)

        _run(run())
        self.assertTrue(follow[0].done.is_set())
        self.assertEqual(RUN_SUCCESS, follow[0].task.status)
        self.assertEqual(RUN_SUCCESS, first.task.status)


class TestQueueWhileTheGraphRuns(unittest.TestCase):
    def test_queue_task_from_the_loop_is_admitted(self) -> None:
        manager = TaskManager()
        entered = threading.Event()
        release = threading.Event()
        queued_during_run = threading.Event()
        saw_queued: list[object] = []

        class Later(Task):
            DISCOVER = True

            def run(self) -> None:
                saw_queued.append("later")

        class Block(Task):
            DISCOVER = True

            def run(self) -> None:
                entered.set()
                _ = release.wait(timeout=5)
                saw_queued.append(queued_during_run.is_set())

        block = manager.queue_task(Block())

        async def run() -> None:
            runner = asyncio.create_task(manager.start_runner())
            try:
                while not entered.is_set():
                    await asyncio.sleep(0.01)

                later = manager.queue_task(Later())
                queued_during_run.set()
                release.set()
                await asyncio.wait_for(block, timeout=2)
                await asyncio.wait_for(later, timeout=2)
            finally:
                release.set()
                runner.cancel()
                with suppress(asyncio.CancelledError):
                    await runner

        asyncio.run(run())
        self.assertEqual([True, "later"], saw_queued)
        self.assertEqual(RUN_SUCCESS, block.task.status)


class TestRunnerLoopRebind(unittest.TestCase):
    def test_second_event_loop_wakes_trackers(self) -> None:
        manager = TaskManager()

        async def first() -> None:
            tracker = manager.queue_task(SimpleTask())
            await manager.run_until_idle()
            self.assertTrue(tracker.done.is_set())

        asyncio.run(first())

        entered = threading.Event()
        release = threading.Event()

        class Block(Task):
            DISCOVER = True

            def run(self) -> None:
                _block_until_released(entered, release)

        async def second() -> None:
            asyncio.get_running_loop().set_debug(True)
            tracker = manager.queue_task(Block())
            finished = asyncio.create_task(manager.run_until_idle())
            try:
                while not entered.is_set():
                    await asyncio.sleep(0.01)
                waiting = asyncio.create_task(tracker.done.wait())
                await asyncio.sleep(0)
                release.set()
                await asyncio.wait_for(waiting, timeout=2)
                await asyncio.wait_for(finished, timeout=2)
            finally:
                release.set()

        _run(second())


class TestGraphRunCancellation(unittest.TestCase):
    def test_second_cancel_waits_for_the_worker(self) -> None:
        manager = TaskManager()
        entered = threading.Event()
        release = threading.Event()
        finished = threading.Event()

        class Block(Task):
            DISCOVER = True

            def run(self) -> None:
                entered.set()
                _ = release.wait(timeout=5)
                finished.set()

        _ = manager.queue_task(Block())

        async def run() -> None:
            runner = asyncio.create_task(manager.start_runner())
            try:
                while not entered.is_set():
                    await asyncio.sleep(0.01)
                runner.cancel()
                await asyncio.sleep(0)
                runner.cancel()
                await asyncio.sleep(0)
                self.assertFalse(runner.done())
                self.assertFalse(finished.is_set())
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(runner, timeout=2)
            finally:
                release.set()

        asyncio.run(run())
        self.assertTrue(finished.is_set())

    def test_new_runner_waits_for_a_cancelled_graph(self) -> None:
        manager = TaskManager()
        entered = threading.Event()
        release = threading.Event()
        depth = 0
        peak = 0

        class Block(Task):
            DISCOVER = True

            def run(self) -> None:
                nonlocal depth, peak
                depth += 1
                peak = max(peak, depth)
                entered.set()
                _ = release.wait(timeout=5)
                depth -= 1

        _ = manager.queue_task(Block())

        async def run() -> None:
            nonlocal depth, peak
            first = asyncio.create_task(manager.start_runner())
            try:
                while not entered.is_set():
                    await asyncio.sleep(0.01)
                first.cancel()
                second = asyncio.create_task(manager.start_runner())
                await asyncio.sleep(0.05)
                self.assertEqual(1, depth)
                self.assertFalse(second.done())
                release.set()
                with suppress(asyncio.CancelledError):
                    await asyncio.wait_for(first, timeout=2)
                await asyncio.sleep(0.05)
                self.assertEqual(1, peak)
                second.cancel()
                with suppress(asyncio.CancelledError):
                    await second
            finally:
                release.set()

        asyncio.run(run())
        self.assertEqual(1, peak)

    def test_graph_error_after_cancel_is_chained(self) -> None:
        entered = threading.Event()
        release = threading.Event()

        class Exploding(TaskManager):
            def run(self, opts: RunOptions | None = None) -> bool:
                entered.set()
                _ = release.wait(timeout=5)
                raise RuntimeError("boom")

        manager = Exploding()
        _ = manager.queue_task(SimpleTask())

        async def run() -> None:
            runner = asyncio.create_task(manager.start_runner())
            try:
                while not entered.is_set():
                    await asyncio.sleep(0.01)
                runner.cancel()
                release.set()
                with self.assertRaises(asyncio.CancelledError) as caught:
                    await asyncio.wait_for(runner, timeout=2)
            finally:
                release.set()

            # 3.11+ surfaces the CancelledError we raised. 3.10 wraps it and
            # keeps that error as __context__.
            chained = caught.exception
            cause = chained.__cause__
            if cause is None and chained.__context__ is not None:
                cause = chained.__context__.__cause__
            self.assertIsInstance(cause, RuntimeError)
            self.assertEqual("boom", str(cause))

        asyncio.run(run())
