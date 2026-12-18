# AI Productivity Assistant

DADS5250 Group 3 final project. The goal is a conversational productivity assistant that helps a user turn larger goals into actionable steps, set priorities and deadlines, and check in on progress. The proposal also describes using uploaded documents as context and possibly connecting an external app such as Google Calendar.

## What works now

1. Use **Conversation** for AI replies, suggested tasks, and PDF, DOCX, TXT, or MD attachments. Review and edit suggestions in **Create task** before choosing **Add to my tasks**.
2. Add or edit tasks in **Tasks**, track individual steps, filter by completion, and switch between **Default order** and **Recommended order**.
3. Open a task chat to discuss its current details. For advice based on saved open tasks, choose **Prioritize my day** on the welcome screen or type "Prioritize my tasks" in general chat.
4. With local Google Calendar enabled, use **Integrations** to check availability or request a suggested work plan. The integration is read-only.

| Capability | Default local and hosted settings | Optional local settings |
| --- | --- | --- |
| Tasks and progress | Separate Streamlit session per visitor | SQLite persistence across restarts |
| Messages and uploaded document context | Current session only | Current session only |
| AI chat and prioritization | Requires an OpenAI API key | Same |
| Google Calendar | Disabled | Desktop OAuth for the primary calendar |

Manual task management and recommended ordering work without API credentials.

## Run locally

Streamlit 1.68.0 requires Python 3.11 or newer. Python 3.13 matches the deployment
instructions below. The app has been tested locally with Python 3.13.7, and
the automated suite also passes on Python 3.11.9. From the
repository root, run Streamlit with the project's virtual environment explicitly
so it does not pick up another Python installation (such as Anaconda).

On macOS or Linux, check that `python3 --version` reports a compatible version first.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m streamlit run app.py
```

On Windows, the PowerShell example uses the Python launcher with Python 3.13 installed. Skip the first two commands if the project environment is already set up.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py
```

If the default port is busy, add `--server.port PORT` to the Streamlit command,
replacing `PORT` with a free local port number.
Open the local URL printed by Streamlit and stop the server with `Ctrl+C`.
In an IDE, select `.venv/bin/python` (or `.venv\Scripts\python.exe` on Windows)
as the project interpreter before using its Run button. The chat agent needs
`OPENAI_API_KEY` in a local `.env`, environment variable, or local
`.streamlit/secrets.toml` for live responses. Do not commit either secrets file.

### Enable local SQLite storage

Stop Streamlit, then set these variables in the PowerShell session that launches the app. The example stores the database in your home directory. Omit the optional `TASK_DB_PATH` line in a fresh shell to use the default `data/tasks.db` under the repository.

```powershell
$env:TASK_STORAGE_MODE = "sqlite"
$env:TASK_DB_PATH = Join-Path $HOME ".dads5250\tasks.db"
.\.venv\Scripts\python.exe -m streamlit run app.py
```

The app creates missing directories and schema objects, then reads the selected database on each rerun. Use the same path to reopen existing tasks. Changing paths selects a different database. Switching modes does not copy tasks between stores. To return to session storage, set `$env:TASK_STORAGE_MODE = "session"` and restart Streamlit.

Use SQLite on a trusted, single-user machine. Every session pointed at the same file shares its records. The schema has no user accounts or per-user access controls. If storage cannot be opened, the app reports an error and stops loading tasks. It never switches to session storage automatically.

## Deploy on Streamlit Community Cloud

1. Push the deployment branch to GitHub. In Community Cloud, select repository `TristanOther/dads5250-group-03-final-project`, that branch, and main file `app.py`.
2. In **Advanced settings**, select Python **3.13** and paste the contents of `.streamlit/secrets.toml.example` into **Secrets**, replacing its placeholder with your own OpenAI API key. Keep `OPENAI_API_KEY` at the TOML root; Streamlit exposes root secrets as environment variables. Never commit the real key.
3. Deploy. The root `requirements.txt` pins Streamlit to `1.68.0` and declares the other Python dependencies. No local credential files or external database are needed to open the app.

Leave `TASK_STORAGE_MODE` unset or set it to `session`, and leave `CALENDAR_ENABLED` unset or set it to `false`. The hosted chat needs `OPENAI_API_KEY` for AI requests. Without it, the page and task UI still load. Desktop OAuth uses a localhost consent flow and files on the user's computer. Hosted Google authorization is unsupported. Do not upload Google credentials or tokens to the hosted app.

