import unittest
from typing import List

from ..runner import RunnerGraph, RunOptions
from ..task import RUN_FAIL, RUN_SUCCESS, Task, gather_debug


class TestThroughSetup(unittest.TestCase):
    def test_stops_before_run_and_tears_down_on_close(self) -> None:
        order: List[str] = []

        class Parent(Task):
            DISCOVER = False
            PRESENTED_ATTRS = ["token"]

            def setup(self) -> None:
                order.append("parent-setup")
                self.token = "tok"
                self.add_teardown(lambda: order.append("parent-teardown"))

            def run(self) -> None:
                order.append("parent-run")

        class Child(Parent):
            DISCOVER = True

            def setup(self) -> None:
                order.append(f"child-setup:{self.token}")
                self.add_teardown(lambda: order.append("child-teardown"))

            def run(self) -> None:
                order.append("child-run")

        child = Child()
        graph = RunnerGraph([child])
        with graph.through_setup(child) as live:
            self.assertIs(live, child)
            self.assertEqual("tok", child.token)
            self.assertIsNone(child.status)
            self.assertEqual(
                ["parent-setup", "parent-run", "child-setup:tok"],
                order,
            )

        self.assertEqual(
            [
                "parent-setup",
                "parent-run",
                "child-setup:tok",
                "child-teardown",
                "parent-teardown",
            ],
            order,
        )
        self.assertEqual(RUN_SUCCESS, child.status)

    def test_close_is_idempotent_and_runs_on_an_error(self) -> None:
        order: List[str] = []

        class Parent(Task):
            DISCOVER = False

            def setup(self) -> None:
                self.add_teardown(lambda: order.append("parent-teardown"))

        class Child(Parent):
            DISCOVER = True

            def setup(self) -> None:
                self.add_teardown(lambda: order.append("child-teardown"))

            def run(self) -> None:
                order.append("child-run")

        child = Child()
        graph = RunnerGraph([child])
        live = graph.through_setup(child)
        live.close()
        live.close()
        self.assertEqual(["child-teardown", "parent-teardown"], order)
        self.assertNotIn("child-run", order)

        order.clear()
        other = Child()
        graph = RunnerGraph([other])
        with self.assertRaises(RuntimeError):
            with graph.through_setup(other):
                raise RuntimeError("diag")

        self.assertEqual(["child-teardown", "parent-teardown"], order)
        self.assertNotIn("child-run", order)

    def test_task_missing_from_the_graph(self) -> None:
        class Child(Task):
            DISCOVER = True

        graph = RunnerGraph([Child()])
        with self.assertRaises(ValueError):
            _ = graph.through_setup(Child())

    def test_second_setup_without_reset_is_rejected(self) -> None:
        class Child(Task):
            DISCOVER = True

            def setup(self) -> None:
                pass

        child = Child()
        graph = RunnerGraph([child])
        live = graph.through_setup(child)
        live.close()
        with self.assertRaises(RuntimeError):
            _ = graph.through_setup(child)

    def test_setup_failure_collects_and_still_tears_down(self) -> None:
        order: List[str] = []

        class Parent(Task):
            DISCOVER = False

            def setup(self) -> None:
                self.add_teardown(lambda: order.append("parent-teardown"))

        class Child(Parent):
            DISCOVER = True

            def setup(self) -> None:
                order.append("child-setup")
                self.add_teardown(lambda: order.append("child-teardown"))
                raise AssertionError("nope")

            def run(self) -> None:
                order.append("child-run")

            @gather_debug
            def collect(self) -> None:
                order.append("gather")

        child = Child()
        graph = RunnerGraph([child])
        with graph.through_setup(child) as live:
            self.assertIs(live, child)
            self.assertEqual(RUN_FAIL, child.status)
            self.assertEqual(
                ["child-setup", "gather"],
                [step for step in order if step != "parent-teardown"],
            )
            self.assertNotIn("child-run", order)
            self.assertNotIn("child-teardown", order)

        self.assertIn("child-teardown", order)
        self.assertIn("parent-teardown", order)
        self.assertEqual(RUN_FAIL, child.status)
        self.assertNotIn("child-run", order)

    def test_parent_failure_skips_child_setup(self) -> None:
        order: List[str] = []

        class Parent(Task):
            DISCOVER = False

            def setup(self) -> None:
                self.add_teardown(lambda: order.append("parent-teardown"))

            def run(self) -> None:
                order.append("parent-run")
                raise AssertionError("parent")

        class Child(Parent):
            DISCOVER = True

            def setup(self) -> None:
                order.append("child-setup")

            def run(self) -> None:
                order.append("child-run")

        child = Child()
        graph = RunnerGraph([child])
        with graph.through_setup(child, RunOptions(failfast=True)) as live:
            self.assertEqual(RUN_FAIL, live.status)
            self.assertEqual(["parent-run"], order)

        self.assertIn("parent-teardown", order)
        self.assertNotIn("child-setup", order)
        self.assertNotIn("child-run", order)

    def test_between_tasks_waits_until_close(self) -> None:
        calls: List[str] = []

        class Child(Task):
            DISCOVER = True

            def run(self) -> None:
                calls.append("run")

        child = Child()
        graph = RunnerGraph([child])
        opts = RunOptions(between_tasks=lambda: calls.append("between"))
        with graph.through_setup(child, opts):
            self.assertEqual([], calls)

        self.assertIn("between", calls)
        self.assertNotIn("run", calls)
