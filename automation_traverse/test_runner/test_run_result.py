import unittest

from ..manager import TaskManager
from ..runner import RunnerGraph, RunnerNode, RunOptions, RunResult, TaskRun
from ..task import (
    RUN_CATASTROPHIC,
    RUN_ERROR,
    RUN_FAIL,
    RUN_SKIP,
    RUN_SUCCESS,
    Task,
)
from .common import (
    CatastrophicTask,
    ChildTask,
    ErrorTask,
    FailingTask,
    LeafTask,
    ParentTask,
    SkippingTask,
)


class TestRunResultValue(unittest.TestCase):
    def test_empty_graph_is_success(self) -> None:
        result = RunnerGraph([]).run()
        self.assertTrue(result)
        self.assertTrue(result.success)
        self.assertEqual([], result.tasks)

    def test_success_is_truthy_and_omits_the_base_task(self) -> None:
        task = LeafTask()
        result = RunnerGraph([task]).run()
        self.assertTrue(result)
        self.assertTrue(result.success)
        self.assertEqual(1, len(result.tasks))
        self.assertEqual(RUN_SUCCESS, result.tasks[0].status)
        self.assertIsNone(result.tasks[0].error_text)
        self.assertIs(task, result.tasks[0].task)
        self.assertEqual(RunnerNode.generate_key(task), result.tasks[0].key)

    def test_failure_is_falsy_and_keeps_the_traceback(self) -> None:
        result = RunnerGraph([FailingTask()]).run()
        self.assertFalse(result)
        self.assertFalse(result.success)
        self.assertTrue(result.tasks)
        self.assertEqual(RUN_FAIL, result.tasks[0].status)
        self.assertIsNotNone(result.tasks[0].error_text)
        self.assertIn("AssertionError", result.tasks[0].error_text)
        self.assertIn("fail", result.tasks[0].error_text)

    def test_skip_counts_as_success(self) -> None:
        result = RunnerGraph([SkippingTask()]).run()
        self.assertTrue(result)
        self.assertEqual(RUN_SKIP, result.tasks[0].status)
        self.assertIsNotNone(result.tasks[0].error_text)
        self.assertIn("TaskSkip", result.tasks[0].error_text)

    def test_error_status(self) -> None:
        result = RunnerGraph([ErrorTask()]).run()
        self.assertFalse(result)
        self.assertEqual(RUN_ERROR, result.tasks[0].status)
        self.assertIsNotNone(result.tasks[0].error_text)
        self.assertIn("RuntimeError", result.tasks[0].error_text)

    def test_catastrophic_status(self) -> None:
        result = RunnerGraph([CatastrophicTask()]).run()
        self.assertFalse(result)
        self.assertEqual(RUN_CATASTROPHIC, result.tasks[0].status)
        self.assertIsNotNone(result.tasks[0].error_text)
        self.assertIn("teardown boom", result.tasks[0].error_text)

    def test_failfast_reports_the_failing_task(self) -> None:
        result = RunnerGraph([FailingTask()]).run(RunOptions(failfast=True))
        self.assertFalse(result)
        self.assertEqual(RUN_FAIL, result.tasks[0].status)


