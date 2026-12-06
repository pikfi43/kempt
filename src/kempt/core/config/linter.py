"""Multi-level configuration linter verifying schema, safety boundaries, and routing loops."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from kempt.core.models.config import KemptConfig

Severity = Literal["ERROR", "WARN", "INFO"]

SYSTEM_VOLUME_ARTIFACT_REGEX = re.compile(
    r"^[a-zA-Z]:[\\/](\$recycle\.bin|system volume information)($|[\\/])",
    re.IGNORECASE,
)


def get_system_protected_dirs() -> set[str]:
    """Returns lowercased normalized system directory prefixes from environment and defaults."""
    dirs: set[str] = set()
    for env_k in ("WINDIR", "SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
        val = os.environ.get(env_k)
        if val:
            dirs.add(val.strip().lower().replace("/", "\\"))
    # Always include standard fallbacks
    for fb in (r"c:\windows", r"c:\program files", r"c:\program files (x86)", r"c:\programdata"):
        dirs.add(fb.lower().replace("/", "\\"))
    return dirs


SYSTEM_PROTECTED_DIR_PATTERNS = [
    r"c:\windows",
    r"c:\program files",
    r"c:\program files (x86)",
    r"c:\programdata",
    r"c:\system volume information",
    r"c:\$recycle.bin",
]

FORBIDDEN_DIR_NAMES = {
    ".git",
    ".svn",
    ".hg",
    "venv",
    ".venv",
    "virtualenv",
    "node_modules",
    "__pycache__",
}


@dataclass(frozen=True, slots=True)
class LintIssue:
    severity: Severity
    code: str
    message: str
    context: str = ""
    remediation: str | None = None


@dataclass(frozen=True, slots=True)
class LintResult:
    issues: list[LintIssue] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        """Returns True if there are zero ERROR level issues."""
        return not any(i.severity == "ERROR" for i in self.issues)

    @property
    def errors(self) -> list[LintIssue]:
        return [i for i in self.issues if i.severity == "ERROR"]

    @property
    def warnings(self) -> list[LintIssue]:
        return [i for i in self.issues if i.severity == "WARN"]


class ConfigLinter:
    """Performs comprehensive validation across all loaded configuration files."""

    def __init__(self, config: KemptConfig) -> None:
        self.config = config

    def lint_all(self, check_filesystem: bool = True) -> LintResult:
        """Runs all levels of validation and aggregates issues."""
        issues: list[LintIssue] = []

        issues.extend(self._lint_duplicate_ids())
        issues.extend(self._lint_relative_paths())
        issues.extend(self._lint_safety_boundaries())
        issues.extend(self._lint_loops_and_conflicts())
        issues.extend(self._lint_job_references())
        issues.extend(self._lint_extension_conflicts())

        if check_filesystem:
            issues.extend(self._lint_filesystem_existence())

        return LintResult(issues=issues)

    def _lint_relative_paths(self) -> list[LintIssue]:
        """Warns if configured source or destination paths are relative rather than absolute."""
        issues: list[LintIssue] = []

        for s in self.config.sources_cfg.sources:
            raw_p = Path(os.path.expandvars(s.path.strip()))
            if not raw_p.is_absolute():
                issues.append(
                    LintIssue(
                        severity="WARN",
                        code="WARNING_RELATIVE_PATH",
                        message=f"Source '{s.id}' uses a relative path: '{s.path}'. It will resolve against the current working directory.",
                        context=f"sources.toml: id='{s.id}', path='{s.path}'",
                        remediation="Specify an absolute path (e.g. 'C:\\Data\\...') or use environment variables like '%USERPROFILE%\\...'",
                    )
                )

        for d in self.config.destinations_cfg.destinations:
            raw_p = Path(os.path.expandvars(d.root.strip()))
            if not raw_p.is_absolute():
                issues.append(
                    LintIssue(
                        severity="WARN",
                        code="WARNING_RELATIVE_PATH",
                        message=f"Destination '{d.id}' uses a relative path: '{d.root}'. It will resolve against the current working directory.",
                        context=f"destinations.toml: id='{d.id}', root='{d.root}'",
                        remediation="Specify an absolute path (e.g. 'D:\\Archive\\...') or use environment variables like '%USERPROFILE%\\...'",
                    )
                )

        return issues

    def _lint_duplicate_ids(self) -> list[LintIssue]:
        issues: list[LintIssue] = []

        # Check duplicate sources
        seen_src = set()
        for s in self.config.sources_cfg.sources:
            if s.id in seen_src:
                issues.append(
                    LintIssue(
                        severity="ERROR",
                        code="CONFIG_DUPLICATE_SOURCE_ID",
                        message=f"Duplicate source ID: '{s.id}'",
                        context=f"sources.toml: id='{s.id}'",
                        remediation="Ensure every source has a unique identifier",
                    )
                )
            seen_src.add(s.id)

        # Check duplicate destinations
        seen_dst = set()
        for d in self.config.destinations_cfg.destinations:
            if d.id in seen_dst:
                issues.append(
                    LintIssue(
                        severity="ERROR",
                        code="CONFIG_DUPLICATE_DEST_ID",
                        message=f"Duplicate destination ID: '{d.id}'",
                        context=f"destinations.toml: id='{d.id}'",
                        remediation="Ensure every destination has a unique identifier",
                    )
                )
            seen_dst.add(d.id)

        # Check duplicate jobs
        seen_job = set()
        for j in self.config.jobs_cfg.jobs:
            if j.id in seen_job:
                issues.append(
                    LintIssue(
                        severity="ERROR",
                        code="CONFIG_DUPLICATE_JOB_ID",
                        message=f"Duplicate job ID: '{j.id}'",
                        context=f"jobs.toml: id='{j.id}'",
                        remediation="Ensure every job has a unique identifier",
                    )
                )
            seen_job.add(j.id)

        return issues

    def _lint_safety_boundaries(self) -> list[LintIssue]:
        """Enforces Invariant I4 & I5: system paths and protected paths are strictly forbidden."""
        issues: list[LintIssue] = []
        appdata_roaming = os.environ.get("APPDATA", "").lower()
        appdata_local = os.environ.get("LOCALAPPDATA", "").lower()
        temp_dir = os.environ.get("TEMP", "").lower()
        tmp_dir = os.environ.get("TMP", "").lower()

        # Build list of protected prefixes
        custom_protected = [p.lower() for p in self.config.global_cfg.safety.protected_paths]
        system_protected_dirs = get_system_protected_dirs()

        def is_temp(p: str) -> bool:
            return (
                (bool(temp_dir) and (p == temp_dir or p.startswith(temp_dir + "\\")))
                or (bool(tmp_dir) and (p == tmp_dir or p.startswith(tmp_dir + "\\")))
                or "\\temp\\" in p
                or p.endswith("\\temp")
            )

        def check_path_forbidden(p_str: str, target_desc: str) -> None:
            norm = p_str.lower().replace("/", "\\")

            # Always forbid Kempt internal state directories
            if (
                "\\kempt\\config" in norm
                or "\\kempt\\db" in norm
                or "\\kempt\\.history" in norm
            ):
                issues.append(
                    LintIssue(
                        severity="ERROR",
                        code="SAFETY_KEMPT_INTERNAL_PATH",
                        message=f"{target_desc} resides within Kempt internal state directory: '{p_str}'",
                        context=p_str,
                        remediation="Do not target Kempt internal configuration or database folders",
                    )
                )
                return

            # Check multi-drive volume artifacts ($Recycle.Bin, System Volume Information)
            if SYSTEM_VOLUME_ARTIFACT_REGEX.match(norm):
                issues.append(
                    LintIssue(
                        severity="ERROR",
                        code="SAFETY_PROTECTED_SYSTEM_PATH",
                        message=f"{target_desc} resides within protected volume artifact: '{p_str}'",
                        context=p_str,
                        remediation="Do not configure $Recycle.Bin or System Volume Information as source or destination (Invariant I4/I5)",
                    )
                )
                return

            # Check dynamically resolved Windows system directories and fallbacks
            for sys_dir in system_protected_dirs:
                if norm == sys_dir or norm.startswith(sys_dir + "\\"):
                    issues.append(
                        LintIssue(
                            severity="ERROR",
                            code="SAFETY_PROTECTED_SYSTEM_PATH",
                            message=f"{target_desc} resides within protected system directory: '{p_str}'",
                            context=p_str,
                            remediation="Do not configure Windows system folders as source or destination (Invariant I4/I5)",
                        )
                    )
                    return

            # Check AppData (exclude temporary scratch directories)
            if not is_temp(norm) and (
                (
                    appdata_roaming
                    and (norm == appdata_roaming or norm.startswith(appdata_roaming + "\\"))
                )
                or (
                    appdata_local
                    and (norm == appdata_local or norm.startswith(appdata_local + "\\"))
                )
            ):
                issues.append(
                    LintIssue(
                        severity="ERROR",
                        code="SAFETY_PROTECTED_APPDATA_PATH",
                        message=f"{target_desc} resides within AppData application directory: '{p_str}'",
                        context=p_str,
                        remediation="Select personal user folders (Documents, Downloads, Desktop) instead of AppData",
                    )
                )
                return

            # Check forbidden directory components (.git, venv, etc.)
            parts = {part.lower() for part in Path(p_str).parts}
            forbidden_found = parts.intersection(FORBIDDEN_DIR_NAMES)
            if forbidden_found:
                issues.append(
                    LintIssue(
                        severity="ERROR",
                        code="SAFETY_FORBIDDEN_COMPONENT",
                        message=f"{target_desc} contains restricted folder name {forbidden_found}: '{p_str}'",
                        context=p_str,
                        remediation="Exclude code repositories (.git) and virtualenvs (venv) from organization paths",
                    )
                )
                return

            # Check user custom protected paths
            for cp in custom_protected:
                if norm == cp or norm.startswith(cp + "\\"):
                    issues.append(
                        LintIssue(
                            severity="ERROR",
                            code="SAFETY_CUSTOM_PROTECTED_PATH",
                            message=f"{target_desc} is within configured protected_paths: '{p_str}'",
                            context=p_str,
                            remediation="Path is blocked by safety.protected_paths in global.toml",
                        )
                    )
                    return

        for s in self.config.sources_cfg.sources:
            check_path_forbidden(s.path, f"Source '{s.id}'")

        for d in self.config.destinations_cfg.destinations:
            check_path_forbidden(d.root, f"Destination '{d.id}'")

        return issues

    def _lint_loops_and_conflicts(self) -> list[LintIssue]:
        """Detects cyclic re-sorting loops where destinations overlap with sources."""
        issues: list[LintIssue] = []

        for s in self.config.sources_cfg.sources:
            s_path = s.resolved_path
            for d in self.config.destinations_cfg.destinations:
                d_path = d.resolved_root

                # Direct identity
                if s_path == d_path:
                    issues.append(
                        LintIssue(
                            severity="ERROR",
                            code="LOOP_IDENTICAL_SOURCE_DEST",
                            message=f"Re-sorting loop: destination '{d.id}' has identical path to source '{s.id}': '{s_path}'",
                            context=f"source={s.id}, dest={d.id}",
                            remediation="Ensure destination project roots are separate from monitored source folders",
                        )
                    )
                    continue

                # Destination inside source with recursive scan
                try:
                    if d_path.is_relative_to(s_path):
                        if s.recursive:
                            issues.append(
                                LintIssue(
                                    severity="ERROR",
                                    code="LOOP_DEST_INSIDE_RECURSIVE_SOURCE",
                                    message=f"Re-sorting loop: destination '{d.id}' is inside recursive source '{s.id}': '{d_path}' is child of '{s_path}'",
                                    context=f"source={s.id}, dest={d.id}",
                                    remediation="Move destination root outside recursive source directory or set recursive = false",
                                )
                            )
                        else:
                            issues.append(
                                LintIssue(
                                    severity="WARN",
                                    code="WARN_DEST_INSIDE_SOURCE",
                                    message=f"Destination '{d.id}' is inside non-recursive source '{s.id}'",
                                    context=f"source={s.id}, dest={d.id}",
                                )
                            )
                except ValueError:
                    pass

                # Source inside destination
                try:
                    if s_path.is_relative_to(d_path):
                        issues.append(
                            LintIssue(
                                severity="WARN",
                                code="WARN_SOURCE_INSIDE_DEST",
                                message=f"Source '{s.id}' ({s_path}) is inside destination '{d.id}' ({d_path})",
                                context=f"source={s.id}, dest={d.id}",
                            )
                        )
                except ValueError:
                    pass

        return issues

    def _lint_job_references(self) -> list[LintIssue]:
        """Verifies that jobs reference valid sources."""
        issues: list[LintIssue] = []
        known_sources = {s.id for s in self.config.sources_cfg.sources}

        for j in self.config.jobs_cfg.jobs:
            for s_id in j.sources:
                if s_id not in known_sources:
                    issues.append(
                        LintIssue(
                            severity="ERROR",
                            code="JOB_UNDEFINED_SOURCE_REF",
                            message=f"Job '{j.id}' references undefined source: '{s_id}'",
                            context=f"jobs.toml: job='{j.id}'",
                            remediation=f"Define source '{s_id}' in sources.toml or update job sources",
                        )
                    )

        return issues

    def _lint_extension_conflicts(self) -> list[LintIssue]:
        """Verifies that destinations don't have overlapping allowed and denied extensions."""
        issues: list[LintIssue] = []

        for d in self.config.destinations_cfg.destinations:
            overlap = set(d.allowed_ext).intersection(set(d.denied_ext))
            if overlap:
                issues.append(
                    LintIssue(
                        severity="ERROR",
                        code="DEST_EXTENSION_CONFLICT",
                        message=f"Destination '{d.id}' contains conflicting extensions in allowed_ext and denied_ext: {sorted(overlap)}",
                        context=f"destinations.toml: dest='{d.id}'",
                        remediation="Remove conflicting extensions from either allowed_ext or denied_ext",
                    )
                )

        return issues

    def _lint_filesystem_existence(self) -> list[LintIssue]:
        """Checks whether configured paths currently exist on disk."""
        issues: list[LintIssue] = []

        for s in self.config.sources_cfg.sources:
            if not s.resolved_path.exists():
                issues.append(
                    LintIssue(
                        severity="WARN",
                        code="FS_SOURCE_PATH_MISSING",
                        message=f"Source directory does not exist on disk: '{s.path}'",
                        context=f"source='{s.id}'",
                        remediation="Create folder or verify volume is connected",
                    )
                )

        for d in self.config.destinations_cfg.destinations:
            if not d.resolved_root.exists():
                issues.append(
                    LintIssue(
                        severity="INFO",
                        code="FS_DEST_PATH_MISSING",
                        message=f"Destination directory does not exist yet (will be created): '{d.root}'",
                        context=f"destination='{d.id}'",
                    )
                )

        return issues
