# Fixtures

Built by scripts, not by hand, so they can be regenerated when the schema changes (issue S2). They are committed so CI can use them without S3 access; `.gitignore` makes an exception for this folder, and `tests/test_repo.py` keeps it under 5 MB.

- `loansight_fixture.duckdb` and `serving/current.json`: the serving-file contract with a few thousand loans over three releases, from the 20% sample (`make fixture`, issue S2)
- `fannie_sample/`: a few loans in the Fannie Mae layout, plus one corrupted file the data-quality checks must stop (issue D3)
