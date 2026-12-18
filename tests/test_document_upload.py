"""Exercise the Streamlit attachment controls with a local chat double."""

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from src.chat_validation import AgentResponse, TaskSuggestion


APP = Path(__file__).resolve().parents[1] / "app.py"


class DocumentUploadTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            "TASK_STORAGE_MODE": "session", "OPENAI_API_KEY": "offline-test", "PYTHON_DOTENV_DISABLED": "1",
        }))
        self.chat = self.enterContext(patch("src.chat_service.process_chat"))
        self.chat.return_value = AgentResponse(message="Ready.")
        self.app = AppTest.from_file(str(APP), default_timeout=15).run()
        self.assertFalse(self.app.exception)

    def attach(self, name, data):
        self.app.file_uploader[0].upload(name, data, "text/plain").run()
        self.assertFalse(self.app.exception)

    def click(self, label):
        matches = [button for button in self.app.button if button.label == label]
        self.assertEqual(len(matches), 1, label)
        matches[0].click().run()
        self.assertFalse(self.app.exception)

    def ask(self, message):
        before = self.chat.call_count
        self.app.chat_input[0].set_value(message).run()
        self.assertFalse(self.app.exception)
        self.assertEqual(self.chat.call_count, before + 1)
        question, history, context = self.chat.call_args.args
        self.assertEqual(question, message)
        return history, context

    def create_task_chat(self, title):
        self.app.radio[0].set_value("Tasks").run()
        self.app.text_input[0].set_value(title)
        self.click("Add to my tasks")
        task_id = self.app.session_state["tasks"][-1]["id"]
        self.app.button(key=f"discuss_{task_id}").click().run()
        self.assertFalse(self.app.exception)
        self.assertEqual(self.app.session_state["active_task_id"], task_id)
        return task_id

    def test_successful_attachment_reaches_chat_as_separate_context(self):
        self.attach("notes.txt", "Café & 東京".encode())
        self.assertFalse(self.app.error)
        self.assertTrue(self.app.success)
        self.chat.assert_not_called()
        history, context = self.ask("Summarize")
        self.assertEqual(history, [])
        self.assertIn("DOCUMENT: notes.txt", context)
        self.assertIn("Café & 東京", context)
        history, repeated = self.ask("Next steps?")
        self.assertEqual(repeated, context)
        self.assertEqual(history, [{"role": "user", "content": "Summarize"},
                                   {"role": "assistant", "content": "Ready."}])

    def test_duplicate_bytes_under_different_names_are_attached_once(self):
        self.attach("original.txt", b"Unique content")
        self.attach("renamed.txt", b"Unique content")
        self.app.run()
        self.assertEqual(len(self.app.session_state["documents"][None]), 1)
        _, context = self.ask("Plan")
        self.assertEqual(context.count("Unique content"), 1)
        self.assertIn("original.txt", context)
        self.assertNotIn("renamed.txt", context)

    def test_removing_one_attachment_keeps_the_other_across_reruns(self):
        self.attach("one.txt", b"Remove this")
        self.attach("two.md", b"Keep this")
        _, before = self.ask("Use both")
        self.assertIn("Remove this", before)
        self.assertIn("Keep this", before)
        first = self.app.session_state["documents"][None][0]
        self.app.button(key=f"remove_general_{first['id']}").click().run()
        self.app.run()
        _, after = self.ask("What remains?")
        self.assertNotIn("one.txt", after)
        self.assertNotIn("Remove this", after)
        self.assertIn("two.md", after)
        self.assertIn("Keep this", after)

    def test_removed_file_can_be_reattached(self):
        self.attach("brief.txt", b"Project brief")
        self.click("✕")
        self.assertEqual(self.ask("No files")[1], "")
        self.attach("brief.txt", b"Project brief")
        self.assertEqual(self.ask("Read again")[1].count("Project brief"), 1)

    def test_invalid_upload_reports_error_without_losing_valid_attachment(self):
        self.attach("good.txt", b"Valid notes")
        self.attach("bad.txt", b"\xff")
        self.assertTrue(any("bad.txt" in error.value for error in self.app.error))
        _, context = self.ask("Read notes")
        self.assertIn("Valid notes", context)
        self.assertNotIn("bad.txt", context)

    def test_general_and_task_context_are_separate_and_restored(self):
        self.attach("general.txt", b"General only")
        _, general = self.ask("General question")
        self.create_task_chat("Slides")
        self.attach("slides.md", b"Slides only")
        history, task = self.ask("Task question")
        self.assertEqual(history, [])
        self.assertIn("Task: Slides", task)
        self.assertIn("Slides only", task)
        self.assertNotIn("General only", task)
        self.click("Back to general conversation")
        history, restored = self.ask("Continue")
        self.assertEqual(restored, general)
        self.assertIn("General only", restored)
        self.assertNotIn("Slides only", restored)
        self.assertEqual([m["content"] for m in history], ["General question", "Ready."])

    def test_duplicate_detection_and_removal_are_scoped_to_each_task(self):
        first = self.create_task_chat("One")
        self.attach("first.txt", b"Shared reference")
        self.create_task_chat("Two")
        _, task_only = self.ask("Empty?")
        self.assertIn("Task: Two", task_only)
        self.assertNotIn("DOCUMENT:", task_only)
        self.assertNotIn("Shared reference", task_only)
        self.attach("second.txt", b"Shared reference")
        self.assertIn("second.txt", self.ask("Read")[1])
        self.click("✕")
        self.assertEqual(self.ask("After removal")[1], task_only)
        self.app.radio[0].set_value("Tasks").run()
        self.app.button(key=f"discuss_{first}").click().run()
        _, context = self.ask("First task")
        self.assertIn("Task: One", context)
        self.assertNotIn("second.txt", context)
        self.assertIn("first.txt", context)
        self.assertIn("Shared reference", context)

    def test_approval_preserves_attachment_in_originating_conversation(self):
        self.chat.return_value = AgentResponse(
            message="Review the plan.",
            tasks=[TaskSuggestion(title="Draft", steps=["Outline"])],
        )
        self.attach("brief.txt", b"Deadline Friday")
        _, before = self.ask("Plan the assignment")
        self.assertIn("Deadline Friday", before)
        self.app.text_input[0].set_value("Final report")
        self.click("Add to my tasks")
        self.chat.assert_called_once()
        saved, = self.app.session_state["tasks"]
        self.assertEqual(saved["title"], "Final report")
        self.assertEqual(saved["source_message"], "Plan the assignment")
        self.assertNotIn("Deadline Friday", str(saved))
        self.chat.return_value = AgentResponse(message="Ready.")
        self.assertEqual(self.ask("What is due?")[1], before)
        self.app.radio[0].set_value("Tasks").run()
        self.app.button(key=f"discuss_{saved['id']}").click().run()
        self.assertEqual(self.app.session_state["active_task_id"], saved["id"])
        history, context = self.ask("New conversation")
        self.assertEqual(history, [])
        self.assertIn("Task: Final report", context)
        self.assertIn("Outline", context)
        self.assertNotIn("DOCUMENT:", context)
        self.assertNotIn("Deadline Friday", context)
