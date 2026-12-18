"""Streamlit workspace for the AI Productivity Assistant prototype."""

from html import escape
import streamlit as st
import hashlib

# Import the chat service helper.
from src.chat_service import process_chat
from src import calendar_planning
from src.chat_validation import AgentResponse, validate_input
from src.document_service import (extract_document_text, build_document_context)
from src.task_planning import (PRIORITY_PROMPT, planning_context, ranked_open_tasks,
                               requests_prioritization)
from src.task_ui import (begin_edit, completion_checkbox, creation_form, load_tasks, task_editor)
from src.task_workflow import (normalize_saved_task, task_context,
                               deadline_is_overdue, deadline_label)


st.set_page_config(
    page_title="AI Productivity Assistant",
    page_icon="✓",
    layout="centered",
    initial_sidebar_state="collapsed",
)

st.html(
    """
    <style>
      :root { --green: #345849; --sage: #EAF0EC; --page: #FAFAF8; --text: #25332D; --muted: #737B76; --border: #E0E4E1; }
      html, body, [data-testid="stApp"] { background: var(--page); color: var(--text); font-family: Inter, system-ui, sans-serif; }
      main .block-container { max-width: 800px; padding-top: 5rem; padding-bottom: 7rem; }
      .app-header { display: flex; align-items: center; gap: 12px; padding: 0 0 18px; }
      .app-logo { display: grid; place-items: center; width: 42px; height: 42px; flex: none; border-radius: 12px; background: var(--green); color: white; font: 700 25px/1 system-ui, sans-serif; }
      .app-header h1 { color: var(--text); font: 650 1.15rem/1.3 system-ui, sans-serif; margin: 0; }
      .app-header p { color: var(--muted); font: 400 .85rem/1.4 system-ui, sans-serif; margin: 0; }
      div[role="radiogroup"] { gap: 1.5rem; border-bottom: 1px solid var(--border); }
      div[role="radiogroup"] label { padding: .65rem 0; margin: 0; border-bottom: 2px solid transparent; color: var(--muted); }
      div[role="radiogroup"] label > div:first-child { display: none; }
      div[role="radiogroup"] label:has(input:checked) { border-bottom-color: var(--green); color: var(--green); }
      .app-welcome { text-align: center; margin: 3.8rem 0 1.9rem; }
      .app-spark { display: grid; place-items: center; width: 50px; height: 50px; margin: 0 auto 1rem; border-radius: 13px; background: var(--sage); color: var(--green); font: 400 1.7rem/1 system-ui, sans-serif; }
      .app-welcome h2 { color: var(--text); font: 650 2rem/1.2 system-ui, sans-serif; letter-spacing: -.035em; margin: 0 0 .5rem; }
      .app-welcome p { color: var(--muted); font: 400 .95rem/1.5 system-ui, sans-serif; margin: 0; }
      .app-user-row { display: flex; width: 100%; justify-content: flex-end; margin: 12px 0 24px; }
      .app-user-bubble { width: fit-content; max-width: 75%; margin-left: auto; padding: 12px 16px; border-radius: 18px; background: var(--sage); color: var(--text); font: 400 16px/1.5 Inter, system-ui, sans-serif; text-align: left; white-space: pre-wrap; overflow-wrap: anywhere; }
      [data-testid="stChatMessage"] { background: transparent; border: 0; box-shadow: none; padding: 0; margin: 0 0 24px; gap: 12px; align-items: flex-start; }
      [data-testid="stChatMessageContent"] { min-width: 0; margin: 0 !important; padding: 1px 0 0; color: var(--text); font-size: 16px; line-height: 1.55; }
      [data-testid="chatAvatarIcon-custom"] { flex: 0 0 30px; width: 30px; height: 30px; align-self: flex-start; border: 0; border-radius: 50%; background: var(--green); color: white; }
      [data-testid="chatAvatarIcon-custom"] svg { fill: white; color: white; }
      [data-testid="stChatMessage"] [data-testid="stMarkdownContainer"] p:first-child { margin-top: 0; }
      [data-testid="stChatMessage"] [data-testid="stMarkdownContainer"] p:last-child { margin-bottom: 0; }
      [data-testid="stPopOver"] button { color: var(--muted); font-size: .85rem; border: 0; box-shadow: none; }
      [data-testid="stChatInput"] { min-height: 64px; background: white !important; border: 1px solid var(--border) !important; border-radius: 24px !important; box-shadow: 0 5px 18px #25332d0d !important; overflow: hidden; }
      [data-testid="stChatInput"]:focus-within { border-color: var(--green) !important; box-shadow: 0 0 0 3px #34584920 !important; }
      [data-testid="stChatInput"] > div, [data-testid="stChatInput"] [data-baseweb="textarea"] { background: transparent !important; border: 0 !important; border-radius: 0 !important; box-shadow: none !important; }
      [data-testid="stChatInput"] textarea { border: 0 !important; outline: 0 !important; box-shadow: none !important; background: transparent !important; padding: 12px 14px !important; color: var(--text); }
      [data-testid="stChatInputSubmitButton"] { width: 36px; height: 36px; min-width: 36px; margin: 0 12px 12px 0; padding: 0; border: 0; border-radius: 50%; background: var(--green); color: white; }
      [data-testid="stChatInputSubmitButton"] svg { display: none; }
      [data-testid="stChatInputSubmitButton"]::after { content: "↑"; font: 700 21px/1 system-ui, sans-serif; color: white; }
      [data-testid="stChatInputSubmitButton"]:hover { background: #294b3c; color: white; }
      [data-testid="stStatusWidget"] { visibility: hidden; }
      .app-section-label { color: var(--muted); font: 650 .75rem/1.4 system-ui, sans-serif; letter-spacing: .07em; text-transform: uppercase; margin: 1.8rem 0 .4rem; }
      .app-integration { padding: .45rem 0; }
      .app-integration strong { color: var(--text); }
      .app-integration span { color: var(--muted); font-size: .82rem; }
      .tasks-subtitle { color: var(--muted); margin: -.3rem 0 1rem; }
      .task-metric { background: white; border: 1px solid var(--border); border-radius: 14px; padding: 12px 16px; }
      .task-metric small { color: var(--muted); font-size: .78rem; }
      .task-metric strong { display: block; color: var(--text); font-size: 1.55rem; line-height: 1.3; }
      .task-meta { color: var(--muted); font-size: .8rem; margin: -.2rem 0 .45rem; }
      .task-priority-high, .task-overdue { color: #B45D43; }
      .task-priority-medium { color: #9A783F; }
      .task-priority-low { color: var(--green); }
      [data-testid="stVerticalBlockBorderWrapper"] { border-radius: 14px; }
      [data-testid="stVerticalBlockBorderWrapper"] [data-testid="stVerticalBlock"] { gap: .45rem; }
      @media (max-width: 640px) { main .block-container { padding-top: 4.5rem; padding-left: 1rem; padding-right: 1rem; } .app-welcome { margin-top: 2rem; } .app-welcome h2 { font-size: 1.7rem; } .app-user-bubble { max-width: 88%; } }
    </style>
    """
)

