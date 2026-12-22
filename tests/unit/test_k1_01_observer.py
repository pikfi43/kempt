from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from kempt.core import runner as mod


class RunTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.runner = object.__new__(mod.KemptRunner)
        self.runner.data_dir = self.root / "data"
        self.runner.journal_conn = Mock()
        self.runner.journal_conn.fetchall.return_value = []
        self.runner.platform = Mock()
        self.runner.repo = Mock()
        self.runner.tx_engine = self.tx = Mock()
        self.runner._recover = Mock()
        self.runner.policy_guard = Mock()
        self.runner.recovery_engine = Mock()
        self.runner.platform.path_exists.return_value = False
        self.runner.check_system_conditions = Mock(return_value=(True, None))
        self.runner.event_callback = Mock()
        self.settings = Mock()
        self.move = SimpleNamespace(
            src=Mock(), dst=Mock(), rule_id="demo", explanation="demo", file_id="",
            src_mtime=1, mtime_ns=None, file_size=1, l2_profile_id=None, review_reason=None,
        )
        self.move.src.lstat.return_value = SimpleNamespace(st_mtime=1, st_size=1)
        self.move.src.parents = self.move.dst.parents = ()
        self.move.src.is_file.return_value = True
        self.tx.begin_run.return_value.run_id = "run"
        self.tx.execute_move.return_value.op_id = "op"
        self.tx.begin_transaction.return_value.tx_id = "tx"
        self.plan = SimpleNamespace(planned_moves=[self.move], skipped_count=0, total_bytes=1, policy_blocks=[])
        self.l2 = Mock(projects=[])
        self.enterContext(patch.object(mod.L2KNNClassifier, "load", return_value=self.l2))
        self.build = self.enterContext(patch.object(mod, "build_personal_plan", return_value=(self.plan, 1, 0)))
        self.enterContext(patch.object(mod, "is_link", return_value=False))

    def test_output_failure_after_move_does_not_abort_it(self):
        seen = []

        def sink(event):
            if event.type == "tx_state":
                seen.append(event.data["state"])
                if event.data["state"] == "COMMITTED":
                    raise BrokenPipeError()

        self.runner.event_callback = sink
        self.plan.planned_moves.append(self.move)
        self.assertEqual(self.runner.execute(self.settings), mod.ExitCode.ERROR)
        self.assertEqual(seen, ["COMMITTED"])
        self.tx.execute_move.assert_called_once()
        self.tx.commit_transaction.assert_called_once_with("tx")
        self.tx.abort_transaction.assert_not_called()
        self.runner.platform.acquire_runner_mutex.return_value.release.assert_called_once()

    def test_terminal_event_failure_cannot_reopen_run(self):
        def sink(event):
            if event.type == "run_finished":
                raise BrokenPipeError()

        self.runner.event_callback = sink
        self.assertEqual(self.runner.execute(self.settings), mod.ExitCode.ERROR)
        self.tx.finish_run.assert_called_once()
        self.assertEqual(self.tx.finish_run.call_args.kwargs["status"], mod.RunStatus.COMPLETED)

    def test_cancel_before_recovery(self):
        (self.root / "CANCEL-stop").touch()
        self.assertEqual(self.runner.execute(self.settings, cancel_token="stop"), mod.ExitCode.WARNING_SKIP)
        self.runner._recover.assert_not_called()
        self.build.assert_not_called()
        self.runner.platform.acquire_runner_mutex.return_value.release.assert_called_once()

    def test_pause_during_recovery_skips_planning(self):
        self.runner._recover.side_effect = lambda settings: (self.root / "PAUSE").touch()
        self.assertEqual(self.runner.execute(self.settings), mod.ExitCode.WARNING_SKIP)
        self.build.assert_not_called()

    def test_cleanup_probe_failure_still_releases_mutex(self):
        self.runner.check_system_conditions.return_value = False, "skip"

        def probe(path):
            if path.name == "CANCEL-stop":
                raise PermissionError("probe unavailable")
            return False

        with patch.object(Path, "exists", probe):
            self.assertEqual(self.runner.execute(self.settings, cancel_token="stop"), mod.ExitCode.WARNING_SKIP)
        self.runner.platform.acquire_runner_mutex.return_value.release.assert_called_once()

    def test_stop_between_moves_is_not_completion(self):
        def sink(event):
            if event.type == "tx_state":
                (self.root / "PAUSE").touch()

        self.runner.event_callback = sink
        self.plan.planned_moves.append(self.move)
        self.assertEqual(self.runner.execute(self.settings), mod.ExitCode.SUCCESS)
        self.tx.execute_move.assert_called_once()
        self.tx.commit_transaction.assert_called_once_with("tx")
        self.assertEqual(self.tx.finish_run.call_args.kwargs["status"], mod.RunStatus.COMPLETED)

    def _check_metadata_warning(self):
        expected = mod.ExitCode.REVIEW_PENDING if self.move.rule_id == "review" else mod.ExitCode.SUCCESS
        self.assertEqual(self.runner.execute(self.settings), expected)
        events = [call.args[0] for call in self.runner.event_callback.call_args_list]
        self.assertEqual([e.data["state"] for e in events if e.type == "tx_state"], ["COMMITTED"])
        self.assertEqual([e.type for e in events].count("warning"), 1)
        self.assertEqual(events[-1].data["errors"], 0)
        self.assertEqual(events[-1].data["deferred"], 0)
        self.tx.commit_transaction.assert_called_once_with("tx")
        self.tx.abort_transaction.assert_not_called()

    def test_l2_tracking_failure_is_not_a_move_failure(self):
        self.move.l2_profile_id = "sample"
        self.l2.track_prediction.side_effect = ValueError("bad profile")
        self._check_metadata_warning()

    def test_review_write_failure_is_not_a_move_failure(self):
        self.move.review_reason = "uncertain"
        self.move.rule_id = "review"
        self.runner.repo.get_review_item.return_value = None
        self.runner.repo.create_review_item.side_effect = mod.sqlite3.OperationalError("disk full")
        with patch.object(mod, "personal_file_key", return_value="key"):
            self._check_metadata_warning()
        self.runner.repo.create_review_item.assert_called_once()

    def test_planned_identity_is_preserved_at_engine_boundary(self):
        self.runner.platform.get_file_id.return_value = self.move.file_id = "identity-test"
        self.assertEqual(self.runner.execute(self.settings), mod.ExitCode.SUCCESS)
        self.assertEqual(self.tx.execute_move.call_args.kwargs.get("expected_file_id"), self.move.file_id)

    def test_unknown_commit_cannot_be_overwritten_by_abort(self):
        self.tx.commit_transaction.side_effect = mod.sqlite3.OperationalError("commit result unavailable")
        self.assertEqual(self.runner.execute(self.settings), mod.ExitCode.ERROR)
        self.tx.abort_transaction.assert_not_called()

    def test_unknown_finish_must_not_be_written_twice(self):
        self.tx.finish_run.side_effect = mod.sqlite3.OperationalError("finish result unavailable")
        self.assertEqual(self.runner.execute(self.settings), mod.ExitCode.ERROR)
        self.tx.finish_run.assert_called_once()

    def test_secondary_errors_cannot_hide_uncertain_move(self):
        self.plan.planned_moves.append(self.move)
        self.tx.execute_move.side_effect = mod.JournalUpdateError("recovery required")
        self.tx.abort_transaction.side_effect = mod.sqlite3.OperationalError("disk full")
        self.tx.finish_run.side_effect = mod.sqlite3.OperationalError("disk full")
        self.assertEqual(self.runner.execute(self.settings), mod.ExitCode.ERROR)
        self.tx.execute_move.assert_called_once()
        self.tx.finish_run.assert_called_once()
        self.assertEqual(self.runner.event_callback.call_args.args[0].type, "error")
        self.runner.platform.acquire_runner_mutex.return_value.release.assert_called_once()
