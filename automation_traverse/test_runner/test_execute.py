import unittest
from typing import List
from unittest.mock import MagicMock

from ..emitters.emitter import Emitter
from ..runner import FinishRun, RunnerGraph, RunnerNode, RunOptions, StopRun
from ..task import RUN_CATASTROPHIC, RUN_FAIL, RUN_SKIP, Task, gather_debug
from .common import (
    CatastrophicTask,
    ChildTask,
    FailingTask,
    LeafTask,
    SkippingTask,
    make_opts,
)


class TestRunOptions(unittest.TestCase):
    def test_accepts_keywords(self) -> None:
        emitter = MagicMock()
        opts = RunOptions(emitters=[emitter], failfast=True)
        self.assertEqual([emitter], opts.emitters)
        self.assertTrue(opts.failfast)
        self.assertFalse(opts.debug)
        self.assertTrue(opts.gather_debug)
        self.assertFalse(RunOptions(gather_debug=False).gather_debug)
        self.assertIsNone(opts.config_filepath)


class TestSeparateParentContexts(unittest.TestCase):
    def test_child_keeps_its_context_when_parents_differ(self) -> None:
        class Held:
            def __init__(self, context: object) -> None:
                self.context = context
                self.opened_on = context

        class Left(Task):
            DISCOVER = False
            PRESENTED_ATTRS = ["left_obj"]

            def setup(self) -> None:
                self.left_obj = Held(self.context)

        class Right(Task):
            DISCOVER = False
            PRESENTED_ATTRS = ["right_obj"]

            def setup(self) -> None:
                self.right_obj = Held(self.context)

        class Both(Left, Right):
            DISCOVER = True

            def run(self) -> None:
                self.during = self.context

        task = Both()
        graph = RunnerGraph([task])
        self.assertTrue(graph.run())
        self.assertIs(task.during, task.context)
        self.assertIsNot(task.context, task.left_obj.opened_on)
        self.assertIsNot(task.context, task.right_obj.opened_on)
        self.assertIs(task.left_obj.context, task.left_obj.opened_on)
        self.assertIs(task.right_obj.context, task.right_obj.opened_on)
        self.assertIsNot(task.left_obj.opened_on, task.right_obj.opened_on)


class TestForkedParentsShareALogTarget(unittest.TestCase):
    def test_child_logs_on_the_common_target(self) -> None:
        class Root(Task):
            DISCOVER = False
            ARGUMENTS = {"group": ""}

            def setup(self) -> None:
                self.root_context = self.context

        class Left(Root):
            DISCOVER = False
            ARGUMENTS = {"group": "", "side": ""}
            CONFIG_DEFAULTS = {"side": "left"}

            def setup(self) -> None:
                self.left_context = self.context

        class Right(Root):
            DISCOVER = False
            ARGUMENTS = {"group": "", "side": ""}
            CONFIG_DEFAULTS = {"side": "right"}

            def setup(self) -> None:
                self.right_context = self.context

        class Child(Left, Right):
            DISCOVER = True
            ARGUMENTS = {"group": "", "side": "", "name": ""}

            def run(self) -> None:
                self.seen_target = self.context.log_target
                self.seen_side = self.context.config.get("side")

        child = Child({"group": "g", "side": "child", "name": "c"})
        graph = RunnerGraph([child])
        self.assertTrue(graph.run())

        root = graph.all_nodes[RunnerNode.generate_key(Root({"group": "g"}))].task
        left = graph.all_nodes[
            RunnerNode.generate_key(Left({"group": "g", "side": "child"}))
        ].task
        right = graph.all_nodes[
            RunnerNode.generate_key(Right({"group": "g", "side": "child"}))
        ].task

        self.assertIs(child.seen_target, root.root_context)
        self.assertIs(left.left_context.log_target, root.root_context)
        self.assertIs(right.right_context.log_target, root.root_context)
        self.assertIsNot(left.left_context, right.right_context)
        self.assertEqual("left", child.seen_side)


