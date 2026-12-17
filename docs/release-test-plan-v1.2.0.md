# Release test plan for 1.2.0

Run this from a checkout of `master` after pull requests 59, 60, 61, 62, 63, 64, 65, and 66 are merged. The last published release is `v1.1.0` (tag, GitHub Release, and `pyproject.toml`). Those pulls change behavior, and behavior changes ship as a minor bump, so the next release is `1.2.0`.

`pyproject.toml` and `.bumpversion.cfg` still say `1.1.0`. The Release to PyPI workflow (`publish.yml`, input `minor`) is what bumps them, tags `v1.2.0`, and creates the GitHub Release. This plan does not do that.

## Setup

```bash
git checkout master
git pull
uv sync --locked
```

## Test suite

CI's Python workflow runs format, typing, the suite, and docs on Python 3.10 through 3.14. Locally:

```bash
make test
```

`make check` is the same set of steps CI runs on one interpreter: `make format-check`, `make pyright`, `make test`, and `make docs`.

## Version stays at the last release

The package version in the tree stays at `1.1.0` until the release workflow runs. The dependency floor is automation-entities 1.3.0.

```python
from pathlib import Path

project = Path("pyproject.toml").read_text().splitlines()
print(next(line for line in project if line.startswith("version = ")))
print(any("automation-entities>=1.3.0" in line for line in project))
bump = Path(".bumpversion.cfg").read_text().splitlines()
print(next(line for line in bump if line.startswith("current_version")))
```

Expected:

```text
version = "1.1.0"
True
current_version = 1.1.0
```

## ON_DEMAND (#56 / #59)

A default `walk_tasks` yields `DISCOVER` classes and leaves `ON_DEMAND` out. `include_on_demand=True` adds those classes and still hides a base with both flags false. `discover_all=True` also yields the hidden base and the imported `Task` name.

```python
import os
import tempfile
import textwrap

from automation_traverse.discover import walk_tasks

with tempfile.TemporaryDirectory() as root:
    pkg = os.path.join(root, "taskpkg")
    os.makedirs(pkg)
    open(os.path.join(pkg, "__init__.py"), "w").close()
    with open(os.path.join(pkg, "tasks.py"), "w", encoding="utf-8") as handle:
        handle.write(textwrap.dedent("""\
            from automation_traverse.task import Task

            class Hidden(Task):
                DISCOVER = False

            class Visible(Task):
                DISCOVER = True

            class OnDemand(Task):
                ON_DEMAND = True
            """))

    def names(**kwargs):
        return sorted(name for _, name, _ in walk_tasks(pkg, **kwargs))

    print("default", names())
    print("on demand", names(include_on_demand=True))
    print("all", names(discover_all=True))
```

Expected:

```text
default ['Visible']
on demand ['OnDemand', 'Visible']
all ['Hidden', 'OnDemand', 'Task', 'Visible']
```

## Tracker meta and responses (#60)

`queue_task(task, meta)` keeps `meta` on the tracker. `log_response` appends to the task, and `tracker.response` is that same list. After the idle run the tracker is done, successful, and gone from `trackers`.

```python
import asyncio

from automation_traverse.manager import TaskManager
from automation_traverse.task import RUN_SUCCESS, Task


class Work(Task):
    DISCOVER = True

    def run(self) -> None:
        self.log_response({"ok": True})
        self.log_response({"n": 2})


manager = TaskManager()
tracker = manager.queue_task(Work(), {"req": 7})
asyncio.run(manager.run_until_idle())
print(tracker.meta)
print(tracker.response)
print(tracker.response is tracker.task.responses)
print(tracker.done.is_set(), tracker.task.status == RUN_SUCCESS)
print(tracker.task_uuid in manager.trackers)
```

Expected:

```text
{'req': 7}
[{'ok': True}, {'n': 2}]
True
True True
False
```

## Task source (#60)

`between_tasks` pulls ready pairs from `source` before it admits the queue. The pair's meta is on the tracker, and the run succeeds.

