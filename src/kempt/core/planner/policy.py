"""Policy Guard enforcing filesystem boundary and safety invariants (I1, I4, I11, I13).

Invariants:
    I1: Deletions forbidden outside human-confirmed Review queue.
    I4: Allowlist bounding and system path blocking.
    I11: Reparse points / junctions forbidden as destinations.
    I13: Win32 reserved name sanitization.
"""

from __future__ import annotations

import os
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any

from kempt.core.utils.naming import WIN32_RESERVED_NAMES

_STATIC_ROOTS = {
    "c:\\windows",
    "c:\\program files",
    "c:\\program files (x86)",
    "c:\\programdata",
    "c:\\recovery",
    "c:\\system volume information",
    "c:\\$recycle.bin",
}
_ROOT_ENV_VARS = ("SYSTEMROOT", "WINDIR", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "PROGRAMDATA")


def _system_roots() -> set[str]:
    """System roots on the real system drive, not only on C:."""
    roots = set(_STATIC_ROOTS)
    for name in _ROOT_ENV_VARS:
        value = os.environ.get(name)
        if value:
            roots.add(value.rstrip("\\/").lower())
    drive = os.environ.get("SYSTEMDRIVE", "").lower()
    if drive:
        roots.update(f"{drive}\\{tail}" for tail in ("recovery", "system volume information", "$recycle.bin"))
    return roots


FORBIDDEN_ROOTS = _system_roots()

FORBIDDEN_SUBSTRINGS = {
    "\\windows\\",
    "\\system32\\",
    "\\syswow64\\",
    "\\program files\\",
    "\\program files (x86)\\",
    "\\.git\\",
    "\\node_modules\\",
    "\\venv\\",
}

# AppData holds application state and is off limits, except the user's own TEMP folder,
# which only ever contains user-owned scratch files.
APPDATA_COMPONENT = "\\appdata\\"


def _user_temp_dir() -> str:
    return _resolved_dir(tempfile.gettempdir())


@lru_cache(maxsize=8)
def _resolved_dir(folder: str) -> str:
    return str(Path(folder).resolve()).lower().rstrip("\\") + "\\"


def system_path_violation(path: Path, role: str) -> str | None:
    """Returns a violation message if ``path`` lies inside a protected system location."""
    text = str(path).lower().replace("/", "\\")
    for forb in FORBIDDEN_ROOTS:
        if text == forb or text.startswith(f"{forb}\\"):
            return f"Invariant I4: {role} is inside forbidden system path: {forb}"
    for sub in FORBIDDEN_SUBSTRINGS:
        if sub in text:
            return f"Invariant I4: {role} path contains forbidden system component: {sub}"
    if APPDATA_COMPONENT in text and not text.startswith(_user_temp_dir()):
        return f"Invariant I4: {role} path contains forbidden system component: {APPDATA_COMPONENT}"
    return None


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
        folder_cache: dict[Path, bool] | None = None,
    ) -> tuple[bool, str | None]:
        """Validates proposed operation against invariants.

        Returns:
            (is_allowed: bool, violation_reason: str | None)
        """
        # Invariant I1: Deletion is forbidden outside Review queue
        if action in ("delete", "purge") and not is_review_approved:
            return False, "Invariant I1: Deletion cannot be executed without human approval in Review queue"

        # Invariant I4: system locations are always blocked, whatever folder names they contain
        if violation := system_path_violation(src, "Source"):
            return False, violation

        if dst is not None:
            # Invariant I4: system locations are always blocked
            if violation := system_path_violation(dst, "Destination"):
                return False, violation

            # Invariant I11: neither the destination nor any folder above it may be a link.
            # Fail-closed: a path whose attributes cannot be read is refused.
            if self.platform is not None:
                # A planner may remember folders it has already checked; the engine never does.
                for component in (dst, *dst.parents):
                    cacheable = folder_cache is not None and component != dst
                    if cacheable and component in folder_cache:  # type: ignore[operator]
                        is_link = folder_cache[component]  # type: ignore[index]
                    else:
                        try:
                            is_link = self.platform.path_exists(component) and self.platform.is_reparse_point(
                                component
                            )
                        except Exception as exc:
                            return False, f"Invariant I11: Cannot check '{component}' for links: {exc}"
                        if cacheable:
                            folder_cache[component] = is_link  # type: ignore[index]
                    if is_link:
                        return False, f"Invariant I11: '{component}' is an NTFS reparse point or directory junction"

            # Invariant I13: Win32 reserved device names
            for part in dst.parts:
                stem = part.split(".")[0].upper()
                if stem in WIN32_RESERVED_NAMES:
                    return False, f"Invariant I13: Destination component '{part}' is a Win32 reserved device name"

        return True, None
