import os
from pathlib import Path
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from src.chat_validation import AgentResponse, TaskSuggestion


@patch.dict("os.environ", {"TASK_STORAGE_MODE": "session"})
class TaskReviewTests(unittest.TestCase):
    def test_title_edit_after_reopening_keeps_dashboard_and_filters_in_sync(self):
        path = Path(__file__).resolve().parents[1] / "app.py"
        with patch("src.chat_service.process_chat") as chat:
            app = AppTest.from_file(str(path), default_timeout=15).run()
            app.radio[0].set_value("Tasks").run()
            app.text_input[0].set_value("Report")
            app.text_area[0].set_value("Draft\nReview\nPublish")
            app.button[0].click().run()
            app.checkbox[0].check().run()
            self.assertTrue(app.session_state["tasks"][0]["done"])
            app.checkbox[0].uncheck().run()
            self.assertEqual([box.value for box in app.checkbox], [False, True, True, True])
            app.button(key="edit_" + app.session_state["tasks"][0]["id"]).click().run()
            app.text_input[2].set_value("Final report")
            next(button for button in app.button if button.label == "Save changes").click().run()
            self.assertFalse(app.exception)
            task, = app.session_state["tasks"]
            self.assertEqual(task["title"], "Final report")
            self.assertFalse(task["done"])
            self.assertTrue(any("0/1 completed" in text.value for text in app.caption))
            self.assertEqual([box.value for box in app.checkbox], [False, True, True, True])
            app.radio(key="task_filter").set_value("Completed").run()
            self.assertFalse(app.exception)
            self.assertEqual(len(app.checkbox), 0)
            app.radio(key="task_filter").set_value("In progress").run()
            self.assertFalse(app.exception)
            self.assertEqual([box.value for box in app.checkbox], [False, True, True, True])
            chat.assert_not_called()

    def test_draft_requires_confirmation_and_saves_edits(self):
        response = AgentResponse(
            message="First write a report, then send an email.",
            tasks=[TaskSuggestion(title="Prepare slides", priority="medium", steps=["Outline"])],
        )
        with patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test-placeholder"}):
            app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py")).run()
            with patch("src.chat_service.process_chat", return_value=response):
                app.chat_input[0].set_value("Help me prepare").run()

            self.assertEqual(app.session_state["tasks"], [])
            self.assertFalse(app.exception)
            draft_reply = app.session_state["messages"][-1]["content"]
            self.assertIn("Prepare slides", draft_reply)
            self.assertIn("Outline", draft_reply)
            self.assertNotIn("write a report", draft_reply)

            app.text_input[0].set_value(" ")
            app.button[0].click().run()
            self.assertEqual(app.session_state["tasks"], [])
            self.assertTrue(app.error)

            app.text_input[0].set_value("Make final slides")
            app.text_input[1].set_value("2026-12-20")
            app.text_area[0].set_value("Outline\nCreate slides")
            app.selectbox[0].set_value("High")
            app.button[0].click().run()

            self.assertFalse(app.exception)
            saved = app.session_state["tasks"]
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0]["title"], "Make final slides")
            self.assertEqual(saved[0]["priority"], "high")
            self.assertEqual(saved[0]["deadline"], "2026-12-20")
            self.assertEqual(saved[0]["source_message"], "Help me prepare")
            self.assertEqual([step["title"] for step in saved[0]["steps"]],
                             ["Outline", "Create slides"])
            self.assertEqual(app.session_state["messages"][-1]["suggested_tasks"], [])
            saved_reply = app.session_state["messages"][-1]["content"]
            self.assertIn("Make final slides", saved_reply)
            self.assertIn("Create slides", saved_reply)
            self.assertNotIn("Prepare slides", saved_reply)

            app.radio[0].set_value("Tasks").run()
            self.assertFalse(app.exception)
            self.assertEqual([item.label for item in app.checkbox[1:]],
                             ["Outline", "Create slides"])
            app.checkbox[1].check().run()
            self.assertTrue(app.session_state["tasks"][0]["steps"][0]["done"])
            self.assertFalse(app.session_state["tasks"][0]["done"])
            app.button(key="edit_" + saved[0]["id"]).click().run()
            self.assertEqual(app.text_input[2].value, "Make final slides")
            self.assertEqual(app.text_input[3].value, "2026-12-20")
            app.text_input[2].set_value("Final demo slides")
            app.text_input[5].set_value("Rehearse demo")
            next(button for button in app.button if button.label == "Save changes").click().run()
            self.assertEqual(len(app.session_state["tasks"]), 1)
            updated = app.session_state["tasks"][0]
            self.assertEqual(updated["id"], saved[0]["id"])
            self.assertEqual(updated["title"], "Final demo slides")
            self.assertEqual([step["title"] for step in updated["steps"]],
                             ["Outline", "Rehearse demo"])
            self.assertTrue(updated["steps"][0]["done"])
            self.assertFalse(updated["steps"][1]["done"])
            app.button(key="discuss_" + updated["id"]).click().run()
            self.assertEqual(app.radio[0].value, "Conversation")
            self.assertEqual(app.session_state["active_task_id"], updated["id"])
            with patch("src.chat_service.process_chat", return_value=AgentResponse(message="OK")) as process:
                app.chat_input[0].set_value("What's next?").run()
            context = process.call_args.args[2]
            self.assertIn("Final demo slides", context)
            self.assertIn("Priority: high", context)
            self.assertIn("Deadline: 2026-12-20", context)
            self.assertIn("[x] Outline", context)
            self.assertIn("[ ] Rehearse demo", context)
            app.radio[0].set_value("Tasks").run()
            self.assertEqual(app.session_state["tasks"][0]["steps"][0]["done"], True)


if __name__ == "__main__":
    unittest.main()
