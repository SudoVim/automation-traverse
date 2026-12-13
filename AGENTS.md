# AGENTS.md — automation-traverse

Guidance for coding agents working in this repository.

## Domain model

- **Task**: unit of work with optional `setup` / `run` / teardown stack.
- **Task DAG**: `RunnerGraph` + `RunnerNode`. Declaring a subclass makes each
  direct base class a **parent** (`Task.PARENTS` via `TaskMeta`). Parents run
  before children.
- **PRESENTED_ATTRS**: attribute names produced in parent `setup` and copied to
  children through `RunnerNode.run_attrs` / `Task.patch_attrs`.
- **Runlevels / teardown**: a node’s runlevel stays up until teardown. When
  switching branches, `teardown_outstanding` tears down unrelated ancestors.
- **Status** (`Task.status`): `RUN_SKIP`, `RUN_SUCCESS`, `RUN_FAIL`,
  `RUN_ERROR`, `RUN_CATASTROPHIC` (aliases of `LogLevel` values).

## Layout

| Path | Role |
|------|------|
| `automation_traverse/task.py` | Task, TaskMeta, gather_debug, args_from_str |
| `automation_traverse/runner.py` | RunnerGraph, RunnerNode, RunOptions |
| `automation_traverse/manager.py` | TaskManager (WIP async wrapper) |
| `automation_traverse/asserter.py` | DictAsserter |
| `automation_traverse/discover.py` | walk_modules / walk_object / walk_tasks |
| `automation_traverse/context.py` | TraverseContext multiplexes emitters |
| `automation_traverse/emitters/` | Emitter, SimpleLogEmitter, TerminalEmitter |
| `automation_traverse/test_*/` | Co-located unittest + pytest suites |
| `docs/conf.py`, `index.rst`, `*.rst` | Sphinx (build from repo root) |

## How to add a task

1. Subclass `Task`.
2. Set `DISCOVER = True` if it should appear in `walk_tasks`.
3. Declare `ARGUMENTS`, `CONFIG_DEFAULTS`, `PRESENTED_ATTRS` as needed.
4. Implement `setup` and/or `run`. Register cleanups with `add_teardown`.
5. Mark debug collectors with `@gather_debug` (run after failed setup/run).

## How to add an emitter

1. Subclass `Emitter` (or `SimpleLogEmitter` and implement `emit`).
2. Override hooks: `start_task`, `end_task`, `log_message`, `log_file`,
   `log_response`, `finalize`, `subcontext` / `pop_subcontext`.
3. Pass instances via `RunOptions.emitters`.
4. Add tests under `automation_traverse/emitters/test_*.py`.

## How to add a test

- Framework: `unittest.TestCase` discovered by pytest.
- Co-locate under `test_<module>/` packages or `emitters/test_*.py`.
- Prefer `unittest.mock`; avoid real I/O where practical.
- Match existing style (small TestCase classes, explicit asserts).

## Dependency: automation-entities

Uses `Context`, `Config`, `Subcontext`, `Entity`, and `patch_dict` from
`automation-entities`. Traverse extends Context with multi-emitter fan-out.

## Caveats

- **`TaskManager` is unfinished**: `queue_task` creates a `TaskTracker` but does
  **not** put the task on `queue`. `find_task` calls `prune_tasks` /
  `queue.task_done()` before any `get`, which raises `ValueError` unless that
  is patched. Prefer `RunnerGraph` until the manager is completed.
- **Base `Task` nodes are skipped** in `RunnerNode.execute_run` /
  `execute_teardown` (`task.__class__ != Task`) to reduce log noise. Graph
  `root` is usually that base ancestor, not the leaf you added.
- **Discovery**: `walk_tasks` yields only subclasses with `DISCOVER=True`
  unless `discover_all=True`.
- **`walk_object`**: uses `obj.__getattribute__`; pass module instances, not
  class objects.

## Commands

```bash
make check         # pyright + format-check + test (+ docs)
make test
make docs          # sphinx-build . docs/build -c docs/
make format-check
make pyright
```

## Docs hosting

`.github/workflows/docs.yml` publishes the Sphinx HTML to Netlify. A pull request gets a preview at `pr-<number>--stalwart-pixie-4a77f5.netlify.app`. That address stays up. Netlify keeps the latest deploy for the preview and deletes older deploys after 30 days. A push to `master` publishes https://stalwart-pixie-4a77f5.netlify.app. The site sends `X-Robots-Tag: noindex`. The site id and auth token are GitHub secrets `NETLIFY_SITE_ID` and `NETLIFY_AUTH_TOKEN`.
