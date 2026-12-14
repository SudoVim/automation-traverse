import unittest

from ..runner import RunnerGraph, RunnerNode
from ..task import Task
from .common import ChildTask, ParentTask


class TestAddTask(unittest.TestCase):
    def test_adds_parents_and_links_children(self) -> None:
        graph = RunnerGraph([])
        child = ChildTask({"x": 1, "y": 2})
        node = graph.add_task(child)

        # Root becomes the deepest ancestor (base Task) created first.
        self.assertIsNotNone(graph.root)
        assert graph.root is not None
        self.assertIs(Task, graph.root.task.__class__)
        self.assertEqual(child, node.task)
        self.assertEqual(1, len(node.parents))
        parent_node = node.parents[0]
        self.assertIsInstance(parent_node.task, ParentTask)
        self.assertEqual({"x": 1}, parent_node.task.args)
        self.assertIn(node, parent_node.children)
        self.assertEqual(1, len(parent_node.parents))
        self.assertIs(Task, parent_node.parents[0].task.__class__)

    def test_key_ignores_argument_order(self) -> None:
        first = ChildTask({"y": 2, "x": 1})
        second = ChildTask({"x": 1, "y": 2})
        self.assertEqual(
            RunnerNode.generate_key(first),
            RunnerNode.generate_key(second),
        )
        graph = RunnerGraph([])
        self.assertIs(graph.add_task(first), graph.add_task(second))

    def test_duplicate_returns_existing(self) -> None:
        graph = RunnerGraph([])
        task_a = ChildTask({"x": 1, "y": 2})
        task_b = ChildTask({"x": 1, "y": 2})
        node_a = graph.add_task(task_a)
        node_b = graph.add_task(task_b)
        self.assertIs(node_a, node_b)
        key = RunnerNode.generate_key(task_a)
        self.assertEqual(key, RunnerNode.generate_key(task_b))
        self.assertIn(key, graph.all_nodes)

    def test_allow_duplicate_skips_all_nodes_storage(self) -> None:
        graph = RunnerGraph([])
        task = ChildTask({"x": 3, "y": 4})
        node = graph.add_task(task, allow_duplicate=True)
        key = RunnerNode.generate_key(task)
        # Current behavior: node is created/linked but not stored in all_nodes
        # when allow_duplicate=True on first insert.
        self.assertNotIn(key, graph.all_nodes)
        self.assertIs(task, node.task)

    def test_init_with_tasks(self) -> None:
        graph = RunnerGraph([ChildTask({"x": 0, "y": 0})])
        self.assertIsNotNone(graph.root)
        self.assertGreaterEqual(len(graph.all_nodes), 1)
