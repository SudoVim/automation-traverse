from typing import Any, List, Optional

from ..runner import RunOptions
from ..task import Task


class ParentTask(Task):
    DISCOVER = False
    ARGUMENTS = {"x": 0}
    PRESENTED_ATTRS = ["token"]

    def setup(self) -> None:
        self.token = f"parent-{self.args.get('x', 0)}"

    def run(self) -> None:
        pass


class ChildTask(ParentTask):
    DISCOVER = True
    ARGUMENTS = {"x": 0, "y": 0}
    PRESENTED_ATTRS = ["child_seen"]

    def setup(self) -> None:
        # Parent presented attrs are patched before setup via runner.
        self.child_seen = getattr(self, "token", None)

    def run(self) -> None:
        pass


class LeafTask(Task):
    DISCOVER = True
    order: Optional[List[str]] = None

    def run(self) -> None:
        if self.order is not None:
            self.order.append(str(self))


class FailingTask(Task):
    DISCOVER = True

    def run(self) -> None:
        raise AssertionError("fail")


class SkippingTask(Task):
    DISCOVER = True

    def run(self) -> None:
        from ..task import TaskSkip

        raise TaskSkip("skip")


class ErrorTask(Task):
    DISCOVER = True

    def run(self) -> None:
        raise RuntimeError("err")


class CatastrophicTask(Task):
    DISCOVER = True

    def run(self) -> None:
        self.add_teardown(self._boom)

    def _boom(self) -> None:
        raise RuntimeError("teardown boom")


def make_opts(**overrides: Any) -> RunOptions:
    opts = RunOptions()
    for key, value in overrides.items():
        setattr(opts, key, value)
    return opts
