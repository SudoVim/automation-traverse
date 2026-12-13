import asyncio
import unittest
from unittest.mock import patch

from ..manager import TaskManager, TaskTracker
from ..task import Task


class SimpleTask(Task):
    DISCOVER = True

    def run(self) -> None:
        pass


class TestTaskManagerInit(unittest.TestCase):
    def test_starts_empty(self) -> None:
        manager = TaskManager()
        self.assertEqual({}, manager.trackers)
        self.assertIsNone(manager.root)
        self.assertEqual({}, manager.all_nodes)


class TestQueueTask(unittest.TestCase):
    def test_creates_tracker_without_enqueueing(self) -> None:
        """Document current WIP behavior: queue_task does not put on the queue."""
        manager = TaskManager()
        task = SimpleTask()
        tracker = manager.queue_task(task)

        self.assertIsInstance(tracker, TaskTracker)
        self.assertIs(task, tracker.task)
        self.assertIn(tracker.task_uuid, manager.trackers)
        self.assertIs(tracker, manager.trackers[tracker.task_uuid])
        self.assertTrue(manager.queue.empty())


class TestFindAvailableTasks(unittest.TestCase):
    def test_drains_queue_into_graph(self) -> None:
        manager = TaskManager()
        task = SimpleTask()
        manager.queue.put_nowait(task)
        manager.find_available_tasks()
        self.assertTrue(manager.queue.empty())
        self.assertIsNotNone(manager.root)
        found = [
            n for n in manager.all_nodes.values() if isinstance(n.task, SimpleTask)
        ]
        self.assertEqual(1, len(found))
        self.assertIs(task, found[0].task)


class TestBetweenTasks(unittest.TestCase):
    def test_prunes_and_finds(self) -> None:
        manager = TaskManager()
        with patch.object(manager, "prune_tasks") as mock_prune:
            with patch.object(manager, "find_available_tasks") as mock_find:
                manager.between_tasks()
                mock_prune.assert_called_once_with()
                mock_find.assert_called_once_with()


class TestPruneTasks(unittest.TestCase):
    def test_marks_queue_task_done(self) -> None:
        manager = TaskManager()
        manager.queue.put_nowait(SimpleTask())
        _ = manager.queue.get_nowait()
        manager.prune_tasks()
        # After task_done matching the get, join would not block; unverified
        # unfinished tasks would raise ValueError on task_done.
        with self.assertRaises(ValueError):
            manager.prune_tasks()


class TestFindTask(unittest.TestCase):
    def test_prune_before_get_raises_without_pending_work(self) -> None:
        """Document WIP: find_task calls prune_tasks/task_done before any get."""
        manager = TaskManager()

        async def run() -> None:
            with self.assertRaises(ValueError):
                await manager.find_task()

        asyncio.run(run())

    def test_awaits_queue_and_adds_when_prune_noop(self) -> None:
        manager = TaskManager()
        task = SimpleTask()

        async def run() -> None:
            manager.queue.put_nowait(task)
            with patch.object(manager, "prune_tasks"):
                await manager.find_task()

        asyncio.run(run())
        self.assertIsNotNone(manager.root)
        found = [
            n for n in manager.all_nodes.values() if isinstance(n.task, SimpleTask)
        ]
        self.assertEqual(1, len(found))
        self.assertIs(task, found[0].task)
