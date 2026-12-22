from __future__ import annotations

from pathlib import Path

import pytest

from app.analyzers.manifest_parser import parse_repository_manifests


def test_parse_requirements_and_nested_includes(tmp_path: Path) -> None:
    (tmp_path / "base.txt").write_text("requests==2.31.0 # http client\npydantic>=1.10,<2.0\n")
    (tmp_path / "requirements.txt").write_text(
        "-r base.txt\nfastapi[all]==0.110.0\n-r ../../outside.txt\n"
    )

    result = parse_repository_manifests(tmp_path)
    names = {r.name: r for r in result.requirements}
    assert "requests" in names
    assert names["requests"].specifier == "==2.31.0"
    assert "pydantic" in names
    assert "fastapi" in names
    assert names["fastapi"].extras == ("all",)
    assert any("Blocked requirements include" in w for w in result.warnings)
    assert "requirements.txt" in result.manifest_hashes
    assert "base.txt" in result.manifest_hashes


def test_parse_pyproject_pep621_and_poetry(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        """
[project]
name = "sample-app"
version = "0.1.0"
dependencies = [
  "SQLAlchemy>=2.0,<2.1",
  "urllib3==1.26.18; python_version < '3.13'",
]

[project.optional-dependencies]
dev = ["pytest>=8.0"]

[tool.poetry.dependencies]
python = "^3.12"
httpx = "^0.27.0"
"""
    )

    from packaging.specifiers import SpecifierSet

    result = parse_repository_manifests(tmp_path)
    req_map = {r.name: r for r in result.requirements}
    assert SpecifierSet(req_map["sqlalchemy"].specifier) == SpecifierSet(">=2.0,<2.1")
    assert req_map["urllib3"].marker is not None
    assert req_map["pytest"].is_optional is True
    assert req_map["httpx"].specifier == ">=0.27.0,<0.28.0"
    assert "python" not in req_map


def test_poetry_caret_and_tilde_preserve_prerelease_bounds(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.poetry.dependencies]
python = "^3.12"
caret-pre = "^0.0.3rc1"
tilde-pre = "~1.2.3rc1"
invalid-caret = "^not-a-version"
unsupported = 7
"""
    )

    result = parse_repository_manifests(tmp_path)
    parsed = {requirement.name: requirement for requirement in result.requirements}

    assert parsed["caret-pre"].specifier == ">=0.0.3rc1,<0.0.4"
    assert parsed["tilde-pre"].specifier == ">=1.2.3rc1,<1.3.0"
    assert parsed["invalid-caret"].specifier == "^not-a-version"
    assert any("unsupported Poetry dependency" in warning for warning in result.warnings)


def test_parse_constraint_includes_and_direct_url_without_resolving_it(tmp_path: Path) -> None:
    (tmp_path / "constraints.txt").write_text("urllib3<3\n")
    (tmp_path / "requirements.txt").write_text(
        "-c constraints.txt\n"
        "sample-vcs @ git+https://github.com/acme/sample.git@main\n"
    )

    result = parse_repository_manifests(tmp_path)
    parsed = {requirement.name: requirement for requirement in result.requirements}

    assert parsed["urllib3"].is_constraint is True
    assert parsed["sample-vcs"].url == "git+https://github.com/acme/sample.git@main"
    assert parsed["sample-vcs"].specifier == ""


def test_missing_requirements_include_is_reported(tmp_path: Path) -> None:
    (tmp_path / "requirements.txt").write_text(
        "-r missing.txt\nrequests==2.31.0\n"
    )

    result = parse_repository_manifests(tmp_path)

    assert any("missing.txt" in warning and "not found" in warning for warning in result.warnings)


def test_oversized_manifest_is_reported_without_reading_it(
    tmp_path: Path,
    monkeypatch,
) -> None:
    from app.analyzers import manifest_parser

    requirements_file = tmp_path / "requirements.txt"
    requirements_file.write_text("requests==2.31.0\n")
    monkeypatch.setattr(manifest_parser, "MAX_MANIFEST_BYTES", 1)

    result = parse_repository_manifests(tmp_path)

    assert result.requirements == []
    assert any("parser limit" in warning for warning in result.warnings)


def test_parse_poetry_and_uv_lockfiles(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.poetry.dependencies]
python = "^3.12"
root = "^1.0"
"""
    )
    (tmp_path / "poetry.lock").write_text(
        """
[[package]]
name = "root"
version = "1.2.0"
python-versions = ">=3.12"

[package.dependencies]
child = { version = ">=2,<3", optional = true }

[package.extras]
docs = ["child (>=2,<3)"]

[[package]]
name = "child"
version = "2.5.0"
python-versions = ">=3.10"
"""
    )

    poetry_result = parse_repository_manifests(tmp_path)
    assert {package.name for package in poetry_result.locked_packages} == {"root", "child"}
    root = next(package for package in poetry_result.locked_packages if package.name == "root")
    assert root.version == "1.2.0"
    assert root.dependencies[0].name == "child"
    assert root.dependencies[0].specifier == ">=2,<3"
    assert root.dependencies[0].optional_extras == ("docs",)
    assert "poetry.lock" in poetry_result.manifest_hashes

    (tmp_path / "poetry.lock").unlink()
    (tmp_path / "uv.lock").write_text(
        """
version = 1
requires-python = ">=3.12"

[[package]]
name = "root"
version = "1.2.0"

[package.metadata]
requires-python = ">=3.12"
requires-dist = ["child>=2,<3; python_version >= '3.12'"]

[[package]]
name = "child"
version = "2.5.0"

[package.metadata]
requires-dist = []
"""
    )
    uv_result = parse_repository_manifests(tmp_path)
    uv_root = next(package for package in uv_result.locked_packages if package.name == "root")
    assert uv_root.dependencies[0].name == "child"
    from packaging.markers import Marker

    assert Marker(uv_root.dependencies[0].marker) == Marker("python_version >= '3.12'")
    assert "uv.lock" in uv_result.manifest_hashes