```python
from automation_traverse.manager import TaskManager
from automation_traverse.task import RUN_SUCCESS, Task


class Sourced(Task):
    DISCOVER = True

    def run(self) -> None:
        pass


pending = [(Sourced(), {"ready": True})]


def source():
    batch = list(pending)
    pending.clear()
    return batch


manager = TaskManager(source=source)
manager.between_tasks()
print("queued", manager.queue.empty(), len(manager.trackers))
print("ran", bool(manager.run()))
sourced = next(iter(manager.trackers.values()))
print(sourced.meta, sourced.task.status == RUN_SUCCESS)
```

Expected:

```text
queued True 1
ran True
{'ready': True} True
```

`bool(manager.run())` is the run's success. The return value is a `RunResult`.

## gather_debug without pdb (#57 / #62)

A failed run calls `@gather_debug` methods when `gather_debug` is left at its default. `debug` stays false, so pdb is not entered.

```python
from unittest.mock import patch

from automation_traverse.task import RUN_FAIL, Task, gather_debug

calls = []


class Failing(Task):
    @gather_debug
    def collect(self) -> None:
        calls.append("collect")

    def run(self) -> None:
        raise AssertionError("nope")


task = Failing()
with patch("automation_traverse.task.pdb.post_mortem") as post_mortem:
    task.execute_run()
print(calls, task.status == RUN_FAIL, post_mortem.call_count)
```

Expected:

```text
['collect'] True 0
```

## Run result and retained files (#58 / #63)

`RunnerGraph.run` returns a `RunResult`. It is true when the run succeeded, and the task's status is on it. Bytes written with `log_file` in mode `wb` are still on `MemoryEmitter` after the call returns. A text emitter on the same run is not given that file.

```python
from automation_traverse.emitters import Emitter
from automation_traverse.emitters.memory import MemoryEmitter
from automation_traverse.runner import RunnerGraph, RunOptions
from automation_traverse.task import RUN_SUCCESS, Task


class Shot(Task):
    DISCOVER = True

    def run(self) -> None:
        with self.context.log_file("page", ".png", "wb") as handle:
            _ = handle.write(b"\x89PNG-data")


memory = MemoryEmitter()
shot = Shot()
result = RunnerGraph([shot]).run(RunOptions(emitters=[Emitter(), memory]))
print(bool(result), result.success)
print(
    len(result.tasks),
    result.tasks[0].status == RUN_SUCCESS,
    result.tasks[0].error_text is None,
)
print(memory.get("page", ".png"))
print(result.tasks[0].task is memory.records[0].task)
```

Expected:

```text
True True
1 True True
b'\x89PNG-data'
True
```

## Child fork and presented entity (#64)

Each child keeps its own config. A sibling's defaults do not show up on the other child or on the parent after teardown. A key the parent already set stays the parent's value. The presented entity is the parent's context, which is the child's log target, and the child's config object is a different one.

```python
from automation_traverse.runner import RunnerGraph, RunOptions
from automation_traverse.task import Task

parent_seen = {}


class Parent(Task):
    DISCOVER = False
    ARGUMENTS = {"store": ""}
    CONFIG_DEFAULTS = {"shared": "parent"}
    PRESENTED_ATTRS = ["browser"]

    def setup(self) -> None:
        self.browser = self.context

        def remember() -> None:
            parent_seen["keys"] = sorted(self.context.config)
            parent_seen["shared"] = self.context.config.get("shared")

        self.add_teardown(remember)


class ChildA(Parent):
    DISCOVER = True
    ARGUMENTS = {"store": "", "item": ""}
    CONFIG_DEFAULTS = {"onlyA": "a", "clash": "a", "shared": "from-a"}

    def run(self) -> None:
        config = self.context.config
        self.onlyA = config.get("onlyA")
        self.onlyB = config.get("onlyB")
        self.clash = config.get("clash")
        self.shared = config.get("shared")
        self.on_parent = self.browser is self.context.log_target
        self.distinct = self.context.config is not self.browser.config


class ChildB(Parent):
    DISCOVER = True
    ARGUMENTS = {"store": "", "item": ""}
    CONFIG_DEFAULTS = {"onlyB": "b", "clash": "b", "shared": "from-b"}

    def run(self) -> None:
        config = self.context.config
        self.onlyA = config.get("onlyA")
        self.onlyB = config.get("onlyB")
        self.clash = config.get("clash")
        self.shared = config.get("shared")
        self.on_parent = self.browser is self.context.log_target
        self.distinct = self.context.config is not self.browser.config


first = ChildA({"store": "main", "item": "a"})
second = ChildB({"store": "main", "item": "b"})
print("ran", bool(RunnerGraph([first, second]).run(RunOptions())))
print(
    "a",
    first.onlyA,
    first.onlyB,
    first.clash,
    first.shared,
    first.on_parent,
    first.distinct,
)
print(
    "b",
    second.onlyA,
    second.onlyB,
    second.clash,
    second.shared,
    second.on_parent,
    second.distinct,
)
print("parent", parent_seen)
```

