"""Persist confirmed tasks in an explicitly initialized SQLite database.

With valid inputs, a missing task or a step outside the specified task returns
None, except that delete_task returns False. Invalid inputs raise ValueError
and SQLite constraint violations propagate as sqlite3.IntegrityError.
"""

import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from uuid import UUID, uuid4

from .database import DEFAULT_DB_PATH, get_connection


_TASK_FIELDS = ("title", "priority", "deadline", "status", "source_message")
_STEP_FIELDS = ("title", "done")


class TaskEditConflict(Exception):
    """The saved task changed or disappeared while the user was editing it."""


def _validate_id(value):
    """Validate a UUID string without changing the caller's identifier."""
    if not isinstance(value, str):
        raise ValueError("Expected a UUID string")
    parsed = UUID(value)
    if value.lower() not in (str(parsed), parsed.hex):
        raise ValueError("Invalid UUID formatting")
    return value


def _validate_title(title):
    if not isinstance(title, str) or not title.strip():
        raise ValueError("Each task and step needs a nonblank title")


def _record_id(record):
    if not isinstance(record, dict):
        raise ValueError("Each task and step must be a dictionary")
    _validate_title(record.get("title"))
    return _validate_id(record["id"]) if "id" in record else str(uuid4())


def _validate_task_fields(task):
    for field in ("priority", "deadline", "source_message"):
        if task.get(field) is not None and not isinstance(task[field], str):
            raise ValueError(f"{field} must be a string or None")
    if "status" in task and not isinstance(task["status"], str):
        raise ValueError("status must be a string")


def _step_values(step):
    step_id = _record_id(step)
    done = step.get("done", False)
    if not isinstance(done, bool):
        raise ValueError("Step done must be a boolean")
    return step_id, step["title"], done


def _read_tasks(connection, task_id=None):
    """Group one ordered LEFT JOIN into tasks, including those with no steps."""
    query = """
        SELECT t.id, t.title, t.priority, t.deadline, t.status, t.source_message,
               s.id AS step_id, s.title AS step_title, s.done
        FROM tasks AS t LEFT JOIN steps AS s ON s.task_id = t.id
    """
    parameters = ()
    if task_id is not None:
        query += " WHERE t.id = ?"
        parameters = (task_id,)
    query += " ORDER BY t.rowid, s.position"

    connection.row_factory = sqlite3.Row
    tasks = []
    for row in connection.execute(query, parameters):
        if not tasks or tasks[-1]["id"] != row["id"]:
            tasks.append({
                "id": row["id"],
                "title": row["title"],
                "steps": [],
                "priority": row["priority"],
                "deadline": row["deadline"],
                "status": row["status"],
                "source_message": row["source_message"],
            })
        if row["step_id"] is not None:
            tasks[-1]["steps"].append({
                "id": row["step_id"],
                "title": row["step_title"],
                "done": bool(row["done"]),
            })
    return tasks