if "messages" not in st.session_state:
    st.session_state.messages = []
if "tasks" not in st.session_state:
    st.session_state.tasks = []
if "page" not in st.session_state:
    st.session_state.page = "Conversation"
if "active_task_id" not in st.session_state:
    st.session_state.active_task_id = None
if "example_prompt" not in st.session_state:
    st.session_state.example_prompt = None
if "documents" not in st.session_state:
    st.session_state.documents = {}
if "upload_versions" not in st.session_state:
    st.session_state.upload_versions = {}


def show_page(name):
    st.session_state.page = name


def open_task(task_id):
    st.session_state.active_task_id = task_id
    st.session_state.page = "Conversation"


def get_ai_reply(message, task_id=None):
    """Process a message using the AI chat service."""

    if task_id is None and requests_prioritization(message):
        context = planning_context(st.session_state.tasks)
        if context is None:
            return AgentResponse(
                message="No open tasks to prioritize. Add a task or approve a suggestion first."
            )
        return process_chat(message, [], "", planning_context=context)

    history = [
        {"role": item["role"], "content": item["content"]}
        for item in st.session_state.messages
        if item["task_id"] == task_id and not item.get("calendar")
    ]

    # Get documents associated with this conversation.
    documents = st.session_state.documents.get(task_id, [])

    # Convert uploaded documents into AI-readable context.
    document_context = build_document_context(documents)
    if task_id:
        task = next((item for item in st.session_state.tasks
                     if item["id"] == task_id), None)
        if task:
            document_context = ("Current saved task context:\n" + task_context(task)
                                + "\n\n" + document_context)

    return process_chat(
        message,
        history,
        document_context
    )


