"""Rolling 20-version historical configuration snapshots and rollback manager."""

from __future__ import annotations

import contextlib
import datetime
import hashlib
import json
import os
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class SnapshotRecord:
    version: int
    timestamp: str
    zip_filename: str
    sha256: str
    reason: str
    files_count: int


class ConfigHistoryManager:
    """Manages rolling 20-version zip snapshots of configuration files."""

    MAX_HISTORY = 20

    def __init__(self, config_dir: Path | str) -> None:
        self.config_dir = Path(config_dir).resolve()
        self.history_dir = self.config_dir / ".history"
        self.ledger_file = self.history_dir / "history.json"

    def _ensure_history_dir(self) -> None:
        self.history_dir.mkdir(parents=True, exist_ok=True)

    def _load_ledger(self) -> list[SnapshotRecord]:
        if not self.ledger_file.exists():
            return []
        try:
            with self.ledger_file.open(encoding="utf-8") as f:
                raw = json.load(f)
            return [SnapshotRecord(**item) for item in raw]
        except Exception:
            return []

    def _save_ledger(self, records: list[SnapshotRecord]) -> None:
        self._ensure_history_dir()
        data = [asdict(r) for r in records]
        # Atomic write to ledger
        tmp_ledger = self.history_dir / ".history.json.tmp"
        with tmp_ledger.open("w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        tmp_ledger.replace(self.ledger_file)

    def _collect_config_files(self) -> list[Path]:
        """Collects all TOML files in config root and subdirectories."""
        files: list[Path] = []
        if not self.config_dir.exists():
            return files

        for f in self.config_dir.glob("*.toml"):
            if f.is_file():
                files.append(f)

        for subdir in ("rules", "detectors"):
            s_path = self.config_dir / subdir
            if s_path.exists():
                for f in s_path.glob("*.toml"):
                    if f.is_file():
                        files.append(f)
        return sorted(files)

    def create_snapshot(self, reason: str = "") -> SnapshotRecord | None:
        """Archives current TOML configuration into a versioned zip snapshot."""
        files = self._collect_config_files()
        if not files:
            return None

        self._ensure_history_dir()
        records = self._load_ledger()
        next_ver = (max((r.version for r in records), default=0)) + 1

        now = datetime.datetime.now(datetime.UTC)
        ts_str = now.strftime("%Y%m%d_%H%M%S")

        # Build zip in temporary file first
        tmp_zip = self.history_dir / f".v{next_ver:04d}_{ts_str}.tmp"
        hasher = hashlib.sha256()

        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for file_path in files:
                rel_path = file_path.relative_to(self.config_dir)
                zf.write(file_path, arcname=str(rel_path))
                # Update hash
                hasher.update(file_path.read_bytes())

        digest = hasher.hexdigest()
        short_hash = digest[:8]
        final_zip_name = f"v{next_ver:04d}_{ts_str}_{short_hash}.zip"
        final_zip_path = self.history_dir / final_zip_name

        tmp_zip.replace(final_zip_path)

        rec = SnapshotRecord(
            version=next_ver,
            timestamp=now.isoformat(),
            zip_filename=final_zip_name,
            sha256=digest,
            reason=reason or f"Snapshot v{next_ver}",
            files_count=len(files),
        )
        records.append(rec)

        # Prune oldest if exceeding MAX_HISTORY
        while len(records) > self.MAX_HISTORY:
            oldest = records.pop(0)
            old_file = self.history_dir / oldest.zip_filename
            with contextlib.suppress(Exception):
                old_file.unlink(missing_ok=True)

        self._save_ledger(records)
        return rec

    def list_history(self) -> list[SnapshotRecord]:
        """Returns all recorded historical snapshots."""
        return self._load_ledger()

    def rollback(self, version: int) -> SnapshotRecord:
        """Restores configuration files from the specified snapshot version."""
        records = self._load_ledger()
        target_rec: SnapshotRecord | None = None
        for r in records:
            if r.version == version:
                target_rec = r
                break

        if target_rec is None:
            raise ValueError(f"Snapshot version {version} not found in history ledger.")

        zip_path = self.history_dir / target_rec.zip_filename
        if not zip_path.exists():
            raise FileNotFoundError(f"Snapshot archive missing: {zip_path}")

        # Create a pre-rollback snapshot of current state
        self.create_snapshot(reason=f"Auto pre-rollback before restoring v{version}")

        # Extract archive
        with zipfile.ZipFile(zip_path, "r") as zf:
            for member in zf.infolist():
                # Prevent zip-slip vulnerability
                member_path = Path(member.filename)
                if member_path.is_absolute() or ".." in member_path.parts:
                    continue
                target_dest = self.config_dir / member_path
                target_dest.parent.mkdir(parents=True, exist_ok=True)
                tmp_dest = target_dest.parent / f".{target_dest.name}.tmp"
                with zf.open(member) as src, tmp_dest.open("wb") as dst:
                    dst.write(src.read())
                    dst.flush()
                    os.fsync(dst.fileno())
                tmp_dest.replace(target_dest)

        return target_rec