@contextmanager
def _transaction(db_path):
    """Reserve the writer before reading state used to decide a mutation."""
    path = DEFAULT_DB_PATH if db_path is None else db_path
    with closing(get_connection(path)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        yield connection


def create_task(task, db_path=None, *, submission_id=None, creation_kind="manual"):
    """Save a confirmed task and its ordered steps atomically and return the saved record.

    Invalid input shapes raise ValueError. SQLite reports duplicate IDs and
    schema constraint violations as sqlite3.IntegrityError. An optional submission
    UUID identifies the original normalized request, independent of later edits.
    """
    task_id = _record_id(task)
    steps = task.get("steps", [])
    if not isinstance(steps, list):
        raise ValueError("steps must be a list")
    _validate_task_fields(task)

    # Omit an absent status so the schema supplies its default.
    columns = ["id", "title", "priority", "deadline", "source_message"]
    if "status" in task:
        columns.append("status")
    values = [task_id] + [task.get(field) for field in columns[1:]]
    placeholders = ", ".join("?" for _ in columns)
    insert = f"INSERT INTO tasks ({', '.join(columns)}) VALUES ({placeholders})"

    with _transaction(db_path) as connection:
        if submission_id is not None:
            submission_id = str(UUID(_validate_id(submission_id)))
            payload = json.dumps([creation_kind, task], sort_keys=True, separators=(",", ":"))
            digest = hashlib.sha256(payload.encode()).hexdigest()
            receipt = connection.execute(
                "SELECT task_id, request_hash FROM task_submissions WHERE submission_id = ?",
                (submission_id,),
            ).fetchone()
            if receipt is not None:
                saved_id, original = receipt
                if original != digest:
                    raise ValueError("Submission ID already used for a different request.")
                if saved_id is None:
                    raise ValueError("This submission's task has been deleted.")
                return _read_tasks(connection, saved_id)[0]

        connection.execute(insert, values)
        for position, step in enumerate(steps):
            step_id, title, done = _step_values(step)
            connection.execute(
                "INSERT INTO steps (id, task_id, title, position, done) VALUES (?, ?, ?, ?, ?)",
                (step_id, task_id, title, position, done),
            )
        if submission_id is not None:
            connection.execute(
                "INSERT INTO task_submissions (submission_id, task_id, request_hash) VALUES (?, ?, ?)",
                (submission_id, task_id, digest),
            )
        return _read_tasks(connection, task_id)[0]


def get_task(task_id, db_path=None):
    """Return a task by UUID, or None if that UUID is absent."""
    _validate_id(task_id)
    path = DEFAULT_DB_PATH if db_path is None else db_path
    with closing(get_connection(path)) as connection:
        tasks = _read_tasks(connection, task_id)
        return tasks[0] if tasks else None


def get_all_tasks(db_path=None):
    """Return all tasks with ordered steps, or an empty list."""
    path = DEFAULT_DB_PATH if db_path is None else db_path
    with closing(get_connection(path)) as connection:
        return _read_tasks(connection)


def _assignments(updates, allowed):
    """Build SET clauses from fixed column names, binding all values separately."""
    if not isinstance(updates, dict) or not updates:
        raise ValueError("updates must be a nonempty dictionary")
    if updates.keys() - set(allowed):
        raise ValueError(f"Only these fields can be updated: {', '.join(allowed)}")
    if "title" in updates:
        _validate_title(updates["title"])
    fields = [field for field in allowed if field in updates]
    return ", ".join(f"{field} = ?" for field in fields), tuple(updates[f] for f in fields)


def _write_and_read(task_id, sql, parameters, db_path):
    """Run one mutation and read its result before committing the transaction."""
    path = DEFAULT_DB_PATH if db_path is None else db_path
    with closing(get_connection(path)) as connection, connection:
        cursor = connection.execute(sql, parameters)
        if cursor.rowcount == 0:
            return None
        return _read_tasks(connection, task_id)[0]


def update_task(task_id, updates, db_path=None):
    """Return the updated task or None. Pass None to clear a nullable field."""
    _validate_id(task_id)
    assignments, values = _assignments(updates, _TASK_FIELDS)
    _validate_task_fields(updates)
    return _write_and_read(
        task_id, f"UPDATE tasks SET {assignments} WHERE id = ?", values + (task_id,), db_path
    )


def _edit_steps(connection, task_id, steps):
    """Apply a complete ordered checklist. Existing IDs are references, never inserts."""
    if not isinstance(steps, list):
        raise ValueError("Steps must be an ordered list of dictionaries.")
    existing = dict(connection.execute(
        "SELECT id, position FROM steps WHERE task_id = ?", (task_id,)
    ))
    retained = set()
    for step in steps:
        if not isinstance(step, dict) or step.keys() - {"id", "title", "done"}:
            raise ValueError("Expected a step dictionary with title and optional id.")
        _validate_title(step.get("title"))
        if "done" in step and not isinstance(step["done"], bool):
            raise ValueError("Step done must be a boolean")
        if "id" in step:
            step_id = _validate_id(step["id"])
            if step_id not in existing or step_id in retained:
                raise ValueError("Unknown or repeated step ID for this task.")
            retained.add(step_id)
        elif step.get("done"):
            raise ValueError("New steps start incomplete.")

    connection.executemany(
        "DELETE FROM steps WHERE task_id = ? AND id = ?",
        [(task_id, step_id) for step_id in existing.keys() - retained],
    )
    # Park retained rows above both position ranges before swapping unique positions.
    if retained:
        offset = max(max(existing.values()) + 1, len(steps))
        connection.execute(
            "UPDATE steps SET position = position + ? WHERE task_id = ?", (offset, task_id)
        )
    for position, step in enumerate(steps):
        if "id" in step:
            connection.execute(
                "UPDATE steps SET title = ?, position = ? WHERE task_id = ? AND id = ?",
                (step["title"], position, task_id, step["id"]),
            )
        else:
            connection.execute(
                "INSERT INTO steps (id, task_id, title, position) VALUES (?, ?, ?, ?)",
                (str(uuid4()), task_id, step["title"], position),
            )
    return len(steps) > len(retained)


def _check_original(current, original, updates):
    """Compare only the fields this edit could overwrite, under the writer lock."""
    if current is None:
        raise TaskEditConflict("This task was deleted. Refresh the task list.")
    fields = set(updates)
    if "steps" in fields:
        # A replacement can reopen the parent. List equality includes order, IDs,
        # titles and completion, even when several titles are identical.
        fields.add("status")
    if not fields.issubset(original):
        raise ValueError("Incomplete original task snapshot.")
    if any(current[key] != original[key] for key in fields):
        raise TaskEditConflict("This task changed. Reload it and review your edits.")


def edit_task(task_id, updates, db_path=None, *, original=None):
    """Atomically edit a task. Omit original only for unconditional writes."""
    _validate_id(task_id)
    fields = ("title", "priority", "deadline")
    if not isinstance(updates, dict) or not updates or updates.keys() - set(fields) - {"steps"}:
        raise ValueError("Expected task title, priority, deadline or steps.")
    metadata = {key: updates[key] for key in fields if key in updates}
    _validate_task_fields(metadata)
    if original is not None and (not isinstance(original, dict) or original.get("id") != task_id):
        raise ValueError("The original snapshot must belong to this task.")
    with _transaction(db_path) as connection:
        records = _read_tasks(connection, task_id)
        current = records[0] if records else None
        if original is not None:
            _check_original(current, original, updates)
        if current is None:
            return None
        if "steps" in updates:
            added = _edit_steps(connection, task_id, updates["steps"])
            if added and current["status"] == "completed":
                metadata["status"] = "in_progress"
        if metadata:
            assignments, values = _assignments(metadata, _TASK_FIELDS)
            connection.execute(
                f"UPDATE tasks SET {assignments} WHERE id = ?", values + (task_id,)
            )
        return _read_tasks(connection, task_id)[0]


def set_coordinated_completion(task_id, done, db_path=None, *, step_id=None):
    """Apply one explicit checkbox action. Repeated checks are not new transitions."""
    _validate_id(task_id)
    if not isinstance(done, bool):
        raise ValueError("Completion must be a boolean.")
    if step_id is not None:
        _validate_id(step_id)
    with _transaction(db_path) as connection:
        records = _read_tasks(connection, task_id)
        if not records:
            return None
        current = records[0]
        status = current["status"]
        if step_id is None:
            if done:
                connection.execute("UPDATE steps SET done = 1 WHERE task_id = ? AND done = 0",
                                   (task_id,))
                status = "completed"
            elif status == "completed":
                status = "in_progress"
        else:
            steps = current["steps"]
            step = next((item for item in steps if item["id"] == step_id), None)
            if step is None:
                return None
            if step["done"] == done:
                return current
            connection.execute("UPDATE steps SET done = ? WHERE task_id = ? AND id = ?",
                               (done, task_id, step_id))
            step["done"] = done
            if all(item["done"] for item in steps):
                status = "completed"
            elif status == "completed":
                status = "in_progress"
        if status != current["status"]:
            connection.execute("UPDATE tasks SET status = ? WHERE id = ?", (status, task_id))
        return _read_tasks(connection, task_id)[0]


def delete_task(task_id, db_path=None):
    """Delete a task and cascade to its steps. Return False if it was absent."""
    _validate_id(task_id)
    path = DEFAULT_DB_PATH if db_path is None else db_path
    with closing(get_connection(path)) as connection, connection:
        return connection.execute("DELETE FROM tasks WHERE id = ?", (task_id,)).rowcount == 1


def add_step(task_id, step, db_path=None):
    """Append a step and return its task, or None if the task is absent."""
    _validate_id(task_id)
    step_id, title, done = _step_values(step)
    # Select from the parent so a missing task inserts nothing. MAX handles
    # gaps left by deletions and runs in the same write statement as the insert.
    sql = """
        INSERT INTO steps (id, task_id, title, done, position)
        SELECT ?, t.id, ?, ?,
               COALESCE((SELECT MAX(position) FROM steps WHERE task_id = t.id), -1) + 1
        FROM tasks AS t WHERE t.id = ?
    """
    return _write_and_read(task_id, sql, (step_id, title, done, task_id), db_path)


def update_step(task_id, step_id, updates, db_path=None):
    """Change a step's title or done flag without changing the task's status."""
    _validate_id(task_id)
    _validate_id(step_id)
    assignments, values = _assignments(updates, _STEP_FIELDS)
    if "done" in updates and not isinstance(updates["done"], bool):
        raise ValueError("Step done must be a boolean")
    sql = f"UPDATE steps SET {assignments} WHERE task_id = ? AND id = ?"
    return _write_and_read(task_id, sql, values + (task_id, step_id), db_path)


def delete_step(task_id, step_id, db_path=None):
    """Remove one matching step and return its task, leaving other positions intact."""
    _validate_id(task_id)
    _validate_id(step_id)
    sql = "DELETE FROM steps WHERE task_id = ? AND id = ?"
    return _write_and_read(task_id, sql, (task_id, step_id), db_path)
