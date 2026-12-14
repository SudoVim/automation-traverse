import asyncio
import unittest
from unittest.mock import MagicMock

from ..manager import TaskManager, TaskTracker
from ..runner import RunOptions
from ..task import RUN_SUCCESS, Task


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
        self.assertIs(milk.task.context, browser.opened_on)
        self.assertIs(eggs.task.context, browser.opened_on)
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
        self.assertIs(first.task.context, first.task.browser.opened_on)
        self.assertIs(second.task.context, second.task.browser.opened_on)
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

        first = manager.queue_task(First())
        opts = RunOptions(between_tasks=user_hook, debug=True)

        async def run() -> None:
            await manager.run_until_idle(opts)

        asyncio.run(run())
        self.assertIs(user_hook, opts.between_tasks)
        self.assertTrue(opts.debug)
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

        first = manager.queue_task(First())
        opts = RunOptions(between_tasks=user_hook, debug=True)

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