def format_task_reply(suggested_tasks, approved_tasks=()):
    """Use the task records as the single source for the chat breakdown."""
    sections = []
    for label, tasks in (("Suggested", suggested_tasks), ("Saved", approved_tasks)):
        for task in tasks:
            parts = [f"**{label} task: {task['title']}**"]
            steps = [f"{number}. {step['title'] if isinstance(step, dict) else step}"
                     for number, step in enumerate(task["steps"], 1)]
            if steps:
                parts.append("\n".join(steps))
            details = []
            if task.get("priority"):
                details.append(f"Priority: {task['priority']}")
            if task.get("deadline"):
                details.append(f"Deadline: {task['deadline']}")
            if details:
                parts.append(" · ".join(details))
            sections.append("\n\n".join(parts))
    return "\n\n".join(sections)


service = load_tasks()
saved_by_id = {task["id"]: task for task in st.session_state.tasks}
for message in st.session_state.messages:
    if message.get("approved_tasks"):
        approved = [saved_by_id[item["id"]] for item in message["approved_tasks"]
                    if item["id"] in saved_by_id]
        message["approved_tasks"] = approved
        message["content"] = format_task_reply(message["suggested_tasks"], approved)


def send_example(message):
    st.session_state.example_prompt = message


def request_calendar(message):
    st.session_state.active_task_id = None
    show_page("Conversation")
    send_example(message)


st.html(
    """
    <div class="app-header">
      <span class="app-logo" aria-hidden="true">✓</span>
      <div><h1>AI Productivity Assistant</h1><p>Your personal productivity coach</p></div>
    </div>
    """
)
page = st.radio(
    "Workspace section",
    ("Conversation", "Tasks", "Integrations"),
    key="page",
    horizontal=True,
    label_visibility="collapsed",
)

