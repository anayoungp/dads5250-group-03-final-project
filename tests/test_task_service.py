"""Exercise the service against a private database per test."""

import sqlite3
import unittest
from copy import deepcopy
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID, uuid4

from src import priority_deadline, task_dao
from src.task_service import TaskService, to_dao_task, to_ui_task


class TaskServiceTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.path = directory / "data" / "tasks.db"
        self.enterContext(patch.object(task_dao, "DEFAULT_DB_PATH", directory / "unused.db"))
        self.service = TaskService(self.path)
        self.service.initialize()

    def test_initialization_is_explicit_and_repeatable(self):
        other_path = self.path.with_name("other.db")
        other = TaskService(str(other_path))
        with self.assertRaises(sqlite3.OperationalError):
            other.get_all_tasks()
        self.assertFalse(other_path.exists())
        other.initialize()
        saved = other.create_manual_task("Other")
        other.initialize()
        self.assertEqual(other.get_all_tasks(), [saved])
        self.assertEqual(self.service.get_all_tasks(), [])

    def test_manual_defaults_and_retrieval(self):
        saved = self.service.create_manual_task("  Prepare slides  ")
        self.assertEqual(UUID(saved["id"]).version, 4)
        self.assertEqual(saved, {
            "id": saved["id"], "title": "Prepare slides", "priority": None,
            "deadline": None, "status": "in_progress", "done": False,
            "source_message": None, "steps": [],
        })
        self.assertEqual(TaskService(self.path).get_task(saved["id"]), saved)
        self.assertEqual(task_dao.get_task(saved["id"], self.path), to_dao_task(saved))

    def test_approved_suggestion_preserves_order_source_and_generated_ids(self):
        draft = {"title": "Slides", "steps": [" Write ", "Revise", "Present"],
                 "priority": "High", "deadline": "2028-02-29"}
        original = deepcopy(draft)
        saved = self.service.create_approved_task(
            draft, approved=True, source_message="  Help me prepare.  "
        )
        self.assertEqual(draft, original)
        self.assertEqual(saved["title"], "Slides")
        self.assertEqual(saved["source_message"], "  Help me prepare.  ")
        self.assertEqual(saved["priority"], "high")
        self.assertEqual(saved["deadline"], "2028-02-29")
        self.assertEqual([s["title"] for s in saved["steps"]], ["Write", "Revise", "Present"])
        self.assertTrue(all(s["done"] is False for s in saved["steps"]))
        ids = [saved["id"]] + [s["id"] for s in saved["steps"]]
        self.assertEqual(len({UUID(value) for value in ids}), 4)
        self.assertEqual(TaskService(self.path).get_all_tasks(), [saved])

    def test_unapproved_draft_cannot_authorize_itself(self):
        draft = {"title": "Plan", "approved": True}
        for options in ({}, {"approved": False}, {"approved": 1},
                        {"approved": "true"}, {"approved": None}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.service.create_approved_task(draft, **options)
        self.assertEqual(self.service.get_all_tasks(), [])

    def test_optional_suggestion_fields(self):
        saved = self.service.create_approved_task({"title": "Plan"}, approved=True)
        self.assertIsNone(saved["deadline"])
        self.assertIsNone(saved["priority"])
        self.assertIsNone(saved["source_message"])
        self.assertEqual(saved["steps"], [])

    def test_ui_dictionary_round_trip_and_detached_steps(self):
        ui = {
            "id": str(uuid4()), "title": "Plan", "done": True, "priority": "medium",
            "deadline": "2027-03-04", "source_message": "My project",
            "steps": [{"id": str(uuid4()), "title": title, "done": done}
                      for title, done in [("Z", True), ("A", False)]],
        }
        record = to_dao_task(ui)
        self.assertNotIn("done", record)
        self.assertEqual(record["status"], "completed")
        saved = self.service.create_approved_task(ui, approved=True)
        self.assertEqual(saved, dict(ui, status="completed"))
        self.assertEqual(task_dao.get_task(ui["id"], self.path), record)
        view = to_ui_task(record)
        view["steps"][0]["title"] = "Edited"
        self.assertEqual(record["steps"][0]["title"], "Z")

    def test_status_overrides_stale_checkbox(self):
        for status in ("pending", "in_progress", "completed"):
            done = status == "completed"
            record = to_dao_task({"title": "Plan", "status": status, "done": not done})
            self.assertEqual(record["status"], status)
            self.assertIs(to_ui_task(record)["done"], done)

    def test_pending_display_and_uncheck_do_not_write(self):
        pending = task_dao.create_task({"title": "Read", "status": "pending"}, self.path)
        with patch.object(task_dao, "update_task") as update:
            shown = self.service.get_all_tasks()[0]
            self.assertIs(shown["done"], False)
            self.assertEqual(self.service.set_task_done(pending["id"], False), shown)
            update.assert_not_called()
        self.assertEqual(task_dao.get_task(pending["id"], self.path), pending)

    def test_task_completion_reopening_and_progress(self):
        first = self.service.create_manual_task("A", steps=["Start"])
        second = task_dao.create_task({"title": "B", "status": "pending"}, self.path)
        completed = self.service.set_task_done(second["id"], True)
        self.assertEqual(completed["status"], "completed")
        self.assertIs(completed["done"], True)
        tasks = TaskService(self.path).get_all_tasks()
        self.assertEqual(sum(t["done"] for t in tasks) / len(tasks), 0.5)
        self.assertEqual(tasks, [first, completed])
        reopened = self.service.set_task_done(second["id"], False)
        self.assertEqual(reopened["status"], "in_progress")
        self.assertIs(reopened["done"], False)
        self.assertEqual(TaskService(self.path).get_task(second["id"]), reopened)

    def test_step_progress_and_reopening_are_independent_of_task_status(self):
        task = self.service.create_manual_task("A", steps=["First", "Second"])
        for count, step in enumerate(task["steps"], 1):
            updated = self.service.set_step_done(task["id"], step["id"], True)
            self.assertEqual(sum(s["done"] for s in updated["steps"]), count)
            self.assertFalse(updated["done"])
            self.assertEqual(updated["status"], "in_progress")
            self.assertEqual(TaskService(self.path).get_task(task["id"]), updated)
        self.service.set_task_done(task["id"], True)
        reopened = self.service.set_step_done(task["id"], task["steps"][0]["id"], False)
        self.assertTrue(reopened["done"])
        self.assertEqual([s["done"] for s in reopened["steps"]], [False, True])
        self.assertEqual(TaskService(self.path).get_task(task["id"]), reopened)

    def test_priority_and_reminder_compatibility(self):
        today = date(2028, 2, 29)
        tasks = [self.service.create_manual_task("Plan", priority=p, deadline=today.isoformat())
                 for p in (None, "LOW", " Medium ", "high")]
        self.assertEqual([t["priority"] for t in tasks], [None, "low", "medium", "high"])
        self.assertEqual(priority_deadline.prioritize_tasks(self.service.get_all_tasks(), today),
                         tasks[::-1])
        self.service.set_task_done(tasks[0]["id"], True)
        self.assertEqual(priority_deadline.tasks_due_today(self.service.get_all_tasks(), today),
                         tasks[1:])

    def test_invalid_deadlines_and_priorities(self):
        for value in ("urgent", "unknown", "", False, 1, []):
            with self.subTest(priority=value), self.assertRaises(ValueError):
                self.service.create_manual_task("Plan", priority=value)
        for value in ("2027-02-29", "2028-2-9", "20280229", "2028-W01-1", "",
                      "2028-02-29T10:00:00Z", date(2028, 2, 29), 1):
            with self.subTest(deadline=value), self.assertRaises(ValueError):
                self.service.create_approved_task({"title": "Plan", "deadline": value},
                                                  approved=True)
        self.assertEqual(self.service.get_all_tasks(), [])

    def test_legacy_timestamp_survives_reads_and_completion_changes(self):
        stamp = "2027-01-01T23:30:00-05:00"
        row = task_dao.create_task({
            "title": "Legacy", "deadline": stamp, "priority": "high",
            "source_message": "Original", "steps": [{"title": "Draft"}],
        }, self.path)
        self.assertEqual(self.service.get_all_tasks(), [to_ui_task(row)])
        self.assertEqual(self.service.get_task(row["id"])["deadline"], stamp)
        with self.assertRaises(ValueError):
            to_dao_task(row)
        self.service.set_step_done(row["id"], row["steps"][0]["id"], True)
        self.service.set_task_done(row["id"], True)
        self.service.set_task_done(row["id"], False)
        row["steps"][0]["done"] = True
        self.assertEqual(task_dao.get_task(row["id"], self.path), row)

    def test_malformed_creation_inputs(self):
        for value in (None, " ", 1, {}, ["A"]):
            with self.subTest(title=value), self.assertRaises(ValueError):
                self.service.create_manual_task(value)
        malformed = [None, "Plan", {}, {"title": " "}]
        malformed.extend(dict(title="Task", **fields) for fields in [
            {"steps": None}, {"steps": "A"}, {"steps": [None]}, {"steps": [" "]},
            {"steps": [{}]}, {"steps": [{"title": 1}]}, {"steps": [{"title": "A", "done": 1}]},
            {"source_message": 12}, {"id": "invalid"}, {"status": "done"}, {"done": 0},
        ])
        for draft in malformed:
            with self.subTest(draft=draft), self.assertRaises(ValueError):
                self.service.create_approved_task(draft, approved=True)
        self.assertEqual(self.service.get_all_tasks(), [])

    def test_duplicate_task_id_preserves_original(self):
        task = self.service.create_manual_task("Original")
        with self.assertRaises(sqlite3.IntegrityError):
            self.service.create_approved_task(dict(task, title="Duplicate"), approved=True)
        self.assertEqual(self.service.get_all_tasks(), [task])

    def test_second_step_failure_rolls_back_parent_and_first_step(self):
        original = self.service.create_manual_task("Existing", steps=["Existing step"])
        expected = [original]
        for bad_id, error in [(original["steps"][0]["id"], sqlite3.IntegrityError),
                              ("bad-id", ValueError)]:
            first = {"id": str(uuid4()), "title": "First"}
            with self.subTest(step_id=bad_id), self.assertRaises(error):
                self.service.create_manual_task("New", steps=[first, {"id": bad_id, "title": "B"}])
            self.assertEqual(TaskService(self.path).get_all_tasks(), expected)
            retry = self.service.create_manual_task("Retry", steps=[first])
            self.assertEqual(retry["steps"][0]["id"], first["id"])
            expected.append(retry)

    def test_missing_and_cross_task_records(self):
        a = self.service.create_manual_task("A", steps=["Step"])
        b = self.service.create_manual_task("B")
        missing = str(uuid4())
        self.assertIsNone(self.service.get_task(missing))
        self.assertIsNone(self.service.set_task_done(missing, True))
        self.assertIsNone(self.service.set_step_done(a["id"], missing, True))
        self.assertIsNone(self.service.set_step_done(b["id"], a["steps"][0]["id"], True))
        self.assertEqual(self.service.get_all_tasks(), [a, b])

    def test_malformed_updates_leave_records_unchanged(self):
        saved = self.service.create_manual_task("Plan", steps=["A"])
        for value in (1, 0, "false", None, []):
            with self.subTest(done=value), self.assertRaises(ValueError):
                self.service.set_task_done(saved["id"], value)
            with self.subTest(step_done=value), self.assertRaises(ValueError):
                self.service.set_step_done(saved["id"], saved["steps"][0]["id"], value)
        with self.assertRaises(ValueError):
            self.service.get_task("invalid")
        with self.assertRaises(ValueError):
            self.service.set_step_done(saved["id"], "invalid", True)
        self.assertEqual(self.service.get_all_tasks(), [saved])
