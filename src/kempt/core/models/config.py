"""Pydantic v2 configuration models for Kempt TOML files."""

from __future__ import annotations

import colorsys
import hashlib
import os
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

DURATION_REGEX = re.compile(r"^(\d+)\s*([smhdw])$", re.IGNORECASE)

DURATION_MULTIPLIERS = {
    "s": 1,
    "m": 60,
    "h": 3600,
    "d": 86400,
    "w": 604800,
}


def parse_duration_seconds(value: str | int) -> int:
    """Parses duration strings like '30s', '30m', '20h', '3d', '2w' to integer seconds."""
    if isinstance(value, int):
        if value < 0:
            raise ValueError(f"Duration cannot be negative: {value}")
        return value

    val_str = str(value).strip()
    if val_str.isdigit():
        return int(val_str)

    match = DURATION_REGEX.match(val_str)
    if not match:
        raise ValueError(
            f"Invalid duration format: '{value}'. Expected format like '30s', '30m', '2h', '3d'."
        )

    amount, unit = match.groups()
    return int(amount) * DURATION_MULTIPLIERS[unit.lower()]


def normalize_win_path(path_str: str) -> Path:
    """Expands Windows environment variables and normalizes path separators."""
    expanded = os.path.expandvars(path_str.strip())
    return Path(expanded).expanduser().resolve()


class BaseConfigModel(BaseModel):
    """Base model enforcing strict configuration rules: no extra fields, stripped strings."""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        validate_assignment=True,
        populate_by_name=True,
    )


# -----------------------------------------------------------------------------
# Global Configuration Models
# -----------------------------------------------------------------------------


class GeneralSettings(BaseConfigModel):
    """General operational parameters."""

    min_file_age: str = Field(
        default="30m", description="Minimum age of file before inspection/move"
    )
    quarantine_retention: str = Field(
        default="3d", description="Retention time for files in quarantine"
    )
    quarantine_max_gb: float = Field(
        default=20.0,
        gt=0,
        description="Max disk space for quarantine before pause",
    )
    min_free_gb: float = Field(
        default=5.0,
        gt=0,
        description="Minimum free disk space required on destination",
    )
    timezone: str = Field(default="UTC", description="Display timezone for GUI and reports")
    tag_to_category: dict[str, str] = Field(
        default_factory=lambda: {
            "screenshot": "screens",
            "log": "logs",
            "crash_dump": "logs",
            "backup": "backups",
            "installer": "installers",
            "firmware": "firmware",
            "ml_model": "models",
            "archive_project": "builds",
            "study_doc": "documents",
        },
        description="Mapping of detector tags to category folder names",
    )

    @field_validator("min_file_age", "quarantine_retention")
    @classmethod
    def validate_duration(cls, v: str) -> str:
        parse_duration_seconds(v)
        return v

    @property
    def min_file_age_seconds(self) -> int:
        return parse_duration_seconds(self.min_file_age)

    @property
    def quarantine_retention_seconds(self) -> int:
        return parse_duration_seconds(self.quarantine_retention)


class SafetySettings(BaseConfigModel):
    """Safety invariants and circuit breaker settings."""

    protected_paths: list[str] = Field(
        default_factory=list,
        description="Additional absolute paths blocked from source and destination operations",
    )
    circuit_breaker_window: int = Field(
        default=20,
        ge=5,
        le=100,
        description="Rolling window size of decisions",
    )
    circuit_breaker_max_error_rate: float = Field(
        default=0.05,
        ge=0.01,
        le=0.50,
        description="Max error/rollback fraction tripping rule demotion to review",
    )
    quarantine_path: str = Field(
        default="",
        description="Global quarantine root override. If empty, uses <source_root>/.kempt/quarantine",
    )

    @field_validator("protected_paths")
    @classmethod
    def normalize_protected(cls, v: list[str]) -> list[str]:
        return [str(normalize_win_path(p)) for p in v]


class ResourceSettings(BaseConfigModel):
    """Hardware resource limits and execution priorities."""

    io_profile: Literal["ssd", "hdd"] = Field(
        default="ssd",
        description="I/O profile: hdd enforces sequential scans",
    )
    hash_threads: int = Field(
        default=4,
        ge=1,
        le=16,
        description="Max worker threads for BLAKE3 hashing",
    )
    onnx_threads: int = Field(default=2, ge=1, le=8, description="Worker threads for ONNX runtime")
    memory_cap_mb: int = Field(
        default=4096,
        ge=512,
        description="Memory cap in MB for background execution",
    )
    n_gpu_layers: int = Field(
        default=0,
        ge=0,
        description="GPU offload layers for SLM (default 0 for CPU)",
    )


