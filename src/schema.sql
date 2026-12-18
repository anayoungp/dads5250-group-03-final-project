-- IDs are UUID strings supplied by the caller. SQLite's 'now' uses UTC.
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY NOT NULL,
    title TEXT NOT NULL CHECK (length(trim(title)) > 0),
    priority TEXT CHECK (priority IN ('low', 'medium', 'high')),
    deadline TEXT,  -- Timezone-aware ISO 8601 string when known.
    status TEXT NOT NULL DEFAULT 'in_progress'
        CHECK (status IN ('pending', 'in_progress', 'completed')),
    source_message TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS steps (
    id TEXT PRIMARY KEY NOT NULL,
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    title TEXT NOT NULL CHECK (length(trim(title)) > 0),
    done INTEGER NOT NULL DEFAULT 0 CHECK (done IN (0, 1)),
    position INTEGER NOT NULL CHECK (typeof(position) = 'integer' AND position >= 0),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (task_id, position)
);

-- Keep the original request identity across edits and prevent a retry after deletion.
CREATE TABLE IF NOT EXISTS task_submissions (
    submission_id TEXT PRIMARY KEY NOT NULL,
    task_id TEXT REFERENCES tasks(id) ON DELETE SET NULL,
    request_hash TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS task_submissions_task_id ON task_submissions(task_id);

-- Only watch data columns so updating the timestamp cannot trigger another update.
CREATE TRIGGER IF NOT EXISTS tasks_updated_at
AFTER UPDATE OF title, priority, deadline, status, source_message ON tasks
BEGIN
    UPDATE tasks SET updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE id = NEW.id;
END;

CREATE TRIGGER IF NOT EXISTS steps_updated_at
AFTER UPDATE OF task_id, title, done, position ON steps
BEGIN
    UPDATE steps SET updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE id = NEW.id;
END;
