"""Offline checks for atomic edits, checkbox transitions and creation retries."""

import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from uuid import UUID, uuid4

from src import database, task_dao
from src.task_service import TaskService


class TaskDatabaseCase(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "tasks.db"
        self.service = TaskService(self.path)
        self.service.initialize()
        self.other = TaskService(self.path)

    def execute(self, sql):
        with closing(database.get_connection(self.path)) as connection, connection:
            return connection.execute(sql).fetchall()

    def fail_before(self, operation):
        self.execute(f"""
            CREATE TRIGGER reject_write BEFORE {operation}
            BEGIN SELECT RAISE(ABORT, 'simulated failure'); END
        """)


class EditTests(TaskDatabaseCase):
    def setUp(self):
        super().setUp()
        self.saved = self.service.create_approved_task(
            {"title": "Report", "steps": ["Read", "Read", "Submit"]},
            approved=True, source_message="Plan my report",
        )
        self.task_id = self.saved["id"]
        self.first, self.second, self.last = self.saved["steps"]

    def test_combined_edit_uses_ids_even_with_duplicates_and_stale_progress(self):
        self.other.set_step_done(self.task_id, self.second["id"], True)
        steps = [dict(self.second, title=" Revise "), {"title": "Read"}, self.first]
        updated = self.service.edit_task(self.task_id, {
            "title": " Final report ", "priority": " HIGH ", "deadline": "2028-02-29",
            "steps": steps,
        })
        self.assertEqual(updated["title"], "Final report")
        self.assertEqual(updated["source_message"], "Plan my report")
        self.assertEqual(updated["priority"], "high")
        self.assertEqual(updated["deadline"], "2028-02-29")
        renamed, added, retained = updated["steps"]
        self.assertEqual(renamed, dict(self.second, title="Revise", done=True))
        self.assertEqual(retained, self.first)
        self.assertEqual(added["title"], "Read")
        self.assertFalse(added["done"])
        self.assertEqual(UUID(added["id"]).version, 4)
        self.assertNotIn(added["id"], [s["id"] for s in self.saved["steps"]])
        self.assertEqual(self.other.get_task(self.task_id), updated)
        self.assertEqual(self.execute("SELECT count(*) FROM steps"), [(3,)])
        self.assertEqual(self.execute("PRAGMA foreign_key_check"), [])
        self.assertIsNone(self.service.set_step_done(self.task_id, self.last["id"], True))

    def test_reorder_after_position_gap_and_duplicate_title_removal(self):
        task_dao.delete_step(self.task_id, self.first["id"], self.path)
        self.service.set_step_done(self.task_id, self.second["id"], True)
        steps = [self.last, self.second] + [{"title": "Read"} for _ in range(4)]
        updated = self.service.edit_task(self.task_id, {"steps": steps})
        self.assertEqual(updated["steps"][:2], [self.last, dict(self.second, done=True)])
        self.assertEqual(self.execute("SELECT position FROM steps ORDER BY position"),
                         [(i,) for i in range(6)])
        self.assertEqual(self.other.get_task(self.task_id), updated)

    def test_metadata_clear_preserves_steps_and_state_after_reopening(self):
        self.service.set_task_done_with_steps(self.task_id, True)
        opened = self.service.set_task_done_with_steps(self.task_id, False)
        for change in ({"title": "New"}, {"priority": "low"}, {"deadline": "2027-12-31"},
                       {"priority": None, "deadline": None}):
            opened.update(change)
            self.assertEqual(self.service.edit_task(self.task_id, change), opened)
            self.assertEqual(self.other.get_task(self.task_id), opened)

    def test_rename_and_reorder_preserve_completed_and_reopened_states(self):
        for done in (True, False):
            task = self.service.set_task_done_with_steps(self.task_id, done)
            steps = list(reversed(task["steps"]))
            steps[0]["title"] = "Revised"
            updated = self.service.edit_task(self.task_id, {"steps": steps})
            self.assertEqual(updated, dict(task, steps=steps))
            self.assertEqual(self.other.get_task(self.task_id), updated)

    def test_insert_reopens_completed_task_and_removal_is_not_a_checkbox_action(self):
        completed = self.service.set_task_done_with_steps(self.task_id, True)
        updated = self.service.edit_task(
            self.task_id, {"steps": completed["steps"] + [{"title": "Review"}]}
        )
        self.assertEqual(updated["status"], "in_progress")
        self.assertEqual(updated["steps"][:-1], completed["steps"])
        self.assertFalse(updated["steps"][-1]["done"])
        self.assertFalse(self.service.edit_task(self.task_id, {"steps": completed["steps"]})["done"])
        self.assertEqual(self.service.edit_task(self.task_id, {"steps": []})["steps"], [])

    def test_legacy_deadline_survives_unrelated_edit(self):
        stamp = "2026-12-31T23:59:59.123-05:00"
        task_dao.update_task(self.task_id, {"deadline": stamp}, self.path)
        self.service.edit_task(self.task_id, {"title": "Edited", "steps": [self.second]})
        self.assertEqual(self.other.get_task(self.task_id)["deadline"], stamp)
        self.assertIsNone(self.service.edit_task(self.task_id, {"deadline": None})["deadline"])

    def test_failed_parent_write_rolls_back_step_removal_rename_reorder_and_insert(self):
        self.fail_before("UPDATE ON tasks")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "simulated failure"):
            self.service.edit_task(self.task_id, {
                "title": "New", "steps": [dict(self.last, title="First"), {"title": "New"}],
            })
        self.assertEqual(self.other.get_task(self.task_id), self.saved)
        self.assertEqual(self.execute("SELECT position FROM steps ORDER BY position"),
                         [(0,), (1,), (2,)])

    def test_cross_task_and_unknown_step_rejected(self):
        other = self.service.create_manual_task("Other", steps=["Read"])
        for step in (other["steps"][0], dict(self.first, id=str(uuid4()))):
            with self.assertRaises(ValueError):
                self.service.edit_task(self.task_id, {"title": "Wrong", "steps": [step]})
        self.assertEqual(self.other.get_all_tasks(), [self.saved, other])

    def test_invalid_patches_do_not_change_storage(self):
        for change in (None, {}, {"title": " "}, {"status": "completed"}, {"priority": "urgent"},
                       {"source_message": "Override"}, {"deadline": "2026-02-29"},
                       {"deadline": "2026-01-01T12:00:00Z"}, {"steps": None},
                       {"steps": ["Read"]}, {"steps": [self.first, self.first]},
                       {"steps": [{"id": "bad", "title": "Read"}]}, {"steps": [{"title": " "}]},
                       {"steps": [{"title": "Extra", "done": True}]}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.service.edit_task(self.task_id, change)
        self.assertEqual(self.other.get_task(self.task_id), self.saved)
        self.assertIsNone(self.service.edit_task(str(uuid4()), {"title": "Missing"}))


class CompletionTests(TaskDatabaseCase):
    def test_parent_reopen_preserves_progress_and_ignores_repeated_checks(self):
        task = self.service.create_manual_task("Plan", steps=["A", "B"])
        tid = task["id"]
        sid = task["steps"][0]["id"]
        completed = self.service.set_task_done_with_steps(tid, True)
        self.assertEqual(completed["status"], "completed")
        self.assertTrue(all(step["done"] for step in completed["steps"]))
        self.assertEqual(self.other.set_task_done_with_steps(tid, True), completed)
        reopened = self.service.set_task_done_with_steps(tid, False)
        self.assertEqual(reopened, dict(completed, status="in_progress", done=False))
        self.assertEqual(self.other.set_step_done_with_parent(tid, sid, True), reopened)
        self.assertEqual(self.other.get_all_tasks(), [reopened])

    def test_last_step_completes_and_unchecking_reopens(self):
        task = self.service.create_manual_task("Plan", steps=["A", "B"])
        tid = task["id"]
        first, second = [s["id"] for s in task["steps"]]
        self.assertFalse(self.service.set_step_done_with_parent(tid, second, True)["done"])
        self.assertTrue(self.other.set_step_done_with_parent(tid, first, True)["done"])
        reopened = self.service.set_step_done_with_parent(tid, second, False)
        self.assertEqual(reopened["status"], "in_progress")
        self.assertEqual([s["done"] for s in reopened["steps"]], [True, False])
        self.assertEqual(self.other.get_task(tid), reopened)

    def test_pending_and_no_steps(self):
        task = task_dao.create_task({"title": "Plan", "status": "pending"}, self.path)
        tid = task["id"]
        self.assertEqual(self.service.set_task_done_with_steps(tid, False)["status"], "pending")
        self.assertTrue(self.service.set_task_done_with_steps(tid, True)["done"])
        self.assertEqual(self.other.set_task_done_with_steps(tid, False)["status"], "in_progress")
        self.assertEqual(self.service.get_task(tid)["steps"], [])

    def test_pending_survives_nonfinal_progress_and_edits(self):
        task = task_dao.create_task({"title": "Plan", "status": "pending"}, self.path)
        saved = self.service.edit_task(task["id"], {"steps": [{"title": "A"}, {"title": "B"}]})
        self.assertEqual(saved["status"], "pending")
        result = self.service.set_step_done_with_parent(task["id"], saved["steps"][0]["id"], True)
        self.assertEqual(result["status"], "pending")

    def test_missing_cross_task_and_invalid_completion(self):
        a = self.service.create_manual_task("A", steps=["Step"])
        b = self.service.create_manual_task("B")
        sid = a["steps"][0]["id"]
        self.assertIsNone(self.service.set_step_done_with_parent(b["id"], sid, True))
        self.assertIsNone(self.service.set_task_done_with_steps(str(uuid4()), True))
        self.assertIsNone(self.service.set_step_done_with_parent(a["id"], str(uuid4()), True))
        for invalid in (None, "bad"):
            with self.assertRaises(ValueError):
                self.service.set_step_done_with_parent(a["id"], invalid, True)
        with self.assertRaises(ValueError):
            self.service.set_task_done_with_steps(a["id"], 1)
        self.assertEqual(self.other.get_all_tasks(), [a, b])

    def test_failure_between_child_and_parent_writes_rolls_back_both_actions(self):
        task = self.service.create_manual_task("A", steps=["Only"])
        self.fail_before("UPDATE OF status ON tasks")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "simulated failure"):
            self.service.set_task_done_with_steps(task["id"], True)
        self.assertEqual(self.other.get_all_tasks(), [task])
        with self.assertRaisesRegex(sqlite3.IntegrityError, "simulated failure"):
            self.service.set_step_done_with_parent(task["id"], task["steps"][0]["id"], True)
        self.assertEqual(self.other.get_all_tasks(), [task])


