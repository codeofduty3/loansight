# Common tasks. Each component installs into its own <component>/.venv, created on first use.
PY ?= python3.11
TOOLS := .venv-dev
DVC := $(TOOLS)/bin/dvc
# Hand DVC whatever AWS sign-in the CLI has (aws login, SSO, profile); DVC can't read every kind itself.
AWS_ENV = eval "$$(aws configure export-credentials --format env 2>/dev/null)";
COMPONENTS := common risk api app pipeline ai
PRESENT := $(foreach c,$(COMPONENTS),$(if $(wildcard $(c)/pyproject.toml $(c)/requirements-dev.txt $(c)/requirements.txt),$(c)))

.PHONY: help setup lint format links test test-repo $(addprefix test-,$(COMPONENTS)) fixture fixture-pull fixture-inputs-push fixture-hmda api app tf-check clean

help:  ## List the targets
	@grep -E '^[a-zA-Z_-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

$(TOOLS)/bin/ruff: requirements-dev.txt
	$(PY) -m venv $(TOOLS)
	$(TOOLS)/bin/pip install -q -r requirements-dev.txt
	@touch $@

setup: $(TOOLS)/bin/ruff  ## Install the repo tools and the git pre-commit hook
	$(TOOLS)/bin/pre-commit install

lint: $(TOOLS)/bin/ruff  ## Lint and check formatting (what CI runs)
	$(TOOLS)/bin/ruff check .
	$(TOOLS)/bin/ruff format --check .

format: $(TOOLS)/bin/ruff  ## Fix lint issues and format the code
	$(TOOLS)/bin/ruff check --fix .
	$(TOOLS)/bin/ruff format .

links: $(TOOLS)/bin/ruff  ## Check that local links in Markdown files resolve
	$(TOOLS)/bin/python scripts/check_links.py

test-repo: $(TOOLS)/bin/ruff  ## Repo-wide tests in tests/
	$(TOOLS)/bin/python -m pytest -q tests

$(addprefix test-,$(COMPONENTS)): test-%:  ## (test-api, test-risk, ...) Test one component
	PYTHON=$(PY) scripts/ci/test_component.sh $*

test: lint links test-repo $(addprefix test-,$(PRESENT))  ## Everything CI runs, except Docker and Terraform

FIXTURES := tests/fixtures

fixture: $(TOOLS)/bin/ruff  ## Rebuild the serving fixture from the inputs in the DVC remote, then push it there
	@[ -x common/.venv/bin/python ] || $(PY) -m venv common/.venv
	common/.venv/bin/python -m pip install -q -e './common[dev]'
	$(AWS_ENV) $(DVC) pull $(FIXTURES)/inputs.dvc
	common/.venv/bin/python $(FIXTURES)/build_fixture.py --sample-dir $(FIXTURES)/inputs
	$(DVC) add $(FIXTURES)/loansight_fixture.duckdb
	$(AWS_ENV) $(DVC) push $(FIXTURES)/loansight_fixture.duckdb.dvc
	@echo "Commit $(FIXTURES)/loansight_fixture.duckdb.dvc and $(FIXTURES)/serving/current.json"

fixture-pull: $(TOOLS)/bin/ruff  ## Download the serving fixture from the DVC remote (needs AWS access)
	$(AWS_ENV) $(DVC) pull $(FIXTURES)/loansight_fixture.duckdb.dvc

fixture-inputs-push: $(TOOLS)/bin/ruff  ## Push changed fixture inputs (a new sample, new HMDA years) to the DVC remote
	$(DVC) add $(FIXTURES)/inputs
	$(AWS_ENV) $(DVC) push $(FIXTURES)/inputs.dvc
	@echo "Commit $(FIXTURES)/inputs.dvc"

fixture-hmda:  ## Pull the HMDA metro counts for the fairness bands into tests/fixtures/inputs/hmda_msa (a few GB streamed)
	@[ -x common/.venv/bin/python ] || $(PY) -m venv common/.venv
	common/.venv/bin/python -m pip install -q -e './common[dev]'
	common/.venv/bin/python $(FIXTURES)/pull_hmda.py 2024 2025 --out $(FIXTURES)/inputs/hmda_msa

api:  ## Run the API locally on :8000 (needs api/.env)
	cd api && .venv/bin/uvicorn loansight_api.main:app --reload --port 8000

app:  ## Run the Streamlit app locally on :8501 (needs app/.streamlit/secrets.toml)
	cd app && .venv/bin/streamlit run Home.py

tf-check:  ## terraform fmt and validate, without the backend
	cd infra && terraform fmt -check -recursive && terraform init -backend=false -input=false >/dev/null && terraform validate

clean:  ## Remove local virtualenvs and caches
	rm -rf $(TOOLS) */.venv .ruff_cache .pytest_cache */.pytest_cache
