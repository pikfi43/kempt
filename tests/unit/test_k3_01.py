from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from kempt.core.models.records import OperationRecord
from kempt.core.tx.rollback import RollbackManager


def manager():
    obj = object.__new__(RollbackManager)
    obj.platform = Mock()
    obj.platform.stat_file.return_value = SimpleNamespace(size=4, mtime=10.0)
    obj.engine, obj.repo, obj.purge_manager = Mock(), MagicMock(), Mock()
    return obj


@pytest.mark.parametrize(("recorded", "current"), [(None, "A"), ("A", "B"), ("A", OSError())])
def test_unverified_identity_needs_explicit_relocate(recorded, current):
    op = OperationRecord(src_path="a", dst_path="b", file_size=4, src_mtime=10, src_file_id=recorded)
    obj = manager()
    obj.platform.path_exists.side_effect = lambda p: p == op.dst
    obj.platform.get_file_id.side_effect = [current]
    assert obj._rollback_single_op(op, False, "tx", "run").status == "SKIPPED_MODIFIED"
    obj.engine.execute_move.assert_not_called()


def test_return_passes_expected_identity():
    op = OperationRecord(src_path="a", dst_path="b", src_file_id="A")
    obj = manager()
    obj.platform.path_exists.side_effect = lambda p: p == op.dst
    obj.platform.get_file_id.return_value = "A"
    assert obj._rollback_single_op(op, True, "tx", "run").status == "ROLLED_BACK"
    obj.engine.execute_move.assert_called_once_with(
        op.dst, op.src, "tx", "run", expected_file_id="A", reverses_op_id=op.op_id
    )
