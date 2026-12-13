"""AST-based invariant tests enforcing Invariant I1 (Purge Isolation) and I9 (Offline Core)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

FORBIDDEN_DELETION_CALLS = {"unlink", "rmdir", "rmtree"}
FORBIDDEN_NETWORK_MODULES = {
    "urllib",
    "requests",
    "httpx",
    "http",
    "socket",
    "socketserver",
    "aiohttp",
    "websockets",
    "ftplib",
    "smtplib",
    "poplib",
    "imaplib",
}

WHITELISTED_DELETION_FILES = {
    Path("src/kempt/core/tx/purge.py"),
    Path("src/kempt/platform/win32.py"),
    Path("src/kempt/platform/fake.py"),
    Path("src/kempt/core/config/loader.py"),
    Path("src/kempt/platform/doctor.py"),
    Path("src/kempt/platform/scheduler.py"),
    Path("src/kempt/platform/startup.py"),  # Removes only its own verified Windows startup shortcut.
    # Remove only Kempt's own PAUSE and CANCEL marker files.
    Path("src/kempt/gui/services/personal_service.py"),
    Path("src/kempt/gui/services/runner_service.py"),
}


class DeletionCallVisitor(ast.NodeVisitor):
    def __init__(self, rel_path: Path) -> None:
        self.rel_path = rel_path
        self.violations: list[str] = []

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        # Check method calls (e.g. path.unlink(), os.rmdir())
        if isinstance(func, ast.Attribute):
            if func.attr in FORBIDDEN_DELETION_CALLS:
                self.violations.append(f"{self.rel_path}:{node.lineno} calls '{func.attr}'")
            elif (
                func.attr == "remove" and isinstance(func.value, ast.Name) and func.value.id == "os"
            ):
                self.violations.append(f"{self.rel_path}:{node.lineno} calls 'os.remove'")
        # Check direct function calls (e.g. unlink(p), rmdir(p))
        elif isinstance(func, ast.Name) and func.id in FORBIDDEN_DELETION_CALLS:
            self.violations.append(f"{self.rel_path}:{node.lineno} calls '{func.id}'")
        self.generic_visit(node)


class ImportVisitor(ast.NodeVisitor):
    def __init__(self, rel_path: Path, forbidden_roots: set[str]) -> None:
        self.rel_path = rel_path
        self.forbidden_roots = forbidden_roots
        self.violations: list[str] = []

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            root_mod = alias.name.split(".")[0]
            if root_mod in self.forbidden_roots:
                self.violations.append(
                    f"{self.rel_path}:{node.lineno} imports forbidden '{alias.name}'"
                )
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.module:
            root_mod = node.module.split(".")[0]
            if root_mod in self.forbidden_roots:
                self.violations.append(
                    f"{self.rel_path}:{node.lineno} imports from forbidden '{node.module}'"
                )
        self.generic_visit(node)


@pytest.mark.unit
def test_invariant_i1_deletion_isolation_ast() -> None:
    """Invariant I1: Deletion primitives must NOT appear outside purge.py and platform primitives."""
    repo_root = Path(__file__).resolve().parent.parent.parent
    src_dir = repo_root / "src" / "kempt"

    all_violations: list[str] = []

    for py_file in src_dir.rglob("*.py"):
        rel_path = py_file.relative_to(repo_root)

        # Normalize relative path comparison
        rel_posix = rel_path.as_posix()
        is_whitelisted = any(rel_posix.endswith(w.as_posix()) for w in WHITELISTED_DELETION_FILES)

        if is_whitelisted:
            continue

        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            visitor = DeletionCallVisitor(rel_path=rel_path)
            visitor.visit(tree)
            all_violations.extend(visitor.violations)
        except SyntaxError as e:
            all_violations.append(f"Syntax error in {rel_path}: {e}")

    assert not all_violations, (
        "Invariant I1 Violation! Deletion calls found outside authorized modules:\n"
        + "\n".join(all_violations)
    )


@pytest.mark.unit
def test_invariant_i9_core_offline_ast() -> None:
    """Invariant I9: kempt.core must have zero network library imports."""
    repo_root = Path(__file__).resolve().parent.parent.parent
    core_dir = repo_root / "src" / "kempt" / "core"

    all_violations: list[str] = []

    for py_file in core_dir.rglob("*.py"):
        rel_path = py_file.relative_to(repo_root)
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            visitor = ImportVisitor(rel_path=rel_path, forbidden_roots=FORBIDDEN_NETWORK_MODULES)
            visitor.visit(tree)
            all_violations.extend(visitor.violations)
        except SyntaxError as e:
            all_violations.append(f"Syntax error in {rel_path}: {e}")

    assert not all_violations, (
        "Invariant I9 Violation! Network imports found in core:\n" + "\n".join(all_violations)
    )


@pytest.mark.unit
def test_no_unconfined_platform_delete_file_calls() -> None:
    """Invariant I1: delete_file method calls must reside within core/tx/purge.py."""
    repo_root = Path(__file__).resolve().parent.parent.parent
    src_dir = repo_root / "src"

    unauthorized: list[str] = []
    authorized_purge_calls: list[str] = []

    for py_path in src_dir.rglob("*.py"):
        rel_posix = py_path.relative_to(repo_root).as_posix()
        tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "delete_file"
            ):
                call_info = f"{rel_posix}:{node.lineno}"
                if rel_posix.endswith("core/tx/purge.py"):
                    authorized_purge_calls.append(call_info)
                else:
                    unauthorized.append(call_info)

    assert not unauthorized, (
        f"Found {len(unauthorized)} unauthorized 'delete_file' call(s) outside purge.py:\n"
        + "\n".join(unauthorized)
    )
    assert len(authorized_purge_calls) >= 1, (
        "Expected at least one authorized delete_file call in core/tx/purge.py"
    )



@pytest.mark.unit
def test_production_code_does_not_branch_on_the_fake_platform() -> None:
    """Core logic must be identical on Win32Platform and FakePlatform: no peeking at fake internals."""
    repo_root = Path(__file__).resolve().parent.parent.parent
    offenders = []
    for py_file in (repo_root / "src" / "kempt").rglob("*.py"):
        if py_file.name == "fake.py":
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in {"nodes", "_normalize_key"}:
                offenders.append(f"{py_file.relative_to(repo_root)}:{node.lineno} .{node.attr}")
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "hasattr"
                and len(node.args) == 2
                and isinstance(node.args[1], ast.Constant)
                and node.args[1].value in {"nodes", "_normalize_key"}
            ):
                offenders.append(f"{py_file.relative_to(repo_root)}:{node.lineno} hasattr(..., {node.args[1].value!r})")
    assert not offenders, "\n".join(offenders)
