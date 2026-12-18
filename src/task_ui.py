"""Streamlit task storage selection, explicit user actions and draft controls."""

import os
import sqlite3
from copy import deepcopy
from uuid import uuid4

import streamlit as st

from .database import DEFAULT_DB_PATH
from .task_service import TaskEditConflict, TaskService
from .task_workflow import (make_task, normalize_task_draft, set_step_done,
                            set_task_done, task_context)


STORAGE_ERRORS = (sqlite3.Error, OSError, RuntimeError)
SAVE_ERROR = "Could not confirm the save. Check task storage and retry the same draft."


def load_tasks():
    """Bind storage once per session and refresh SQLite records on every run."""
    state = st.session_state
    if "task_storage" not in state:
        mode = os.getenv("TASK_STORAGE_MODE", "session").strip().lower()
        if mode not in ("session", "sqlite"):
            st.error("Invalid task storage configuration. Choose session or sqlite.")
            st.stop()
        state.task_storage = (TaskService(os.getenv("TASK_DB_PATH") or DEFAULT_DB_PATH)
                              if mode == "sqlite" else None)
    service = state.task_storage
    if service is not None:
        try:
            if not state.get("task_storage_ready"):
                service.initialize()
                state.task_storage_ready = True
            state.tasks = service.get_all_tasks()
        except STORAGE_ERRORS + (ValueError,):
            st.error("Cannot open local task storage. Check the database configuration and permissions.")
            st.stop()
    if state.pop("completion_failed", False):
        st.error("Could not update completion. Check the saved task and try again.")
    return service


def change_completion(task, step_id, key):
    service = st.session_state.task_storage
    done = st.session_state[key]
    if service is None:
        if step_id is None:
            set_task_done(task, done)
        else:
            set_step_done(task, step_id, done)
        return
    try:
        saved = (service.set_task_done_with_steps(task["id"], done) if step_id is None
                 else service.set_step_done_with_parent(task["id"], step_id, done))
        if saved is None:
            st.session_state.completion_failed = True
    except STORAGE_ERRORS + (ValueError,):
        st.session_state.completion_failed = True


def completion_checkbox(task, step=None):
    item = task if step is None else step
    key = ("task_done_" if step is None else "step_done_") + item["id"]
    # Callbacks run before rendering. Reflect the saved result, including failed writes.
    st.session_state[key] = item["done"]
    st.checkbox("Complete task" if step is None else step["title"], key=key,
                label_visibility="collapsed" if step is None else "visible",
                on_change=change_completion, args=(task, None if step is None else step["id"], key))


def metadata_inputs(initial, key):
    title = st.text_input("Task title", initial.get("title", ""), key=f"title_{key}")
    options = ["Not set", "Low", "Medium", "High"]
    current = (initial.get("priority") or "not set").capitalize()
    priority = st.selectbox("Priority", options, index=options.index(current), key=f"priority_{key}")
    deadline = st.text_input("Deadline (YYYY-MM-DD, optional)",
                             initial.get("deadline") or "", key=f"deadline_{key}")
    # Preserve untouched legacy values verbatim, including their original formatting.
    if deadline != initial.get("deadline"):
        deadline = deadline.strip() or None
    return {"title": title, "priority": None if priority == "Not set" else priority.lower(),
            "deadline": deadline}


def creation_form(service, suggestion=None, source_message=None):
    """A form and its submission UUID survive retries until a save is confirmed."""
    state = st.session_state
    if suggestion is None:
        if "manual_submission" not in state:
            state.manual_submission = str(uuid4())
        key = state.manual_submission
    else:
        key = suggestion.setdefault("submission_id", str(uuid4()))
    drafts = state.setdefault("creation_drafts", {})
    initial = drafts.get(key, suggestion or {})
    with st.form(f"create_{key}"):
        draft = metadata_inputs(initial, key)
        lines = st.text_area("Steps (one per line)", "\n".join(initial.get("steps", [])),
                             key=f"steps_{key}")
        if not st.form_submit_button("Add to my tasks"):
            return None
    draft["steps"] = [line.strip() for line in lines.splitlines() if line.strip()]
    drafts[key] = draft
    try:
        if service is None:
            saved = make_task(draft, source_message)
            state.tasks.append(saved)
        elif suggestion is None:
            saved = service.create_manual_task(**draft, submission_id=key)
        else:
            saved = service.create_approved_task(draft, approved=True, source_message=source_message,
                                                 submission_id=key)
    except ValueError:
        st.error("Check the title and deadline (YYYY-MM-DD). For a retry, use the original values.")
        return None
    except STORAGE_ERRORS:
        st.error(SAVE_ERROR)
        return None
    drafts.pop(key, None)
    if suggestion is None:
        del state.manual_submission
    return saved


