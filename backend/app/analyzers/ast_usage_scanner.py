from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

from packaging.utils import canonicalize_name

# Map Python import module names to PyPI distribution names where they differ
IMPORT_TO_DIST: dict[str, str] = {
    "PIL": "pillow",
    "bs4": "beautifulsoup4",
    "cv2": "opencv-python",
    "yaml": "pyyaml",
    "sklearn": "scikit-learn",
    "dotenv": "python-dotenv",
    "jose": "python-jose",
    "jwt": "pyjwt",
    "dateutil": "python-dateutil",
    "pydantic_settings": "pydantic-settings",
    "attr": "attrs",
    "Crypto": "pycryptodome",
    "git": "gitpython",
    "MySQLdb": "mysqlclient",
    "fitz": "pymupdf",
    "pkg_resources": "setuptools",
}

SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", "node_modules", "build", "dist", ".pytest_cache"}


@dataclass(frozen=True)
class ExtractedApiUsage:
    """A single AST-extracted third-party API import, call, attribute, or inheritance usage."""

    package_name: str
    file_path: str
    line_number: int
    col_offset: int
    symbol_path: str
    usage_kind: str
    snippet: str


def _dist_name_for_module(top_module: str) -> str:
    if top_module in IMPORT_TO_DIST:
        return IMPORT_TO_DIST[top_module]
    return canonicalize_name(top_module)


def _resolve_expr_chain(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _resolve_expr_chain(node.value)
        if parent:
            return f"{parent}.{node.attr}"
    return None


def scan_python_file(
    file_path: Path,
    repo_root: Path,
    known_packages: set[str] | None = None,
) -> list[ExtractedApiUsage]:
    """Parse a single `.py` file with `ast` and extract third-party symbol usages."""
    try:
        source = file_path.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(source, filename=str(file_path))
    except SyntaxError:
        return []

    lines = source.splitlines()
    rel_path = file_path.resolve().relative_to(repo_root.resolve()).as_posix()

    alias_to_symbol: dict[str, str] = {}
    usages: list[ExtractedApiUsage] = []

    def _snippet(lineno: int) -> str:
        if 1 <= lineno <= len(lines):
            return lines[lineno - 1].strip()[:400]
        return ""

    def _record_if_tracked(
        full_symbol: str,
        lineno: int,
        col: int,
        kind: str,
    ) -> None:
        top_mod = full_symbol.split(".", 1)[0]
        pkg = _dist_name_for_module(top_mod)
        if known_packages is not None and pkg not in known_packages:
            return
        usages.append(
            ExtractedApiUsage(
                package_name=pkg,
                file_path=rel_path,
                line_number=lineno,
                col_offset=col,
                symbol_path=full_symbol,
                usage_kind=kind,
                snippet=_snippet(lineno),
            )
        )

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                local = alias.asname or alias.name.split(".", 1)[0]
                alias_to_symbol[local] = alias.name
                _record_if_tracked(alias.name, node.lineno, node.col_offset, "import")
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            for alias in node.names:
                if alias.name == "*":
                    full = f"{node.module}.*"
                else:
                    full = f"{node.module}.{alias.name}"
                    local = alias.asname or alias.name
                    alias_to_symbol[local] = full
                _record_if_tracked(full, node.lineno, node.col_offset, "from_import")

    # Second pass resolves calls, attributes, and class bases using gathered import aliases
    class UsageVisitor(ast.NodeVisitor):
        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            for base in node.bases:
                chain = _resolve_expr_chain(base)
                if chain:
                    parts = chain.split(".", 1)
                    if parts[0] in alias_to_symbol:
                        base_sym = alias_to_symbol[parts[0]]
                        full = f"{base_sym}.{parts[1]}" if len(parts) > 1 else base_sym
                        _record_if_tracked(full, node.lineno, node.col_offset, "inherit")
            self.generic_visit(node)

        def visit_Call(self, node: ast.Call) -> None:
            chain = _resolve_expr_chain(node.func)
            if chain:
                parts = chain.split(".", 1)
                if parts[0] in alias_to_symbol:
                    sym = alias_to_symbol[parts[0]]
                    full = f"{sym}.{parts[1]}" if len(parts) > 1 else sym
                    _record_if_tracked(full, node.lineno, node.col_offset, "call")
                elif isinstance(node.func, ast.Attribute) and node.func.attr in {
                    "dict",
                    "json",
                    "parse_obj",
                    "parse_raw",
                    "schema",
                    "copy",
                    "update_forward_refs",
                    "from_orm",
                }:
                    # Common Pydantic v1 instance method names attached to imported BaseModel files
                    for pkg_sym in alias_to_symbol.values():
                        if pkg_sym.startswith("pydantic"):
                            _record_if_tracked(
                                f"pydantic.BaseModel.{node.func.attr}",
                                node.lineno,
                                node.col_offset,
                                "call",
                            )
                            break
            self.generic_visit(node)

        def visit_Attribute(self, node: ast.Attribute) -> None:
            chain = _resolve_expr_chain(node)
            if chain:
                parts = chain.split(".", 1)
                if parts[0] in alias_to_symbol:
                    sym = alias_to_symbol[parts[0]]
                    full = f"{sym}.{parts[1]}" if len(parts) > 1 else sym
                    _record_if_tracked(full, node.lineno, node.col_offset, "attribute")
            self.generic_visit(node)

    UsageVisitor().visit(tree)
    return usages


def scan_repository_usages(
    repo_root: Path,
    known_packages: set[str] | None = None,
) -> list[ExtractedApiUsage]:
    """Recursively scan all `.py` files in a repository for third-party API usages."""
    all_usages: list[ExtractedApiUsage] = []
    for path in sorted(repo_root.rglob("*.py")):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        all_usages.extend(scan_python_file(path, repo_root, known_packages))
    return all_usages
