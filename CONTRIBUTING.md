# Contributing

## First-time setup

You need Python 3.11, Docker, and (for `infra/`) Terraform 1.9 or later.

```bash
git clone https://github.com/codeofduty3/loansight.git && cd loansight
git switch staging
make setup        # repo tools in .venv-dev, plus the pre-commit hook
make test         # lint, link check, repo tests, and every component's tests
```

To build against the serving fixture (the API, the agents, the app), sign in with `aws login`, then download it from the DVC remote:

```bash
make fixture-pull
```

It's real loan data, so it isn't in Git; [`tests/fixtures/README.md`](tests/fixtures/README.md) explains why and how to rebuild it. Without it, the fixture tests skip.

Each component installs into its own `<component>/.venv` the first time you run `make test-<component>`, so different pins never collide. Run `make help` for every target.

## Branches

| Branch | Purpose | Merges in by |
|---|---|---|
| `main` | Released work. Deploys to production. | PR from `staging` (or `hotfix/*`), **merge commit**, Dany's approval (or Dany merges) |
| `staging` | Integration. Deploys to the staging API and app. Every feature PR targets it. | PR from a feature branch, **squash merge** |
| `<name>/<issue>-<slug>` | One branch per issue, for example `julio/12-backfill` | none |

Both branches are protected, and nobody can push to them directly or force-push them.

- **`staging`:** open a PR and merge it yourself once **CI passed** is green. No approval is needed, but a teammate's review is welcome.
- **`main`:** a PR from `staging` (or `hotfix/*`) that passes **CI passed**, merged with a merge commit. It needs one approval from Dany. Dany, the repo admin, can merge without a review by ticking "Merge without waiting for requirements to be met" on the PR, or with `gh pr merge <n> --merge --admin`; CI is still required either way.

```bash
git switch staging && git pull
git switch -c dany/21-rules-engine
# ...work, commit...
git push -u origin HEAD
gh pr create --base staging --fill
```

Keep PRs small (aim for under 400 changed lines) and link the issue with `Closes #N`. Review teammates' PRs within about four hours during the day.

## What CI checks

On every PR into `staging` or `main`:

- `ruff check` and `ruff format --check` across the repo (config in `ruff.toml`; `research/` is excluded)
- Local links in Markdown files resolve (`scripts/check_links.py`)
- Repo tests in `tests/`: the OpenAPI spec parses, and no secrets, data files or Terraform state are committed
- gitleaks secret scan on the PR's commits
- `pytest` for each component whose files changed (a change in `common/` tests everything that uses it)
- Docker builds for `api/` (and `pipeline/` once it has a Dockerfile)
- `terraform fmt` and `validate` when `infra/` changed
- PRs into `main` must come from `staging` or `hotfix/*`

**CI passed** is the one required check. It passes when every job passed or was skipped because nothing it covers changed.

## Rules that keep the repo working

- **Contracts change in one PR.** If you change `docs/api/openapi.yaml`, a schema in `common/`, or the serving file layout, change the code on both sides in the same PR and add the other owners as reviewers.
- **No secrets, data or binaries in Git.** Use `.env` files (from each `.env.example`), Streamlit secrets, or GitHub environment secrets. Data, models and Terraform state go in S3.
- **Tests come with the code.** Every component must have tests, and CI fails a component with none. Data code needs edge-case tests (forbearance, prepayment, cured loans, point-in-time).
- **Docs come with the code.** Each issue has a `Docs:` checklist item naming the `docs/*.md` section it fills in. Write that section in the same PR, as described in [Updating the docs](#updating-the-docs).
- **`research/` is read-only history.** If production code needs something from a notebook, move it into `common/` with tests.

## Updating the docs

Every unwritten section in `docs/` starts with a `_TODO (issue)_` line that names the issue that owns it, followed by a table with the columns we want and one example row in _[italics]_. When you work on an issue:

1. Find the `Docs:` items in the issue's checklist. Each one names a section and links to it.
2. Write the section as you build. Replace the example row with real rows, one per item, and keep the given columns (you can add more).
3. Delete the `_TODO_` line once the section is complete.
4. If a section says **Planned**, change it to as built when the code exists, and record any difference from the plan in its Proposal / As built / Why table.
5. Give every number its source and date (the run, release or query it came from). Never copy the example row's values.
6. Tick the `Docs:` item in the PR description.

[Writing a docs section](docs/README.md#writing-a-docs-section) sets out what each kind of section needs and how to check that it's done. The docs on `staging` describe the code as built, not the plan. If your change makes any other doc wrong (another issue's section, `docs/model.md`, a component README, `docs/api/openapi.yaml`), fix it in the same PR. A PR that changes code without updating its docs isn't finished.

## Adding a component

1. Create `<name>/` with a `pyproject.toml` (with a `dev` extra containing `pytest`), a package, `tests/`, and a `README.md` that names the owner.
2. Add it to `COMPONENTS` in `scripts/ci/select_components.py` and the `Makefile`, add a filter in `.github/workflows/ci.yml`, and add a line to `.github/CODEOWNERS`.
