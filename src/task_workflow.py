"""Shared task data operations for the Conversation and Tasks views."""

from collections import Counter
from datetime import date, datetime, timezone
from uuid import uuid4

from .chat_validation import TaskSuggestion


def normalize_task_draft(draft):
    """Apply the same validation to AI suggestions, manual tasks, and edits."""
    return TaskSuggestion.model_validate(draft)


def make_task(draft, source_message=None):
    value = normalize_task_draft(draft)
    return {
        "id": str(uuid4()), "title": value.title, "done": False,
        "source_message": source_message, "priority": value.priority,
        "deadline": value.deadline,
        "steps": [{"id": str(uuid4()), "title": title, "done": False}
                  for title in value.steps],
    }


def normalize_saved_task(task):
    """Give older in-session steps stable IDs without changing their content."""
    task.setdefault("steps", [])
    task.setdefault("done", False)
    for step in task["steps"]:
        step.setdefault("id", str(uuid4()))
        step.setdefault("done", False)
    return task


def edit_task(task, draft):
    """Update in place, retaining matching step IDs and completion states."""
    if isinstance(draft, dict):
        draft = {
            "title": task["title"], "priority": task.get("priority"),
            "deadline": task.get("deadline"),
            "steps": [step["title"] for step in task.get("steps", [])],
            **draft,
        }
    value = normalize_task_draft(draft)
    normalize_saved_task(task)
    remaining = list(task["steps"])
    # The text form cannot identify which duplicate line retained its progress.
    before = Counter(step["title"] for step in remaining)
    after = Counter(value.steps)
    for step in remaining:
        title = step["title"]
        if step["done"] and after[title] and before[title] != after[title]:
            raise ValueError(f"Cannot identify which '{title}' step should keep its progress.")
    steps = []
    added = False
    for title in value.steps:
        match = next((step for step in remaining if step["title"] == title), None)
        if match is None:
            added = True
            steps.append({"id": str(uuid4()), "title": title, "done": False})
        else:
            remaining.remove(match)
            steps.append(match)
    task.update(title=value.title, priority=value.priority,
                deadline=value.deadline, steps=steps)
    # Only an explicit step check can complete an open task.
    if added:
        task["done"] = False
    return task


def set_task_done(task, done):
    normalize_saved_task(task)
    task["done"] = done
    if done:
        for step in task["steps"]:
            step["done"] = True


def set_step_done(task, step_id, done):
    normalize_saved_task(task)
    step = next(step for step in task["steps"] if step["id"] == step_id)
    step["done"] = done
    task["done"] = all(item["done"] for item in task["steps"])


def task_context(task):
    """Current saved task details for its existing conversation."""
    normalize_saved_task(task)
    lines = [f"Task: {task['title']}",
             f"Priority: {task.get('priority') or 'Not set'}",
             f"Deadline: {task.get('deadline') or 'No deadline'}",
             f"Status: {'Completed' if task['done'] else 'In progress'}",
             "Steps:"]
    lines.extend(f"- [{'x' if step['done'] else ' '}] {step['title']}"
                 for step in task["steps"])
    return "\n".join(lines)


def _saved_deadline(value):
    """Read stored dates or legacy timestamps without changing draft validation."""
    if not isinstance(value, str):
        return None
    try:
        if "T" in value or " " in value:
            timestamp = value[:-1] + "+00:00" if value.endswith("Z") else value
            return datetime.fromisoformat(timestamp)
        day = date.fromisoformat(value)
        return day if day.isoformat() == value else None
    except ValueError:
        return None


def deadline_label(deadline):
    if deadline is None or deadline == "":
        return "No deadline"
    due = _saved_deadline(deadline)
    if due is None:
        return "Invalid deadline"
    if isinstance(due, datetime):
        return deadline
    return f"{due:%b} {due.day}, {due.year:04d}"


def deadline_is_overdue(deadline):
    due = _saved_deadline(deadline)
    if isinstance(due, datetime):
        return due.tzinfo is not None and due < datetime.now(timezone.utc)
    return due is not None and due < date.today()


def ranking_deadline(value, zone=None):
    """Project aware timestamps onto the planning day (host timezone by default).

    Naive timestamps and invalid values have no reliable day for ranking.
    This projection is never used to display, validate or store a deadline.
    """
    due = _saved_deadline(value)
    if isinstance(due, datetime):
        if due.tzinfo is None:
            return None
        try:
            due = due.astimezone(zone).date()
        except (OverflowError, OSError, ValueError):
            return None
    return due.isoformat() if due else None