if page == "Conversation":
    active_task = next(
        (task for task in st.session_state.tasks if task["id"] == st.session_state.active_task_id),
        None,
    )
    visible_messages = [
        message for message in st.session_state.messages
        if message["task_id"] == st.session_state.active_task_id
    ]

    if active_task:
        st.subheader(active_task["title"])
        if active_task["source_message"]:
            st.caption(f'Created from your message: “{active_task["source_message"]}”')
    elif st.session_state.active_task_id is not None:
        st.warning("This task is no longer available.")
    if st.session_state.active_task_id is not None:
        if st.button("Back to general conversation"):
            st.session_state.active_task_id = None
            st.rerun()


    # -----------------------------------------
    # DOCUMENT UPLOAD
    # -----------------------------------------

    current_task_id = st.session_state.active_task_id

    # Get documents associated with this conversation.
    conversation_documents = st.session_state.documents.setdefault(
        current_task_id, []
    )

    # Unique key for the upload widget.
    upload_version = st.session_state.upload_versions.get(
        current_task_id, 0
    )

    conversation_key = current_task_id or "general"

    with st.expander("📎 Attach documents", expanded=False):

        st.caption(
            "Upload assignments, project instructions, or other "
            "documents to give your AI assistant additional context."
        )

        uploaded_files = st.file_uploader(
            "Choose documents",
            type=["pdf", "docx", "txt", "md"],
            accept_multiple_files=True,
            key=f"document_upload_{conversation_key}_{upload_version}",
            help="Maximum file size: 10 MB per document."
        )

        # Process uploaded files.
        for uploaded_file in uploaded_files or []:

            file_hash = hashlib.sha256(
                uploaded_file.getvalue()
            ).hexdigest()

            # Check whether this document is already attached.
            already_uploaded = any(
                document["id"] == file_hash
                for document in conversation_documents
            )

            if already_uploaded:
                continue

            try:
                document = extract_document_text(uploaded_file)

                document["id"] = file_hash

                conversation_documents.append(document)

                st.success(f"Uploaded {uploaded_file.name}")

            except Exception as error:
                st.error(
                    f"Could not upload {uploaded_file.name}: {error}"
                )

        # Display attached documents.
        if conversation_documents:

            st.divider()
            st.write("**Attached documents**")

            for document in conversation_documents:

                doc_col, remove_col = st.columns([5, 1])

                with doc_col:
                    st.write(f"📄 {document['name']}")

                with remove_col:
                    if st.button(
                        "✕",
                        key=f"remove_{conversation_key}_{document['id']}",
                        help="Remove document"
                    ):
                        conversation_documents.remove(document)

                        # Reset uploader so removed files aren't
                        # automatically added again.
                        st.session_state.upload_versions[
                            current_task_id
                        ] = upload_version + 1

                        st.rerun()

    # -----------------------------------------
    # END DOCUMENT UPLOAD
    # -----------------------------------------

    prompt = st.chat_input("What would you like to work on?")
    if st.session_state.example_prompt:
        prompt = st.session_state.example_prompt
        st.session_state.example_prompt = None

    if not active_task and not visible_messages and not prompt:
        st.html(
            """
            <div class="app-welcome">
              <div class="app-spark" aria-hidden="true">✦</div>
              <h2>Let's make things happen.</h2>
              <p>Tell me what you need to do. We'll figure out the next steps together.</p>
            </div>
            """
        )

        examples = (
            ("Plan a project", "Plan my final project"),
            ("Break down a task", "Break down a big task"),
            ("Prioritize my day", PRIORITY_PROMPT),
        )
        for column, (label, example) in zip(st.columns(3, gap="small"), examples):
            with column:
                st.button(label, key=f"example_{example}", on_click=send_example,
                          args=(example,), use_container_width=True)

    for message in visible_messages:
        role = message["role"]
        if role == "user":
            st.html(f'<div class="app-user-row"><div class="app-user-bubble">{escape(message["content"])}</div></div>')
        else:
            with st.chat_message("assistant", avatar=":material/auto_awesome:"):
                if message.get("calendar"):
                    st.text(message["content"])
                else:
                    st.markdown(message["content"])
                suggestions = message.get("suggested_tasks", [])
                if suggestions:
                    with st.popover("＋ Create task"):
                        for task_index, task in enumerate(suggestions):
                            st.caption("Review this suggestion before saving")
                            saved = creation_form(service, task, message.get("source_message"))
                            if saved is not None:
                                suggestions.pop(task_index)
                                message.setdefault("approved_tasks", []).append(saved)
                                st.rerun()

    if prompt and prompt.strip():
        prompt = prompt.strip()
        task_id = st.session_state.active_task_id
        request = calendar_planning.calendar_request(prompt)
        st.html(f'<div class="app-user-row"><div class="app-user-bubble">{escape(prompt)}</div></div>')
        try:
            with st.chat_message("assistant", avatar=":material/auto_awesome:"):
                with st.spinner("Thinking..."):
                    if request:
                        validate_input(prompt, [])
                        tasks = st.session_state.tasks
                        if task_id is not None:
                            tasks = [task for task in tasks if task["id"] == task_id]
                        response = AgentResponse(message=calendar_planning.calendar_reply(request, tasks))
                    else:
                        response = get_ai_reply(prompt, task_id)

            suggested_tasks = [task.model_dump() for task in response.tasks]
            st.session_state.messages.append({
                "role": "user", "content": prompt, "task_id": task_id, "calendar": bool(request),
            })
            st.session_state.messages.append({
                "role": "assistant",
                "calendar": bool(request),
                "content": (format_task_reply(suggested_tasks)
                            if suggested_tasks else response.message),
                "task_id": task_id,
                "source_message": prompt,
                "suggested_tasks": suggested_tasks,
            })
            st.rerun()
        except (ValueError, RuntimeError) as error:
            st.error(str(error))

