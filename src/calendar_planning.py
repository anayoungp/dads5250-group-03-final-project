"""Explicit local Calendar commands. Only the MCP tool establishes availability."""

import asyncio
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .chat_agent import estimate_focus_minutes
from .task_planning import planning_context


CHECK = "Check my availability"
PLAN = "Help me schedule my remaining tasks"
DISABLED = "Google Calendar is disabled. Enable it locally with CALENDAR_ENABLED=true and restart."
UNAVAILABLE = "Calendar temporarily unavailable. No availability was confirmed. Try again later."
UNSUPPORTED = "Choose today or tomorrow, 09:00–17:00 local time. Custom ranges are unsupported."


def enabled():
    return os.getenv("CALENDAR_ENABLED", "").strip().lower() == "true"


def calendar_request(message):
    """Match explicit commands only. Do not send arbitrary chat to the calendar."""
    text = " ".join(message.casefold().split()).rstrip(".?!").removeprefix("please ")
    for action, phrases in (
        ("check", (CHECK.lower(), "check my calendar availability", "check my calendar",
                   "when am i free", "when do i have time to work on my tasks")),
        ("plan", (PLAN.lower(), "schedule my tasks", "plan my day around my calendar",
                  "plan my tasks around my calendar", "help me schedule my tasks")),
    ):
        for phrase in phrases:
            if text in (phrase, phrase + " today", phrase + " tomorrow",
                        phrase + " for today", phrase + " for tomorrow"):
                return action, int(text.endswith(" tomorrow"))
            if text.startswith(phrase + " "):
                return "unsupported", 0
    return None


def _now(zone):
    return datetime.now(zone)


def _ceil_minute(instant):
    minute = instant.replace(second=0, microsecond=0)
    return minute if minute == instant else minute + timedelta(minutes=1)


def day_window(now, offset):
    """Use wall-clock work hours on the target date, then do interval math in UTC."""
    day = now.date() + timedelta(days=offset)
    start = datetime.combine(day, time(9), now.tzinfo).astimezone(timezone.utc)
    end = datetime.combine(day, time(17), now.tzinfo).astimezone(timezone.utc)
    return day, max(start, _ceil_minute(now.astimezone(timezone.utc))), end


def _lookup(start, end):
    from .calendar_client import get_calendar_availability, validate_availability

    args = start.isoformat(), end.isoformat()

    # A worker owns the event loop even when the caller already has a running loop.
    def query():
        return asyncio.run(get_calendar_availability(*args))

    with ThreadPoolExecutor(max_workers=1) as worker:
        result = worker.submit(query).result()
    return validate_availability(result, *args)


def _windows(free, now):
    """Round inward, including any time spent waiting for MCP and the model."""
    cutoff = _ceil_minute(now.astimezone(timezone.utc))
    windows = []
    for item in free:
        left = datetime.fromisoformat(item["start"].replace("Z", "+00:00")).astimezone(timezone.utc)
        right = datetime.fromisoformat(item["end"].replace("Z", "+00:00")).astimezone(timezone.utc)
        left = max(cutoff, _ceil_minute(left))
        right = right.replace(second=0, microsecond=0)
        if left < right:
            windows.append((left, right))
    return windows


def allocate(windows, estimates):
    """Place one focus block per task in rank order, using only whole 15-minute units."""
    blocks = []
    for cursor, end in windows:
        while len(blocks) < len(estimates) and cursor + timedelta(minutes=15) <= end:
            available = (end - cursor) // timedelta(minutes=15) * 15
            minutes = min(available, estimates[len(blocks)])
            finish = cursor + timedelta(minutes=minutes)
            blocks.append((cursor, finish))
            cursor = finish
    return blocks


def _span(left, right, zone):
    return f"{left.astimezone(zone):%H:%M}–{right.astimezone(zone):%H:%M}"


def calendar_reply(request, tasks):
    if not enabled():
        return DISABLED
    action, offset = request
    if action not in ("check", "plan") or offset not in (0, 1):
        return UNSUPPORTED
    try:
        zone = ZoneInfo(os.getenv("CALENDAR_TIMEZONE", "America/New_York"))
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return "Calendar timezone unavailable. Check CALENDAR_TIMEZONE and local timezone data."
    now = _now(zone)
    day, start, end = day_window(now, offset)
    if start >= end:
        return "No remaining planning time today. Try tomorrow (09:00–17:00)."
    if action == "plan":
        context = planning_context(tasks, now.date(), zone=zone)
        if not context:
            return "No open tasks to schedule. Add a task or check availability separately."
    try:
        result = _lookup(start, end)
    except Exception:
        return UNAVAILABLE
    if result["status"] != "ok":
        if result["error"]["code"] == "authentication":
            return "Calendar authentication required. Run python -m src.calendar_auth locally and retry."
        return UNAVAILABLE

    header = f"Calendar checked · {day} · {_span(start, end, zone)} {zone.key} · Read-only"
    windows = _windows(result["free"], _now(zone))
    if not windows:
        return header + "\nNo available time within this range."
    if action == "check":
        return header + "\nFree time: " + ", ".join(_span(a, b, zone) for a, b in windows)

    longest = max((b - a) // timedelta(minutes=15) * 15 for a, b in windows)
    if longest < 15:
        return header + "\nNo free block of at least 15 minutes."
    data = json.loads(context)
    items = data["tasks"]
    try:
        estimates = estimate_focus_minutes(items, day, min(longest, 60))
        if (not isinstance(estimates, list) or len(estimates) != len(items)
                or any(type(n) is not int or n not in (15, 30, 45, 60) for n in estimates)):
            raise ValueError
        label = "AI-estimated focus blocks"
    except Exception:
        estimates = [15 if item["steps_total"] and item["steps_total"] == item["steps_completed"]
                     else 30 for item in items]
        label = "AI estimates unavailable. Using local estimates"

    blocks = allocate(_windows(result["free"], _now(zone)), estimates)
    if not blocks:
        return header + "\nNo remaining free block of at least 15 minutes."
    lines = [header, label + " · Suggestions only. Nothing was booked."]
    for (left, right), item in zip(blocks, items):
        title = " ".join(item["title"].split())
        review = item["steps_total"] and item["steps_completed"] == item["steps_total"]
        lines.append(f"{_span(left, right, zone)}  {title}" + (" (review)" if review else ""))
    remaining = data["open_count"] - len(blocks)
    if remaining:
        lines.append(f"Open tasks without a suggested block: {remaining}")
    return "\n".join(lines)
