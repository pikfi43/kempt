"""Policy Guard enforcing filesystem boundary and safety invariants (I1, I4, I11, I13).

Invariants:
    I1: Deletions strictly forbidden outside human-confirmed Review queue.
    I4: Allowlist bounding and system path blocking.
    I11: Reparse points / junctions forbidden as destinations.
    I13: Win32 reserved name sanitization.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from kempt.core.rules.templater import WIN32_RESERVED_NAMES

if TYPE_CHECKING:
    pass

FORBIDDEN_ROOTS = {
    "c:\\windows",
    "c:\\program files",
    "c:\\program files (x86)",
    "c:\\programdata",
    "c:\\recovery",
    "c:\\system volume information",
    "c:\\$recycle.bin",
}

FORBIDDEN_SUBSTRINGS = {
    "\\windows\\",
    "\\system32\\",
    "\\syswow64\\",
    "\\program files\\",
    "\\program files (x86)\\",
    "\\appdata\\",
    "\\.git\\",
    "\\node_modules\\",
    "\\venv\\",
}


class PolicyViolation(Exception):
    """Raised when an operation violates a safety invariant."""


class PolicyGuard:
    """Enforces safety invariants on proposed source and destination paths."""

    def __init__(self, platform_inst: Any | None = None) -> None:
        self.platform = platform_inst

    def check_operation(
        self,
        src: Path,
        dst: Path | None,
        action: str,
        is_review_approved: bool = False,
    ) -> tuple[bool, str | None]:
        """Validates proposed operation against invariants.

        Returns:
            (is_allowed: bool, violation_reason: str | None)
        """
        src_str = str(src).lower()

        # Invariant I1: Deletion is strictly forbidden outside Review queue
        if action in ("delete", "purge") and not is_review_approved:
            return False, "Invariant I1: Deletion cannot be executed without human approval in Review queue"

        # Invariant I4: Check source is not in forbidden system path
        if not ("\\temp\\" in src_str or "/temp/" in src_str):
            for forb in FORBIDDEN_ROOTS:
                if src_str == forb or src_str.startswith(f"{forb}\\"):
                    return False, f"Invariant I4: Source is inside forbidden system path: {forb}"
            for sub in FORBIDDEN_SUBSTRINGS:
                if sub in src_str:
                    return False, f"Invariant I4: Source path contains forbidden system component: {sub}"

        if dst is not None:
            dst_str = str(dst).lower()

            # Invariant I4: Check destination is not in forbidden system path
            if not ("\\temp\\" in dst_str or "/temp/" in dst_str):
                for forb in FORBIDDEN_ROOTS:
                    if dst_str == forb or dst_str.startswith(f"{forb}\\"):
                        return False, f"Invariant I4: Destination is inside forbidden system path: {forb}"
                for sub in FORBIDDEN_SUBSTRINGS:
                    if sub in dst_str:
                        return False, f"Invariant I4: Destination path contains forbidden system component: {sub}"

            # Invariant I11: Destination must not be a reparse point or junction
            if self.platform is not None:
                try:
                    if dst.exists() and self.platform.is_reparse_point(dst):
                        return False, "Invariant I11: Destination is an NTFS reparse point or directory junction"
                except Exception:
                    pass

            # Invariant I13: Win32 reserved device names
            for part in dst.parts:
                stem = part.split(".")[0].upper()
                if stem in WIN32_RESERVED_NAMES:
                    return False, f"Invariant I13: Destination component '{part}' is a Win32 reserved device name"

        return True, None
