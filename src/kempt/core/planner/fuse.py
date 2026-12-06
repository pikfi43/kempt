"""Emergency Limits Fuse (Circuit Breaker) protecting filesystem from runaway operations.

Invariants:
    I6: Emergency limits per run (max moves, max bytes, max errors, max duration).
"""

from __future__ import annotations

import time


class EmergencyFuseTripped(Exception):
    """Raised when emergency limits are breached (Exit Code 40)."""

    def __init__(self, limit_name: str, current_val: int | float, limit_val: int | float) -> None:
        self.limit_name = limit_name
        self.current_val = current_val
        self.limit_val = limit_val
        super().__init__(
            f"Emergency Fuse Tripped! Limit '{limit_name}' exceeded: {current_val} >= {limit_val}. "
            "Execution halted fail-closed to protect filesystem."
        )


class EmergencyFuse:
    """Monitors running counters and trips circuit breaker upon boundary violation."""

    def __init__(
        self,
        max_moves: int = 500,
        max_bytes: int = 10 * 1024 * 1024 * 1024,  # 10 GB
        max_errors: int = 5,
        max_duration_seconds: float = 1800.0,      # 30 min
    ) -> None:
        self.max_moves = max_moves
        self.max_bytes = max_bytes
        self.max_errors = max_errors
        self.max_duration_seconds = max_duration_seconds

        self.moves_count = 0
        self.bytes_count = 0
        self.errors_count = 0
        self.start_time = time.time()

    def record_move(self, file_size: int) -> None:
        """Records a planned or executed file move."""
        self.moves_count += 1
        self.bytes_count += file_size
        self.check_limits()

    def record_error(self) -> None:
        """Records an operational failure."""
        self.errors_count += 1
        self.check_limits()

    def check_limits(self) -> None:
        """Verifies current counters against thresholds; trips if breached."""
        if self.moves_count > self.max_moves:
            raise EmergencyFuseTripped("max_moves", self.moves_count, self.max_moves)

        if self.bytes_count > self.max_bytes:
            raise EmergencyFuseTripped("max_bytes", self.bytes_count, self.max_bytes)

        if self.errors_count > self.max_errors:
            raise EmergencyFuseTripped("max_errors", self.errors_count, self.max_errors)

        elapsed = time.time() - self.start_time
        if elapsed > self.max_duration_seconds:
            raise EmergencyFuseTripped("max_duration_seconds", elapsed, self.max_duration_seconds)
