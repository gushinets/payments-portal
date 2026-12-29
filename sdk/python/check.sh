#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../.."
# Rebuild the local package even when only its Python sources changed.
uv run --no-build --isolated --locked --no-editable --refresh-package payments-portal-sdk --project sdk/python --python 3.12 \
  python -m pytest -c sdk/python/pyproject.toml sdk/python/tests

sdk_version=$(uv run --no-build --no-project --python 3.12 python -c \
  'import tomllib; print(tomllib.load(open("sdk/python/pyproject.toml", "rb"))["project"]["version"])')
out=$(mktemp -d)
trap 'rm -rf -- "$out"' EXIT
uv build --no-sources --wheel --out-dir "$out" sdk/python
cp sdk/python/examples/sign_in.py "$out/"
(
  cd "$out"
  sha256sum ./*.whl
  uv venv --python 3.12 clean
  uv pip install --no-build --python clean/bin/python ./*.whl
  uv pip check --python clean/bin/python
  clean/bin/python -I sign_in.py "$sdk_version"
  if clean/bin/python -I sign_in.py 0.0.0; then
    echo "The example accepted the wrong installed version" >&2
    exit 1
  fi
)
