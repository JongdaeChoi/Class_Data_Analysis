import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / "insight_history.sqlite3"
MAX_CONVERSATION_TITLE = 80
SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope TEXT NOT NULL,
    title TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS conversations_scope ON conversations(scope, updated_at, id);
CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    question TEXT,
    answer TEXT NOT NULL,
    prompt TEXT NOT NULL,
    evidence TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS conversation_turns ON turns(conversation_id, id);
CREATE TABLE IF NOT EXISTS analysis_results (
    id INTEGER PRIMARY KEY,
    scope TEXT NOT NULL,
    evidence TEXT NOT NULL,
    UNIQUE (scope, evidence)
);
"""


@contextmanager
def database():
    connection = sqlite3.connect(DB_PATH, timeout=10)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(SCHEMA)
        with connection:
            yield connection
    finally:
        connection.close()


def get_prompt(default):
    with database() as connection:
        row = connection.execute("SELECT value FROM settings WHERE name = 'prompt'").fetchone()
    return row["value"] if row else default


def save_prompt(prompt):
    with database() as connection:
        connection.execute("INSERT OR REPLACE INTO settings (name, value) VALUES ('prompt', ?)", (prompt,))


def get_ai_preferences():
    with database() as connection:
        row = connection.execute("SELECT value FROM settings WHERE name = 'ai_preferences'").fetchone()
    if row is not None:
        try:
            preferences = json.loads(row["value"])
            if isinstance(preferences, dict):
                return preferences
        except ValueError:
            pass
    return {}


def save_ai_preferences(provider, model, effort):
    preferences = json.dumps({"provider": provider, "model": model, "effort": effort}, ensure_ascii=False)
    with database() as connection:
        connection.execute(
            "INSERT OR REPLACE INTO settings (name, value) VALUES ('ai_preferences', ?)", (preferences,),
        )


def list_conversations(scope):
    with database() as connection:
        return connection.execute(
            "SELECT id, title, updated_at FROM conversations WHERE scope = ? ORDER BY updated_at DESC, id DESC",
            (scope,),
        ).fetchall()


def save_analysis_result(scope, evidence):
    snapshot = json.dumps(evidence, ensure_ascii=False, allow_nan=False, sort_keys=True)
    with database() as connection:
        connection.execute(
            "INSERT INTO analysis_results (scope, evidence) VALUES (?, ?) ON CONFLICT (scope, evidence) DO NOTHING",
            (scope, snapshot),
        )
        return connection.execute(
            "SELECT id FROM analysis_results WHERE scope = ? AND evidence = ?", (scope, snapshot),
        ).fetchone()["id"]


def list_analysis_results(scope):
    with database() as connection:
        rows = connection.execute(
            "SELECT id, evidence FROM analysis_results WHERE scope = ? ORDER BY id DESC", (scope,),
        ).fetchall()
    return {row["id"]: json.loads(row["evidence"]) for row in rows}


def read_turns(scope, conversation_id):
    if conversation_id is None:
        return []
    with database() as connection:
        return connection.execute(
            "SELECT turns.* FROM turns JOIN conversations ON conversations.id = turns.conversation_id "
            "WHERE conversations.scope = ? AND conversations.id = ? ORDER BY turns.id",
            (scope, conversation_id),
        ).fetchall()


def save_conversation(scope, conversation_id, title, pending_turns, *, expected_turns):
    title = title.strip()
    if not 1 <= len(title) <= MAX_CONVERSATION_TITLE:
        raise ValueError(f"대화 제목을 1~{MAX_CONVERSATION_TITLE}자로 입력해 주세요.")
    if conversation_id is None and not pending_turns:
        raise ValueError("답변이 하나 이상 있어야 대화를 저장할 수 있습니다.")
    with database() as connection:
        connection.execute("BEGIN IMMEDIATE")
        if conversation_id is None:
            conversation_id = connection.execute(
                "INSERT INTO conversations (scope, title) VALUES (?, ?)", (scope, title),
            ).lastrowid
        else:
            conversation = connection.execute(
                "SELECT id FROM conversations WHERE scope = ? AND id = ?", (scope, conversation_id),
            ).fetchone()
            if not conversation:
                raise ValueError("이 대화가 삭제되었습니다. 새 대화에서 다시 시작해 주세요.")
            count = connection.execute(
                "SELECT COUNT(*) FROM turns WHERE conversation_id = ?", (conversation_id,),
            ).fetchone()[0]
            if pending_turns and count != expected_turns:
                raise ValueError("다른 화면에서 대화가 변경되어 저장하지 못했습니다. 미저장 답변은 현재 화면에 남아 있습니다.")
        connection.executemany(
            "INSERT INTO turns (conversation_id, question, answer, prompt, evidence, provider, model) "
            "VALUES (:conversation_id, :question, :answer, :prompt, :evidence, :provider, :model)",
            ({**turn, "conversation_id": conversation_id} for turn in pending_turns),
        )
        connection.execute("UPDATE conversations SET title = ? WHERE id = ?", (title, conversation_id))
        if pending_turns:
            connection.execute("UPDATE conversations SET updated_at = CURRENT_TIMESTAMP WHERE id = ?", (conversation_id,))
    return conversation_id


def delete_conversation(scope, conversation_id):
    with database() as connection:
        connection.execute("DELETE FROM conversations WHERE scope = ? AND id = ?", (scope, conversation_id))
