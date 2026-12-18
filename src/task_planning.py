"""Read-only task ordering and opt-in planning context."""

import json
from datetime import date

from .priority_deadline import prioritize_tasks
from .task_workflow import ranking_deadline


MAX_TASKS = 10
MAX_CONTEXT_CHARS = 4000
PRIORITY_PROMPT = "Prioritize my day using my saved tasks"


def requests_prioritization(message):
    """Only explicit requests opt into sharing tasks across the workspace."""
    request = " ".join(message.casefold().split()).rstrip(".?!")
    return request.removeprefix("please ") in {
        PRIORITY_PROMPT.casefold(), "prioritize my day", "prioritize my tasks",
        "prioritize my saved tasks", "rank my tasks", "rank my saved tasks",
        "what should i work on first from my saved tasks",
    }


def ranked_open_tasks(tasks, reference_date=None, *, zone=None):
    """Rank projections, returning the original objects for session callbacks."""
    candidates = []
    for task in tasks:
        if task.get("status") == "completed" or ("status" not in task and task.get("done")):
            continue
        candidates.append({"task": task, "id": task["id"], "priority": task.get("priority"),
                           "deadline": ranking_deadline(task.get("deadline"), zone)})
    return [row["task"] for row in prioritize_tasks(candidates, reference_date)]


def planning_context(tasks, reference_date=None, *, zone=None):
    """Send a bounded prefix of ranked tasks. Never serialize whole records."""
    today = reference_date or date.today()
    ranked = ranked_open_tasks(tasks, today, zone=zone)
    if not ranked:
        return None
    summaries = []
    data = {"today": today.isoformat(), "open_count": len(ranked), "tasks": summaries}
    for task in ranked[:MAX_TASKS]:
        steps = task.get("steps", [])
        title = task["title"]
        summaries.append({
            "title": title if len(title) <= 160 else title[:159] + "…",
            "priority": task.get("priority"),
            "deadline": ranking_deadline(task.get("deadline"), zone),
            "steps_completed": sum(step["done"] for step in steps),
            "steps_total": len(steps),
        })
        if len(json.dumps(data, ensure_ascii=False)) > MAX_CONTEXT_CHARS:
            summaries.pop()
            break
    return json.dumps(data, ensure_ascii=False)
