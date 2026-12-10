# Common tasks. Each component installs into its own <component>/.venv, created on first use.
PY ?= python3.11
TOOLS := .venv-dev
COMPONENTS := common risk api app pipeline ai
PRESENT := $(foreach c,$(COMPONENTS),$(if $(wildcard $(c)/pyproject.toml $(c)/requirements-dev.txt $(c)/requirements.txt),$(c)))

.PHONY: help setup lint format links test test-repo $(addprefix test-,$(COMPONENTS)) fixture-hmda api app tf-check clean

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

SAMPLE_DIR ?= $(HOME)/fannie_raw

fixture-hmda:  ## Pull the HMDA metro counts the fixture's fairness bands need into SAMPLE_DIR/hmda_msa (a few GB streamed)
	@[ -x common/.venv/bin/python ] || $(PY) -m venv common/.venv
	common/.venv/bin/python -m pip install -q -e './common[dev]'
	common/.venv/bin/python tests/fixtures/pull_hmda.py 2024 2025 --out "$(SAMPLE_DIR)/hmda_msa"

api:  ## Run the API locally on :8000 (needs api/.env)
	cd api && .venv/bin/uvicorn loansight_api.main:app --reload --port 8000

app:  ## Run the Streamlit app locally on :8501 (needs app/.streamlit/secrets.toml)
	cd app && .venv/bin/streamlit run Home.py

tf-check:  ## terraform fmt and validate, without the backend
	cd infra && terraform fmt -check -recursive && terraform init -backend=false -input=false >/dev/null && terraform validate

clean:  ## Remove local virtualenvs and caches
	rm -rf $(TOOLS) */.venv .ruff_cache .pytest_cache */.pytest_cache