**Demo data and privacy**

The default UI keeps tasks, conversation history, and extracted document text in `st.session_state`. There is no login or durable identity. Anyone using the same browser session can see its data. Ending the session or restarting the app can clear it. Community Cloud local files can disappear on restart, redeploy, or instance replacement. Do not use this academic demo for sensitive documents or expect durable hosted storage.

## Folder structure

```text
.
├── app.py                  Streamlit entry point, styles, navigation, and local UI flows
├── requirements.txt        Python dependencies for local and hosted use
├── src/                    Chat, document processing, task management and Calendar MCP
├── tests/                  Offline unit and Streamlit integration tests
├── .streamlit/
│   ├── config.toml         Streamlit theme colors
│   └── secrets.toml.example  Placeholder for Cloud secrets
├── .gitignore              Local environment and secret-file exclusions
├── .codex/
│   └── changes.md          Local change history
└── README.md               Setup and integration guide
```

`.venv/` is a local virtual environment created by the run instructions and is ignored by Git. Agent, task storage, document parsing, and calendar helper code live in `src/`; the Streamlit UI remains in `app.py`.

## How the pieces fit together

```text
User message or document
    → input validation (Tristan)
    → agent + relevant document context (team integration)
    → proposed task/steps, priority, deadline, or progress response
    → output validation and user confirmation (Ana)
    → task storage (Evan)
    → later check-in or optional read-only availability check (Ana / Evan)
```

### Conversation and document context

`app.py` routes ordinary chat through `src/chat_service.py`. Input and scope checks precede the agent call. The agent returns a structured `AgentResponse` with a message, optional task suggestions and a clarification flag. Output validation runs before display. The conversation breakdown and editable approval forms use the same suggestions. The app saves only the values the user confirms.

General messages use `task_id=None`. A task chat uses the task UUID and includes the current saved task and step progress. `src/document_service.py` extracts text from attachments. Each conversation has its own attachments, duplicate detection and removal controls. Relevant extracted text can be sent to the AI for ordinary chat. Removing an attachment excludes it from future document context but does not erase prior messages.

### Task storage and progress

`src/task_ui.py` selects session storage or calls `TaskService` in `src/task_service.py`. In SQLite mode, `src/database.py` initializes `src/schema.sql`, and `src/task_dao.py` manages SQLite operations. The database stores tasks, ordered steps and submission receipts. An approved task can retain its originating message. Conversation transcripts and uploaded files are not persisted in SQLite.

- Task and step UUIDs preserve identity across renames, reordering and duplicate titles. In SQLite mode, the form keeps a submission UUID for retries in the same session. Retrying the same request returns its saved task. Reusing the UUID with different data is rejected. Separate submissions may have identical titles.
- SQLite edits use `edit_task_if_current()` with the original edit snapshot. The comparison and write share one transaction. A conflicting edit leaves the draft available for comparison with the latest saved version. Metadata-only edits omit unchanged steps. Failed transactions roll back.
- SQLite status is `pending`, `in_progress` or `completed`. The dashboard groups the first two as open. Checking a task completes its steps. Checking the last unfinished step completes the parent. Reopening a task preserves checked steps, even when all are checked. Unchecking a step or adding an unfinished step reopens a completed parent. Editing a title alone preserves completion.

### Priorities and deadlines

Priority is optional (`high`, `medium` or `low`). New deadlines must be valid `YYYY-MM-DD` dates or blank. A date-only task becomes overdue after the due day. **Default order** preserves the saved sequence. **Recommended order** uses `prioritize_tasks()` in `src/priority_deadline.py` to rank open tasks in four groups. The order is overdue, due today, future and undated. Within each group it sorts by priority (unset last), deadline and task ID. Completed tasks follow in saved order. Sorting never rewrites records.

Legacy timestamps retain their original display and stored values. Ranking uses the host's calendar day by default and the configured timezone for Calendar planning. Timestamps with offsets are converted to that zone for ranking. Invalid or timezone-naive timestamps rank as undated. The overdue indicator compares an offset-aware timestamp with the current instant.

For an explicit general-chat priority request, `src/task_planning.py` supplies up to 10 ranked open tasks within 4,000 JSON characters. Summaries include titles (up to 160 characters), priority, deadline and step counts. This request excludes conversation history, attachments, source messages and step text. It does not query Calendar or change tasks.

## Read-only Google Calendar availability

### Local setup

Run the commands below in PowerShell from the repository root. Calendar works with either task storage mode.

