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

opts = RunOptions()
opts.emitters = [TerminalEmitter()]
RunnerGraph([Hello()]).run(opts)
```

## Long-running worker

`TaskManager` accepts further tasks while a graph is already running. Submit
work with `queue_task` and wait on the tracker's `done` event. The Sphinx
manager page has a worked example: a catalog index task submits one store
task per page, and the caller waits until each of those tasks has finished.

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
https://docs.sudovim.net/automation-traverse/pr/<number>/.
That preview is removed after 30 days.
`master` publishes https://docs.sudovim.net/automation-traverse/latest/.
A release tag `v<version>` publishes
https://docs.sudovim.net/automation-traverse/<version>/.
