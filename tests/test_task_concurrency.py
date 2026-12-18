"""Optimistic edits and submission lookup against isolated SQLite files."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from src import database, task_dao
from src.task_service import TaskEditConflict, TaskService


class ConcurrentEditTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "tasks.db"
        self.a = TaskService(self.path)
        self.b = TaskService(self.path)
        self.a.initialize()
        self.key = str(uuid4())
        task = self.a.create_manual_task("Original", steps=["Read", "Read"], submission_id=self.key)
        self.tid = task["id"]
        self.original = self.a.get_task(self.tid)
        self.first, self.second = self.original["steps"]

    def save_other(self, **changes):
        snapshot = self.b.get_task(self.tid)
        return self.b.edit_task_if_current(self.tid, changes, original=snapshot)

    def rows(self):
        with closing(database.get_connection(self.path)) as connection:
            return [connection.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
                    for table in ("tasks", "steps", "task_submissions")]

    def assert_conflict(self, **changes):
        before = self.rows()
        with self.assertRaises(TaskEditConflict):
            self.a.edit_task_if_current(self.tid, changes, original=self.original)
        self.assertEqual(self.rows(), before)

    def test_stale_replacement_after_insert_does_not_delete_or_change_title(self):
        inserted = self.save_other(steps=[self.first, self.second, {"title": "Review"}])
        self.assert_conflict(title="Stale", steps=self.original["steps"])
        self.assertEqual(self.a.get_all_tasks(), [inserted])

    def test_stale_replacement_after_removal(self):
        self.save_other(steps=[self.first])
        self.assert_conflict(title="Stale", steps=self.original["steps"])

    def test_concurrent_rename_blocks_replacement_even_if_id_is_unchanged(self):
        self.save_other(steps=[dict(self.first, title="Draft"), self.second])
        self.assert_conflict(steps=[dict(self.first, title="Proofread"), self.second])

    def test_order_matters_even_with_duplicate_titles(self):
        self.save_other(steps=[self.second, self.first])
        self.assert_conflict(steps=[self.first, {"title": "New"}])

    def test_conflicting_metadata_edits_do_not_partially_apply(self):
        self.save_other(title="New", priority="high", deadline="2028-02-29")
        self.assert_conflict(title="Other", steps=[])
        self.assert_conflict(priority=None, steps=[self.second])
        self.assert_conflict(deadline="2029-02-01")

    def test_metadata_only_preserves_newer_steps_progress_and_unrelated_metadata(self):
        self.save_other(priority="low", steps=[self.first, self.second, {"title": "Review"}])
        completed = self.b.set_task_done_with_steps(self.tid, True)
        saved = self.a.edit_task_if_current(self.tid, {"title": "Renamed"}, original=self.original)
        self.assertEqual(saved, dict(completed, title="Renamed"))
        self.assertEqual(self.b.get_task(self.tid), saved)

    def test_new_step_progress_blocks_stale_deletion(self):
        self.b.set_step_done_with_parent(self.tid, self.first["id"], True)
        self.assert_conflict(steps=[self.second])

    def test_reopened_parent_blocks_stale_checklist_even_with_identical_step_values(self):
        self.original = self.a.set_task_done_with_steps(self.tid, True)
        reopened = self.b.set_task_done_with_steps(self.tid, False)
        self.assertEqual(reopened["steps"], self.original["steps"])
        self.assert_conflict(steps=[], title="Stale")

    def test_refresh_then_intentionally_remove_one_step_and_keep_new_order(self):
        self.save_other(steps=[self.first, self.second, {"title": "Review"}])
        self.assert_conflict(steps=[self.second])
        fresh = self.a.get_task(self.tid)
        added = fresh["steps"][-1]
        result = self.a.edit_task_if_current(self.tid, {
            "title": "Reconciled", "steps": [added, dict(self.second, title="Revised")],
        }, original=fresh)
        self.assertEqual(result["steps"], [added, dict(self.second, title="Revised")])
        self.assertEqual(result["title"], "Reconciled")
        self.assertEqual(self.b.get_all_tasks(), [result])

    def test_deleted_task_is_a_conflict_and_cannot_be_recreated_by_replay(self):
        task_dao.delete_task(self.tid, self.path)
        self.assert_conflict(title="Stale")
        with self.assertRaises(ValueError):
            self.a.create_manual_task("Original", steps=["Read", "Read"], submission_id=self.key)
        self.assertEqual(self.b.get_all_tasks(), [])

    def test_missing_wrong_or_incomplete_snapshot_cannot_authorize_an_edit(self):
        before = self.rows()
        for snapshot in (None, {}, dict(self.original, id=str(uuid4())),
                         {"id": self.tid, "steps": self.original["steps"]}):
            with self.subTest(snapshot=snapshot), self.assertRaises(ValueError):
                self.a.edit_task_if_current(self.tid, {"steps": []}, original=snapshot)
        self.assertEqual(self.rows(), before)

    def test_conflict_check_is_inside_write_transaction(self):
        self.save_other(title="Other")
        statements = []

        def traced_connection(path):
            connection = database.get_connection(path)
            connection.set_trace_callback(statements.append)
            return connection

        with patch.object(task_dao, "get_connection", side_effect=traced_connection):
            self.assert_conflict(title="Stale")
        operations = [sql.split()[0] for sql in statements]
        self.assertEqual(operations, ["BEGIN", "SELECT", "ROLLBACK"])
        self.assertEqual(statements[0], "BEGIN IMMEDIATE")

    def test_simultaneous_conflicting_saves_have_one_winner(self):
        ready = Barrier(2)

        def submit(service, title):
            original = service.get_task(self.tid)
            ready.wait(timeout=5)
            try:
                return service.edit_task_if_current(self.tid, {"title": title}, original=original)
            except TaskEditConflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(submit, (self.a, self.b), ("First", "Second")))
        self.assertEqual(results.count(None), 1)
        self.assertEqual(self.a.get_all_tasks(), [result for result in results if result])

    def test_initialization_adds_index_to_existing_database_without_changing_records(self):
        before = self.rows()
        with closing(database.get_connection(self.path)) as connection:
            connection.execute("DROP INDEX task_submissions_task_id")
        self.b.initialize()
        self.a.initialize()
        self.assertEqual(self.rows(), before)
        with closing(database.get_connection(self.path)) as connection:
            plan = connection.execute("EXPLAIN QUERY PLAN DELETE FROM tasks WHERE id = ?",
                                      (self.tid,)).fetchall()
            self.assertTrue(any("task_submissions_task_id" in row[3] for row in plan), plan)
            self.assertFalse(any("SCAN task_submissions" in row[3] for row in plan), plan)
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
        retry = self.b.create_manual_task("Original", steps=["Read", "Read"], submission_id=self.key)
        self.assertEqual(retry, self.original)
