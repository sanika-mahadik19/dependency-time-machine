from __future__ import annotations

from pathlib import Path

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