elif page == "Tasks":
    tasks = st.session_state.tasks
    for task in tasks:
        normalize_saved_task(task)
    st.title("My tasks")
    st.html('<p class="tasks-subtitle">Turn your plans into progress.</p>')
    completed = sum(task["done"] for task in tasks)
    for column, (label, value) in zip(st.columns(3, gap="small"), (
        ("Total tasks", len(tasks)), ("In progress", len(tasks) - completed),
        ("Completed", completed),
    )):
        with column:
            st.html(f'<div class="task-metric"><small>{label}</small><strong>{value}</strong></div>')
    st.caption(f"Overall progress · {completed}/{len(tasks)} completed")
    st.progress(completed / len(tasks) if tasks else 0)

    with st.popover("＋ Add task"):
        st.caption("Add a task with the same details available in chat.")
        if creation_form(service) is not None:
            st.rerun()

    task_editor(service, tasks)
    filters, sorting = st.columns([2, 1], vertical_alignment="center")
    selected_filter = filters.radio("Show tasks", ("All tasks", "In progress", "Completed"),
                                    key="task_filter", horizontal=True, label_visibility="collapsed")
    order = sorting.selectbox("Task order", ("Default order", "Recommended order"),
                              key="task_order", label_visibility="collapsed")
    if order == "Recommended order":
        tasks = ranked_open_tasks(tasks) + [task for task in tasks if task["done"]]
    shown = [task for task in tasks if selected_filter == "All tasks" or
             (task["done"] if selected_filter == "Completed" else not task["done"])]
    if not shown:
        st.caption("No tasks in this view. Create one here or from a conversation.")
    first_active = next((task["id"] for task in tasks if not task["done"]), None)
    for task in shown:
        task_id = task["id"]
        with st.container(border=True):
            check_col, title_col = st.columns([1, 12], vertical_alignment="center")
            with check_col:
                completion_checkbox(task)
            with title_col:
                st.markdown(f"**{escape(task['title'])}**")
            priority = task.get("priority")
            priority_class = f"task-priority-{priority}" if priority else ""
            overdue = not task["done"] and deadline_is_overdue(task.get("deadline"))
            deadline_class = "task-overdue" if overdue else ""
            st.html(
                '<div class="task-meta">'
                f'<span class="{priority_class}">⚑ {escape(priority.title()) if priority else "Priority not set"}</span>'
                ' &nbsp;·&nbsp; '
                f'<span class="{deadline_class}">▣ {escape(deadline_label(task.get("deadline")))}'
                f'{" · Overdue" if overdue else ""}</span>'
                ' &nbsp;·&nbsp; '
                f'{"Completed" if task["done"] else "In progress"}</div>'
            )
            steps = task["steps"]
            done_steps = sum(step["done"] for step in steps)
            st.progress(done_steps / len(steps) if steps else (1.0 if task["done"] else 0.0))
            st.caption(f"{done_steps}/{len(steps)} steps" if steps else "No steps")
            with st.expander("Steps and actions", expanded=task_id == first_active):
                if steps:
                    for step in steps:
                        completion_checkbox(task, step)
                else:
                    st.caption("No steps added yet.")
                edit_col, chat_col = st.columns(2)
                with edit_col:
                    st.button("✎ Edit task", key=f"edit_{task_id}", on_click=begin_edit,
                              args=(task,), disabled="task_editor" in st.session_state)
                with chat_col:
                    st.button("▢ Open task chat", key=f"discuss_{task_id}",
                              on_click=open_task, args=(task_id,))