Expected:

```text
ran True
a a None a parent True True
b None b b parent True True
parent {'keys': ['shared'], 'shared': 'parent'}
```

`onlyA` is only on A, `onlyB` is only on B, and the parent's teardown config is still just `shared`. Both children read the presented entity on the parent context.

## through_setup (#55 / #65)

`through_setup` runs the parent, then the child's setup, and returns the live task before the child's `run`. The presented token is already set. Leaving the block tears the child down, then the parent.

```python
from automation_traverse.runner import RunnerGraph
from automation_traverse.task import Task

order = []


class HoldParent(Task):
    DISCOVER = False
    PRESENTED_ATTRS = ["token"]

    def setup(self) -> None:
        order.append("parent-setup")
        self.token = "tok"
        self.add_teardown(lambda: order.append("parent-teardown"))

    def run(self) -> None:
        order.append("parent-run")


class HoldChild(HoldParent):
    DISCOVER = True

    def setup(self) -> None:
        order.append("child-setup")
        self.add_teardown(lambda: order.append("child-teardown"))

    def run(self) -> None:
        order.append("child-run")


child = HoldChild()
graph = RunnerGraph([child])
with graph.through_setup(child) as live:
    print("inside", live is child, child.token, order)
print("after", order)
```

Expected:

```text
inside True tok ['parent-setup', 'parent-run', 'child-setup']
after ['parent-setup', 'parent-run', 'child-setup', 'child-teardown', 'parent-teardown']
```

`child-run` is absent. The child teardown is before the parent teardown.

## checkpoint (#57 / #66)

`checkpoint` during `run` runs the collectors under that name before `run` returns. A later failure collects again with the name cleared. The trace entry keeps the name from the checkpoint.

```python
from automation_traverse.task import RUN_FAIL, Task, gather_debug

seen = []


class Marked(Task):
    @gather_debug
    def collect(self) -> None:
        seen.append(self.checkpoint_name)

    def run(self) -> None:
        self.checkpoint("confirm")
        self.during = list(seen)
        raise AssertionError("later")


marked = Marked()
marked.execute_run()
print(marked.during)
print(seen, marked.status == RUN_FAIL, marked.trace[0].name)
```

Expected:

```text
['confirm']
['confirm', None] True confirm
```

A checkpoint does not enter pdb, including when a collector raises and `execute_run(debug=True)` is set. The run itself succeeded, so the status stays unset.

```python
from unittest.mock import patch

from automation_traverse.task import Task, gather_debug


class Boom(Task):
    @gather_debug
    def collect(self) -> None:
        raise RuntimeError("dump failed")

    def run(self) -> None:
        self.checkpoint("now")


boom = Boom()
with patch("automation_traverse.task.pdb.post_mortem") as post_mortem:
    boom.execute_run(debug=True)
print(post_mortem.call_count, boom.status is None, boom.trace[0].name)
```

Expected:

```text
0 True now
```

PNG bytes written by a collector go through `log_file` and stay on `MemoryEmitter`.

```python
from automation_traverse.emitters.memory import MemoryEmitter
from automation_traverse.task import Task, gather_debug


class Png(Task):
    @gather_debug
    def collect(self) -> None:
        with self.context.log_file("page", "png", "wb") as handle:
            _ = handle.write(b"\x89PNG")

    def run(self) -> None:
        self.checkpoint("confirm")


png = Png()
store = MemoryEmitter()
png.add_emitter(store)
store.start_task(png)
png.execute_run()
print(store.get("page", "png", task=png))
```

Expected:

```text
b'\x89PNG'
```
