"""Persistent cache for progressive inspection results (index.db).

Invariants:
    I9: Offline core.
    Pragmas: PRAGMA journal_mode = WAL; PRAGMA synchronous = NORMAL;
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from kempt.core.models.metadata import FileMetadata


class IndexDatabase:
    """SQLite cache for file inspection attributes and tags indexed by (file_id, size, mtime_ns)."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._get_connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS file_cache (
                    file_id TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    mtime_ns INTEGER NOT NULL,
                    stage TEXT NOT NULL,
                    data_json TEXT NOT NULL,
                    tags_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (file_id, size_bytes, mtime_ns)
                );
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_file_cache_lookup
                ON file_cache(file_id, size_bytes, mtime_ns);
            """)

    def get_cached_metadata(self, file_id: str | None, size_bytes: int, mtime_ns: int) -> dict[str, Any] | None:
        """Retrieves cached inspection attributes if file hasn't changed."""
        if not file_id:
            return None

        with self._get_connection() as conn:
            row = conn.execute(
                """
                SELECT stage, data_json, tags_json
                FROM file_cache
                WHERE file_id = ? AND size_bytes = ? AND mtime_ns = ?
                """,
                (file_id, size_bytes, mtime_ns),
            ).fetchone()

            if row:
                data = json.loads(row["data_json"])
                data["tags"] = json.loads(row["tags_json"])
                data["stage"] = row["stage"]
                return data

        return None

    def store_cached_metadata(self, meta: FileMetadata) -> None:
        """Saves current inspection state and tags to index.db."""
        if not meta.file_id:
            return

        tags_dict = {
            t.tag: {
                "tag": t.tag,
                "confidence": t.confidence,
                "evidence": t.evidence,
                "detector_id": t.detector_id,
            }
            for t in meta.tags.values()
        }

        data_dict = {
            "magic_mime": meta.magic_mime,
            "extension_spoofed": meta.extension_spoofed,
            "blake3_partial": meta.blake3_partial,
            "blake3_full": meta.blake3_full,
            "head_text": meta.head_text,
            "tail_text": meta.tail_text,
            "text_encoding": meta.text_encoding,
            "error_strings": meta.error_strings,
        }

        import datetime
        now_iso = datetime.datetime.now(datetime.UTC).isoformat()

        with self._get_connection() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO file_cache (
                    file_id, size_bytes, mtime_ns, stage, data_json, tags_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    meta.file_id,
                    meta.size_bytes,
                    meta.mtime_ns,
                    meta.current_stage.value,
                    json.dumps(data_dict),
                    json.dumps(tags_dict),
                    now_iso,
                ),
            )
