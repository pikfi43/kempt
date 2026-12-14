from unittest.mock import Mock

from kempt.core.models import OperationRecord
from kempt.core.tx.errors import JournalUpdateError
from kempt.core.tx.rollback import RollbackManager


def test_uncertain_compensating_move_stops_lifo():
    obj = object.__new__(RollbackManager)
    obj.repo, obj.engine, obj.platform = Mock(), Mock(), Mock()
    ops = [
        OperationRecord(src_path="b", dst_path="c", state="COMMITTED", src_file_id="id"),
        OperationRecord(src_path="a", dst_path="b", state="COMMITTED", src_file_id="id"),
    ]
    obj.repo.list_committed_operations_for_rollback_tx.return_value = ops
    obj.platform.get_file_id.return_value = "id"
    obj.platform.path_exists.side_effect = [True, False, True, False]
    obj.engine.execute_move.side_effect = JournalUpdateError("reconciliation required")
    summary = obj.rollback("tx", "tx1", relocate_modified=True)
    assert [r.status for r in summary.results] == ["FAILED", "FAILED"]
    assert obj.engine.execute_move.call_count == 1
    obj.repo.update_operation_state.assert_not_called()
    obj.engine.commit_transaction.assert_not_called()
