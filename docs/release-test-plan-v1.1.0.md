# Release test plan for 1.1.0

Run this from a checkout of `master` after pull requests 46, 48, 45, 50, 49, 47, and 51 are merged. The last published release is `v1.0.3` (tag, GitHub Release, and `pyproject.toml`). Those pulls change behavior, and behavior changes ship as a minor bump, so the next release is `1.1.0`.

`pyproject.toml` and `.bumpversion.cfg` still say `1.0.3`. The Release to PyPI workflow (`publish.yml`, input `minor`) is what bumps them, tags `v1.1.0`, and creates the GitHub Release. This plan does not do that.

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

## Tracker pruning (#37 / #46)

`prune_tasks` drops a finished submission from `TaskManager.trackers`. The tracker returned by `queue_task` stays usable.

```python
import asyncio

from automation_traverse.manager import TaskManager
from automation_traverse.task import RUN_SUCCESS, Task


class Work(Task):
    DISCOVER = True

    def run(self) -> None:
        pass


manager = TaskManager()
tracker = manager.queue_task(Work())
print("queued", tracker.task_uuid in manager.trackers, len(manager.trackers))


async def main() -> None:
    await manager.run_until_idle()


asyncio.run(main())
print(
    "after",
    tracker.task_uuid in manager.trackers,
    len(manager.trackers),
    tracker.done.is_set(),
    tracker.task.status == RUN_SUCCESS,
)
```

Expected:

```text
queued True 1
after False 0 True True
```

## on_done (#39 / #48)

`on_done` runs once per finished submission, after that tracker is marked done and removed from `trackers`.

```python
import asyncio

from automation_traverse.manager import TaskManager
from automation_traverse.task import RUN_SUCCESS, Task


class Work(Task):
    DISCOVER = True

    def run(self) -> None:
        pass


seen = []


def on_done(tracker) -> None:
    seen.append(
        (
            tracker.done.is_set(),
            tracker.task.status == RUN_SUCCESS,
            tracker.task_uuid in manager.trackers,
        )
    )


manager = TaskManager(on_done=on_done)
manager.queue_task(Work())
asyncio.run(manager.run_until_idle())
print(seen)
```

Expected:

```text
[(True, True, False)]
```

## Release notes (#42 / #45)

The README says a behavior change is a minor bump. The package version in the tree stays at the last release until the release workflow runs.

```python
from pathlib import Path

readme = Path("README.md").read_text()
print(
    "a behavior change is" in readme and "minor version bump" in readme
)
for line in Path("pyproject.toml").read_text().splitlines():
    if line.startswith("version = "):
        print(line)
```

Expected:

```text
True
version = "1.0.3"
```

## Child config isolation (#43 / #50)

Each child keeps its own config. A sibling's defaults do not show up on the other child or on the parent after teardown. A key the parent already set stays the parent's value. Presented entities still read the parent's config; this check covers the child's own context.

```python
from automation_traverse.runner import RunnerGraph, RunOptions
from automation_traverse.task import Task

parent_seen = {}


class Parent(Task):
    DISCOVER = False
    ARGUMENTS = {"store": ""}
    CONFIG_DEFAULTS = {"shared": "parent"}

    def setup(self) -> None:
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


first = ChildA({"store": "main", "item": "a"})
second = ChildB({"store": "main", "item": "b"})
print("ran", RunnerGraph([first, second]).run(RunOptions()))
print("a", first.onlyA, first.onlyB, first.clash, first.shared)
print("b", second.onlyA, second.onlyB, second.clash, second.shared)
print("parent", parent_seen)
```

Expected:

```text
ran True
a a None a parent
b None b b parent
parent {'keys': ['shared'], 'shared': 'parent'}
```

`onlyA` is only on A, `onlyB` is only on B, and the parent's teardown config is still just `shared`.

## Emitter pruning (#38 / #49)

`end_task` leaves the task on the emitter. `prune_tasks` drops the finished task and its parent task.

```python
import asyncio

from automation_traverse.emitters.emitter import Emitter
from automation_traverse.manager import TaskManager
from automation_traverse.runner import RunOptions
from automation_traverse.task import Task


class Session(Task):
    DISCOVER = False
    ARGUMENTS = {"n": 0}

    def setup(self) -> None:
        pass


class Work(Session):
    DISCOVER = True

    def run(self) -> None:
        pass


ended = []


class Recording(Emitter):
    def end_task(self, instance: Task) -> None:
        ended.append((type(instance).__name__, instance in self.tasks))


emitter = Recording()
manager = TaskManager()
manager.queue_task(Work({"n": 1}))
asyncio.run(manager.run_until_idle(RunOptions(emitters=[emitter])))
print(ended)
print("left", list(emitter.tasks))
```

Expected:

```text
[('Work', True), ('Session', True)]
left []
```

Both tasks were still recorded at `end_task`. Neither remains after the idle run prunes them.

## Chained between_tasks (#41 / #47)

`run_until_idle` copies the caller's options. The caller's hook still runs, work it queues is run in that same call, and the caller's object is unchanged.