class UISettings(BaseConfigModel):
    """GUI appearance settings conforming to corporate palette."""

    theme: Literal["dark", "light"] = Field(default="dark", description="Visual theme")
    accent: str = Field(
        default="#D97706",
        description="Warm amber accent color. Zero neon/blue/purple permitted.",
    )
    notifications_enabled: bool = Field(
        default=True,
        description="Enable Windows toast notifications via winotify",
    )
    quiet_during_fullscreen: bool = Field(
        default=True,
        description="Suppress toast notifications during gaming/presentations",
    )

    @field_validator("accent")
    @classmethod
    def validate_accent_color(cls, v: str) -> str:
        color = v.strip().upper()
        if not re.match(r"^#[0-9A-F]{6}$", color):
            raise ValueError(f"Invalid hex color format: {v}")

        # RGB in [0.0, 1.0]
        r = int(color[1:3], 16) / 255.0
        g = int(color[3:5], 16) / 255.0
        b = int(color[5:7], 16) / 255.0

        h, s, v_val = colorsys.rgb_to_hsv(r, g, b)
        h_deg = h * 360.0

        # Enforce corporate visual specification §11.1:
        # Strictly forbid blue hues (180° <= Hue <= 260°)
        if 180.0 <= h_deg <= 260.0 and s > 0.15:
            raise ValueError(
                f"Forbidden color hue: blue shades ({h_deg:.1f}°) violate visual specification §11.1."
            )

        # Strictly forbid purple / violet / magenta / indigo hues (260° < Hue <= 330°)
        if 260.0 < h_deg <= 330.0 and s > 0.15:
            raise ValueError(
                f"Forbidden color hue: purple/violet/magenta/indigo shades ({h_deg:.1f}°) violate visual specification §11.1."
            )

        # Forbid neon colors: high saturation (S >= 0.70) and high brightness (V >= 0.70) outside warm amber/orange
        is_warm_amber = 20.0 <= h_deg <= 50.0
        if s >= 0.70 and v_val >= 0.70 and not is_warm_amber:
            raise ValueError(
                f"Forbidden color: high saturation/brightness neon hue ({h_deg:.1f}°, S={s:.2f}, V={v_val:.2f}) violates visual specification §11.1."
            )

        # Only permit delicate warm amber/terracotta/gold accents (Hue 20°-50°) or neutral tones (Saturation <= 0.15)
        if not (s <= 0.15 or is_warm_amber):
            raise ValueError(
                f"Forbidden color hue: accent must be a delicate warm amber/terracotta/gold (Hue 20°-50°) or neutral tone (Saturation <= 0.15), got {h_deg:.1f}°."
            )

        return color


class LoggingSettings(BaseConfigModel):
    """Diagnostic logging settings."""

    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = Field(default="INFO")
    log_dir: str = Field(
        default="",
        description="Log directory override (default: %LOCALAPPDATA%/Kempt/logs)",
    )
    retention_days: int = Field(default=30, ge=1, le=365)


class GlobalConfig(BaseConfigModel):
    """Root model for global.toml."""

    general: GeneralSettings = Field(default_factory=GeneralSettings)
    safety: SafetySettings = Field(default_factory=SafetySettings)
    resources: ResourceSettings = Field(default_factory=ResourceSettings)
    ui: UISettings = Field(default_factory=UISettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)


# -----------------------------------------------------------------------------
# Sources Configuration Models
# -----------------------------------------------------------------------------


class SourceConfig(BaseConfigModel):
    """Configuration for a monitored source directory."""

    id: str = Field(
        ...,
        pattern=r"^[a-zA-Z0-9_\-]+$",
        description="Unique source identifier",
    )
    path: str = Field(
        ...,
        description="Filesystem directory path (supports %USERPROFILE%, %APPDATA%)",
    )
    recursive: bool = Field(default=False, description="Scan subfolders recursively")
    exclude: list[str] = Field(
        default_factory=lambda: [
            "*.crdownload",
            "*.part",
            "*.tmp",
            "desktop.ini",
            "Thumbs.db",
        ],
        description="Glob patterns to ignore",
    )
    include: list[str] = Field(
        default_factory=lambda: ["*"], description="Glob patterns to include"
    )
    skip_shortcuts: bool = Field(default=True, description="Skip .lnk Windows shortcut files")
    skip_hidden: bool = Field(default=True, description="Skip files with FILE_ATTRIBUTE_HIDDEN")
    skip_system: bool = Field(default=True, description="Skip files with FILE_ATTRIBUTE_SYSTEM")
    min_file_age: str | None = Field(
        default=None, description="Optional override of global min_file_age"
    )
    enabled: bool = Field(
        default=True,
        description="Enable or disable source without removing config",
    )

    @field_validator("path")
    @classmethod
    def validate_and_normalize_path(cls, v: str) -> str:
        expanded = os.path.expandvars(v.strip())
        p = Path(expanded).expanduser()
        if p.is_absolute():
            return str(p.resolve())
        return str(p)

    @field_validator("min_file_age")
    @classmethod
    def validate_min_age(cls, v: str | None) -> str | None:
        if v is not None:
            parse_duration_seconds(v)
        return v

    @property
    def resolved_path(self) -> Path:
        return Path(self.path).resolve()