def test_uv_lock_preserves_package_resolution_markers(tmp_path: Path) -> None:
    (tmp_path / "uv.lock").write_text(
        """
version = 1
requires-python = ">=3.12"

[[package]]
name = "shared"
version = "1.0"
resolution-markers = "python_full_version < '3.13'"

[[package]]
name = "shared"
version = "2.0"
resolution-markers = "python_full_version >= '3.13'"
"""
    )

    result = parse_repository_manifests(tmp_path)
    packages = {package.version: package for package in result.locked_packages}

    assert packages["1.0"].resolution_markers == ("python_full_version < '3.13'",)
    assert packages["2.0"].resolution_markers == ("python_full_version >= '3.13'",)


def test_poetry_lock_without_dependency_version_is_reported(tmp_path: Path) -> None:
    (tmp_path / "poetry.lock").write_text(
        """
[[package]]
name = "root"
version = "1.0"

[package.dependencies]
child = {}
"""
    )

    result = parse_repository_manifests(tmp_path)

    assert any("has no version" in warning for warning in result.warnings)


def test_reports_unsupported_manifest_and_empty_repository(tmp_path: Path) -> None:
    (tmp_path / "Pipfile.lock").write_text("{}")
    result = parse_repository_manifests(tmp_path)
    assert result.unsupported_manifests == ["pipfile.lock"]

    empty = parse_repository_manifests(tmp_path / "empty")
    assert empty.unsupported_manifests == ["No supported Python dependency manifest found"]


@pytest.mark.parametrize("filename", ["Pipfile", "pipfile", "PIPFILE"])
def test_detects_pipfile_case_insensitively(tmp_path: Path, filename: str) -> None:
    (tmp_path / filename).write_text("[[source]]\nurl = \"https://pypi.org/simple\"\n")

    result = parse_repository_manifests(tmp_path)

    assert result.unsupported_manifests == ["pipfile"]


@pytest.mark.parametrize("filename", ["Pipfile.lock", "pipfile.lock", "PIPFILE.LOCK"])
def test_detects_pipfile_lock_case_insensitively(tmp_path: Path, filename: str) -> None:
    (tmp_path / filename).write_text("{}")

    result = parse_repository_manifests(tmp_path)

    assert result.unsupported_manifests == ["pipfile.lock"]


def test_setup_cfg_tool_configuration_is_not_reported_as_dependency_manifest(tmp_path: Path) -> None:
    (tmp_path / "setup.cfg").write_text(
        """
[tool:pytest]
addopts = -q

[flake8]
max-line-length = 100

[coverage:run]
source = app
"""
    )
    (tmp_path / "requirements.txt").write_text("requests>=2\n")

    result = parse_repository_manifests(tmp_path)

    assert "setup.cfg" not in result.unsupported_manifests
    assert "requests" in {requirement.name for requirement in result.requirements}


def test_setup_cfg_static_dependency_configuration_is_parsed(tmp_path: Path) -> None:
    (tmp_path / "setup.cfg").write_text(
        """
[options]
python_requires = >=3.10
install_requires =
    requests>=2

[options.extras_require]
dev =
    pytest>=8
"""
    )

    result = parse_repository_manifests(tmp_path)

    assert "setup.cfg" not in result.unsupported_manifests
    assert result.requires_python == ">=3.10"
    reqs = {r.name: r for r in result.requirements}
    assert reqs["requests"].specifier == ">=2"
    assert reqs["requests"].is_optional is False
    assert reqs["pytest"].is_optional is True
    assert reqs["pytest"].dependency_group == "dev"


def test_setup_cfg_dependency_links_and_dynamic_setup_py_are_unsupported(tmp_path: Path) -> None:
    (tmp_path / "setup.cfg").write_text(
        """
[options]
dependency_links =
    https://example.invalid/custom.whl
"""
    )
    (tmp_path / "setup.py").write_text(
        """
from setuptools import setup
with open("requirements.txt") as fh:
    reqs = fh.read().splitlines()
setup(name="dyn", install_requires=reqs)
"""
    )

    result = parse_repository_manifests(tmp_path)

    assert "setup.cfg" in result.unsupported_manifests
    assert "setup.py" in result.unsupported_manifests


def test_shim_setup_py_and_editable_self_in_dev_reqs_do_not_warn(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        """
[project]
name = "requests"
dependencies = ["urllib3>=1.26,<3"]
[project.optional-dependencies]
socks = ["PySocks>=1.5.6"]
"""
    )
    (tmp_path / "setup.py").write_text(
        """
from setuptools import setup
setup()
"""
    )
    (tmp_path / "requirements-dev.txt").write_text("-e .[socks]\npytest>=8\n")

    result = parse_repository_manifests(tmp_path)

    assert result.warnings == []
    assert result.unsupported_manifests == []
    assert [r.name for r in result.requirements if not r.is_optional] == ["urllib3"]
