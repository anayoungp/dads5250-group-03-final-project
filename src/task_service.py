"""Persistence for manual tasks and explicitly reviewed suggestion dictionaries.

New deadlines must be calendar dates. Reads and completion changes preserve
legacy timestamps verbatim, including their offsets. Such records need an
explicit date decision before use with date-only reminder or ranking functions.
"""

from pathlib import Path

from . import database, task_dao
from .priority_deadline import normalize_priority, validate_deadline
from .task_dao import TaskEditConflict as TaskEditConflict


def _title(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Task and step titles must be nonblank text.")
    return value.strip()


def _done(value):
    if not isinstance(value, bool):
        raise ValueError("Completion must be a boolean.")
    return value


def _step_record(step):
    if isinstance(step, str):
        step = {"title": step}
    if not isinstance(step, dict):
        raise ValueError("Expected step text or a step dictionary.")
    record = {"title": _title(step.get("title")), "done": _done(step.get("done", False))}
    if "id" in step:
        record["id"] = step["id"]
    return record


def to_dao_task(task: dict) -> dict:
    """Convert a suggestion.model_dump() or UI dictionary for insertion only.

    Explicit status takes precedence over a cached checkbox. The DAO validates
    supplied UUIDs and generates any omitted IDs during the transaction.
    """
    if not isinstance(task, dict):
        raise ValueError("Expected a task dictionary.")
    done = _done(task.get("done", False))
    status = task.get("status", "completed" if done else "in_progress")
    if status not in ("pending", "in_progress", "completed"):
        raise ValueError("Invalid task status.")
    steps = task.get("steps", [])
    if not isinstance(steps, list):
        raise ValueError("Steps must be a list.")
    source = task.get("source_message")
    if source is not None and not isinstance(source, str):
        raise ValueError("Source message must be text or None.")
    record = {
        "title": _title(task.get("title")),
        "priority": normalize_priority(task.get("priority")),
        "deadline": validate_deadline(task.get("deadline")),
        "source_message": source,
        "status": status,
        "steps": [_step_record(step) for step in steps],
    }
    if "id" in task:
        record["id"] = task["id"]
    return record


def to_ui_task(record: dict) -> dict:
    """Return a detached view of a saved DAO task, retaining its status."""
    return {
        **record,
        "done": record["status"] == "completed",
        "steps": [step.copy() for step in record["steps"]],
    }


class TaskService:
    """Return saved tasks with a derived UI checkbox, or None for missing rows."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)

    def initialize(self) -> None:
        database.initialize_database(self.db_path)

    def _create(self, task, submission_id, kind):
        return to_ui_task(task_dao.create_task(
            to_dao_task(task), self.db_path, submission_id=submission_id, creation_kind=kind
        ))

    def create_manual_task(self, title: str, *, priority=None, deadline=None, steps=None,
                           submission_id: str | None = None) -> dict:
        """Reuse a submission UUID only for retries of the same manual request."""
        return self._create({
            "title": title,
            "priority": priority,
            "deadline": deadline,
            "steps": [] if steps is None else steps,
        }, submission_id, "manual")

    def create_approved_task(self, suggestion: dict, *, approved: bool = False,
                             source_message: str | None = None,
                             submission_id: str | None = None) -> dict:
        """Require a separate affirmative decision, never a flag inside the draft."""
        if approved is not True:
            raise ValueError("Explicit approval is required.")
        if not isinstance(suggestion, dict):
            raise ValueError("Expected a reviewed task dictionary.")
        if source_message is not None:
            suggestion = {**suggestion, "source_message": source_message}
        return self._create(suggestion, submission_id, "approved")

    def edit_task(self, task_id: str, updates: dict) -> dict | None:
        """Unconditional legacy write. A stale checklist can overwrite newer work.

        Interactive editors should use edit_task_if_current instead.
        """
        return self._edit_task(task_id, updates, original=None)

    def edit_task_if_current(self, task_id: str, updates: dict, *, original: dict) -> dict:
        """Save against an unmodified get_task snapshot captured when editing began.

        Send changed fields only. Omit steps for metadata edits. A supplied steps
        list replaces the checklist and requires unchanged steps and parent status.
        On TaskEditConflict, refresh and reconcile the draft before retrying.
        """
        if not isinstance(original, dict):
            raise ValueError("An original task snapshot is required.")
        return self._edit_task(task_id, updates, original=original)

    def _edit_task(self, task_id, updates, *, original):
        """Patch metadata. Supply steps only to replace the entire ordered list.

        Retained steps need their IDs, including on rename. Omitted IDs on new
        rows request insertion. Completion on retained rows comes from SQLite.
        Omit an unchanged legacy deadline. Explicit None clears priority or date.
        """
        if not isinstance(updates, dict):
            raise ValueError("Expected a task edit dictionary.")
        changes = updates.copy()
        if "title" in changes:
            changes["title"] = _title(changes["title"])
        if "priority" in changes:
            changes["priority"] = normalize_priority(changes["priority"])
        if "deadline" in changes:
            changes["deadline"] = validate_deadline(changes["deadline"])
        if "steps" in changes:
            steps = changes["steps"]
            if not isinstance(steps, list) or not all(isinstance(s, dict) for s in steps):
                raise ValueError("Use step dictionaries with IDs for existing steps.")
            changes["steps"] = [{**s, "title": _title(s.get("title"))} for s in steps]
        record = task_dao.edit_task(task_id, changes, self.db_path, original=original)
        return to_ui_task(record) if record is not None else None

    def set_task_done_with_steps(self, task_id: str, done: bool) -> dict | None:
        """Complete all steps on check, preserving them on reopen."""
        record = task_dao.set_coordinated_completion(task_id, done, self.db_path)
        return to_ui_task(record) if record is not None else None

    def set_step_done_with_parent(self, task_id: str, step_id: str, done: bool) -> dict | None:
        """Complete on the last step transition or reopen when a step is unchecked."""
        if step_id is None:
            raise ValueError("A step ID is required.")
        record = task_dao.set_coordinated_completion(task_id, done, self.db_path, step_id=step_id)
        return to_ui_task(record) if record is not None else None

    def get_task(self, task_id: str) -> dict | None:
        record = task_dao.get_task(task_id, self.db_path)
        return to_ui_task(record) if record is not None else None

    def get_all_tasks(self) -> list[dict]:
        return [to_ui_task(record) for record in task_dao.get_all_tasks(self.db_path)]

    def set_task_done(self, task_id: str, done: bool) -> dict | None:
        """Only reopen completed tasks. An unchecked pending task stays pending."""
        _done(done)
        current = self.get_task(task_id)
        if current is None or current["done"] == done:
            return current
        status = "completed" if done else "in_progress"
        record = task_dao.update_task(task_id, {"status": status}, self.db_path)
        return to_ui_task(record) if record is not None else None

    def set_step_done(self, task_id: str, step_id: str, done: bool) -> dict | None:
        """Return the parent task without changing its completion status."""
        record = task_dao.update_step(task_id, step_id, {"done": _done(done)}, self.db_path)
        return to_ui_task(record) if record is not None else None