class SourcesConfig(BaseConfigModel):
    """Root model for sources.toml."""

    sources: list[SourceConfig] = Field(default_factory=list)


# -----------------------------------------------------------------------------
# Destinations Configuration Models
# -----------------------------------------------------------------------------

CollisionPolicy = Literal["increment", "review", "skip", "dedupe"]


class DestinationConfig(BaseConfigModel):
    """Configuration for an allowed destination project or storage root."""

    id: str = Field(
        ...,
        pattern=r"^[a-zA-Z0-9_\-]+$",
        description="Unique destination / project ID",
    )
    root: str = Field(
        ...,
        description="Root destination path (must be an allowlist boundary)",
    )
    description: str = Field(default="", description="Human-readable project description")
    keywords: list[str] = Field(
        default_factory=list,
        description="Keywords used by L2/L3 classifier profiles",
    )
    examples_from: list[str] = Field(
        default_factory=list,
        description="Directories containing positive examples for centroid training",
    )
    routes: dict[str, str] = Field(
        default_factory=dict,
        description="Category to subpath template mapping, e.g. {'logs': 'Logs/{yyyy-mm}'}",
    )
    default_route: str = Field(
        default="_Unsorted/{yyyy-mm}",
        description="Fallback subpath template when detector category is not mapped",
    )
    allowed_ext: list[str] = Field(
        default_factory=list,
        description="Allowed file extensions (e.g. ['.pdf', '.docx']). Empty allows all non-denied.",
    )
    denied_ext: list[str] = Field(
        default_factory=list,
        description="Strictly denied file extensions (e.g. ['.exe', '.dll'])",
    )
    on_collision: CollisionPolicy = Field(
        default="increment",
        description="Action when target exists: increment, review, skip, dedupe",
    )
    enabled: bool = Field(default=True, description="Enable or disable destination")

    @field_validator("root")
    @classmethod
    def validate_and_normalize_root(cls, v: str) -> str:
        expanded = os.path.expandvars(v.strip())
        p = Path(expanded).expanduser()
        if p.is_absolute():
            return str(p.resolve())
        return str(p)

    @field_validator("examples_from")
    @classmethod
    def normalize_example_paths(cls, v: list[str]) -> list[str]:
        return [str(normalize_win_path(p)) for p in v]

    @field_validator("allowed_ext", "denied_ext")
    @classmethod
    def normalize_extensions(cls, v: list[str]) -> list[str]:
        res = []
        for ext in v:
            e = ext.strip().lower()
            if not e.startswith("."):
                e = f".{e}"
            res.append(e)
        return res

    @property
    def resolved_root(self) -> Path:
        return Path(self.root).resolve()


class DestinationsConfig(BaseConfigModel):
    """Root model for destinations.toml."""

    destinations: list[DestinationConfig] = Field(default_factory=list)


# -----------------------------------------------------------------------------
# Jobs Configuration Models
# -----------------------------------------------------------------------------

JobMode = Literal["dry-run", "shadow", "review", "auto"]
ScheduleKind = Literal["daily", "weekly", "interval", "manual"]