class TestExecuteOrdering(unittest.TestCase):
    def test_parent_runs_before_child(self) -> None:
        order: List[str] = []

        class OrderedParent(Task):
            DISCOVER = False
            ARGUMENTS = {"n": 0}
            PRESENTED_ATTRS = ["token"]

            def setup(self) -> None:
                order.append("parent-setup")
                self.token = "tok"

            def run(self) -> None:
                order.append("parent-run")

        class OrderedChild(OrderedParent):
            DISCOVER = True
            ARGUMENTS = {"n": 0}

            def setup(self) -> None:
                order.append(f"child-setup:{self.token}")

            def run(self) -> None:
                order.append("child-run")

        graph = RunnerGraph([OrderedChild({"n": 1})])
        self.assertTrue(graph.run())
        self.assertEqual(
            ["parent-setup", "parent-run", "child-setup:tok", "child-run"],
            order,
        )

    def test_presented_attrs_via_run_attrs(self) -> None:
        graph = RunnerGraph([ChildTask({"x": 7, "y": 1})])
        self.assertTrue(graph.run())
        # Child setup should have seen parent's presented token.
        child_nodes = [
            n for n in graph.all_nodes.values() if isinstance(n.task, ChildTask)
        ]
        self.assertEqual(1, len(child_nodes))
        # After run, task is still the executed instance until reset.
        self.assertEqual("parent-7", child_nodes[0].task.child_seen)


class TestSkipChildrenOnFailure(unittest.TestCase):
    def test_failed_parent_marks_children_complete(self) -> None:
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
        graph = RunnerGraph([Dependent()])
        self.assertFalse(graph.run())
        self.assertFalse(Dependent.ran)
        dep = next(n for n in graph.all_nodes.values() if isinstance(n.task, Dependent))
        self.assertTrue(dep.complete)
        self.assertEqual(RUN_FAIL, dep.task.status)


class TestGatherDebugOption(unittest.TestCase):
    class Gathering(Task):
        DISCOVER = True
        calls: List[str]

        def __init__(self, args=None) -> None:
            super().__init__(args)
            self.calls = []

        def run(self) -> None:
            raise AssertionError("fail")

        @gather_debug
        def gather(self) -> None:
            self.calls.append("gather")

    def test_graph_gathers_by_default(self) -> None:
        task = self.Gathering()
        graph = RunnerGraph([task])
        self.assertFalse(graph.run())
        node = next(
            n for n in graph.all_nodes.values() if isinstance(n.task, self.Gathering)
        )
        self.assertIs(node.task, task)
        self.assertEqual(["gather"], task.calls)

    def test_graph_skips_gather_when_disabled(self) -> None:
        task = self.Gathering()
        graph = RunnerGraph([task])
        self.assertFalse(graph.run(RunOptions(gather_debug=False)))
        node = next(
            n for n in graph.all_nodes.values() if isinstance(n.task, self.Gathering)
        )
        self.assertIs(node.task, task)
        self.assertEqual([], task.calls)


class TestFailfast(unittest.TestCase):
    def test_failfast_raises_finish_run(self) -> None:
        graph = RunnerGraph([FailingTask()])
        opts = make_opts(failfast=True)
        with self.assertRaises(FinishRun):
            assert graph.root is not None
            graph.root.execute(opts=opts)


class TestCatastrophic(unittest.TestCase):
    def test_catastrophic_teardown_raises_stop_run(self) -> None:
        graph = RunnerGraph([CatastrophicTask()])
        opts = make_opts()
        with self.assertRaises(StopRun):
            assert graph.root is not None
            graph.root.execute(opts=opts)

        node = next(
            n for n in graph.all_nodes.values() if isinstance(n.task, CatastrophicTask)
        )
        self.assertEqual(RUN_CATASTROPHIC, node.task.status)