def begin_edit(task):
    st.session_state.task_editor = {
        "original": deepcopy(task), "draft": deepcopy(task), "key": str(uuid4()),
    }


def _changes(original, draft):
    data = {field: draft[field] for field in ("title", "priority", "deadline")
            if draft[field] != original.get(field)}
    if draft["steps"] != original["steps"]:
        existing = {step["id"] for step in original["steps"]}
        data["steps"] = [step if step["id"] in existing else {"title": step["title"]}
                         for step in draft["steps"]]
    return data


def _edit_session_task(task, changes):
    # Validate only newly entered deadlines. Existing timestamps stay verbatim.
    steps = changes.get("steps", [])
    value = normalize_task_draft({**changes, "title": changes.get("title", task["title"]),
                                  "steps": [step["title"] for step in steps]})
    saved = {step["id"]: step for step in task["steps"]}
    updated = []
    for step, title in zip(steps, value.steps):
        if "id" in step:
            updated.append({**saved[step["id"]], "title": title})
        else:
            updated.append({"id": str(uuid4()), "title": title, "done": False})
    task["title"] = value.title
    if "steps" in changes:
        task["steps"] = updated
    for field in ("priority", "deadline"):
        if field in changes:
            task[field] = getattr(value, field)
    if any("id" not in step for step in steps):
        set_task_done(task, False)


def _step_controls(steps, key):
    action = None
    for index, step in enumerate(steps):
        row = f"{key}_{step['id']}"
        name, up, down, remove = st.columns([7, 1, 1, 1], vertical_alignment="bottom")
        step["title"] = name.text_input(f"Step {index + 1}", step["title"], key=f"name_{row}")
        if up.button("↑", key=f"up_{row}", disabled=index == 0, help="Move up"):
            action = (index, index - 1)
        if down.button("↓", key=f"down_{row}", disabled=index == len(steps) - 1, help="Move down"):
            action = (index, index + 1)
        if remove.button("✕", key=f"remove_{row}", help="Remove step"):
            action = (index, None)
    if action:
        source, target = action
        moved = steps.pop(source)
        if target is not None:
            steps.insert(target, moved)
        st.rerun()
    if st.button("Add step", key=f"add_{key}"):
        steps.append({"id": str(uuid4()), "title": "", "done": False})
        st.rerun()


def task_editor(service, tasks):
    editor = st.session_state.get("task_editor")
    if not editor:
        return
    original, draft, key = editor["original"], editor["draft"], editor["key"]
    current = next((task for task in tasks if task["id"] == original["id"]), None)
    with st.container(border=True):
        st.subheader("Edit task")
        draft.update(metadata_inputs(draft, key))
        _step_controls(draft["steps"], key)
        if current is None:
            st.warning("The saved task was deleted. Your draft is shown above.")
        elif editor.get("conflict"):
            st.warning("This task changed. Compare your draft above with the latest saved version.")
            st.text(task_context(current))
            st.button("Discard draft and reload", on_click=begin_edit, args=(current,))
        save, cancel = st.columns(2)
        if cancel.button("Cancel"):
            del st.session_state.task_editor
            st.rerun()
        if save.button("Save changes", disabled=current is None):
            changes = _changes(original, draft)
            try:
                if changes and service is not None:
                    service.edit_task_if_current(original["id"], changes, original=original)
                elif changes:
                    _edit_session_task(current, changes)
            except TaskEditConflict:
                editor["conflict"] = True
                st.rerun()
            except ValueError:
                st.error("Enter nonblank titles and a valid date (YYYY-MM-DD) or leave the date empty.")
            except STORAGE_ERRORS:
                st.error(SAVE_ERROR)
            else:
                del st.session_state.task_editor
                st.rerun()
