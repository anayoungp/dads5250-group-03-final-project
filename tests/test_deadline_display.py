"""Regression tests for dashboard dates and legacy stored values."""

import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from src.task_workflow import deadline_is_overdue, deadline_label, make_task


@patch.dict("os.environ", {"TASK_STORAGE_MODE": "session"})
class DeadlineDisplayTests(unittest.TestCase):
    def test_day_without_leading_zero(self):
        self.assertEqual(deadline_label("2026-12-03"), "Dec 3, 2026")
        self.assertEqual(deadline_label("2026-12-20"), "Dec 20, 2026")

    def test_optional_deadline(self):
        for value in (None, ""):
            self.assertEqual(deadline_label(value), "No deadline")
            self.assertFalse(deadline_is_overdue(value))

    def test_local_date_includes_the_entire_due_day(self):
        today = date.today()
        self.assertTrue(deadline_is_overdue((today - timedelta(days=1)).isoformat()))
        self.assertFalse(deadline_is_overdue(today.isoformat()))
        self.assertFalse(deadline_is_overdue((today + timedelta(days=1)).isoformat()))

    def test_legacy_timestamp_display_preserves_offset_and_precision(self):
        for stamp, overdue in (("2000-01-01T23:59:59.123-05:00", True),
                               ("2099-01-02T00:15:00Z", False),
                               ("2000-01-01T12:00:00", False)):
            with self.subTest(stamp=stamp):
                self.assertEqual(deadline_label(stamp), stamp)
                self.assertIs(deadline_is_overdue(stamp), overdue)

    def test_invalid_values_are_not_marked_overdue(self):
        for value in ("2026-02-29", "broken", "20260101", "2026-01-01T99:00Z", 123):
            with self.subTest(value=value):
                self.assertEqual(deadline_label(value), "Invalid deadline")
                self.assertFalse(deadline_is_overdue(value))

    def test_new_drafts_still_require_valid_dates(self):
        for value in ("2026-02-29", "2026-01-01T10:00:00Z", "20260101"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                make_task({"title": "Draft", "deadline": value})

    def test_dashboard_renders_mixed_deadlines_without_rewriting_them(self):
        values = ["2026-12-03", "2000-01-02T18:30:00+05:30", "invalid", None]
        tasks = [dict(make_task({"title": f"Task {i}"}), deadline=value)
                 for i, value in enumerate(values)]
        path = Path(__file__).resolve().parents[1] / "app.py"
        with patch("src.chat_service.process_chat") as chat:
            app = AppTest.from_file(str(path), default_timeout=15).run()
            app.session_state["tasks"] = tasks
            app.radio[0].set_value("Tasks").run()
            self.assertFalse(app.exception)
            self.assertEqual(len(app.checkbox), len(tasks))
            self.assertEqual([task["deadline"] for task in app.session_state["tasks"]], values)
            chat.assert_not_called()
