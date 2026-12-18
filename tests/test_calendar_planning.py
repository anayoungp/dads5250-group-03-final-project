"""Synthetic FreeBusy responses and isolated Streamlit calendar commands."""

import asyncio
import os
import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

from streamlit.testing.v1 import AppTest

from src import calendar_client as client, calendar_planning as planner
from src.calendar_auth import SCOPES
from src.chat_agent import FocusEstimates
from src.chat_validation import AgentResponse
from src.task_service import TaskService
from src.task_workflow import make_task


ZONE = ZoneInfo("America/New_York")
NOW = datetime(2027, 3, 13, 10, 27, 11, tzinfo=ZONE)
START = "2027-03-14T13:00:00+00:00"
END = "2027-03-14T21:00:00+00:00"
APP = Path(__file__).resolve().parents[1] / "app.py"


def span(start, end):
    return {"start": start, "end": end}


def reply(start=START, end=END):
    return {"status": "ok", "calendar": "primary", "timezone": "UTC",
            "range": span(start, end), "busy": [], "free": [span(start, end)]}


def split_day():
    first = "2027-03-14T13:20:00Z"
    last = "2027-03-14T20:30:00Z"
    return dict(reply(), free=[span(START, first), span(last, END)], busy=[span(first, last)])


class ValidationTests(unittest.TestCase):
    def invalid(self, data):
        result = client.validate_availability(data, START, END)
        self.assertEqual(result["status"], "unknown")
        self.assertNotIn("free", result)
        self.assertNotIn("busy", result)
        self.assertNotIn("PRIVATE", str(result))

    def test_complete_partition_and_equivalent_offsets(self):
        data = split_day()
        self.assertEqual(client.validate_availability(data, "2027-03-14T09:00-04:00", END), data)
        booked = dict(reply(), free=[], busy=[span(START, END)])
        self.assertEqual(client.validate_availability(booked, START, END), booked)

    def test_invalid_types_status_metadata_and_private_fields(self):
        for data in (None, [], {}, {"status": "ok"}, dict(reply(), status="other"),
                     dict(reply(), timezone="EST"), dict(reply(), calendar="other"),
                     dict(reply(), free=None), dict(reply(), busy={}),
                     dict(reply(), status="unknown"), dict(reply(), error={"code": "PRIVATE"}),
                     dict(reply(), free=[dict(span(START, END), summary="PRIVATE")]),
                     {"status": "unknown", "error": {"message": "PRIVATE", "code": "other"}}):
            with self.subTest(data=data):
                self.invalid(data)

    def test_invalid_timestamps_and_reversed_periods(self):
        for period in (None, {}, [], span(END, END), span(END, START),
                       span("2027-03-14T13:00:00", END), span("2027-02-30T09:00Z", END),
                       span("2027-03-14T13:00:00+00:60", END), span(START, 42)):
            with self.subTest(period=period):
                self.invalid(dict(reply(), free=[period]))

    def test_gaps_overlaps_holes_and_wrong_range(self):
        mid = "2027-03-14T15:00Z"
        for data in (dict(reply(), free=[]), dict(reply(), range=span(mid, END)),
                     dict(reply(), free=[span(START, mid)]),
                     dict(reply(), busy=[span(mid, END)]),
                     dict(reply(), free=[span(START, END), span(mid, END)]),
                     dict(reply(), free=[span(START, "2027-03-14T22:00Z")]),
                     dict(reply(), free=[span("2027-03-14T12:00Z", END)]),
                     dict(split_day(), free=split_day()["free"][::-1])):
            with self.subTest(data=data):
                self.invalid(data)

    def test_bad_request_never_starts_stdio(self):
        with patch.object(client, "stdio_client") as stdio:
            result = asyncio.run(client.get_calendar_availability(END, START))
            self.assertEqual(result["error"]["code"], "invalid_range")
            stdio.assert_not_called()

    def test_timeout_is_redacted(self):
        with patch.object(client, "stdio_client", side_effect=asyncio.TimeoutError("PRIVATE")):
            result = asyncio.run(client.get_calendar_availability(START, END))
        self.assertEqual(result["error"]["code"], "timeout")
        self.assertNotIn("PRIVATE", str(result))

    def test_scope_is_still_freebusy_only(self):
        self.assertEqual(SCOPES, ["https://www.googleapis.com/auth/calendar.freebusy"])


class CalendarTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            "CALENDAR_ENABLED": "true", "CALENDAR_TIMEZONE": ZONE.key,
            "TASK_STORAGE_MODE": "session", "PYTHON_DOTENV_DISABLED": "1",
            "TASK_DB_PATH": str(Path(self.enterContext(TemporaryDirectory())) / "test.db"),
        }))
        self.now = self.enterContext(patch.object(planner, "_now", return_value=NOW))
        self.lookup = self.enterContext(patch.object(client, "get_calendar_availability",
                                                     new_callable=AsyncMock))
        self.lookup.return_value = split_day()
        self.ai = self.enterContext(patch("src.chat_agent.get_openai_client"))
        self.parse = self.ai.return_value.with_options.return_value.responses.parse
        self.parse.return_value.output_parsed = FocusEstimates(minutes=[60, 30])
        self.chat = self.enterContext(patch("src.chat_service.process_chat",
                                            return_value=AgentResponse(message="OK")))
        self.tasks = [make_task({"title": "Later", "steps": ["Private step"]}, "Private source"),
                      make_task({"title": "Earlier", "priority": "high", "deadline": "2027-03-13"}),
                      dict(make_task({"title": "Closed"}), done=True)]

    def test_disabled_by_default_and_false_like_settings(self):
        for value in (None, "false", "1", "yes"):
            if value is None:
                del os.environ["CALENDAR_ENABLED"]
            else:
                os.environ["CALENDAR_ENABLED"] = value
            self.assertEqual(planner.calendar_reply(("plan", 1), self.tasks), planner.DISABLED)
        self.lookup.assert_not_called()
        self.ai.assert_not_called()

    def test_commands_and_unsupported_range(self):
        for phrase, expected in (
            ("Check my availability tomorrow.", ("check", 1)),
            ("Help me schedule my remaining tasks tomorrow.", ("plan", 1)),
            ("When do I have time to work on my tasks?", ("check", 0)),
            ("Plan my day around my calendar.", ("plan", 0)),
            ("Do not check my calendar", None), ("Prioritize my day", None),
        ):
            self.assertEqual(planner.calendar_request(phrase), expected)
        for text in ("Check my availability yesterday", "Check my availability tomorrow 4-6pm"):
            self.assertEqual(planner.calendar_reply(planner.calendar_request(text), []), planner.UNSUPPORTED)
        self.lookup.assert_not_called()

    def test_timezone_dst_boundaries_and_local_date(self):
        for month, day, utc_hour in ((3, 13, 13), (11, 6, 14)):
            now = datetime(2027, month, day, 23, 30, tzinfo=ZONE)
            target, start, end = planner.day_window(now, 1)
            self.assertEqual(target.day, day + 1)
            self.assertEqual(start.hour, utc_hour)
            self.assertEqual(end - start, timedelta(hours=8))
            self.assertEqual(start.astimezone(ZONE).hour, 9)

    def test_configured_timezone_and_invalid_zone(self):
        os.environ["CALENDAR_TIMEZONE"] = "UTC"
        self.now.return_value = NOW.astimezone(timezone.utc)
        self.lookup.side_effect = lambda start, end: reply(start, end)
        text = planner.calendar_reply(("check", 1), [])
        self.assertIn("09:00–17:00 UTC", text)
        self.lookup.assert_awaited_once_with("2027-03-14T09:00:00+00:00", "2027-03-14T17:00:00+00:00")
        os.environ["CALENDAR_TIMEZONE"] = "Invalid/Zone"
        self.assertIn("timezone unavailable", planner.calendar_reply(("check", 1), []))
        self.assertEqual(self.lookup.await_count, 1)

    def test_today_rounds_inward_and_excludes_time_spent_waiting(self):
        self.lookup.side_effect = lambda start, end: reply(start, end)
        self.now.side_effect = [NOW, NOW + timedelta(minutes=1), NOW + timedelta(minutes=2)]
        text = planner.calendar_reply(("plan", 0), self.tasks)
        self.lookup.assert_awaited_once_with("2027-03-13T15:28:00+00:00", "2027-03-13T22:00:00+00:00")
        self.assertIn("10:30–11:30  Earlier", text)
        self.assertIn("11:30–12:00  Later", text)

    def test_after_hours_and_empty_tasks_skip_network(self):
        self.assertIn("No open tasks", planner.calendar_reply(("plan", 1), self.tasks[2:]))
        self.now.return_value = NOW.replace(hour=17)
        self.assertIn("No remaining", planner.calendar_reply(("plan", 0), self.tasks))
        self.lookup.assert_not_called()
        self.ai.assert_not_called()

    def test_missing_auth_unavailable_and_malformed_data(self):
        for code in ("authentication", "api_error", "calendar_unavailable", "timeout"):
            self.lookup.return_value = {"status": "unknown", "error": {"code": code, "message": "PRIVATE"}}
            text = planner.calendar_reply(("plan", 1), self.tasks)
            self.assertIn("authentication required" if code == "authentication" else "unavailable", text)
            self.assertNotIn("PRIVATE", text)
        self.lookup.return_value = dict(reply(), free=[])
        self.assertEqual(planner.calendar_reply(("plan", 1), self.tasks), planner.UNAVAILABLE)
        self.lookup.side_effect = OSError("PRIVATE")
        self.assertEqual(planner.calendar_reply(("check", 1), self.tasks), planner.UNAVAILABLE)
        self.ai.assert_not_called()

    def test_full_calendar_and_short_gap_do_not_trigger_ai(self):
        self.lookup.return_value = dict(reply(), busy=[span(START, END)], free=[])
        self.assertIn("No available time", planner.calendar_reply(("plan", 1), self.tasks))
        mid = "2027-03-14T13:14:59Z"
        self.lookup.return_value = dict(reply(), busy=[span(mid, END)], free=[span(START, mid)])
        self.assertIn("at least 15", planner.calendar_reply(("plan", 1), self.tasks))
        self.ai.assert_not_called()

    def test_estimates_cannot_cross_busy_time_or_disclose_private_context(self):
        original = deepcopy(self.tasks)
        text = planner.calendar_reply(("plan", 1), self.tasks)
        self.assertIn("09:00–09:15  Earlier", text)
        self.assertIn("16:30–17:00  Later", text)
        self.assertIn("Nothing was booked", text)
        self.assertEqual(self.tasks, original)
        args = self.parse.call_args.kwargs["input"][0]["content"]
        for private in ("Closed", "Private", self.tasks[0]["id"], START, END, "13:20", "20:30"):
            self.assertNotIn(private, args)
        for required in ("Earlier", "Later", "high", "steps_completed", "deadline", "max_minutes"):
            self.assertIn(required, args)

    def test_invalid_model_or_missing_key_uses_bounded_local_estimates(self):
        for error in (RuntimeError("PRIVATE"), None):
            self.parse.side_effect = error
            self.parse.return_value.output_parsed = None
            text = planner.calendar_reply(("plan", 1), self.tasks)
            self.assertIn("local estimates", text)
            self.assertIn("09:00–09:15  Earlier", text)
            self.assertNotIn("PRIVATE", text)

    def test_bad_duration_count_or_values_never_control_the_schedule(self):
        with patch.object(planner, "estimate_focus_minutes") as estimate:
            for invalid in ([], [30], [-15, 60], [600, 45], ["30", 15], [False, 30]):
                estimate.return_value = invalid
                text = planner.calendar_reply(("plan", 1), self.tasks)
                self.assertIn("local estimates", text)
                self.assertIn("16:30–17:00  Later", text)

    def test_calendar_command_respects_input_limit(self):
        app = AppTest.from_file(str(APP), default_timeout=15).run()
        app.chat_input[0].set_value("Check my availability" + " " * 5001 + "tomorrow").run()
        self.assertFalse(app.exception)
        self.assertTrue(app.error)
        self.lookup.assert_not_called()
        self.ai.assert_not_called()

    def test_task_chat_only_shares_active_open_task_and_no_documents(self):
        app = AppTest.from_file(str(APP), default_timeout=15).run()
        self.tasks[0]["steps"][0]["done"] = True
        app.session_state["tasks"] = self.tasks
        app.radio[0].set_value("Tasks").run()
        app.button(key="discuss_" + self.tasks[0]["id"]).click().run()
        app.file_uploader[0].upload("notes.txt", b"unrelated document", "text/plain").run()
        self.parse.return_value.output_parsed = FocusEstimates(minutes=[15])
        app.chat_input[0].set_value("Help me schedule my remaining tasks for tomorrow").run()
        self.assertFalse(app.exception)
        self.assertIn("Later (review)", app.session_state["messages"][-1]["content"])
        payload = self.parse.call_args.kwargs["input"][0]["content"]
        self.assertIn("Later", payload)
        for hidden in ("Earlier", "Closed", "Private", "unrelated document"):
            self.assertNotIn(hidden, payload)
        self.chat.assert_not_called()

    def test_many_tasks_do_not_overlap_or_exceed_window(self):
        start = datetime.fromisoformat(START)
        for length in (0, 14, 15, 31, 61, 120, 239):
            end = start + timedelta(minutes=length)
            blocks = planner.allocate([(start, end)], [15, 30, 45, 60] * 5)
            previous = start
            for left, right in blocks:
                self.assertLessEqual(previous, left)
                self.assertGreater(right, left)
                self.assertLessEqual(right, end)
                previous = right

    def test_integrations_control_and_ordinary_reruns_in_both_modes(self):
        for mode in ("session", "sqlite"):
            with self.subTest(mode=mode):
                self.lookup.reset_mock()
                os.environ["TASK_STORAGE_MODE"] = mode
                db = TaskService(os.environ["TASK_DB_PATH"])
                if mode == "sqlite":
                    db.initialize()
                    db.create_manual_task("Later")
                    db.create_manual_task("Earlier", priority="high")
                app = AppTest.from_file(str(APP), default_timeout=15).run()
                if mode == "session":
                    app.session_state["tasks"] = deepcopy(self.tasks)
                original = deepcopy(app.session_state["tasks"])
                app.radio[0].set_value("Integrations").run()
                app.radio[1].set_value("Tomorrow").run()
                self.lookup.assert_not_called()
                next(b for b in app.button if b.label == "Plan my tasks").click().run()
                self.assertFalse(app.exception)
                self.assertIn("09:00–09:15  Earlier", app.session_state["messages"][-1]["content"])
                app.run()
                app.chat_input[0].set_value("Help me focus").run()
                self.assertEqual(self.chat.call_args.args[1], [])
                app.radio[0].set_value("Tasks").run()
                self.assertFalse(app.exception)
                self.lookup.assert_awaited_once_with(START, END)
                self.assertEqual(app.session_state["tasks"], original)
                if mode == "sqlite":
                    self.assertEqual(db.get_all_tasks(), original)

    def test_explicit_availability_then_failure_does_not_reuse_old_result(self):
        app = AppTest.from_file(str(APP), default_timeout=15).run()
        app.chat_input[0].set_value("Check my availability tomorrow.").run()
        self.assertIn("09:00–09:20", app.session_state["messages"][-1]["content"])
        self.lookup.side_effect = TimeoutError()
        app.chat_input[0].set_value("Check my availability tomorrow").run()
        self.assertEqual(app.session_state["messages"][-1]["content"], planner.UNAVAILABLE)
        self.chat.assert_not_called()
        self.ai.assert_not_called()
        app.chat_input[0].set_value("Plan a project").run()
        self.chat.assert_called_once()
        self.assertEqual(self.lookup.await_count, 2)
