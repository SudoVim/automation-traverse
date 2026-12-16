import unittest

from ..runner import RunnerGraph, RunOptions
from ..task import Task
from .emitter import Emitter
from .memory import MemoryEmitter


class TestRetainedBytes(unittest.TestCase):
    def test_text_is_stored_as_utf8(self) -> None:
        emitter: MemoryEmitter[object] = MemoryEmitter()
        handle = emitter.log_file("note", ".txt")
        _ = handle.write("héllo")
        handle.close()

        record = emitter.records[0]
        self.assertEqual("note", record.description)
        self.assertEqual(".txt", record.extension)
        self.assertEqual("w", record.mode)
        self.assertIsNone(record.task)
        self.assertEqual("héllo".encode("utf-8"), record.data)
        self.assertEqual("héllo".encode("utf-8"), emitter.get("note", ".txt"))

    def test_binary_bytes_are_kept(self) -> None:
        emitter: MemoryEmitter[object] = MemoryEmitter()
        handle = emitter.log_file("page", ".png", "wb")
        _ = handle.write(b"\x89PNG\xff")
        handle.close()

        self.assertEqual(b"\x89PNG\xff", emitter.get("page", ".png"))
        self.assertEqual("wb", emitter.records[0].mode)

    def test_bytes_are_visible_before_close(self) -> None:
        emitter: MemoryEmitter[object] = MemoryEmitter()
        handle = emitter.log_file("page", ".png", "wb")
        _ = handle.write(b"ab")
        self.assertEqual(b"ab", emitter.get("page", ".png"))
        _ = handle.write(b"c")
        handle.close()
        self.assertEqual(b"abc", emitter.get("page", ".png"))

        with self.assertRaises(ValueError):
            handle.write(b"d")

        self.assertEqual(b"abc", emitter.get("page", ".png"))

    def test_context_manager_closes(self) -> None:
        emitter: MemoryEmitter[object] = MemoryEmitter()
        with emitter.log_file("note", ".txt") as handle:
            _ = handle.write("z")

        self.assertEqual(b"z", emitter.get("note", ".txt"))

    def test_empty_file(self) -> None:
        emitter: MemoryEmitter[object] = MemoryEmitter()
        handle = emitter.log_file("empty", ".bin", "wb")
        handle.close()
        self.assertEqual(b"", emitter.get("empty", ".bin"))


