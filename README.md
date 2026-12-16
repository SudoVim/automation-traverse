# automation-traverse

Automate tasks arranged as a directed graph. Parent tasks run before children;
`PRESENTED_ATTRS` carry setup results down the graph. Builds on
[automation-entities](https://github.com/SudoVim/automation-entities).

## Install

```bash
uv sync --dev
```

Or from PyPI once published: `uv add automation-traverse`.

## Quickstart

```python
from automation_traverse.task import Task
from automation_traverse.runner import RunnerGraph, RunOptions
from automation_traverse.emitters.terminal import TerminalEmitter

class Hello(Task):
    DISCOVER = True

    def run(self):
        self.context.log_info("hello from traverse")

RunnerGraph([Hello()]).run(RunOptions(emitters=[TerminalEmitter()]))
```

`walk_tasks` yields classes with `DISCOVER = True`. Set `ON_DEMAND = True`
and leave `DISCOVER` false for a task a caller selects by name. Pass
`include_on_demand=True` to yield those classes. Base classes with both
flags false stay hidden unless `discover_all=True`.

## Queued tasks

`TaskManager.queue_task` admits work and returns a `TaskTracker`.
`queue_task(task, meta=None)` stores `meta` on that tracker.
`run_until_idle` runs everything queued, including tasks those tasks submit,
and returns when the graph is idle. Tasks that pass the same parent arguments
share that parent whatever order the keys were written in. A child logs
through the parent's context, so a presented object stays on the context that
created it, and keeps its own config. Config read through a presented entity
is the parent's.

`Task.log_response` appends each dict to `task.responses` and still forwards
it to the emitters. `tracker.response` is that list. A subclass that
overrides `__init__` must call `super().__init__` so `responses` exists.
Pass `on_done` to be called with the tracker when the submission finishes.
The callback runs on the worker that is pruning, and `meta` is on the
tracker it receives. Every finished submission in that prune is notified.
If several callbacks raise, Python 3.11 and newer raise an `ExceptionGroup`
after the batch. Python 3.10 re-raises the first and logs the rest.

`TaskManager(source=..., idle_poll=1.0)` takes any callable source. It must
not block. `idle_poll` must be greater than zero. Each call returns the
`(task, meta)` pairs ready right now. `between_tasks` queues those pairs
before it admits the queue. A source that raises is logged, that poll is
treated as empty, and pairs already queued stay queued. While the graph is
empty, `start_runner` calls the source every `idle_poll` seconds.
`queue_task` still submits work from inside the process. `run_until_idle`
does not poll the source once the graph is idle. While a run still has
work, `between_tasks` pulls from the source. `TaskSource` is exported from
the package.

```python
import asyncio

from automation_traverse.manager import TaskManager
from automation_traverse.runner import RunOptions
from automation_traverse.emitters.terminal import TerminalEmitter

async def main():
    manager = TaskManager()
    manager.queue_task(Hello())
    await manager.run_until_idle(RunOptions(emitters=[TerminalEmitter()]))

asyncio.run(main())
```

`start_runner` keeps that loop running until it is cancelled. The Sphinx
manager page has a worked example: a catalog index task submits one store
task per page, and `run_until_idle` returns after those tasks have finished.

## Development

```bash
make test          # pytest with coverage
make docs          # Sphinx HTML into docs/build
make format-check  # isort (black profile) + black --check
make pyright       # basedpyright
make check         # format-check + pyright + test (+ docs when wired)
```

API docs are built with Sphinx (`docs/conf.py`, root `index.rst`). After
`make docs`, open `docs/build/index.html`.
Pull requests from this repository publish a preview at
`https://docs.sudovim.net/automation-traverse/pr/<number>/`.
That preview is removed after 30 days.
`master` publishes the latest docs at
<https://docs.sudovim.net/automation-traverse/latest/>.
A release tag publishes
`https://docs.sudovim.net/automation-traverse/<version>/`
(for example <https://docs.sudovim.net/automation-traverse/1.0.3/>).

## Releases

Cutting a release follows [`docs/release-process.md`](docs/release-process.md).

Published versions are on the
[GitHub Releases](https://github.com/SudoVim/automation-traverse/releases)
page. The release workflow creates each release with generated notes.

Call out behavior changes in those notes. Generated notes are pull request
titles, so name what callers can observe. From now on, a behavior change is
a minor version bump rather than a patch bump. Tags already published keep
their numbers.
