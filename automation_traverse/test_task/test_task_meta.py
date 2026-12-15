import unittest

from ..task import Task, gather_debug
from .common import BaseParent, ChildTask


class TestTaskMetaInheritance(unittest.TestCase):
    def test_arguments_merged_and_overridden(self) -> None:
        self.assertEqual(
            {"shared": 1, "parent_only": "", "child_only": True},
            ChildTask.ARGUMENTS,
        )
        self.assertEqual({"shared": 0, "parent_only": ""}, BaseParent.ARGUMENTS)

    def test_config_defaults_merged_and_overridden(self) -> None:
        self.assertEqual(
            {
                "parent_key": "parent_val",
                "overridden": "from_child",
                "child_key": "child_val",
            },
            ChildTask.CONFIG_DEFAULTS,
        )

    def test_presented_attrs_union_sorted(self) -> None:
        self.assertEqual(["child_attr", "parent_attr"], ChildTask.PRESENTED_ATTRS)

    def test_parents_lists_bases(self) -> None:
        self.assertEqual([BaseParent], ChildTask.PARENTS)
        self.assertEqual([Task], BaseParent.PARENTS)
        self.assertEqual([], Task.PARENTS)

    def test_debug_fcns_inherited(self) -> None:
        self.assertEqual(1, len(BaseParent.DEBUG_FCNS))
        self.assertEqual(2, len(ChildTask.DEBUG_FCNS))
        for fcn in ChildTask.DEBUG_FCNS:
            self.assertIsInstance(fcn, gather_debug)

    def test_setup_and_run_defined(self) -> None:
        # Base Task defines empty setup/run methods, so its own flags are True.
        self.assertTrue(Task.SETUP_DEFINED)
        self.assertTrue(Task.RUN_DEFINED)
        # Subclasses only get True when they define the method in their body.
        self.assertFalse(BaseParent.SETUP_DEFINED)
        self.assertFalse(BaseParent.RUN_DEFINED)
        self.assertTrue(ChildTask.SETUP_DEFINED)
        self.assertTrue(ChildTask.RUN_DEFINED)

    def test_presented_attrs_initialized_to_none(self) -> None:
        task = ChildTask()
        self.assertIsNone(task.parent_attr)
        self.assertIsNone(task.child_attr)

    def test_base_task_discover_false(self) -> None:
        self.assertFalse(Task.DISCOVER)
        self.assertFalse(Task.ON_DEMAND)
        self.assertTrue(ChildTask.DISCOVER)
        self.assertFalse(ChildTask.ON_DEMAND)
