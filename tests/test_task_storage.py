"""End-to-end task controls with isolated Streamlit sessions and SQLite files."""

import os
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from src import task_dao
from src.chat_validation import AgentResponse, TaskSuggestion
from src.task_service import TaskService


APP = Path(__file__).resolve().parents[1] / "app.py"


class TaskStorageTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "local.db"
        self.enterContext(patch.dict(os.environ, {
            "TASK_STORAGE_MODE": "sqlite", "TASK_DB_PATH": str(self.path),
            "PYTHON_DOTENV_DISABLED": "1",
        }))
        self.chat = self.enterContext(patch("src.chat_service.process_chat"))
        self.chat.return_value = AgentResponse(message="Ready")
        self.db = TaskService(self.path)

    def start(self, tasks=True):
        app = AppTest.from_file(str(APP), default_timeout=15).run()
        self.assertFalse(app.exception)
        if tasks:
            app.radio[0].set_value("Tasks").run()
            self.assertFalse(app.exception)
        return app

    def click(self, app, label, index=0):
        [b for b in app.button if b.label == label][index].click().run()
        self.assertFalse(app.exception)

    def manual(self, app, title="Report", steps="Draft\nReview\nPublish"):
        app.text_input[0].set_value(title)
        app.text_area[0].set_value(steps)
        self.click(app, "Add to my tasks")

    def edit(self, app):
        self.click(app, "✎ Edit task")

    def boxes(self, app, values):
        self.assertFalse(app.exception)
        self.assertEqual([b.value for b in app.checkbox], values)

    def test_default_is_session_only_and_different_visitors_are_isolated(self):
        del os.environ["TASK_STORAGE_MODE"]
        with patch.object(TaskService, "initialize", side_effect=AssertionError):
            a = self.start()
            self.manual(a)
            a.checkbox[0].check().run()
            self.boxes(a, [True] * 4)
            b = self.start()
            self.assertEqual(b.session_state["tasks"], [])
            self.manual(b, "Private", "")
            a.run()
            self.assertEqual([t["title"] for t in a.session_state["tasks"]], ["Report"])
            self.assertFalse(self.path.exists())

    def test_manual_creation_survives_independent_session_and_reruns(self):
        a = self.start()
        a.selectbox[0].set_value("High")
        a.text_input[1].set_value("2028-02-29")
        self.manual(a)
        a.run()
        saved, = self.db.get_all_tasks()
        self.assertEqual((saved["title"], saved["priority"], saved["deadline"]),
                         ("Report", "high", "2028-02-29"))
        self.assertEqual([s["title"] for s in saved["steps"]], ["Draft", "Review", "Publish"])
        b = self.start()
        self.assertEqual(b.session_state["tasks"], [saved])
        self.assertEqual(b.session_state["messages"], [])
        self.assertEqual(b.session_state["documents"], {None: []})

    def test_manual_validation_and_failed_save_preserve_form(self):
        a = self.start()
        self.manual(a, " ")
        self.assertTrue(a.error)
        a.text_input[1].set_value("2027-02-29")
        self.manual(a)
        self.assertTrue(a.error)
        a.text_input[1].set_value("")
        with patch.object(TaskService, "create_manual_task", side_effect=sqlite3.Error("private-path")):
            self.manual(a)
        self.assertTrue(a.error)
        self.assertNotIn("private-path", a.error[0].value)
        self.assertEqual(self.db.get_all_tasks(), [])
        a.radio[0].set_value("Conversation").run()
        a.radio[0].set_value("Tasks").run()
        self.assertEqual(a.text_input[0].value, "Report")
        self.assertEqual(a.text_area[0].value, "Draft\nReview\nPublish")
        self.click(a, "Add to my tasks")
        self.assertEqual(len(self.db.get_all_tasks()), 1)

    def test_interrupted_manual_response_and_distinct_identical_request(self):
        a = self.start()
        key = a.session_state["manual_submission"]
        with patch.object(TaskService, "create_manual_task",
                          side_effect=self.interrupted(self.db.create_manual_task)):
            self.manual(a)
        self.assertTrue(a.error)
        self.assertEqual(a.session_state["manual_submission"], key)
        first, = self.db.get_all_tasks()
        self.click(a, "Add to my tasks")
        self.assertEqual(self.db.get_all_tasks(), [first])
        self.assertNotEqual(a.session_state["manual_submission"], key)
        self.manual(a)
        self.assertEqual(len({t["id"] for t in self.db.get_all_tasks()}), 2)

    @staticmethod
    def interrupted(create):
        def save(*args, **kwargs):
            create(*args, **kwargs)
            raise sqlite3.OperationalError("response interrupted")
        return save

    def test_review_requires_approval_and_preserves_neighbor_identity_after_failure(self):
        a = self.start(False)
        self.chat.return_value = AgentResponse(message="Plan", tasks=[
            TaskSuggestion(title="Same", steps=["A"]), TaskSuggestion(title="Same", steps=["A"])])
        a.chat_input[0].set_value("Plan this").run()
        a.run()
        self.assertEqual(self.db.get_all_tasks(), [])
        reply = a.session_state["messages"][-1]
        first, second = reply["suggested_tasks"]
        self.assertNotEqual(first["submission_id"], second["submission_id"])
        a.text_input[2].set_value("Approved")
        a.text_input[3].set_value("2030-10-01")
        a.selectbox[1].set_value("Low")
        a.text_area[1].set_value("B\nA")
        with patch.object(TaskService, "create_approved_task",
                          side_effect=self.interrupted(self.db.create_approved_task)):
            self.click(a, "Add to my tasks", 1)
        self.assertTrue(a.error)
        self.assertEqual(len(reply["suggested_tasks"]), 2)
        self.click(a, "Add to my tasks", 0)
        self.assertEqual(reply["suggested_tasks"], [second])
        self.assertEqual(a.text_input[0].value, "Approved")
        self.click(a, "Add to my tasks")
        self.assertEqual(reply["suggested_tasks"], [])
        self.assertIn("Saved task: Approved", reply["content"])
        tasks = self.start().session_state["tasks"]
        self.assertEqual(len(tasks), 2)
        saved, = [t for t in tasks if t["title"] == "Approved"]
        self.assertEqual([s["title"] for s in saved["steps"]], ["B", "A"])
        self.assertEqual((saved["source_message"], saved["priority"], saved["deadline"]),
                         ("Plan this", "low", "2030-10-01"))
        a.radio[0].set_value("Tasks").run()
        a.button(key="edit_" + saved["id"]).click().run()
        a.text_input[2].set_value("Revised")
        self.click(a, "Save changes")
        self.assertIn("Saved task: Revised", reply["content"])

    def test_three_completed_steps_reopen_then_title_edit_dashboard(self):
        a = self.start()
        self.manual(a)
        a.checkbox[0].check().run()
        self.boxes(a, [True] * 4)
        a.checkbox[0].uncheck().run()
        self.boxes(a, [False, True, True, True])
        self.edit(a)
        a.text_input[2].set_value("Final report")
        self.click(a, "Save changes")
        b = self.start()
        task, = b.session_state["tasks"]
        self.assertEqual((task["title"], task["status"]), ("Final report", "in_progress"))
        for app in (a, b):
            self.boxes(app, [False, True, True, True])
            metrics = "".join(item.proto.body for item in app.get("html"))
            self.assertIn("In progress</small><strong>1</strong>", metrics)
            self.assertIn("Completed</small><strong>0</strong>", metrics)
            self.assertEqual([bar.proto.value for bar in app.get("progress")], [0, 100])
            self.assertTrue(any("0/1 completed" in c.value for c in app.caption))
            self.assertTrue(any("3/3 steps" in c.value for c in app.caption))
            app.radio(key="task_filter").set_value("Completed").run()
            self.boxes(app, [])
            app.radio(key="task_filter").set_value("In progress").run()
            self.boxes(app, [False, True, True, True])

    def test_step_transitions_refresh_parent_and_unrelated_reruns_are_read_only(self):
        a = self.start()
        self.manual(a, steps="A\nB")
        b = self.start()
        a.checkbox[1].check().run()
        self.boxes(a, [False, True, False])
        a.checkbox[2].check().run()
        self.boxes(a, [True] * 3)
        with patch.object(TaskService, "set_task_done_with_steps") as parent, \
                patch.object(TaskService, "set_step_done_with_parent") as step:
            b.run()
            self.boxes(b, [True] * 3)
            parent.assert_not_called()
            step.assert_not_called()
        b.checkbox[1].uncheck().run()
        self.boxes(b, [False, False, True])
        self.boxes(a.run(), [False, False, True])
        self.boxes(self.start(), [False, False, True])

    def test_no_steps_can_complete_and_reopen(self):
        a = self.start()
        self.manual(a, steps="")
        a.checkbox[0].check().run()
        self.boxes(self.start(), [True])
        a.checkbox[0].uncheck().run()
        self.boxes(self.start(), [False])

    def test_adding_step_unchecks_completed_parent_in_both_modes(self):
        for mode in ("session", "sqlite"):
            with self.subTest(mode=mode):
                os.environ["TASK_STORAGE_MODE"] = mode
                a = self.start()
                self.manual(a, steps="A")
                a.checkbox[0].check().run()
                self.edit(a)
                self.click(a, "Add step")
                a.text_input[-1].set_value("B")
                self.click(a, "Save changes")
                self.boxes(a, [False, True, False])
                self.boxes(a.run(), [False, True, False])
                self.assertTrue(any("0/1 completed" in c.value for c in a.caption))
        self.boxes(self.start(), [False, True, False])

    def test_duplicate_steps_rename_move_and_remove_keep_ids_in_both_modes(self):
        for mode in ("session", "sqlite"):
            with self.subTest(mode=mode):
                os.environ["TASK_STORAGE_MODE"] = mode
                a = self.start()
                self.manual(a, steps="Read\nRead\nRemove")
                a.checkbox[1].check().run()
                first, second, _ = a.session_state["tasks"][0]["steps"]
                self.edit(a)
                a.text_input[4].set_value("Revised")
                self.click(a, "↓", 0)
                self.click(a, "✕", 2)
                self.click(a, "Save changes")
                self.boxes(a, [False, False, True])
                expected = [second, dict(first, title="Revised")]
                self.assertEqual(a.session_state["tasks"][0]["steps"], expected)
        self.assertEqual(self.db.get_all_tasks()[0]["steps"], expected)

    def test_legacy_deadline_metadata_and_explicit_clearing(self):
        self.db.initialize()
        stamp = "2026-03-05T12:30:00.123-05:00"
        task = task_dao.create_task({"title": "Old", "deadline": stamp, "priority": "high",
                                     "status": "pending"}, self.path)
        a = self.start()
        self.edit(a)
        a.text_input[2].set_value("Changed")
        self.click(a, "Save changes")
        saved = self.db.get_task(task["id"])
        self.assertEqual((saved["title"], saved["deadline"], saved["status"]),
                         ("Changed", stamp, "pending"))
        self.edit(a)
        a.text_input[3].set_value("2028-01-01T00:00:00Z")
        self.click(a, "Save changes")
        self.assertTrue(a.error)
        self.assertEqual(self.db.get_task(task["id"]), saved)
        a.text_input[3].set_value("")
        a.selectbox[1].set_value("Not set")
        self.click(a, "Save changes")
        cleared = self.db.get_task(task["id"])
        self.assertIsNone(cleared["priority"])
        self.assertIsNone(cleared["deadline"])

    def test_concurrent_checklist_conflict_keeps_draft_and_shows_latest(self):
        a = self.start()
        self.manual(a, steps="A\nB")
        self.edit(a)
        a.text_input[2].set_value("My draft")
        a.text_input[4].set_value("My rename").run()
        b = self.start()
        self.edit(b)
        self.click(b, "Add step")
        b.text_input[-1].set_value("New step")
        self.click(b, "Save changes")
        latest, = self.db.get_all_tasks()
        a.run()
        self.click(a, "Save changes")
        self.assertTrue(a.warning)
        self.assertIn("New step", a.text[0].value)
        self.assertEqual(a.text_input[2].value, "My draft")
        self.assertEqual(a.text_input[4].value, "My rename")
        self.click(a, "Save changes")
        self.assertEqual(self.db.get_all_tasks(), [latest])
        self.click(a, "Discard draft and reload")
        self.assertFalse(a.warning)
        self.assertEqual(a.text_input[-1].value, "New step")

    def test_title_only_save_preserves_another_sessions_checklist_and_priority(self):
        a = self.start()
        self.manual(a, steps="One")
        self.edit(a)
        original, = self.db.get_all_tasks()
        self.db.edit_task_if_current(original["id"], {
            "steps": original["steps"] + [{"title": "Two"}], "priority": "medium",
        }, original=original)
        a.text_input[2].set_value("New title")
        with patch.object(TaskService, "edit_task", side_effect=AssertionError):
            self.click(a, "Save changes")
        saved, = self.db.get_all_tasks()
        self.assertEqual((saved["title"], saved["priority"]), ("New title", "medium"))
        self.assertEqual([s["title"] for s in saved["steps"]], ["One", "Two"])

    def test_database_initialization_failure_is_redacted_and_stops_app(self):
        os.environ["TASK_DB_PATH"] = str(self.path.parent)
        a = self.start(False)
        self.assertTrue(a.error)
        self.assertNotIn(str(self.path.parent), a.error[0].value)
        self.assertFalse(a.radio)
        self.assertFalse(a.chat_input)

    def test_missing_database_after_startup_does_not_reset_or_fall_back(self):
        a = self.start()
        self.manual(a)
        self.path.rename(self.path.with_suffix(".backup"))
        a.run()
        self.assertFalse(a.exception)
        self.assertTrue(a.error)
        self.assertFalse(a.radio)
        self.assertFalse(self.path.exists())

    def test_failed_approval_keeps_suggestion_and_allows_identical_separate_tasks(self):
        a = self.start(False)
        self.chat.return_value = AgentResponse(message="Plan", tasks=[
            TaskSuggestion(title="Plan"), TaskSuggestion(title="Plan")])
        a.chat_input[0].set_value("Plan").run()
        with patch.object(TaskService, "create_approved_task", side_effect=sqlite3.Error("private")):
            self.click(a, "Add to my tasks")
        self.assertTrue(a.error)
        self.assertEqual(len(a.session_state["messages"][-1]["suggested_tasks"]), 2)
        self.assertEqual(self.db.get_all_tasks(), [])
        self.click(a, "Add to my tasks")
        self.click(a, "Add to my tasks")
        one, two = self.db.get_all_tasks()
        self.assertEqual(one["title"], two["title"])
        self.assertNotEqual(one["id"], two["id"])

    def test_deleted_task_during_edit_preserves_draft_without_recreation(self):
        a = self.start()
        self.manual(a)
        self.edit(a)
        a.text_input[2].set_value("My draft").run()
        task_dao.delete_task(a.session_state["tasks"][0]["id"], self.path)
        a.run()
        self.assertFalse(a.exception)
        self.assertTrue(a.warning)
        self.assertEqual(a.text_input[2].value, "My draft")
        self.assertTrue(next(b for b in a.button if b.label == "Save changes").disabled)
        self.click(a, "Cancel")
        self.assertEqual(self.db.get_all_tasks(), [])

    def test_checkbox_and_edit_failure_restore_database_view_and_keep_draft(self):
        a = self.start()
        self.manual(a, steps="One")
        saved, = self.db.get_all_tasks()
        with patch.object(TaskService, "set_task_done_with_steps", side_effect=sqlite3.Error("private")):
            a.checkbox[0].check().run()
        self.boxes(a, [False, False])
        self.assertTrue(a.error)
        self.edit(a)
        a.text_input[2].set_value("Draft")
        with patch.object(TaskService, "edit_task_if_current", side_effect=sqlite3.Error("private")):
            self.click(a, "Save changes")
        self.assertTrue(a.error)
        self.assertNotIn("private", a.error[0].value)
        self.assertEqual(a.text_input[2].value, "Draft")
        self.assertEqual(self.db.get_all_tasks(), [saved])

    def test_persisted_task_chat_and_documents_remain_session_scoped(self):
        a = self.start()
        self.manual(a, steps="Outline")
        a.checkbox[1].check().run()
        b = self.start()
        tid = b.session_state["tasks"][0]["id"]
        b.button(key=f"discuss_{tid}").click().run()
        b.file_uploader[0].upload("brief.txt", b"Only here", "text/plain").run()
        b.chat_input[0].set_value("Next?").run()
        context = self.chat.call_args.args[2]
        self.assertIn("Task: Report", context)
        self.assertIn("[x] Outline", context)
        self.assertIn("Only here", context)
        self.click(b, "✕")
        b.chat_input[0].set_value("Again?").run()
        self.assertNotIn("Only here", self.chat.call_args.args[2])
        a.button(key=f"discuss_{tid}").click().run()
        self.assertEqual(a.session_state["messages"], [])
        self.assertEqual(a.session_state["documents"][tid], [])
