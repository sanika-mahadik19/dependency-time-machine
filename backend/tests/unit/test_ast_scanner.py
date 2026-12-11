from __future__ import annotations

from pathlib import Path

from app.analyzers.api_compat import match_api_changes
from app.analyzers.ast_usage_scanner import scan_repository_usages

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "repos"


def test_ast_scanner_and_curated_match_on_pydantic_fixture() -> None:
    repo = FIXTURES_DIR / "fixture_pydantic_break"
    usages = scan_repository_usages(repo, known_packages={"pydantic"})
    symbols = {u.symbol_path for u in usages}
    assert "pydantic.BaseSettings" in symbols
    assert "pydantic.BaseModel.dict" in symbols

    usage_dicts = [
        {
            "package_name": u.package_name,
            "file_path": u.file_path,
            "line_number": u.line_number,
            "symbol_path": u.symbol_path,
            "snippet": u.snippet,
        }
        for u in usages
    ]
    matches = match_api_changes(usage_dicts, "pydantic", "1.10.15", "2.8.2")
    matched_syms = {m["change"].symbol_path for m in matches}
    assert "pydantic.BaseSettings" in matched_syms
    assert "pydantic.BaseModel.dict" in matched_syms


def test_clean_patch_has_zero_curated_breakages() -> None:
    repo = FIXTURES_DIR / "fixture_clean_patch"
    usages = scan_repository_usages(repo, known_packages={"requests"})
    usage_dicts = [
        {
            "package_name": u.package_name,
            "file_path": u.file_path,
            "line_number": u.line_number,
            "symbol_path": u.symbol_path,
            "snippet": u.snippet,
        }
        for u in usages
    ]
    matches = match_api_changes(usage_dicts, "requests", "2.31.0", "2.32.3")
    assert matches == []
