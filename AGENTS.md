# Instructions for coding agents

These rules apply to any AI agent working in this repo (Claude Code, Codex, Copilot and others) and to the person driving it. They add to [CONTRIBUTING.md](CONTRIBUTING.md); where the two overlap, CONTRIBUTING.md has the detail.

LoanSight flags Fannie Mae loans likely to default in the next 12 months and serves them as one list, the payment-trouble list ordered by tier, through a FastAPI service and a Streamlit app. [README.md](README.md) has the overview and the folder owners.

## 1. Start from the issue

Every piece of work has a GitHub issue on the [build board](https://github.com/orgs/codeofduty3/projects/1). Read the whole issue before you write any code:

| Part of the issue | What to do with it |
|---|---|
| **Header** (Owner, Due, Milestone, Labels, **Depends on**) | Check that each issue it depends on is merged into `staging`. If one isn't, build against its fixture or stop and say so. |
| **Goal** | The one result the issue must deliver. Keep the change to it. |
| **Read first** | Open and read every link. Staging links (`blob/staging/...`) are the current design. Proposal links (the `proposal-submission` tag) and the AI spec (a pinned commit) are the original plan and may be out of date. |
| **Checklist** | Do every item. Items often record a change since the proposal (a renamed term, a dropped column, a split column). These override the Read first docs. |
| **`Docs:` items** | The `docs/*.md` sections this issue owns. Write them in the same PR (section 3). |
| **Done when** | The test for finishing. Check it before you open the PR. |

When sources disagree, follow this order: the issue, then `docs/` and `docs/api/openapi.yaml` on `staging`, then `common/` schemas, then the AI spec, then the proposal. Say in the PR which one you followed and why.

## 2. Build

- Branch from `staging` as `<name>/<issue>-<slug>`, for example `julio/16-snapshots`. Never push to `staging` or `main`.
- **Contracts change in one PR:** `docs/api/openapi.yaml`, the schemas in `common/`, and the serving file layout in [`docs/data.md`](docs/data.md#serving-file). If you change one, update the code on both sides and the docs in the same PR.
- Use table and column names from `common/`. Don't hard-code them elsewhere.
- Add tests with the code. Data code needs the edge cases: forbearance, prepayment, cured loans, point-in-time.
- Never commit secrets, `.env` files, data, model binaries or Terraform state.
- `research/` is read-only. To reuse something from it, move it into `common/` with tests.

## 3. Write the docs

Docs are part of the work, not a follow-up. The docs on `staging` must describe the code as it was actually built: the real names, steps, settings and numbers, not the plan you started from. They reach `staging` in the same PR as the code.

Two kinds of docs change:

- **The sections the issue owns** (its `Docs:` items): write them with the steps below.
- **Any other doc your change makes wrong:** fix it in the same PR. That includes a section another issue owns, a page that's already written (`docs/model.md`, a table in `docs/data.md`), a component `README.md`, or `docs/api/openapi.yaml`. Search `docs/` and the READMEs for the names you added, renamed or removed.

For each `Docs:` item in the issue:

1. Open the section it links to. Unwritten sections start with a `_TODO (issue)_` line and a placeholder table: the columns we want and one example row in _[italics]_.
2. Follow [Writing a docs section](docs/README.md#writing-a-docs-section): what the section needs, the format for its kind (table, procedure, result or component), the style rules, and the done test.
3. Replace the example row with real rows. Keep the given columns; you can add more.
4. Delete the `_TODO_` line when the section is complete. Change **Planned** to as built when the code exists.
5. Record differences from the proposal in the section's Proposal / As built / Why table.
6. Update the page's **Status** line.

**Never make up numbers.** The example rows are illustrations, not results. Every number in the docs must come from a run, query or release you can name, with its date. If you don't have the number yet, leave the row as a placeholder and say so in the PR.

## 4. Check

```bash
make lint links test-repo
```

```bash
make test-<component>
```

`make test` runs everything CI runs except Docker and Terraform. `make tf-check` covers `infra/`.

## 5. Open the PR

- Target `staging`, use the [PR template](.github/pull_request_template.md), and write `Closes #N`.
- Tick each item in the issue's checklist that the PR completes, including the `Docs:` items.
- Fill in "How I tested it" with the commands you ran and what they showed. If something failed or you skipped a check, say so.
- PRs into `staging` are squash-merged. Only `staging` or `hotfix/*` may target `main`, and a PR into `main` needs Dany's approval.

## Before you finish

- [ ] Every checklist item in the issue is done or explained in the PR
- [ ] Every `Docs:` section is written, with no `_TODO_` or example row left in it
- [ ] The docs describe what you built, not the plan, and no other doc still describes the old behavior
- [ ] Contract files, code and docs agree
- [ ] `make lint links test-repo` and the component's tests pass
