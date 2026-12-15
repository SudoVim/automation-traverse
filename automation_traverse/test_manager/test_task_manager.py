import asyncio
import unittest
from unittest.mock import MagicMock

from ..emitters.emitter import Emitter
from ..manager import TaskManager, TaskTracker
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
        self.assertEqual({}, manager.trackers)
        self.assertIsNone(manager.root)
        self.assertEqual({}, manager.all_nodes)
        self.assertTrue(manager.queue.empty())


class TestQueueTask(unittest.TestCase):
    def test_creates_tracker_and_enqueues(self) -> None:
        manager = TaskManager()
        task = SimpleTask()
        tracker = manager.queue_task(task)

        self.assertIsInstance(tracker, TaskTracker)
        self.assertIs(task, tracker.task)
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

    def test_raising_callback_marks_the_batch_and_stops(self) -> None:
        notified: list[TaskTracker] = []

        def on_done(tracker: TaskTracker) -> None:
            notified.append(tracker)
            raise RuntimeError("reply failed")

        manager = TaskManager(on_done=on_done)
        first = manager.queue_task(SimpleTask())
        second = manager.queue_task(SimpleTask())
        manager.find_available_tasks()
        self.assertTrue(manager.run())

        with self.assertRaises(RuntimeError) as caught:
            manager.prune_tasks()

        self.assertEqual("reply failed", str(caught.exception))
        self.assertEqual(1, len(notified))
        self.assertIn(notified[0], (first, second))
        self.assertTrue(first.done.is_set())
        self.assertTrue(second.done.is_set())
        self.assertNotIn(first.task_uuid, manager.trackers)
        self.assertNotIn(second.task_uuid, manager.trackers)
        self.assertEqual(RUN_SUCCESS, first.task.status)
        self.assertEqual(RUN_SUCCESS, second.task.status)

        async def join() -> None:
            await asyncio.wait_for(manager.queue.join(), timeout=1)

        asyncio.run(join())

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
            await asyncio.wait_for(manager.queue.join(), timeout=1)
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

        self.assertEqual([True], seen)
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
