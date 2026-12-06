"""SQLite storage for JARVIS conversations."""
import json
import sqlite3
from contextlib import closing, contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f', 'now'))
);

CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id),
    user_text TEXT NOT NULL,
    assistant_text TEXT
);

CREATE INDEX IF NOT EXISTS turns_by_conversation
ON turns (conversation_id, id);

CREATE TABLE IF NOT EXISTS turn_sources (
    turn_id INTEGER PRIMARY KEY REFERENCES turns(id),
    sources TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    name TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class ChatHistory:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            with connection:
                yield connection

    def initialize(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(SCHEMA)

    def list(self):
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT id, title, updated_at FROM conversations "
                "ORDER BY updated_at DESC, rowid DESC"
            )
            return [dict(row) for row in rows]

    def setting(self, name):
        with self.connect() as connection:
            row = connection.execute("SELECT value FROM settings WHERE name = ?", (name,)).fetchone()
            return row["value"] if row else None

    def save_setting(self, name, value):
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO settings (name, value) VALUES (?, ?) "
                "ON CONFLICT(name) DO UPDATE SET value = excluded.value",
                (name, value),
            )

    def read(self, conversation_id):
        with self.connect() as connection:
            conversation = connection.execute(
                "SELECT id, title FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            if conversation is None:
                return None
            rows = connection.execute(
                "SELECT user_text, assistant_text, sources FROM turns "
                "LEFT JOIN turn_sources ON turn_sources.turn_id = turns.id "
                "WHERE conversation_id = ? ORDER BY turns.id",
                (conversation_id,),
            )
            messages = []
            for row in rows:
                messages.append({"role": "user", "content": row["user_text"]})
                if row["assistant_text"]:
                    message = {"role": "assistant", "content": row["assistant_text"]}
                    if row["sources"]:
                        message["sources"] = json.loads(row["sources"])
                    messages.append(message)
            return {**dict(conversation), "messages": messages}

    def latest_user_text(self, conversation_id):
        with self.connect() as connection:
            row = connection.execute(
                "SELECT user_text FROM turns WHERE conversation_id = ? ORDER BY id DESC LIMIT 1",
                (conversation_id,),
            ).fetchone()
            return row["user_text"] if row else None

    def start_turn(self, conversation_id, text):
        title = " ".join(text.split())
        if len(title) > 64:
            title = title[:63].rstrip() + "…"
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO conversations (id, title) VALUES (?, ?) "
                "ON CONFLICT(id) DO UPDATE SET updated_at = strftime('%Y-%m-%d %H:%M:%f', 'now')",
                (conversation_id, title),
            )
            turn_id = connection.execute(
                "INSERT INTO turns (conversation_id, user_text) VALUES (?, ?)",
                (conversation_id, text),
            ).lastrowid
            rows = connection.execute(
                "SELECT user_text, assistant_text FROM turns "
                "WHERE conversation_id = ? AND id < ? ORDER BY id DESC LIMIT 5",
                (conversation_id, turn_id),
            )
            messages = [{"role": "user", "content": text}]
            size = len(text)
            for row in rows:
                user = row["user_text"]
                reply = (row["assistant_text"] or "")[:3000]
                if size + len(user) + len(reply) > 6000:
                    break
                if reply:
                    messages.append({"role": "assistant", "content": reply})
                messages.append({"role": "user", "content": user})
                size += len(user) + len(reply)
            return turn_id, messages[::-1]

    def finish_turn(self, turn_id, reply, sources=None):
        with self.connect() as connection:
            connection.execute("UPDATE turns SET assistant_text = ? WHERE id = ?", (reply, turn_id))
            if sources:
                connection.execute(
                    "INSERT OR REPLACE INTO turn_sources (turn_id, sources) VALUES (?, ?)",
                    (turn_id, json.dumps(sources)),
                )
