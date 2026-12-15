from __future__ import annotations

import json
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

from app.sandbox_runner.docker_runner import run_in_hardened_sandbox

DOCKER_AVAILABLE = shutil.which("docker") is not None
SANDBOX_IMAGE = "dtm-python-sandbox:0.1.0"
EGRESS_NETWORK = "dtm_egress_internal"


def _docker_network_available(network: str) -> bool:
    if not DOCKER_AVAILABLE:
        return False
    result = subprocess.run(
        ["docker", "network", "inspect", network],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode == 0


@pytest.mark.skipif(not DOCKER_AVAILABLE, reason="Docker CLI not installed on host")
def test_sandbox_network_disabled_and_non_root() -> None:
    """Verify sandbox container enforces --network=none and non-root UID 10001."""
    proc = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--user",
            "10001:10001",
            "--cap-drop",
            "ALL",
            "--network",
            "none",
            "--entrypoint",
            "python",
            "dtm-python-sandbox:0.1.0",
            "-c",
            "import os, socket; assert os.geteuid() == 10001; "
            "s = socket.socket(); s.settimeout(1); s.connect(('1.1.1.1', 443))",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0


@pytest.mark.skipif(
    not DOCKER_AVAILABLE or not _docker_network_available(EGRESS_NETWORK),
    reason="Docker and the Compose egress network are required",
)
def test_install_network_uses_proxy_and_proxy_enforces_allowlist() -> None:
    """Verify direct egress is blocked and only allowlisted hosts pass through Tinyproxy."""
    network = subprocess.run(
        ["docker", "network", "inspect", EGRESS_NETWORK],
        capture_output=True,
        text=True,
        check=False,
    )
    assert network.returncode == 0, network.stderr
    attached_containers = json.loads(network.stdout)[0]["Containers"]
    assert len(attached_containers) == 1, (
        "The install network should have only the configured egress proxy attached"
    )

    script = """
import socket
import urllib.request

proxy = urllib.request.build_opener(
    urllib.request.ProxyHandler({
        "http": "http://egress-proxy:8888",
        "https": "http://egress-proxy:8888",
    })
)
assert proxy.open("https://pypi.org/simple/pip/", timeout=15).status == 200
try:
    proxy.open("https://example.com/", timeout=10)
except Exception as error:
    assert "403" in str(error) and "Filtered" in str(error), str(error)
else:
    raise AssertionError("Tinyproxy allowed an unlisted host")

direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
try:
    direct.open("https://1.1.1.1/", timeout=3)
except Exception:
    pass
else:
    raise AssertionError("The install network allowed direct internet access")
"""
    proc = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            EGRESS_NETWORK,
            "--entrypoint",
            "python",
            "-e",
            "HTTP_PROXY=http://egress-proxy:8888",
            "-e",
            "HTTPS_PROXY=http://egress-proxy:8888",
            SANDBOX_IMAGE,
            "-c",
            script,
        ],
        capture_output=True,
        text=True,
        timeout=45,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


@pytest.mark.skipif(
    not DOCKER_AVAILABLE or not _docker_network_available(EGRESS_NETWORK),
    reason="Docker and the Compose egress network are required",
)
def test_runner_retrieves_actual_pytest_results(tmp_path: Path) -> None:
    """Exercise the actual sandbox image and ensure its shared-volume result is returned."""
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    (worktree / "requirements.txt").write_text("packaging==24.2\n", encoding="utf-8")
    (worktree / "test_sample.py").write_text(
        "def test_sandbox_result_copy():\n    assert True\n",
        encoding="utf-8",
    )
    original_run_id = f"integration-{uuid.uuid4().hex[:8]}"

    result = run_in_hardened_sandbox(
        worktree,
        original_run_id,
        test_command="pytest -q",
    )

    assert result.run_id == original_run_id
    assert result.install_exit_code == 0, result.logs_excerpt
    assert result.test_exit_code == 0, result.logs_excerpt
    assert result.junit.total == 1
    assert result.collected_nodeids == ["test_sample.py::test_sandbox_result_copy"]