class TestFileKey(unittest.TestCase):
    def test_repeated_description_is_indexed_in_order(self) -> None:
        emitter: MemoryEmitter[object] = MemoryEmitter()
        first = emitter.log_file("shot", ".png", "wb")
        _ = first.write(b"one")
        first.close()
        second = emitter.log_file("shot", ".png", "wb")
        _ = second.write(b"two")
        second.close()
        other = emitter.log_file("shot", ".txt")
        _ = other.write("three")
        other.close()

        self.assertEqual(b"one", emitter.get("shot", ".png"))
        self.assertEqual(b"two", emitter.get("shot", ".png", index=1))
        self.assertEqual(b"three", emitter.get("shot", ".txt"))

    def test_missing_key_raises(self) -> None:
        emitter: MemoryEmitter[object] = MemoryEmitter()
        with self.assertRaises(KeyError):
            emitter.get("missing", ".png")

        handle = emitter.log_file("shot", ".png", "wb")
        _ = handle.write(b"x")
        handle.close()
        with self.assertRaises(KeyError):
            emitter.get("shot", ".png", index=1)

    def test_active_task_is_part_of_the_key(self) -> None:
        emitter: MemoryEmitter[object] = MemoryEmitter()
        parent = object()
        child = object()
        emitter.start_task(parent)
        parent_file = emitter.log_file("shot", ".png", "wb")
        _ = parent_file.write(b"parent")
        parent_file.close()

        emitter.start_task(child)
        child_file = emitter.log_file("shot", ".png", "wb")
        _ = child_file.write(b"child")
        child_file.close()
        emitter.end_task(child)

        after = emitter.log_file("shot", ".png", "wb")
        _ = after.write(b"parent-again")
        after.close()
        emitter.end_task(parent)

        self.assertIs(parent, emitter.records[0].task)
        self.assertIs(child, emitter.records[1].task)
        self.assertIs(parent, emitter.records[2].task)
        self.assertEqual(b"parent", emitter.get("shot", ".png", task=parent))
        self.assertEqual(
            b"parent-again", emitter.get("shot", ".png", task=parent, index=1)
        )
        self.assertEqual(b"child", emitter.get("shot", ".png", task=child))

    def test_teardown_start_does_not_push_the_task_twice(self) -> None:
        emitter: MemoryEmitter[object] = MemoryEmitter()
        task = object()
        emitter.start_task(task)
        emitter.start_task(task)
        handle = emitter.log_file("n", ".bin", "wb")
        _ = handle.write(b"x")
        handle.close()
        emitter.end_task(task)

        follow = emitter.log_file("m", ".bin", "wb")
        _ = follow.write(b"y")
        follow.close()

        self.assertIs(task, emitter.records[0].task)
        self.assertIsNone(emitter.records[1].task)

    def test_records_survive_finalize_and_drop_task(self) -> None:
        emitter: MemoryEmitter[object] = MemoryEmitter()
        task = object()
        emitter.start_task(task)
        handle = emitter.log_file("n", ".txt")
        _ = handle.write("kept")
        handle.close()
        emitter.end_task(task)
        emitter.drop_task(task)
        emitter.finalize()

        self.assertEqual(b"kept", emitter.get("n", ".txt", task=task))
        self.assertNotIn(task, emitter.tasks)


class Shot(Task):
    DISCOVER = True

    def run(self) -> None:
        with self.context.log_file("page", ".png", "wb") as handle:
            _ = handle.write(b"\x89PNG-data")

        with self.context.log_file("note", ".txt") as handle:
            _ = handle.write("hello")


class LoggingParent(Task):
    DISCOVER = False

    def run(self) -> None:
        handle = self.context.log_file("shot", ".png", "wb")
        _ = handle.write(b"parent")
        handle.close()


class LoggingChild(LoggingParent):
    DISCOVER = True

    def run(self) -> None:
        handle = self.context.log_file("shot", ".png", "wb")
        _ = handle.write(b"child")
        handle.close()


class TestFilesAfterRun(unittest.TestCase):
    def test_context_log_file_is_readable_after_run(self) -> None:
        memory: MemoryEmitter[Task] = MemoryEmitter()
        result = RunnerGraph([Shot()]).run(RunOptions(emitters=[Emitter(), memory]))
        self.assertTrue(result)
        self.assertEqual(b"\x89PNG-data", memory.get("page", ".png"))
        self.assertEqual(b"hello", memory.get("note", ".txt"))
        self.assertEqual(1, len(result.tasks))
        self.assertIs(result.tasks[0].task, memory.records[0].task)
        self.assertIs(result.tasks[0].task, memory.records[1].task)

    def test_file_is_keyed_by_the_task_that_opened_it(self) -> None:
        memory: MemoryEmitter[Task] = MemoryEmitter()
        result = RunnerGraph([LoggingChild()]).run(RunOptions(emitters=[memory]))
        self.assertTrue(result)
        parent = next(
            item for item in result.tasks if item.task.__class__ is LoggingParent
        )
        child = next(
            item for item in result.tasks if item.task.__class__ is LoggingChild
        )
        self.assertEqual(b"parent", memory.get("shot", ".png", task=parent.task))
        self.assertEqual(b"child", memory.get("shot", ".png", task=child.task))
        self.assertEqual(b"parent", memory.get("shot", ".png"))
        self.assertEqual(b"child", memory.get("shot", ".png", index=1))
