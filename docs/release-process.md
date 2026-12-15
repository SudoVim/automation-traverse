# Release process

Operator sequence for cutting a release. [ci-cd.md](ci-cd.md) describes what `publish.yml` does inside the job. This page is the order of steps around that job.

This is the sequence used to ship 1.1.0. It is a starting point. Change it when a later release does something different.

A feature pull request leaves the version at the last release. `.github/workflows/publish.yml` bumps `pyproject.toml`, `.bumpversion.cfg`, and `uv.lock`, tags `v<new>`, and publishes.

[automation-entities pull request #92](https://github.com/SudoVim/automation-entities/pull/92) records that repository's sequence in `docs/release-process.md`. The operator steps are the same. This repository's job pushes the tag before it uploads to PyPI.

## Choose the bump

The last release is the git tag, the GitHub Release, and `version` in `pyproject.toml` and `.bumpversion.cfg`. Those should match before a release starts.

| Since the last tag | `publish.yml` input | Example |
|--------------------|---------------------|---------|
| Bug fix | `patch` | 1.1.0 → 1.1.1 |
| Behavior change | `minor` | 1.0.3 → 1.1.0 |
| Breaking change | `major` | 1.1.0 → 2.0.0 |

1.1.0 was a `minor` bump. Behavior since `v1.0.3` shipped as a minor release. A docs-only change does not bump the version.

## 1. Open the test plan

Add `docs/release-test-plan-v<version>.md` on its own pull request. The 1.1.0 plan is [release-test-plan-v1.1.0.md](release-test-plan-v1.1.0.md).

The plan names the last release, the next version, and the bump input. It says the version files stay on the last release until `publish.yml` is dispatched. It names the behavior pull requests that have to be on `master`, and it lists the console checks for behavior since the last tag.

That pull request leaves the version files unchanged. Python CI (`check-merge` on 3.10–3.14) and the docs preview should be green before it is merged.

## 2. Run the plan and post the result

Run the plan from a checkout of `master` after the behavior pull requests named in the plan are merged. The test-plan pull request can still be open. For 1.1.0 that was [PR #52](https://github.com/SudoVim/automation-traverse/pull/52). The code under test was `master`.

From the repo root:

```bash
git checkout master
git pull
uv sync --locked
make check
```

`make check` is the local form of `.github/workflows/python.yml`: format, pyright, the test suite, and the docs build. `make test` is the suite inside that gate.

Then run each console section in the plan with `uv run python`.

Post the result on the test-plan pull request. Include:

- that `make check` passed, and on which Python
- each console section, with the values the plan named

The 1.1.0 result is [this comment](https://github.com/SudoVim/automation-traverse/pull/52#issuecomment-7735016749).

## 3. Merge the test-plan pull request

Merge with a merge commit after the checks are green and the result is on the pull request. This repository deletes the head branch on merge.

A later pull request can still land on `master` before the dispatch, as long as the version files stay on the previous release. 1.1.0 did that for the automation-entities requirement ([PR #53](https://github.com/SudoVim/automation-traverse/pull/53)).

Dispatch from `master` once that tree is the one to ship.

## 4. Dispatch

Confirm all of these on `origin/master` before dispatching:

- `master` contains the merge of the test plan
- `pyproject.toml` is still the previous version
- the new tag and GitHub Release are absent
- no `publish.yml` run is in progress

Dispatch from `master` with the bump chosen above. 1.1.0 used `minor`:

```bash
gh workflow run publish.yml --repo SudoVim/automation-traverse --ref master -f version=minor
```

Watch the run until it finishes. For 1.1.0 that was [run 49542198904](https://github.com/SudoVim/automation-traverse/actions/runs/49542198904).

The job installs the `release` group, bumps the version, updates the lockfile, commits, creates the annotated tag, builds with `python -m build`, pushes the commit and tag, opens the GitHub Release, uploads to PyPI, and dispatches `docs.yml` twice. The push happens before the upload, so a rejected upload has already moved `master`. The job steps and the failure modes are in [ci-cd.md](ci-cd.md).

## 5. Verify the release

After the publish job succeeds:

- `master` has a commit `Bump version: <old> → <new>`, and `pyproject.toml` shows `<new>`
- `gh release view v<new>` is a published release
- `https://pypi.org/pypi/automation-traverse/<new>/json` lists the wheel and the sdist
- both docs runs succeed: one publishes `automation-traverse/<new>`, the other publishes `automation-traverse/latest`
- these pages return 200 and the title is `Automation Traverse <new> documentation`:
  - `https://docs.sudovim.net/automation-traverse/<new>/`
  - `https://docs.sudovim.net/automation-traverse/latest/`

The publish job is what starts the two docs runs. Wait for those runs, then check the public pages. Directory URLs need the trailing slash.

## 1.1.0

| Item | Value |
|------|--------|
| Previous release | `v1.0.3` |
| Bump | `minor` |
| Behavior pulls | #46, #48, #45, #50, #49, #47, #51 |
| Test plan | [PR #52](https://github.com/SudoVim/automation-traverse/pull/52), merged as `38f4f2b` |
| Plan result | [comment on PR #52](https://github.com/SudoVim/automation-traverse/pull/52#issuecomment-7735016749) |
| Dependency pull | [PR #53](https://github.com/SudoVim/automation-traverse/pull/53), merged as `e312457` (`automation-entities>=1.1.0`) |
| Publish run | [49542198904](https://github.com/SudoVim/automation-traverse/actions/runs/49542198904) |
| Version commit | `f776d31` (`Bump version: 1.0.3 → 1.1.0`) |
| GitHub Release | https://github.com/SudoVim/automation-traverse/releases/tag/v1.1.0 |
| PyPI | https://pypi.org/project/automation-traverse/1.1.0/ |
| Version docs | https://docs.sudovim.net/automation-traverse/1.1.0/ ([run 49542337050](https://github.com/SudoVim/automation-traverse/actions/runs/49542337050)) |
| Latest docs | https://docs.sudovim.net/automation-traverse/latest/ ([run 49542340814](https://github.com/SudoVim/automation-traverse/actions/runs/49542340814)) |

Local Python was 3.10.12. `make check` reported 175 passed.

automation-entities shipped 1.1.0 with the same operator sequence. That write-up is [PR #92](https://github.com/SudoVim/automation-entities/pull/92).
