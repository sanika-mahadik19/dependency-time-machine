#!/usr/bin/env bash
set -euo pipefail

MODE="${1:-}"
shift || true

case "$MODE" in
  install)
    if [[ ! -f /out/target-requirements.txt && ! -f /out/test-requirements.txt && ! -f /workspace/requirements.txt && ! -f /workspace/pyproject.toml && ! -f /workspace/setup.py && ! -f /workspace/setup.cfg ]]; then
      echo "No supported Python dependency manifest found in /workspace" >&2
      exit 64
    fi
    python -m venv /opt/target-venv
    /opt/target-venv/bin/pip install --no-cache-dir --prefer-binary pytest pytest-cov coverage pipdeptree
    if [[ -f /out/target-requirements.txt ]]; then
      /opt/target-venv/bin/pip install --no-cache-dir --prefer-binary -r /out/target-requirements.txt > /out/install.stdout.log 2> /out/install.stderr.log
    elif [[ -f /workspace/requirements.txt ]]; then
      /opt/target-venv/bin/pip install --no-cache-dir --prefer-binary -r /workspace/requirements.txt > /out/install.stdout.log 2> /out/install.stderr.log
    elif [[ -f /workspace/pyproject.toml ]]; then
      rm -rf /tmp/workspace-src
      cp -a /workspace /tmp/workspace-src
      /opt/target-venv/bin/pip install --no-cache-dir --prefer-binary /tmp/workspace-src > /out/install.stdout.log 2> /out/install.stderr.log
      rm -rf /tmp/workspace-src
    fi
    if [[ -f /out/test-requirements.txt ]]; then
      /opt/target-venv/bin/pip install --no-cache-dir --prefer-binary -r /out/test-requirements.txt >> /out/install.stdout.log 2>> /out/install.stderr.log
    fi
    if [[ -f /out/install-local-pkg ]]; then
      rm -rf /tmp/workspace-src
      cp -a /workspace /tmp/workspace-src
      /opt/target-venv/bin/pip install --no-cache-dir --no-deps --no-build-isolation /tmp/workspace-src >> /out/install.stdout.log 2>> /out/install.stderr.log || true
      rm -rf /tmp/workspace-src
    fi
    /opt/target-venv/bin/pip freeze > /out/pip-freeze.txt
    /opt/target-venv/bin/pipdeptree --json-tree > /out/pipdeptree.json || true
    ;;
  test)
    export COVERAGE_FILE=/tmp/.coverage
    export PYTHONPYCACHEPREFIX=/tmp/pycache
    COLLECTION_ARGS=()
    for ARG in "$@"; do
      case "$ARG" in
        --quiet|--verbose)
          ;;
        -*)
          if [[ "$ARG" =~ ^-q+$ || "$ARG" =~ ^-v+$ ]]; then
            continue
          fi
          COLLECTION_ARGS+=("$ARG")
          ;;
        *)
          COLLECTION_ARGS+=("$ARG")
          ;;
      esac
    done
    if [[ -d /workspace/src ]]; then
      export PYTHONPATH="/workspace:/workspace/src"
    else
      export PYTHONPATH="/workspace"
    fi
    /opt/target-venv/bin/python -m pytest --collect-only -q --no-cov \
      -o cache_dir=/tmp/pytest_cache "${COLLECTION_ARGS[@]}" \
      > /out/collected.txt 2>/dev/null || true
    set +e
    /opt/target-venv/bin/python -m pytest \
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
