# CI/CD

automation-traverse and its sibling
[automation-entities](https://github.com/SudoVim/automation-entities) use the
same CI/CD shape. This is the traverse copy. When it changes, update the
sibling's `docs/ci-cd.md` too.

## Workflows

| File | When it runs | What it does |
|------|----------------|--------------|
| `.github/workflows/python.yml` | push | `uv sync --locked`, format, pyright, tests, Sphinx, on Python 3.10–3.14 |
| `.github/workflows/docs.yml` | pull request, push to `master`, tag `v*`, `workflow_dispatch` | Build Sphinx and publish HTML to `https://docs.sudovim.net` |
| `.github/workflows/publish.yml` | `workflow_dispatch` (`patch`, `minor`, or `major`) | Bump the version, push the tag, upload to PyPI, dispatch docs |

Dependabot (`.github/dependabot.yml`) groups GitHub Actions and uv updates
and opens them weekly.

## Python CI

`python.yml` checks out the repo, installs uv with `astral-sh/setup-uv`,
then `uv sync --locked`. A lockfile that does not match `pyproject.toml`
fails the job. The matrix is Python 3.10, 3.11, 3.12, 3.13, and 3.14.

## Docs

`docs.yml` publishes to the `PackageDocs` stack in `SudoVim/infra`.

- `master` publishes `https://docs.sudovim.net/automation-traverse/latest/`.
- A tag `v<major>.<minor>.<patch>` publishes `https://docs.sudovim.net/automation-traverse/<version>/` and leaves older versions in place.
- A pull request from this repository publishes `https://docs.sudovim.net/automation-traverse/pr/<number>/`. That prefix expires after 30 days and sends `X-Robots-Tag: noindex`. `latest` and release pages do not.
- The release workflow pushes with `GITHUB_TOKEN`, which does not start this workflow. It dispatches `docs.yml` twice: once with `publish_ref` set to the tag, and once with no input so `latest` publishes from `master`.
- `master` and release tags assume `arn:aws:iam::557423447832:role/docs-automation-traverse`. Pull requests assume `arn:aws:iam::557423447832:role/docs-automation-traverse-preview`, which can write only the `pr/` prefix.
- Dependabot and pull requests from forks still build the docs. They skip the publish. The workflow does not read `NETLIFY_SITE_ID` or `NETLIFY_AUTH_TOKEN`.
- Do not bump the package version for a docs-host change. A missing role fails the job.

Directory URLs on the site need the trailing slash (`.../latest/` is 200;
`.../latest` redirects there). In GitHub Markdown, keep `<number>` and
`<version>` inside code spans. A bare URL is cut off at the slash.

## Release and PyPI

The operator sequence (test plan, run, merge, dispatch, verify) is in [release-process.md](release-process.md). automation-entities records its sequence in [pull request #92](https://github.com/SudoVim/automation-entities/pull/92).

`publish.yml` is manual. The job:

1. Installs only the `release` dependency group (`bump2version`) with
   `uv sync --locked --only-group release --no-install-project`.
2. Runs bump2version with `--no-sync`, then `uv lock`, and commits
   `pyproject.toml`, `.bumpversion.cfg`, and `uv.lock` together.
3. Builds the package with `uv run python -m build`.
4. Pushes the commit and tag, creates the GitHub release, uploads to PyPI,
   then dispatches the docs workflow.

PyPI upload uses trusted publishing. `pypa/gh-action-pypi-publish` gets
`id-token: write` and no password. The trusted publisher on PyPI must name
workflow file `publish.yml`. This job sets no GitHub environment, so the
publisher's environment field stays empty.

## Notable fixes

**uv lock.** `uv sync --locked` fails when `pyproject.toml`'s version is
ahead of `uv.lock` (`the lockfile records` the old version). The release
job no longer syncs the whole project before the bump. It installs
bump2version alone, bumps with `--no-sync`, and commits the refreshed
lockfile. See pull request 32.

**Trusted publishing.** The upload used to pass `PYPI_API_TOKEN`. It now
uses the workflow's OIDC token and does not read that secret. See pull
request 31. `PYPI_API_TOKEN` can be deleted from the repository secrets.

## Differences from automation-entities

Workflows are still meant to match. These do not:

- **Upload order.** This repo pushes the tag, then uploads to PyPI. A
  rejected upload has already moved `master`. automation-entities uploads
  first (`uv build`, then PyPI, then the push), so a rejected upload leaves
  `master` unmoved.
- **Docs install.** This repo runs `uv lock` before `uv sync --locked` so a
  tag whose project version moved can still build. automation-entities
  syncs the committed lockfile and does not refresh it.
- **Package build.** This repo runs `python -m build` and has no
  `[build-system]` table. automation-entities uses `uv build` with
  setuptools declared in `pyproject.toml`.

Python CI, Dependabot, trusted publishing (`publish.yml`, no GitHub
environment, no API token), and the docs host are the same aside from the
package name in URLs and IAM role names.