class TestEmitterHooks(unittest.TestCase):
    def test_start_end_finalize(self) -> None:
        emitter = MagicMock()
        graph = RunnerGraph([LeafTask()])
        opts = make_opts(emitters=[emitter])
        self.assertTrue(graph.run(opts))

        # Base Task ancestors are skipped; LeafTask should get start/end.
        start_tasks = [c.args[0] for c in emitter.start_task.call_args_list]
        end_tasks = [c.args[0] for c in emitter.end_task.call_args_list]
        self.assertTrue(any(isinstance(t, LeafTask) for t in start_tasks))
        self.assertTrue(any(isinstance(t, LeafTask) for t in end_tasks))
        emitter.finalize.assert_called_once_with()

    def test_end_task_leaves_tasks_recorded(self) -> None:
        emitter = Emitter()
        graph = RunnerGraph([LeafTask()])
        self.assertTrue(graph.run(make_opts(emitters=[emitter])))
        self.assertTrue(any(isinstance(task, LeafTask) for task in emitter.tasks))


class TestCleanResetRerun(unittest.TestCase):
    def test_reset_and_rerun(self) -> None:
        order: List[str] = []
        LeafTask.order = order
        graph = RunnerGraph([LeafTask()])
        self.assertTrue(graph.run())
        self.assertEqual(1, len(order))
        graph.reset()
        self.assertTrue(graph.run())
        self.assertEqual(2, len(order))
        LeafTask.order = None

    def test_clean_graph_removes_completed(self) -> None:
        graph = RunnerGraph([LeafTask()])
        self.assertTrue(graph.run())
        assert graph.root is not None
        # Mark complete nodes and clean
        for node in list(graph.root):
            node.complete = True
            node.run_complete = False
        removed = graph.clean_graph()
        self.assertGreaterEqual(len(removed), 1)
        self.assertIsNone(graph.root)

    def test_rerun_failures(self) -> None:
        calls = {"n": 0}

        class Flaky(Task):
            DISCOVER = True

            def run(self) -> None:
                calls["n"] += 1
                if calls["n"] == 1:
                    raise AssertionError("first fail")

        graph = RunnerGraph([Flaky()])
        opts = make_opts(rerun_failures=1)
        self.assertTrue(graph.run(opts))
        self.assertEqual(2, calls["n"])

    def test_between_tasks_called(self) -> None:
        between = MagicMock()
        graph = RunnerGraph([LeafTask()])
        opts = make_opts(between_tasks=between)
        self.assertTrue(graph.run(opts))
        self.assertTrue(between.called)

    def test_skip_is_success_for_run_result(self) -> None:
        graph = RunnerGraph([SkippingTask()])
        self.assertTrue(graph.run())
        node = next(
            n for n in graph.all_nodes.values() if isinstance(n.task, SkippingTask)
        )
        self.assertEqual(RUN_SKIP, node.task.status)

    def test_failure_makes_run_false(self) -> None:
        graph = RunnerGraph([FailingTask()])
        self.assertFalse(graph.run())


class TestTeardownOutstanding(unittest.TestCase):
    def test_teardown_outstanding_tears_unrelated_branch(self) -> None:
        # Build a diamond-ish graph manually:
        #   base -> branch_a
        #        -> branch_b
        # Run branch_a so it's outstanding, then tear down wrt branch_b.
        class BranchA(Task):
            DISCOVER = True

            def run(self) -> None:
                pass

        class BranchB(Task):
            DISCOVER = True

            def run(self) -> None:
                pass

        graph = RunnerGraph([])
        node_a = graph.add_task(BranchA())
        node_b = graph.add_task(BranchB())

        # Both share base Task parent nodes created separately; force a shared
        # parent by linking manually for this unit test.
        shared = node_a.parents[0]
        node_b.parents = [shared]
        shared.children.append(node_b)

        opts = make_opts()
        _ = node_a.execute_run(opts=opts)
        self.assertTrue(node_a.run_complete)

        outstanding = {node_a}
        remaining = node_b.teardown_outstanding(outstanding, node_b, opts=opts)
        self.assertFalse(node_a.run_complete)
        self.assertEqual(set(), remaining)
