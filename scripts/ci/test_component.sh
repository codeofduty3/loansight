#!/usr/bin/env bash
# Install one component with its dev dependencies and run its tests.
#   scripts/ci/test_component.sh <component>      e.g. api, risk, common, app, pipeline, ai
# In CI it installs into the job's Python. Locally it uses <component>/.venv (created on first run),
# so components with different pins never share an environment.
set -euo pipefail

comp="${1:?usage: test_component.sh <component>}"
root="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$root"
[ -d "$comp" ] || { echo "no such component: $comp" >&2; exit 2; }

if [ -z "${CI:-}" ] && [ -z "${VIRTUAL_ENV:-}" ]; then
  py="${PYTHON:-python3.11}"
  [ -x "$comp/.venv/bin/python" ] || "$py" -m venv "$comp/.venv"
  # shellcheck disable=SC1091
  source "$comp/.venv/bin/activate"
fi
python -m pip install -q --upgrade pip

if [ -f "$comp/pyproject.toml" ]; then
  args=()
  # Install the repo's own packages a component depends on from the repo, not from PyPI:
  # common (the shared schemas), and ai (the agents, which the API runs).
  for pkg in common ai; do
    if [ "$comp" != "$pkg" ] && grep -q "\"loansight-$pkg" "$comp/pyproject.toml"; then
      args+=(-e "./$pkg")
    fi
  done
  python -m pip install -q ${args[@]+"${args[@]}"} -e "./$comp[dev]"
elif [ -f "$comp/requirements-dev.txt" ]; then
  python -m pip install -q -r "$comp/requirements-dev.txt"
elif [ -f "$comp/requirements.txt" ]; then
  python -m pip install -q -r "$comp/requirements.txt" pytest
else
  echo "$comp has no pyproject.toml or requirements file" >&2; exit 2
fi

cd "$comp"
# Exit code 5 means no tests were collected; every component must have tests, so that fails too.
python -m pytest -q
