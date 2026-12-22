-- Compensating moves point at the move they undo, so recovery can finish the pair.
ALTER TABLE operations ADD COLUMN reverses_op_id TEXT;

-- User-facing result of a run that did not simply complete: stopped, interrupted or conflict.
ALTER TABLE runs ADD COLUMN outcome TEXT;

-- Every file a run proposed or tried to move, with its own result.
CREATE TABLE IF NOT EXISTS run_items (
    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    src_path TEXT NOT NULL COLLATE NOCASE,
    dst_path TEXT COLLATE NOCASE,
    file_size INTEGER NOT NULL DEFAULT 0,
    mtime_ns INTEGER,
    file_id TEXT,
    rule_id TEXT NOT NULL DEFAULT '',
    review_reason TEXT,
    explanation TEXT NOT NULL DEFAULT '',
    l2_profile_id TEXT,
    status TEXT NOT NULL CHECK (status IN ('proposed', 'planned', 'moved', 'skipped', 'blocked', 'failed', 'cancelled', 'conflict', 'recycling', 'recycled')),
    detail TEXT,
    PRIMARY KEY (run_id, seq)
);

-- A preview that can be applied exactly once, to exactly the files it listed.
CREATE TABLE IF NOT EXISTS plans (
    plan_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('ready', 'used', 'superseded'))
);

CREATE INDEX IF NOT EXISTS idx_run_items_src ON run_items(src_path COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_run_items_dst ON run_items(dst_path COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_runs_started ON runs(started_at, run_id);
CREATE INDEX IF NOT EXISTS idx_operations_reverses ON operations(reverses_op_id);

-- Link compensating moves written by earlier versions. The same NTFS file id at the
-- original destination is the proof that one move undid the other.
UPDATE operations SET reverses_op_id = (
    SELECT o.op_id FROM operations o JOIN runs oru ON oru.run_id = o.run_id
    WHERE o.dst_path = operations.src_path AND o.src_path IS NOT operations.src_path
      AND o.src_file_id = operations.src_file_id AND o.created_at < operations.created_at
      AND o.state IN ('COMMITTED', 'ROLLED_BACK') AND oru.job_name NOT LIKE 'rollback_%'
    ORDER BY o.created_at DESC LIMIT 1
)
WHERE src_file_id IS NOT NULL
  AND run_id IN (SELECT run_id FROM runs WHERE job_name LIKE 'rollback_%' OR job_name = 'review-return');
