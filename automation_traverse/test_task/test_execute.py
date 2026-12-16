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


class ErrorGatherTask(DebugOnFailTask):
    def run(self) -> None:
        raise RuntimeError("boom")


class SkipGatherTask(DebugOnFailTask):
    def run(self) -> None:
        raise TaskSkip("skip")


class SetupFailGatherTask(DebugOnFailTask):
    def setup(self) -> None:
        raise AssertionError("setup fail")

    def run(self) -> None:
        pass


class SuccessGatherTask(DebugOnFailTask):
    def run(self) -> None:
        pass


class TeardownGatherTask(DebugOnFailTask):
    def run(self) -> None:
        self.add_teardown(self._bad_teardown)

    def _bad_teardown(self) -> None:
        raise RuntimeError("teardown boom")


class GatherRaisesTask(Task):
    calls: List[str]

    def __init__(self, args=None) -> None:
        super().__init__(args)
        self.calls = []

    def run(self) -> None:
        raise AssertionError("fail")

    @gather_debug
    def gather(self) -> None:
        self.calls.append("gather")
        raise RuntimeError("gather boom")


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

    def test_gather_debug_disabled_skips_collection(self) -> None:
        task = DebugOnFailTask()
        task.execute_run(gather_debug=False)
        self.assertEqual(RUN_FAIL, task.status)
        self.assertEqual([], task.calls)

    def test_success_does_not_gather(self) -> None:
        task = SuccessGatherTask()
        task.execute_run(gather_debug=True)
        self.assertIsNone(task.status)
        self.assertEqual([], task.calls)

    def test_gather_debug_on_setup_failure(self) -> None:
        task = SetupFailGatherTask()
        task.execute_run(gather_debug=True)
        self.assertEqual(RUN_FAIL, task.status)
        self.assertEqual(["gather"], task.calls)

    @patch("automation_traverse.task.pdb.post_mortem")
    def test_gather_debug_does_not_enter_pdb(self, mock_pm: MagicMock) -> None:
        task = DebugOnFailTask()
        task.execute_run(debug=False, gather_debug=True)
        self.assertEqual(["gather"], task.calls)
        mock_pm.assert_not_called()

    @patch("automation_traverse.task.pdb.post_mortem")
    def test_debug_alone_does_not_gather(self, mock_pm: MagicMock) -> None:
        task = DebugOnFailTask()
        task.execute_run(debug=True, gather_debug=False)
        self.assertEqual([], task.calls)
        mock_pm.assert_called_once_with()

    @patch("automation_traverse.task.pdb.post_mortem")
    def test_gather_runs_before_post_mortem(self, mock_pm: MagicMock) -> None:
        task = DebugOnFailTask()

        def record_pdb(*_args: object, **_kwargs: object) -> None:
            task.calls.append("pdb")

        mock_pm.side_effect = record_pdb
        task.execute_run(debug=True, gather_debug=True)
        self.assertEqual(["gather", "pdb"], task.calls)

    @patch("automation_traverse.task.pdb.post_mortem")
    def test_error_gathers_before_post_mortem(self, mock_pm: MagicMock) -> None:
        task = ErrorGatherTask()

        def record_pdb(*_args: object, **_kwargs: object) -> None:
            task.calls.append("pdb")

        mock_pm.side_effect = record_pdb
        task.execute_run(debug=True, gather_debug=True)
        self.assertEqual(RUN_ERROR, task.status)
        self.assertEqual(["gather", "pdb"], task.calls)

    @patch("automation_traverse.task.pdb.post_mortem")
    def test_skip_gathers_without_post_mortem(self, mock_pm: MagicMock) -> None:
        task = SkipGatherTask()
        task.execute_run(debug=True, gather_debug=True)
        self.assertEqual(RUN_SKIP, task.status)
        self.assertEqual(["gather"], task.calls)
        mock_pm.assert_not_called()

    def test_gather_failure_keeps_run_status(self) -> None:
        task = GatherRaisesTask()
        with patch.object(task.context, "log_error") as log_error:
            task.execute_run(gather_debug=True)

        self.assertEqual(RUN_FAIL, task.status)
        self.assertIsInstance(task.error, AssertionError)
        self.assertEqual(["gather"], task.calls)
        log_error.assert_called_once()

    @patch("automation_traverse.task.pdb.post_mortem")
    def test_gather_failure_then_original_post_mortem(self, mock_pm: MagicMock) -> None:
        task = GatherRaisesTask()

        def record_pdb(*_args: object, **_kwargs: object) -> None:
            task.calls.append("pdb")

        mock_pm.side_effect = record_pdb
        task.execute_run(debug=True, gather_debug=True)
        self.assertEqual(RUN_FAIL, task.status)
        self.assertEqual(["gather", "pdb", "pdb"], task.calls)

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

    def test_execute_can_skip_gather(self) -> None:
        task = DebugOnFailTask()
        status = task.execute(gather_debug=False)
        self.assertEqual(RUN_FAIL, status)
        self.assertEqual([], task.calls)

    @patch("automation_traverse.task.pdb.post_mortem")
    def test_execute_gathers_before_post_mortem(self, mock_pm: MagicMock) -> None:
        task = DebugOnFailTask()

        def record_pdb(*_args: object, **_kwargs: object) -> None:
            task.calls.append("pdb")

        mock_pm.side_effect = record_pdb
        status = task.execute(debug=True, gather_debug=True)
        self.assertEqual(RUN_FAIL, status)
        self.assertEqual(["gather", "pdb"], task.calls)

    @patch("automation_traverse.task.pdb.post_mortem")
    def test_teardown_failure_does_not_gather(self, mock_pm: MagicMock) -> None:
        task = TeardownGatherTask()
        status = task.execute(debug=True, gather_debug=True)
        self.assertEqual(RUN_CATASTROPHIC, status)
        self.assertEqual([], task.calls)
        mock_pm.assert_called_once_with()
