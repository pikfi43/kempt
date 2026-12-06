"""Safety-isolated file deletion subsystem (Invariant I1).

CRITICAL ARCHITECTURAL BOUNDARY:
This module is the ONLY module in Kempt permitted to delete files.
All deletions require explicit user confirmation.
"""

from __future__ import annotations

import datetime
import os
import re
from pathlib import Path

from kempt.platform import Platform, get_platform


class PurgeSecurityViolation(PermissionError):
    """Raised when deletion is attempted without explicit user confirmation (Invariant I1)."""


def _is_reparse_or_junction(platform: Platform, path: Path) -> bool:
    """Checks whether path is a reparse point, junction, or symlink without traversing it (Invariant I11)."""
    try:
        if path.is_symlink():
            return True
        if hasattr(os.path, "isjunction") and os.path.isjunction(path):
            return True
        if hasattr(platform, "is_reparse_point") and platform.is_reparse_point(path):
            return True
        if hasattr(os, "lstat"):
            st = os.lstat(path)
            if getattr(st, "st_file_attributes", 0) & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
                return True
    except Exception:
        pass
    return False


def _validate_quarantine_confinement(
    quarantine_dir: Path | str, platform_inst: Platform | None = None
) -> Path:
    """Verifies that quarantine_dir is strictly confined and not a filesystem root, system folder, or reparse point."""
    raw = str(quarantine_dir).strip()
    if not raw:
        raise PurgeSecurityViolation(
            "Invariant I1 Violation: Quarantine directory cannot be empty."
        )

    raw_path = Path(raw)
    platform = platform_inst or get_platform()

    # Invariants I1 & I11: Reject quarantine if it is a reparse point or junction
    if _is_reparse_or_junction(platform, raw_path):
        raise PurgeSecurityViolation(
            f"Invariant I1/I11 Violation: Quarantine directory cannot be a reparse point or junction: '{quarantine_dir}'."
        )

    resolved = raw_path.resolve()
    if _is_reparse_or_junction(platform, resolved):
        raise PurgeSecurityViolation(
            f"Invariant I1/I11 Violation: Quarantine directory target cannot be a reparse point or junction: '{quarantine_dir}'."
        )

    norm = str(resolved).lower().replace("/", "\\")

    # Check filesystem root
    if (
        resolved == Path(resolved.anchor)
        or str(resolved) in ("/", "\\")
        or len(resolved.parts) <= 1
        or re.match(r"^[a-zA-Z]:[\\/]?$", norm)
    ):
        raise PurgeSecurityViolation(
            f"Invariant I1 Violation: Quarantine directory cannot be a filesystem root: '{quarantine_dir}'."
        )

    # Check volume system artifacts ($Recycle.Bin, System Volume Information)
    if re.match(
        r"^[a-zA-Z]:[\\/](\$recycle\.bin|system volume information)($|[\\/])",
        norm,
        re.IGNORECASE,
    ):
        raise PurgeSecurityViolation(
            f"Invariant I1 Violation: Quarantine directory cannot reside within protected volume artifact: '{quarantine_dir}'."
        )

    # Check Windows system folders
    system_protected = set()
    for env_k in ("WINDIR", "SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
        val = os.environ.get(env_k)
        if val:
            system_protected.add(str(Path(val).resolve()).lower())
    for fb in (r"c:\windows", r"c:\program files", r"c:\program files (x86)", r"c:\programdata"):
        system_protected.add(str(Path(fb).resolve()).lower())

    for sp in system_protected:
        if norm == sp or norm.startswith(sp + "\\"):
            raise PurgeSecurityViolation(
                f"Invariant I1 Violation: Quarantine directory resides within protected system folder: '{quarantine_dir}'."
            )

    return resolved


class PurgeManager:
    """Manages secure, confirmed file purges and quarantine cleanup."""

    def __init__(self, platform_inst: Platform | None = None) -> None:
        self.platform = platform_inst or get_platform()

    def purge_file(self, path: Path | str, confirmed: bool = False) -> None:
        """Deletes a single file after explicit user confirmation.

        Args:
            path: Target file path to delete.
            confirmed: Must be explicitly set to True. If False, raises PurgeSecurityViolation.

        Raises:
            PurgeSecurityViolation: If confirmed is not True (Invariant I1).
            FileNotFoundError: If file does not exist.
        """
        if confirmed is not True:
            raise PurgeSecurityViolation(
                f"Invariant I1 Violation: Deletion of '{path}' blocked because confirmed is False."
            )

        p = Path(path)
        self.platform.delete_file(p)

    def purge_empty_directory(self, path: Path | str, confirmed: bool = False) -> bool:
        """Removes an empty directory non-recursively (Spec §8.5, Invariant I1).

        Args:
            path: Target directory path to delete.
            confirmed: Must be explicitly set to True.

        Returns:
            True if removed, False otherwise.
        """
        if confirmed is not True:
            raise PurgeSecurityViolation(
                f"Invariant I1 Violation: Directory deletion of '{path}' blocked because confirmed is False."
            )

        p = Path(path)
        try:
            resolved = p.resolve()
        except Exception:
            return False

        if resolved == Path(resolved.anchor) or len(resolved.parts) <= 1:
            return False

        norm = str(resolved).lower().replace("/", "\\")
        for env_k in ("WINDIR", "SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
            val = os.environ.get(env_k)
            if val and norm.startswith(str(Path(val).resolve()).lower()):
                return False

        if hasattr(self.platform, "nodes"):
            k_p = self.platform._normalize_key(resolved)
            prefix = k_p.rstrip("\\") + "\\"
            has_children = any(k.startswith(prefix) for k in self.platform.nodes)
            if not has_children:
                self.platform.delete_empty_dir(p)
                return True
            return False

        if not p.exists() or not p.is_dir():
            return False

        try:
            with os.scandir(p) as it:
                if any(it):
                    return False
            self.platform.delete_empty_dir(p)
            return True
        except OSError:
            return False

    def purge_quarantine(
        self,
        quarantine_dir: Path | str,
        older_than_days: int = 3,
        confirmed: bool = False,
    ) -> int:
        """Purges expired files inside quarantine directory after confirmation.

        Args:
            quarantine_dir: Root path of quarantine directory.
            older_than_days: Retention threshold in days.
            confirmed: Must be explicitly set to True.

        Returns:
            Number of files purged.
        """
        if confirmed is not True:
            raise PurgeSecurityViolation(
                "Invariant I1 Violation: Quarantine purge blocked because confirmed is False."
            )

        q_path = _validate_quarantine_confinement(quarantine_dir, platform_inst=self.platform)
        if not q_path.exists() or not q_path.is_dir():
            return 0

        cutoff = datetime.datetime.now(datetime.UTC) - datetime.timedelta(
            days=older_than_days
        )
        cutoff_ts = cutoff.timestamp()
        purged_count = 0
        resolved_q = q_path.resolve()

        # Invariant I11: Walk without following directory junctions, symlinks, or reparse points
        for root, dirs, files in os.walk(q_path, topdown=True, followlinks=False):
            # Prune junctions and symlinks so os.walk does not descend into them
            safe_dirs: list[str] = []
            for d in dirs:
                dir_path = Path(root) / d
                if _is_reparse_or_junction(self.platform, dir_path):
                    continue
                safe_dirs.append(d)
            dirs[:] = safe_dirs

            for f in files:
                item = Path(root) / f

                # Skip reparse points or symlinks
                if _is_reparse_or_junction(self.platform, item):
                    continue

                # Boundary confinement check: resolved path MUST be relative to resolved quarantine root
                try:
                    resolved_item = item.resolve()
                    if not resolved_item.is_relative_to(resolved_q):
                        continue
                except (ValueError, OSError):
                    continue

                if item.is_file():
                    try:
                        stat = item.stat()
                        if stat.st_mtime < cutoff_ts:
                            self.platform.delete_file(item)
                            purged_count += 1
                    except Exception:
                        pass

        return purged_count