```python
import asyncio

from automation_traverse.manager import TaskManager
from automation_traverse.runner import RunOptions
from automation_traverse.task import RUN_SUCCESS, Task

order = []
follow = []


class First(Task):
    DISCOVER = True

    def run(self) -> None:
        order.append("first")


class Second(Task):
    DISCOVER = True

    def run(self) -> None:
        order.append("second")


manager = TaskManager()


def user_hook() -> None:
    order.append("user")
    if not follow:
        follow.append(manager.queue_task(Second()))
        order.append("queued")


first = manager.queue_task(First())
opts = RunOptions(between_tasks=user_hook, debug=True)
asyncio.run(manager.run_until_idle(opts))
print("unchanged", opts.between_tasks is user_hook, opts.debug)
print("queued before second", order.index("queued") < order.index("second"))
print(
    "done",
    first.task.status == RUN_SUCCESS,
    follow[0].done.is_set(),
    follow[0].task.status == RUN_SUCCESS,
)
```

Expected:

```text
unchanged True True
queued before second True
done True True True
```

## Threaded runner and cancel (#36 / #40 / #51)

The admission queue is a `queue.Queue`. The graph runs on a worker thread, so the event loop keeps ticking while a task blocks. Cancelling the runner lets the current task finish, then raises `CancelledError`. The same manager can be used under a later `asyncio.run`; `TaskTracker.done` is set on that new loop. `on_done` runs on the worker, not the loop thread.

```python
import asyncio
import queue
import threading
import time

from automation_traverse.manager import TaskManager
from automation_traverse.task import RUN_SUCCESS, Task

manager = TaskManager()
print("queue.Queue", isinstance(manager.queue, queue.Queue))
print("unfinished", manager.queue.unfinished_tasks)
```

Expected:

```text
queue.Queue True
unfinished 0
```

`queue.join()` is a blocking method. It is not a coroutine, so `await manager.queue.join()` fails.

The loop keeps running during a blocking task:

```python
import asyncio
import time

from automation_traverse.manager import TaskManager
from automation_traverse.task import Task


class Block(Task):
    DISCOVER = True

    def run(self) -> None:
        time.sleep(0.3)


async def main() -> None:
    manager = TaskManager()
    manager.queue_task(Block())
    running = asyncio.create_task(manager.run_until_idle())
    ticks = 0
    while not running.done():
        ticks += 1
        await asyncio.sleep(0.05)
    print("ticks", ticks)


asyncio.run(main())
```

Expected: `ticks` is greater than 1. A run that blocked the loop would print `ticks 0`.

Cancel finishes the task that is already running:

```python
import asyncio
import threading

from automation_traverse.manager import TaskManager
from automation_traverse.task import RUN_SUCCESS, Task

entered = threading.Event()
release = threading.Event()
finished = threading.Event()


class Block(Task):
    DISCOVER = True

    def run(self) -> None:
        entered.set()
        _ = release.wait(timeout=5)
        finished.set()


async def main() -> None:
    manager = TaskManager()
    tracker = manager.queue_task(Block())
    runner = asyncio.create_task(manager.start_runner())
    while not entered.is_set():
        await asyncio.sleep(0.01)
    runner.cancel()
    print("finished before release", finished.is_set())
    release.set()
    try:
        await asyncio.wait_for(runner, timeout=2)
        print("cancelled", False)
    except asyncio.CancelledError:
        print("cancelled", True)
    print(
        "after",
        finished.is_set(),
        tracker.done.is_set(),
        tracker.task.status == RUN_SUCCESS,
    )


asyncio.run(main())
```

Expected:

```text
finished before release False
cancelled True
after True True True
```

A second event loop still wakes the tracker. `on_done` is not on that loop's thread:

```python
import asyncio
import threading

from automation_traverse.manager import TaskManager
from automation_traverse.task import RUN_SUCCESS, Task


class Work(Task):
    DISCOVER = True

    def run(self) -> None:
        pass


manager = TaskManager()
callback_thread = []


def on_done(_tracker) -> None:
    callback_thread.append(threading.get_ident())


manager.on_done = on_done


async def first() -> None:
    tracker = manager.queue_task(Work())
    await manager.run_until_idle()
    print("first", tracker.done.is_set(), tracker.task.status == RUN_SUCCESS)
    print("callback off loop", callback_thread[0] != threading.get_ident())


asyncio.run(first())

entered = threading.Event()
release = threading.Event()


class Block(Task):
    DISCOVER = True

    def run(self) -> None:
        entered.set()
        _ = release.wait(timeout=5)


async def second() -> None:
    asyncio.get_running_loop().set_debug(True)
    tracker = manager.queue_task(Block())
    finished = asyncio.create_task(manager.run_until_idle())
    while not entered.is_set():
        await asyncio.sleep(0.01)
    waiting = asyncio.create_task(tracker.done.wait())
    await asyncio.sleep(0)
    print("waiting before release", waiting.done())
    release.set()
    await asyncio.wait_for(waiting, timeout=2)
    await asyncio.wait_for(finished, timeout=2)
    print("second", tracker.done.is_set(), tracker.task.status == RUN_SUCCESS)


asyncio.run(second())
```

Expected:

```text
first True True
callback off loop True
waiting before release False
second True True
```
