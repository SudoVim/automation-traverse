import unittest
from typing import List
from unittest.mock import MagicMock, patch

from ..task import (
    RUN_CATASTROPHIC,
    RUN_ERROR,
    RUN_FAIL,
    RUN_SKIP,
    RUN_SUCCESS,
    Task,
    TaskSkip,
    gather_debug,
)


class SuccessTask(Task):
    def setup(self) -> None:
        pass

    def run(self) -> None:
        pass


class SkipInRunTask(Task):
    def run(self) -> None:
        raise TaskSkip("skip me")


class FailInRunTask(Task):
    def run(self) -> None:
        raise AssertionError("failed assert")


class ErrorInRunTask(Task):
    def run(self) -> None:
        raise RuntimeError("boom")


class TeardownFailTask(Task):
    def run(self) -> None:
        self.add_teardown(self._bad_teardown)

    def _bad_teardown(self) -> None:
        raise RuntimeError("teardown boom")


class DebugOnFailTask(Task):
    calls: List[str]

    def __init__(self, args=None) -> None:
        super().__init__(args)
        self.calls = []

    def run(self) -> None:
        raise AssertionError("fail")

    @gather_debug
    def gather(self) -> None:
        self.calls.append("gather")


class TestExecuteRun(unittest.TestCase):
    def test_success_leaves_status_none(self) -> None:
        task = SuccessTask()
        task.execute_run()
        self.assertIsNone(task.status)
        self.assertIsNotNone(task.start_time)
        self.assertGreaterEqual(task.time_taken.total_seconds(), 0)

    def test_skip(self) -> None:
        task = SkipInRunTask()
        task.execute_run()
        self.assertEqual(RUN_SKIP, task.status)
        self.assertIsInstance(task.error, TaskSkip)
        self.assertIsNotNone(task.error_text)

    def test_assertion_error_is_fail(self) -> None:
        task = FailInRunTask()
        task.execute_run()
        self.assertEqual(RUN_FAIL, task.status)
        self.assertIsInstance(task.error, AssertionError)

    def test_other_exception_is_error(self) -> None:
        task = ErrorInRunTask()
        task.execute_run()
        self.assertEqual(RUN_ERROR, task.status)
        self.assertIsInstance(task.error, RuntimeError)

    def test_gather_debug_on_failure(self) -> None:
        task = DebugOnFailTask()
        task.execute_run()
        self.assertEqual(RUN_FAIL, task.status)
        self.assertEqual(["gather"], task.calls)

    def test_setup_not_called_when_undefined(self) -> None:
        task = SkipInRunTask()
        with patch.object(SkipInRunTask, "setup") as mock_setup:
            task.execute_run()
            mock_setup.assert_not_called()

    def test_run_not_called_when_undefined(self) -> None:
        class SetupOnly(Task):
            def setup(self) -> None:
                pass

        task = SetupOnly()
        with patch.object(SetupOnly, "run") as mock_run:
            task.execute_run()
            mock_run.assert_not_called()
            self.assertIsNone(task.status)


class TestExecuteTeardown(unittest.TestCase):
    def test_success_sets_status(self) -> None:
        task = SuccessTask()
        task.execute_run()
        task.execute_teardown()
        self.assertEqual(RUN_SUCCESS, task.status)

    def test_preserves_prior_status(self) -> None:
        task = FailInRunTask()
        task.execute_run()
        task.execute_teardown()
        self.assertEqual(RUN_FAIL, task.status)

    def test_teardown_failure_is_catastrophic(self) -> None:
        task = TeardownFailTask()
        task.execute_run()
        self.assertIsNone(task.status)
        task.execute_teardown()
        self.assertEqual(RUN_CATASTROPHIC, task.status)
        self.assertIsInstance(task.error, RuntimeError)


class TestExecute(unittest.TestCase):
    def test_full_success(self) -> None:
        task = SuccessTask()
        status = task.execute()
        self.assertEqual(RUN_SUCCESS, status)

    def test_full_skip(self) -> None:
        self.assertEqual(RUN_SKIP, SkipInRunTask().execute())

    def test_full_fail(self) -> None:
        self.assertEqual(RUN_FAIL, FailInRunTask().execute())

    def test_full_error(self) -> None:
        self.assertEqual(RUN_ERROR, ErrorInRunTask().execute())

    def test_full_catastrophic(self) -> None:
        self.assertEqual(RUN_CATASTROPHIC, TeardownFailTask().execute())

    @patch("automation_traverse.task.pdb.post_mortem")
    def test_debug_posts_mortem_on_fail(self, mock_pm: MagicMock) -> None:
        FailInRunTask().execute(debug=True)
        mock_pm.assert_called_once()