class ScheduleConfig(BaseConfigModel):
    """Schedule definition mapping to Windows Task Scheduler COM triggers."""

    kind: ScheduleKind = Field(default="daily", description="Schedule trigger type")
    at: str = Field(
        default="19:30",
        description="Time string HH:MM for daily/weekly triggers",
    )
    days_of_week: list[str] = Field(
        default_factory=list,
        description="Days of week for weekly schedule: mon, tue...",
    )
    interval: str | None = Field(
        default=None,
        description="Interval duration string (e.g. '4h') if kind='interval'",
    )
    min_interval: str = Field(
        default="20h",
        description="Minimum duration before next run can execute (--if-due)",
    )
    catch_up: bool = Field(
        default=True, description="Windows Task Scheduler StartWhenAvailable flag"
    )

    @field_validator("at")
    @classmethod
    def validate_time(cls, v: str) -> str:
        if v:
            parts = v.strip().split(":")
            if len(parts) != 2 or not all(p.isdigit() for p in parts):
                raise ValueError(f"Invalid time format: '{v}'. Expected 'HH:MM'.")
            h, m = int(parts[0]), int(parts[1])
            if not (0 <= h <= 23 and 0 <= m <= 59):
                raise ValueError(f"Time out of range: '{v}'.")
        return v

    @field_validator("interval", "min_interval")
    @classmethod
    def validate_intervals(cls, v: str | None) -> str | None:
        if v is not None:
            parse_duration_seconds(v)
        return v

    @property
    def min_interval_seconds(self) -> int:
        return parse_duration_seconds(self.min_interval)


class SystemConditionsConfig(BaseConfigModel):
    """Host preconditions evaluated before job execution starts."""

    on_ac: bool = Field(
        default=True,
        description="Require AC power (not running on battery)",
    )
    idle_minutes: int = Field(default=3, ge=0, description="Require user inactivity for N minutes")
    skip_fullscreen: bool = Field(
        default=True,
        description="Postpone run if fullscreen application is active",
    )
    skip_if_running: list[str] = Field(
        default_factory=list,
        description="Process executable names that postpone execution",
    )


class JobLimitsConfig(BaseConfigModel):
    """Circuit breaker fuses (Invariant I6): exceeding triggers fail-closed demotion to Review."""

    max_files: int = Field(default=300, gt=0, description="Max files processed in a single run")
    max_gb: float = Field(
        default=40.0,
        gt=0,
        description="Max total gigabytes moved in a single run",
    )
    max_fraction: float = Field(
        default=0.5,
        gt=0,
        le=1.0,
        description="Max fraction of total files in source allowed to be moved",
    )
    time_budget: str = Field(
        default="20m",
        description="Max run time before graceful pause between transactions",
    )
    max_errors: int = Field(
        default=10, ge=1, description="Max consecutive errors before aborting run"
    )

    @field_validator("time_budget")
    @classmethod
    def validate_budget(cls, v: str) -> str:
        parse_duration_seconds(v)
        return v

    @property
    def time_budget_seconds(self) -> int:
        return parse_duration_seconds(self.time_budget)


class MLFlagsConfig(BaseConfigModel):
    """Toggles for trainable L2 (kNN) and L3 (SLM) decision layers."""

    l2: bool = Field(default=True, description="Enable L2 kNN embedding classifier")
    l3: bool = Field(default=False, description="Enable L3 quantized SLM model (review-only)")


class JobConfig(BaseConfigModel):
    """Complete definition of an organization task."""

    id: str = Field(..., pattern=r"^[a-zA-Z0-9_\-]+$", description="Unique job ID")
    sources: list[str] = Field(
        ..., min_length=1, description="List of source IDs defined in sources.toml"
    )
    rules: list[str] = Field(
        default_factory=lambda: ["*"],
        description="Rule IDs to evaluate ('*' for all)",
    )
    mode: JobMode = Field(
        default="auto", description="Execution mode: dry-run, shadow, review, auto"
    )
    schedule: ScheduleConfig = Field(default_factory=ScheduleConfig)
    conditions: SystemConditionsConfig = Field(default_factory=SystemConditionsConfig)
    limits: JobLimitsConfig = Field(default_factory=JobLimitsConfig)
    ml: MLFlagsConfig = Field(default_factory=MLFlagsConfig)
    enabled: bool = Field(default=True, description="Enable or disable job")


class JobsConfig(BaseConfigModel):
    """Root model for jobs.toml."""

    jobs: list[JobConfig] = Field(default_factory=list)


# -----------------------------------------------------------------------------
# Scenarios Configuration Models
# -----------------------------------------------------------------------------


class ScenarioTriggerConfig(BaseConfigModel):
    """Conditions that dynamically trigger scenario activation."""

    process_running: list[str] = Field(
        default_factory=list,
        description="Activate when any of these processes are running",
    )
    battery_only: bool = Field(default=False, description="Activate when machine runs on battery")
    manual: bool = Field(
        default=False,
        description="Activate only when toggled manually in GUI or CLI",
    )


class ScenarioEffectConfig(BaseConfigModel):
    """Modifications applied when scenario is active."""

    skip_jobs: list[str] = Field(default_factory=list, description="Job IDs to skip completely")
    force_mode: JobMode | None = Field(default=None, description="Force execution mode override")
    override_limits: JobLimitsConfig | None = Field(
        default=None, description="Tighter limits override"
    )
    priority_boost: dict[str, int] = Field(
        default_factory=dict,
        description="Destination ID to priority boost mapping",
    )