class TestRunResultTasks(unittest.TestCase):
    def test_parent_is_listed_before_child(self) -> None:
        child = ChildTask({"x": 1, "y": 2})
        result = RunnerGraph([child]).run()
        self.assertEqual(
            [
                RunnerNode.generate_key(ParentTask({"x": 1})),
                RunnerNode.generate_key(child),
            ],
            [item.key for item in result.tasks],
        )
        self.assertEqual(RUN_SUCCESS, result.tasks[0].status)
        self.assertEqual(RUN_SUCCESS, result.tasks[1].status)
        self.assertIsNone(result.tasks[0].error_text)
        self.assertIsNone(result.tasks[1].error_text)

    def test_failed_parent_is_visible_without_the_child_instance(self) -> None:
        class BadParent(Task):
            DISCOVER = False

            def run(self) -> None:
                raise AssertionError("parent fail")

        class Dependent(BadParent):
            DISCOVER = True
            ran = False

            def run(self) -> None:
                type(self).ran = True

        Dependent.ran = False
        result = RunnerGraph([Dependent()]).run()
        self.assertFalse(result)
        self.assertFalse(Dependent.ran)
        self.assertEqual(2, len(result.tasks))
        self.assertEqual(RUN_FAIL, result.tasks[0].status)
        self.assertEqual(RUN_FAIL, result.tasks[1].status)
        self.assertIn("parent fail", result.tasks[0].error_text)
        self.assertIn("parent fail", result.tasks[1].error_text)

    def test_get_finds_a_task_by_key(self) -> None:
        task = LeafTask()
        result = RunnerGraph([task]).run()
        found = result.get(RunnerNode.generate_key(task))
        self.assertIs(result.tasks[0], found)
        with self.assertRaises(KeyError):
            result.get("missing")

    def test_get_index_selects_a_shared_key(self) -> None:
        first = TaskRun("same", RUN_SUCCESS, None, LeafTask())
        second = TaskRun("same", RUN_FAIL, "x", LeafTask())
        result = RunResult([first, second], success=False)
        self.assertIs(first, result.get("same"))
        self.assertIs(second, result.get("same", index=1))
        with self.assertRaises(KeyError):
            result.get("same", index=2)

    def test_later_run_does_not_change_an_earlier_result(self) -> None:
        graph = RunnerGraph([LeafTask()])
        first = graph.run()
        graph.reset()
        second = graph.run()
        self.assertEqual(1, len(first.tasks))
        self.assertEqual(1, len(second.tasks))
        self.assertEqual(RUN_SUCCESS, first.tasks[0].status)
        self.assertIsNot(first.tasks[0].task, second.tasks[0].task)

    def test_recorded_status_stays_after_the_task_changes(self) -> None:
        result = RunnerGraph([LeafTask()]).run()
        result.tasks[0].task.status = RUN_FAIL
        self.assertEqual(RUN_SUCCESS, result.tasks[0].status)

    def test_rerun_reports_the_attempt_that_finished(self) -> None:
        calls = {"n": 0}

        class Flaky(Task):
            DISCOVER = True

            def run(self) -> None:
                calls["n"] += 1
                if calls["n"] == 1:
                    raise AssertionError("first fail")

        result = RunnerGraph([Flaky()]).run(RunOptions(rerun_failures=1))
        self.assertTrue(result)
        self.assertEqual(2, calls["n"])
        self.assertEqual(1, len(result.tasks))
        self.assertEqual(RUN_SUCCESS, result.tasks[0].status)
        self.assertIsNone(result.tasks[0].error_text)

    def test_exhausted_rerun_reports_the_failure(self) -> None:
        result = RunnerGraph([FailingTask()]).run(RunOptions(rerun_failures=1))
        self.assertFalse(result)
        self.assertEqual(1, len(result.tasks))
        self.assertEqual(RUN_FAIL, result.tasks[0].status)


class TestRemovedTasksStayInTheResult(unittest.TestCase):
    def test_pruned_failure_is_still_reported(self) -> None:
        graph = RunnerGraph([FailingTask()])

        def prune() -> None:
            _ = graph.clean_graph()

        result = graph.run(RunOptions(between_tasks=prune))
        self.assertFalse(result)
        self.assertEqual(1, len(result.tasks))
        self.assertEqual(RUN_FAIL, result.tasks[0].status)
        self.assertIn("fail", result.tasks[0].error_text)

    def test_pruned_success_is_still_reported(self) -> None:
        graph = RunnerGraph([LeafTask()])

        def prune() -> None:
            _ = graph.clean_graph()

        result = graph.run(RunOptions(between_tasks=prune))
        self.assertTrue(result)
        self.assertEqual(RUN_SUCCESS, result.tasks[0].status)
        self.assertIsNone(result.tasks[0].error_text)


class TestManagerRunResult(unittest.TestCase):
    def test_manager_run_reports_the_task(self) -> None:
        manager = TaskManager()
        _ = manager.queue.put_nowait(LeafTask())
        manager.find_available_tasks()
        result = manager.run()
        self.assertTrue(result)
        self.assertEqual(1, len(result.tasks))
        self.assertEqual(RUN_SUCCESS, result.tasks[0].status)
        self.assertIsNone(result.tasks[0].error_text)