1. Follow the [Google Calendar Python setup guide](https://developers.google.com/workspace/calendar/api/quickstart/python) to enable the Calendar API, configure OAuth consent and create a **Desktop app** client. Add your Google account as a test user if required. Use only `https://www.googleapis.com/auth/calendar.freebusy` for this project.
2. Create the private configuration directory outside the repository.

   ```powershell
   New-Item -ItemType Directory -Force -Path (Join-Path $HOME ".dads5250")
   ```

3. Save the downloaded Desktop client JSON as `credentials.json` in that directory. Run the authentication command explicitly and complete browser consent. It saves `token.json` beside the credentials. Queries refresh expired tokens automatically. Rerun authentication if access is revoked or the client changes. Keep both files private.
4. Enable Calendar in the same shell and start the app. To use an existing SQLite database, also set the storage variables above before starting Streamlit.

```powershell
.\.venv\Scripts\python.exe -m src.calendar_auth
$env:CALENDAR_ENABLED = "true"
$env:CALENDAR_TIMEZONE = "America/New_York"
.\.venv\Scripts\python.exe -m streamlit run app.py
```

The default timezone is `America/New_York`. Use an IANA timezone name supported by the local Python installation. Set `$env:CALENDAR_ENABLED = "false"` and restart to disable the controls. Starting the app never launches consent. Only enable Calendar on a trusted local instance because all sessions on that instance use the same authorized Google account.

### Check availability or plan tasks

In **Integrations**, choose **Today** or **Tomorrow**, then **Check availability** or **Plan my tasks**. The result appears in Conversation. Supported chat examples include "Check my availability tomorrow" and "Plan my day around my calendar". A planning request inside a task chat considers only that task.

The app checks 09:00 to 17:00 in the configured timezone, accounting for daylight saving time and excluding elapsed time today. The UI supports these two days and fixed hours. Check again if your calendar changes.

`src/calendar_planning.py` uses the local MCP client on explicit requests. An availability check needs no AI call. For planning, the model receives bounded open-task summaries, the planning date and a maximum focus length. Exact calendar intervals stay local. Calendar commands and results are excluded from subsequent AI chat history.

The model estimates one focus block per task in 15-minute increments up to 60 minutes. If estimates are unavailable or invalid, the app uses local estimates of 30 minutes, or 15 minutes for review when all steps are checked. Python places blocks in ranked order and shortens them to fit verified gaps. It skips gaps under 15 minutes. Suggestions never overlap, create events or update saved tasks. A fully booked day and an unavailable calendar produce different messages.

### MCP interface

To check the tool independently, adjust the timestamps to cover a known busy period and compare the UTC intervals with your calendar. This command contacts Google directly through the MCP tool and operates independently of the Streamlit enable flag.

```powershell
.\.venv\Scripts\python.exe -c "import asyncio; from src.calendar_client import get_calendar_availability as check; print(asyncio.run(check('2027-01-04T09:00:00-05:00', '2027-01-04T17:00:00-05:00')))"
```

The async client in `src/calendar_client.py` launches `python -m src.calendar_server` over local standard input and output using the Model Context Protocol (MCP). The FastMCP server exposes one tool, `get_calendar_availability(start, end)`. Both timestamps require a UTC offset or `Z`. The end is exclusive. The tool calls only [FreeBusy query](https://developers.google.com/workspace/calendar/api/v3/reference/freebusy/query) for `primary`. It cannot create, change or delete events and does not request titles, attendees or descriptions.

Use `busy` and `free` only when `status` is `ok`. Each list contains UTC start/end pairs within the requested range. A status of `unknown` includes an error code and message and supplies no intervals. Never schedule based on that result.

The client checks that free and busy intervals cover the requested range exactly, with no gaps or overlap. Authentication problems, timeouts, unavailable calendars and malformed results provide no evidence of free time. The planner offers no schedule in these cases.

## Automated tests

Run the full offline suite from the repository root. Tests use temporary databases, synthetic documents and mocked services, including a local MCP stdio round trip. No live accounts or OAuth files are required.

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
```

On macOS or Linux, run `.venv/bin/python -B -m unittest discover -s tests -v`.

## Team responsibilities

- **Ana:** Streamlit setup, task breakdown with the user, progress check-ins, and output validation.
- **Tristan:** Chat window, input validation, document upload, repository coordination, and technical report draft.
- **Evan:** Task storage, priorities and deadlines, external integrations, and system validation.
