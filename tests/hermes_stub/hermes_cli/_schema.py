"""The columns of the board's tables that the hooks and the checks read. No imports, so the tests can load it by path."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, status TEXT NOT NULL, current_run_id INTEGER,
                    model_override TEXT, provider_override TEXT);
CREATE TABLE IF NOT EXISTS task_runs (id INTEGER PRIMARY KEY, task_id TEXT NOT NULL, profile TEXT, outcome TEXT,
                        summary TEXT, metadata TEXT, started_at INTEGER, ended_at INTEGER);
CREATE TABLE IF NOT EXISTS task_events (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, run_id INTEGER,
                        kind TEXT NOT NULL, payload TEXT, created_at INTEGER);
"""