else:
    st.html(
        """
        <style>
          .integrations-page { color: #25332D; font: 15px/1.6 Inter, system-ui, sans-serif; }
          .integrations-page * { box-sizing: border-box; }
          .integrations-intro { margin: 0 0 22px; }
          .integrations-intro h2 { margin: 0 0 6px; font-size: 28px; line-height: 1.2; letter-spacing: -.7px; }
          .integrations-tagline { margin: 0 0 10px; color: #737B76; font-size: 14px; }
          .integrations-description { margin: 0; max-width: 660px; }
          .integrations-card { margin: 0 0 14px; padding: 20px; background: #FFFFFF; border: 1px solid #E0E4E1; border-radius: 15px; }
          .integrations-card-head { display: flex; align-items: center; gap: 13px; }
          .integrations-icon-box { display: grid; place-items: center; flex: none; width: 44px; height: 44px; color: #345849; background: #EAF0EC; border-radius: 11px; font-size: 25px; line-height: 1; }
          .integrations-card-title { flex: 1; min-width: 0; }
          .integrations-card-title h3 { margin: 0; font-size: 17px; line-height: 1.4; letter-spacing: -.2px; }
          .integrations-card-title p { margin: 1px 0 0; color: #737B76; font-size: 13px; }
          .integrations-read-only { padding: 3px 10px; color: #59635D; background: #F1F2F0; border-radius: 20px; font-size: 12px; white-space: nowrap; }
          .integrations-card > p { margin: 14px 0 12px; font-size: 14px; }
          .integrations-benefits-title { margin: 0 0 5px; font-size: 13px; font-weight: 600; }
          .integrations-benefits { display: grid; gap: 5px; margin: 0; padding: 0; list-style: none; }
          .integrations-benefits li { display: flex; align-items: flex-start; gap: 9px; font-size: 14px; }
          .integrations-check { flex: none; width: 16px; color: #345849; font-size: 16px; font-weight: 600; line-height: 1.2; }
          .integrations-note { display: flex; align-items: center; gap: 8px; margin-top: 15px; padding-top: 12px; border-top: 1px solid #E0E4E1; color: #345849; font-size: 13px; }
          .integrations-paperclip { flex: none; color: #345849; font-size: 15px; line-height: 1; }
          .integrations-footer { margin: 23px 0 0; color: #737B76; font-size: 12px; text-align: center; }
          @media (max-width: 480px) {
            .integrations-card { padding: 16px; }
            .integrations-intro h2 { font-size: 25px; }
            .integrations-read-only { padding: 3px 8px; font-size: 11px; }
          }
        </style>
        <section class="integrations-page" aria-label="Integrations overview">
          <div class="integrations-intro">
            <h2>Integrations</h2>
            <p class="integrations-tagline">More context. Smarter planning.</p>
            <p class="integrations-description">Additional sources of context help your assistant create more realistic and personalized action plans.</p>
          </div>
          <section class="integrations-card" aria-labelledby="integrations-documents">
            <div class="integrations-card-head">
              <div class="integrations-icon-box" aria-hidden="true">▤</div>
              <div class="integrations-card-title"><h3 id="integrations-documents">Documents</h3><p>Knowledge &amp; context</p></div>
            </div>
            <p>Give your assistant more context by attaching project requirements, assignments, and reference documents.</p>
            <h4 class="integrations-benefits-title">How it helps</h4>
            <ul class="integrations-benefits">
              <li><span class="integrations-check" aria-hidden="true">✓</span>Understand project requirements</li>
              <li><span class="integrations-check" aria-hidden="true">✓</span>Generate relevant tasks and suggested steps</li>
            </ul>
            <div class="integrations-note"><span class="integrations-paperclip" aria-hidden="true">&#128206;&#65038;</span><span>Access through <strong>Attach documents</strong> in Conversation.</span></div>
          </section>
          <section class="integrations-card" aria-labelledby="integrations-calendar">
            <div class="integrations-card-head">
              <div class="integrations-icon-box" aria-hidden="true">▦</div>
              <div class="integrations-card-title"><h3 id="integrations-calendar">Google Calendar</h3><p>Scheduling &amp; availability</p></div>
              <span class="integrations-read-only">Read-only</span>
            </div>
            <p>Check free time or plan focus blocks for your open tasks. No events are created or changed.</p>
            <h4 class="integrations-benefits-title">How it helps</h4>
            <ul class="integrations-benefits">
              <li><span class="integrations-check" aria-hidden="true">✓</span>Identify available time slots</li>
              <li><span class="integrations-check" aria-hidden="true">✓</span>Estimate time for prioritized tasks</li>
              <li><span class="integrations-check" aria-hidden="true">✓</span>Plan around existing commitments</li>
            </ul>
          </section>
          <p class="integrations-footer">Better context. Better decisions. More achievable plans.</p>
        </section>
        """
    )
    if calendar_planning.enabled():
        st.caption("Read-only · 09:00–17:00 local time. Planning sends open task summaries and "
                   "a focus length limit to the AI. Calendar times stay local.")
        day = st.radio("Calendar day", ("Today", "Tomorrow"), horizontal=True)
        check, plan = st.columns(2)
        check.button("Check availability", on_click=request_calendar,
                     args=(f"{calendar_planning.CHECK} {day.lower()}",))
        plan.button("Plan my tasks", on_click=request_calendar,
                    args=(f"{calendar_planning.PLAN} {day.lower()}",))
    else:
        st.caption(calendar_planning.DISABLED)
