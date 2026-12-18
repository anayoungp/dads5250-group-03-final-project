"""Read-only local Calendar MCP client. No server or browser starts on import."""

import asyncio
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

_SERVER = StdioServerParameters(
    command=sys.executable,
    args=["-m", "src.calendar_server"],
    cwd=str(Path(__file__).resolve().parents[1]),
)


def _unknown(code="mcp_error"):
    message = ("Run python -m src.calendar_auth." if code == "authentication"
               else "Calendar tool unavailable.")
    return {"status": "unknown", "error": {"code": code, "message": message}}


def _instant(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d(?:\.\d{1,6})?)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)",
        value,
    ):
        raise ValueError
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def _bounds(item):
    if not isinstance(item, dict) or set(item) != {"start", "end"}:
        raise ValueError
    left, right = _instant(item["start"]), _instant(item["end"])
    if left >= right:
        raise ValueError
    return left, right


def validate_availability(data, start, end):
    """Accept only a complete, disjoint partition of the exact requested range."""
    try:
        if not isinstance(data, dict):
            raise ValueError
        if data.get("status") == "unknown":
            error = data.get("error")
            if (set(data) != {"status", "error"} or not isinstance(error, dict)
                    or not isinstance(error.get("message"), str)):
                raise ValueError
            code = error.get("code")
            if code in ("authentication", "calendar_unavailable", "invalid_range",
                        "invalid_response", "api_error", "mcp_error", "timeout"):
                return _unknown(code)
            raise ValueError
        if (set(data) != {"status", "calendar", "timezone", "range", "free", "busy"}
                or data["status"] != "ok" or data["calendar"] != "primary"
                or data["timezone"] != "UTC"):
            raise ValueError
        lower, upper = _bounds(data["range"])
        if (lower, upper) != (_instant(start), _instant(end)):
            raise ValueError
        intervals = []
        for key in ("free", "busy"):
            if not isinstance(data[key], list):
                raise ValueError
            periods = [_bounds(item) for item in data[key]]
            if periods != sorted(periods):
                raise ValueError
            intervals.extend(periods)
        cursor = lower
        for left, right in sorted(intervals):
            if left != cursor or right > upper:
                raise ValueError
            cursor = right
        if cursor != upper:
            raise ValueError
        return data
    except (KeyError, TypeError, ValueError, OverflowError):
        return _unknown("invalid_response")


async def get_calendar_availability(start: str, end: str) -> dict:
    """Return structured tool output, failing closed on transport errors."""
    async def call():
        async with stdio_client(_SERVER) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                return await session.call_tool(
                    "get_calendar_availability", {"start": start, "end": end}
                )

    try:
        _bounds({"start": start, "end": end})
    except (ValueError, OverflowError):
        return _unknown("invalid_range")
    try:
        result = await asyncio.wait_for(call(), timeout=25)
        if result.isError is False:
            return validate_availability(result.structuredContent, start, end)
    except asyncio.TimeoutError:
        return _unknown("timeout")
    except Exception:
        pass
    return _unknown()
