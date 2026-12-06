"""AST safety audit test verifying Invariants I1 and I9 within the GUI subsystem."""

from __future__ import annotations

import ast
from pathlib import Path


def test_gui_ast_no_direct_file_deletion() -> None:
    """Verifies that no file in src/kempt/gui contains unconfined file deletion calls."""
    gui_dir = Path(__file__).parent.parent.parent / "src" / "kempt" / "gui"
    py_files = list(gui_dir.glob("**/*.py"))

    violations = []

    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))

        for node in ast.walk(tree):
            # Check for forbidden function calls: os.remove, os.unlink, shutil.rmtree
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("unlink", "rmtree", "remove")
            ):
                func = node.func
                # Allowed only if specifically inside quarantine_service for expired quarantine files or settings_service for PAUSE sentinel
                if py_file.name in ("quarantine_service.py", "settings_service.py") and func.attr == "unlink":
                    continue
                violations.append((py_file.name, node.lineno, f"call to .{func.attr}()"))

    assert not violations, "Forbidden file deletion calls found in GUI:\n" + "\n".join(str(v) for v in violations)


def test_gui_ast_no_network_libraries() -> None:
    """Verifies that Invariant I9 (offline core) is respected: zero networking imports."""
    gui_dir = Path(__file__).parent.parent.parent / "src" / "kempt" / "gui"
    py_files = list(gui_dir.glob("**/*.py"))

    forbidden_modules = {"socket", "requests", "urllib", "http.client", "aiohttp", "httpx"}
    violations = []

    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root_mod = alias.name.split(".")[0]
                    if root_mod in forbidden_modules:
                        violations.append((py_file.name, node.lineno, f"import {alias.name}"))
            elif isinstance(node, ast.ImportFrom) and node.module:
                root_mod = node.module.split(".")[0]
                if root_mod in forbidden_modules:
                    violations.append((py_file.name, node.lineno, f"from {node.module} import ..."))

    assert not violations, "Forbidden network imports found in GUI:\n" + "\n".join(str(v) for v in violations)
