"""The only place in the core that removes anything from disk (Invariant I1).

Kempt never deletes user files. What it removes:
* its own CANCEL-<token> marker files (runner);
* category folders that a rollback has emptied (only if empty, never recursively).

Every call needs ``confirmed=True``. The AST test ``test_invariants_ast`` checks that no other
core module calls a deletion primitive.
"""

from __future__ import annotations

import os
from pathlib import Path

from kempt.platform import Platform, get_platform


class PurgeSecurityViolation(PermissionError):
    """Raised when deletion is attempted without explicit confirmation (Invariant I1)."""


_PROTECTED_ENV_ROOTS = ("WINDIR", "SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData")


class PurgeManager:
    """Confirmed, non-recursive removal of Kempt's own files and emptied folders."""

    def __init__(self, platform_inst: Platform | None = None) -> None:
        self.platform = platform_inst or get_platform()

    def purge_file(self, path: Path | str, confirmed: bool = False) -> None:
        """Deletes a single file.

        Raises:
            PurgeSecurityViolation: If confirmed is not True (Invariant I1).
            FileNotFoundError: If the file does not exist.
        """
        if confirmed is not True:
            raise PurgeSecurityViolation(
                f"Invariant I1 Violation: Deletion of '{path}' blocked because confirmed is False."
            )
        self.platform.delete_file(Path(path))

    def purge_empty_directory(self, path: Path | str, confirmed: bool = False) -> bool:
        """Removes a directory only if it is empty; returns True if it is gone afterwards."""
        if confirmed is not True:
            raise PurgeSecurityViolation(
                f"Invariant I1 Violation: Directory deletion of '{path}' blocked because confirmed is False."
            )
        p = Path(path)
        if not self.platform.path_exists(p) or self.platform.is_reparse_point(p):
            return False
        resolved = p.resolve()
        if resolved == Path(resolved.anchor):
            return False
        norm = str(resolved).lower()
        for env_k in _PROTECTED_ENV_ROOTS:
            val = os.environ.get(env_k)
            if val and norm.startswith(str(Path(val).resolve()).lower()):
                return False
        # The platform refuses to remove a non-empty directory (RemoveDirectoryW semantics).
        self.platform.delete_empty_dir(p)
        return not self.platform.path_exists(p)
