#!/usr/bin/env bash
set -euo pipefail

MODE="${1:-}"
shift || true

case "$MODE" in
  install)
    python -m venv /opt/target-venv
    /opt/target-venv/bin/pip install --no-cache-dir --prefer-binary pytest pytest-cov coverage pipdeptree
    if [[ -f /out/target-requirements.txt ]]; then
      /opt/target-venv/bin/pip install --no-cache-dir --prefer-binary -r /out/target-requirements.txt > /out/install.stdout.log 2> /out/install.stderr.log
    elif [[ -f /workspace/requirements.txt ]]; then
      /opt/target-venv/bin/pip install --no-cache-dir --prefer-binary -r /workspace/requirements.txt > /out/install.stdout.log 2> /out/install.stderr.log
    elif [[ -f /workspace/pyproject.toml ]]; then
      /opt/target-venv/bin/pip install --no-cache-dir --prefer-binary /workspace > /out/install.stdout.log 2> /out/install.stderr.log
    fi
    /opt/target-venv/bin/pip freeze > /out/pip-freeze.txt
    /opt/target-venv/bin/pipdeptree --json-tree > /out/pipdeptree.json || true
    ;;
  test)
    /opt/target-venv/bin/python -m pytest --collect-only -q -o cache_dir=/tmp/pytest_cache > /out/collected.txt 2>/dev/null || true
    set +e
    PYTHONPATH=/workspace /opt/target-venv/bin/python -m pytest \
      --junitxml=/out/junit.xml \
      --cov=/workspace \
      --cov-report=json:/out/coverage.json \
      -o cache_dir=/tmp/pytest_cache \
      "$@" > /out/stdout.log 2> /out/stderr.log
    EXIT_CODE=$?
    set -e
    echo "$EXIT_CODE" > /out/exit_code.txt
    exit "$EXIT_CODE"
    ;;
  *)
    echo "Unknown sandbox mode: $MODE" >&2
    exit 64
    ;;
esac
