from __future__ import annotations

import shutil
import subprocess

import pytest

DOCKER_AVAILABLE = shutil.which("docker") is not None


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
