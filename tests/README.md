# `tests/`: cross-component tests and shared fixtures

Each component keeps its own unit tests in `<component>/tests/`. This folder is for tests that span components (pipeline → serving file → API) and for the fixtures they share.

| Path | What | Issue |
|---|---|---|
| `test_repo.py` | Repo-wide checks: the OpenAPI spec parses, no secrets or data files committed, every component has a README | done |
| `fixtures/` | A small made-up Fannie-layout sample, a deliberately corrupted file, and the fixture serving file `loansight_fixture.duckdb` with `serving/current.json`. The serving file and its inputs are real loans, kept by DVC, not Git: `make fixture-pull` | S2, D3 |
| `integration/` | End-to-end: fixture sample → silver → gold → serving file → API responses | D7, T1 |

Fixtures in Git must stay small (under 5 MB in total) and hold no real loan data: Fannie Mae data isn't ours to publish, and this repo is public. A fixture built from real loans goes in the DVC remote, as [`fixtures/README.md`](fixtures/README.md) describes.

```bash
make test-repo
```
