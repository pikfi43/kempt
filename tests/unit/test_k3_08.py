from unittest.mock import Mock

from kempt.core.models import OperationRecord
from kempt.core.tx.rollback import RollbackManager


def test_journal_failure_after_return_preserves_actual_location():
    obj = object.__new__(RollbackManager)
    obj.repo, obj.engine, obj.platform = Mock(), Mock(), Mock()
    op = OperationRecord(src_path="a.txt", dst_path="b.txt", src_file_id="A", state="COMMITTED")
    obj.repo.list_committed_operations_for_rollback_tx.return_value = [op]
    obj.repo.update_operation_state.side_effect = OSError("journal unavailable")
    obj.platform.get_file_id.return_value = "A"
    obj.platform.path_exists.side_effect = [True, True, False]
    result, = obj.rollback("tx", "tx1", relocate_modified=True).results
    assert result.status == "FAILED"
    assert result.restored_to == obj.engine.execute_move.call_args.args[1]
    assert result.collision_renamed
    assert result.file_returned
    assert "File restored" in (result.warning or "")
