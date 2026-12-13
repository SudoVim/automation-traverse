import unittest
from typing import Any, List, Optional

from ..task import Task, gather_debug


class BaseParent(Task):
    DISCOVER = False
    ARGUMENTS = {"shared": 0, "parent_only": ""}
    CONFIG_DEFAULTS = {"parent_key": "parent_val", "overridden": "from_parent"}
    PRESENTED_ATTRS = ["parent_attr"]

    @gather_debug
    def parent_debug(self) -> None:
        pass


class ChildTask(BaseParent):
    DISCOVER = True
    ARGUMENTS = {"shared": 1, "child_only": True}
    CONFIG_DEFAULTS = {"child_key": "child_val", "overridden": "from_child"}
    PRESENTED_ATTRS = ["child_attr"]

    def setup(self) -> None:
        self.parent_attr = "from_setup"
        self.child_attr = 42

    def run(self) -> None:
        pass

    @gather_debug
    def child_debug(self) -> None:
        pass


class SuccessTask(Task):
    DISCOVER = True

    def setup(self) -> None:
        pass

    def run(self) -> None:
        pass


class TaskTestCase(unittest.TestCase):
    def make_task(
        self,
        cls: type = SuccessTask,
        args: Optional[dict] = None,
    ) -> Task:
        return cls(args)
