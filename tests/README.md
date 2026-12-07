# `tests/`: cross-component tests and shared fixtures

Each component keeps its own unit tests in `<component>/tests/`. This folder is for tests that span components (pipeline → serving file → API) and for the fixtures they share.

| Path | What | Issue |
|---|---|---|
| `test_repo.py` | Repo-wide checks: the OpenAPI spec parses, no secrets or data files committed, every component has a README | done |
| `fixtures/` | A small Fannie-layout sample, a deliberately corrupted file, and the fixture serving file `loansight_fixture.duckdb` with `serving/current.json` | S2, D3 |
| `integration/` | End-to-end: fixture sample → silver → gold → serving file → API responses | D7, T1 |

Fixtures must stay small (under 5 MB in total) and contain no real borrower data beyond what Fannie Mae publishes.

```bash
make test-repo
```
