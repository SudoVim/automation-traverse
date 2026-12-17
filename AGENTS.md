# AGENTS.md — automation-traverse

Guidance for coding agents working in this repository.

## Domain model

- **Task**: unit of work with optional `setup` / `run` / teardown stack.
- **Task DAG**: `RunnerGraph` + `RunnerNode`. Declaring a subclass makes each
  direct base class a **parent** (`Task.PARENTS` via `TaskMeta`). Parents run
  before children.
- **PRESENTED_ATTRS**: attribute names produced in parent `setup` and copied to
  children through `RunnerNode.run_attrs` / `Task.patch_attrs`. A child is a
  `Context.fork` of that parent: it logs on the parent's `log_target` and
  keeps its own config. A presented entity stays on the context that created
  it, so config read through that entity is the parent's.
- **Node identity**: `RunnerNode.generate_key` sorts argument names. The same
  class and argument values share one parent whatever order the keys were
  written in.
- **Runlevels / teardown**: a node’s runlevel stays up until teardown. When
  switching branches, `teardown_outstanding` tears down unrelated ancestors.
- **through_setup**: `RunnerGraph.through_setup` runs parents, then the node's
  setup, and returns a `LiveTask`. `run` has not started. Closing it tears the
  node and its parents down. `between_tasks` stays a zero-argument hook.
- **Status** (`Task.status`): `RUN_SKIP`, `RUN_SUCCESS`, `RUN_FAIL`,
  `RUN_ERROR`, `RUN_CATASTROPHIC` (aliases of `LogLevel` values).

## Layout

| Path | Role |
|------|------|
| `automation_traverse/task.py` | Task, TaskMeta, gather_debug, args_from_str |
| `automation_traverse/runner.py` | RunnerGraph, RunnerNode, RunOptions |
| `automation_traverse/manager.py` | TaskManager (async queue onto a RunnerGraph) |
| `automation_traverse/asserter.py` | DictAsserter |
| `automation_traverse/discover.py` | walk_modules / walk_object / walk_tasks |
| `automation_traverse/context.py` | TraverseContext multiplexes emitters |
| `automation_traverse/emitters/` | Emitter, SimpleLogEmitter, TerminalEmitter |
| `automation_traverse/test_*/` | Co-located unittest + pytest suites |
| `docs/conf.py`, `index.rst`, `*.rst` | Sphinx (build from repo root) |
| `docs/release-process.md` | Operator sequence for cutting a release |

## How to add a task

1. Subclass `Task`.
2. Set `DISCOVER = True` if it should appear in a default `walk_tasks`
   suite walk. Set `ON_DEMAND = True` and leave `DISCOVER` false for a task
   a caller selects by name (`include_on_demand=True`).
3. Declare `ARGUMENTS`, `CONFIG_DEFAULTS`, `PRESENTED_ATTRS` as needed.
4. Implement `setup` and/or `run`. Register cleanups with `add_teardown`.
5. Mark debug collectors with `@gather_debug`. They run after setup or run
   sets a status when `gather_debug` is set (the default) and do not enter
   pdb. `debug=True` drops into the debugger. When both are set, collectors
   run before `pdb.post_mortem`. `Task.checkpoint(name)` runs those collectors
   during `run`, while the current state is still current, and appends `name`
   to `Task.trace`. Pass a browser to screenshot the page, and `events=True`
   to store `recorded_events()` on that trace entry. A checkpoint does not
   enter pdb.

## How to add an emitter

1. Subclass `Emitter` (or `SimpleLogEmitter` and implement `emit`).
2. Override hooks: `start_task`, `end_task`, `log_message`, `log_file`,
   `log_response`, `finalize`, `subcontext` / `pop_subcontext`.
   Set `supports_binary = True` and return a binary file from `log_file`
   when the emitter stores bytes, such as a page screenshot.
3. Pass instances via `RunOptions.emitters`.
4. Add tests under `automation_traverse/emitters/test_*.py`.

## How to add a test

- Framework: `unittest.TestCase` discovered by pytest.
- Co-locate under `test_<module>/` packages or `emitters/test_*.py`.
- Prefer `unittest.mock`; avoid real I/O where practical.
- Match existing style (small TestCase classes, explicit asserts).

## Dependency: automation-entities

Uses `Context`, `Config`, `Subcontext`, `Entity`, `Context.fork`,
`Context.log_target`, and `patch_dict` from `automation-entities` >=1.3.0.
Emitters are context listeners on `TraverseContext`. `MemoryEmitter` sets
`supports_binary` so a page screenshot written with `log_file(..., "wb")`
is retained.

## Caveats

- **Base `Task` nodes are skipped** in `RunnerNode.execute_run` /
  `execute_teardown` (`task.__class__ != Task`) to reduce log noise. Graph
  `root` is usually that base ancestor, not the leaf you added.
- **Discovery**: `walk_tasks` yields subclasses with `DISCOVER=True`.
  `include_on_demand=True` also yields `ON_DEMAND=True`. Classes with both
  flags false stay hidden unless `discover_all=True`.
- **`walk_object`**: uses `obj.__getattribute__`; pass module instances, not
  class objects.

## CI/CD

[automation-entities](https://github.com/SudoVim/automation-entities) is a
sibling repository with matching CI/CD (`.github/workflows/python.yml`,
`docs.yml`, and `publish.yml`). Notes for this repo are in
[`docs/ci-cd.md`](docs/ci-cd.md). The steps for cutting a release
(test plan, run, merge, dispatch, verify) are in
[`docs/release-process.md`](docs/release-process.md). When you change CI/CD here, check whether
automation-entities needs the same change and flag that to Michael. Keep
[`docs/ci-cd.md`](docs/ci-cd.md) aligned with the sibling's `docs/ci-cd.md`.

## Commands

```bash
make check         # pyright + format-check + test (+ docs)
make test
make docs          # sphinx-build . docs/build -c docs/
make format-check
make pyright
```

## Docs hosting

See [`docs/ci-cd.md`](docs/ci-cd.md). `.github/workflows/docs.yml` builds the Sphinx HTML and syncs it to the `PackageDocs` stack in `SudoVim/infra`, served at `https://docs.sudovim.net`.

- `master` publishes `https://docs.sudovim.net/automation-traverse/latest/`.
- A tag `v<major>.<minor>.<patch>` publishes `https://docs.sudovim.net/automation-traverse/<version>/` and leaves older versions in place.
- The release workflow dispatches those two publishes after it pushes the tag. That push uses `GITHUB_TOKEN`, and GitHub does not start other workflows from that token, so the tag push by itself does not update the site. `workflow_dispatch` input `publish_ref` (`v1.2.3`) selects the version prefix. An empty input publishes `latest`.
- A pull request from this repository publishes `https://docs.sudovim.net/automation-traverse/pr/<number>/`. That prefix expires after 30 days and sends `X-Robots-Tag: noindex`. `latest` and release pages do not.
- `master` and release tags assume `arn:aws:iam::557423447832:role/docs-automation-traverse`. Pull requests assume `arn:aws:iam::557423447832:role/docs-automation-traverse-preview`, which can write only the `pr/` prefix. The bucket name and distribution id come from the `PackageDocs` stack outputs.
- Dependabot and pull requests from forks still build the docs. They skip the publish. The workflow does not read `NETLIFY_SITE_ID` or `NETLIFY_AUTH_TOKEN`.
- Do not bump the package version for a docs-host change. The site has to exist before this workflow can publish; a missing role fails the job.