class SubmissionTests(TaskDatabaseCase):
    def setUp(self):
        super().setUp()
        self.key = str(uuid4())

    def test_manual_retry_returns_current_record_after_edits_and_reinitialization(self):
        original = self.service.create_manual_task("Plan", steps=["A"], submission_id=self.key)
        changed = self.service.edit_task(original["id"], {"title": "Edited", "steps": []})
        self.other.initialize()
        retry = self.other.create_manual_task(" Plan ", steps=["A"], submission_id=UUID(self.key).hex)
        self.assertEqual(retry, changed)
        self.assertEqual(self.service.get_all_tasks(), [changed])

    def test_approved_retry_requires_confirmation_and_same_source(self):
        draft = {"title": "Reports", "priority": "HIGH", "steps": ["A", "B"]}
        options = dict(submission_id=self.key, source_message="Please plan")
        saved = self.service.create_approved_task(draft, approved=True, **options)
        with self.assertRaises(ValueError):
            self.other.create_approved_task(draft, **options)
        retry = self.other.create_approved_task(dict(draft, priority="high"), approved=True, **options)
        self.assertEqual(retry, saved)
        with self.assertRaises(ValueError):
            self.service.create_approved_task(draft, approved=True, source_message="Different",
                                              submission_id=self.key)
        self.assertEqual(self.other.get_all_tasks(), [saved])

    def test_conflicting_key_reuse_rejected(self):
        saved = self.service.create_manual_task("Plan", steps=["A", "B"], submission_id=self.key)
        for changes in ({"title": "Other"}, {"steps": ["B", "A"]}, {"priority": "high"},
                        {"deadline": "2028-02-29"}):
            data = dict({"title": "Plan", "steps": ["A", "B"]}, **changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.service.create_manual_task(**data, submission_id=self.key)
        with self.assertRaises(ValueError):
            self.service.create_approved_task({"title": "Plan", "steps": ["A", "B"]},
                                              approved=True, submission_id=self.key)
        self.assertEqual(self.other.get_all_tasks(), [saved])

    def test_identical_tasks_with_separate_ids_are_allowed(self):
        first = self.service.create_manual_task("Plan", submission_id=self.key)
        second = self.service.create_manual_task("Plan", submission_id=str(uuid4()))
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(self.other.get_all_tasks(), [first, second])

    def test_invalid_id_and_retry_after_delete(self):
        with self.assertRaises(ValueError):
            self.service.create_manual_task("Plan", submission_id="invalid")
        saved = self.service.create_manual_task("Plan", submission_id=self.key)
        task_dao.delete_task(saved["id"], self.path)
        with self.assertRaises(ValueError):
            self.other.create_manual_task("Plan", submission_id=self.key)
        self.assertEqual(self.other.get_all_tasks(), [])

    def test_submission_write_failure_rolls_back_task_and_allows_retry(self):
        self.fail_before("INSERT ON task_submissions")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "simulated failure"):
            self.service.create_manual_task("Plan", steps=["A"], submission_id=self.key)
        self.assertEqual(self.other.get_all_tasks(), [])
        self.assertEqual(self.execute("SELECT count(*) FROM steps"), [(0,)])
        self.execute("DROP TRIGGER reject_write")
        saved = self.other.create_manual_task("Plan", steps=["A"], submission_id=self.key)
        self.assertEqual(self.service.get_all_tasks(), [saved])

    def test_concurrent_submissions_return_the_same_task_and_steps(self):
        barrier = Barrier(2)

        def submit(service):
            barrier.wait(timeout=5)
            return service.create_manual_task("Plan", steps=["A"], submission_id=self.key)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(submit, (self.service, self.other))
        self.assertEqual(first, second)
        self.assertEqual(self.service.get_all_tasks(), [first])