class ScenarioConfig(BaseConfigModel):
    """Dynamic operational profile."""

    id: str = Field(..., pattern=r"^[a-zA-Z0-9_\-]+$", description="Unique scenario ID")
    description: str = Field(default="", description="Description of the scenario")
    activate_when: ScenarioTriggerConfig = Field(default_factory=ScenarioTriggerConfig)
    effect: ScenarioEffectConfig = Field(default_factory=ScenarioEffectConfig)
    enabled: bool = Field(default=True)


class ScenariosConfig(BaseConfigModel):
    """Root model for scenarios.toml."""

    scenarios: list[ScenarioConfig] = Field(default_factory=list)


# -----------------------------------------------------------------------------
# Rules & Detectors Models
# -----------------------------------------------------------------------------

RuleMode = Literal["auto", "review", "shadow", "off"]
RuleAction = Literal[
    "move",
    "route_to_project",
    "rename",
    "archive",
    "tag_only",
    "leave",
    "review",
]


class ActionConfig(BaseConfigModel):
    """Action definition for matched rule."""

    action: RuleAction = Field(default="move")
    to: str | None = Field(default=None, description="Destination path template")
    dir: str | None = Field(default=None, description="Target directory for archive action")
    name: str | None = Field(default=None, description="Archive or rename template")
    format: Literal["zip", "7z"] = Field(default="zip")
    on_collision: CollisionPolicy = Field(default="increment")
    retire_sources: bool = Field(
        default=True,
        description="Move sources to quarantine after archiving",
    )


class RuleConfig(BaseConfigModel):
    """Single sorting rule model."""

    id: str = Field(..., pattern=r"^[a-zA-Z0-9_\-]+$")
    priority: int = Field(default=100, ge=0, le=1000)
    mode: RuleMode = Field(default="auto")
    terminal: bool = Field(
        default=True,
        description="Stop evaluating subsequent rules if matched",
    )
    unit: Literal["file", "folder"] = Field(default="file")
    when: dict[str, Any] = Field(
        ...,
        description="Canonical condition tree: {all: [...]} or {any: [...]}",
    )
    then: ActionConfig = Field(default_factory=ActionConfig)
    enabled: bool = Field(default=True)
    note: str = Field(default="")


class DetectorConfig(BaseConfigModel):
    """Single detector rule definition."""

    id: str = Field(..., pattern=r"^[a-zA-Z0-9_\-]+$")
    tag: str = Field(..., pattern=r"^[a-zA-Z0-9_:\-]+$")
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    description: str = Field(default="")
    when: dict[str, Any] = Field(...)


class DetectorPackConfig(BaseConfigModel):
    """Modular pack of detectors."""

    id: str = Field(...)
    name: str = Field(default="")
    version: str = Field(default="1.0.0")
    detectors: list[DetectorConfig] = Field(default_factory=list)
    enabled: bool = Field(default=True)


# -----------------------------------------------------------------------------
# Root Unified Configuration Container
# -----------------------------------------------------------------------------


class KemptConfig(BaseConfigModel):
    """Aggregate configuration state loaded from all TOML files."""

    global_cfg: GlobalConfig = Field(default_factory=GlobalConfig)
    sources_cfg: SourcesConfig = Field(default_factory=SourcesConfig)
    destinations_cfg: DestinationsConfig = Field(default_factory=DestinationsConfig)
    jobs_cfg: JobsConfig = Field(default_factory=JobsConfig)
    scenarios_cfg: ScenariosConfig = Field(default_factory=ScenariosConfig)
    rules: list[RuleConfig] = Field(default_factory=list)
    detector_packs: list[DetectorPackConfig] = Field(default_factory=list)

    def compute_hash(self) -> str:
        """Computes deterministic SHA-256 hash of the entire configuration state."""
        raw_json = self.model_dump_json(indent=None)
        return hashlib.sha256(raw_json.encode("utf-8")).hexdigest()

    def get_source(self, source_id: str) -> SourceConfig | None:
        for s in self.sources_cfg.sources:
            if s.id == source_id:
                return s
        return None

    def get_destination(self, dest_id: str) -> DestinationConfig | None:
        for d in self.destinations_cfg.destinations:
            if d.id == dest_id:
                return d
        return None

    def get_job(self, job_id: str) -> JobConfig | None:
        for j in self.jobs_cfg.jobs:
            if j.id == job_id:
                return j
        return None
