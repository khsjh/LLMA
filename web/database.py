from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional
import json
import sqlite3
import time

from agent.config import resolve_path
from web.security import make_salt, hash_password, verify_password


def now_ts() -> int:
    return int(time.time())


class WebDatabase:
    def __init__(self, database_path: str | Path) -> None:
        self.database_path = resolve_path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.database_path)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init_db(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    salt TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS chats (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    attachments_json TEXT NOT NULL DEFAULT '[]',
                    created_at INTEGER NOT NULL,
                    FOREIGN KEY(chat_id) REFERENCES chats(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS uploaded_files (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    chat_id INTEGER NOT NULL,
                    message_id INTEGER,
                    original_name TEXT NOT NULL,
                    stored_path TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    mime_type TEXT,
                    size_bytes INTEGER NOT NULL,
                    created_at INTEGER NOT NULL,
                    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
                    FOREIGN KEY(chat_id) REFERENCES chats(id) ON DELETE CASCADE,
                    FOREIGN KEY(message_id) REFERENCES messages(id) ON DELETE SET NULL
                );
                """
            )

    def create_user(self, username: str, password: str) -> int:
        username = username.strip()
        if not username:
            raise ValueError("Username is required.")
        if len(username) < 3:
            raise ValueError("Username must be at least 3 characters.")
        if len(password) < 6:
            raise ValueError("Password must be at least 6 characters.")

        salt = make_salt()
        password_hash = hash_password(password, salt)
        with self.connect() as conn:
            try:
                cursor = conn.execute(
                    "INSERT INTO users(username, password_hash, salt, created_at) VALUES (?, ?, ?, ?)",
                    (username, password_hash, salt, now_ts()),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("이미 존재하는 계정명입니다.") from exc
            return int(cursor.lastrowid)

    def authenticate(self, username: str, password: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE username = ?", (username.strip(),)).fetchone()
            if row is None:
                return None
            if not verify_password(password, row["salt"], row["password_hash"]):
                return None
            return dict(row)

    def get_user(self, user_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT id, username, created_at FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def create_chat(self, user_id: int, title: str = "New chat") -> int:
        ts = now_ts()
        with self.connect() as conn:
            cursor = conn.execute(
                "INSERT INTO chats(user_id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (user_id, title[:80] or "New chat", ts, ts),
            )
            return int(cursor.lastrowid)

    def list_chats(self, user_id: int) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, title, created_at, updated_at FROM chats WHERE user_id = ? ORDER BY updated_at DESC",
                (user_id,),
            ).fetchall()
            return [dict(row) for row in rows]

    def get_chat(self, user_id: int, chat_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM chats WHERE id = ? AND user_id = ?",
                (chat_id, user_id),
            ).fetchone()
            return dict(row) if row else None

    def rename_chat(self, user_id: int, chat_id: int, title: str) -> bool:
        title = title.strip()[:80] or "New chat"
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE chats SET title = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                (title, now_ts(), chat_id, user_id),
            )
            return cur.rowcount > 0

    def delete_chat(self, user_id: int, chat_id: int) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM chats WHERE id = ? AND user_id = ?",
                (chat_id, user_id),
            )
            return cur.rowcount > 0

    def update_chat_title_if_default(self, user_id: int, chat_id: int, title: str) -> None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT title FROM chats WHERE id = ? AND user_id = ?",
                (chat_id, user_id),
            ).fetchone()
            if row and row["title"] == "New chat":
                conn.execute(
                    "UPDATE chats SET title = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                    (title[:80], now_ts(), chat_id, user_id),
                )

    def add_message(
        self,
        chat_id: int,
        role: str,
        content: str,
        attachments: Optional[List[Dict[str, Any]]] = None,
    ) -> int:
        ts = now_ts()
        with self.connect() as conn:
            cursor = conn.execute(
                "INSERT INTO messages(chat_id, role, content, attachments_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (chat_id, role, content, json.dumps(attachments or [], ensure_ascii=False), ts),
            )
            conn.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (ts, chat_id))
            return int(cursor.lastrowid)

    def list_messages(self, user_id: int, chat_id: int) -> List[Dict[str, Any]]:
        if self.get_chat(user_id, chat_id) is None:
            return []
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, role, content, attachments_json, created_at FROM messages WHERE chat_id = ? ORDER BY id ASC",
                (chat_id,),
            ).fetchall()
            messages = []
            for row in rows:
                item = dict(row)
                try:
                    item["attachments"] = json.loads(item.pop("attachments_json") or "[]")
                except json.JSONDecodeError:
                    item["attachments"] = []
                messages.append(item)
            return messages

    def add_uploaded_file(
        self,
        user_id: int,
        chat_id: int,
        message_id: Optional[int],
        original_name: str,
        stored_path: str,
        kind: str,
        mime_type: Optional[str],
        size_bytes: int,
    ) -> int:
        with self.connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO uploaded_files(user_id, chat_id, message_id, original_name, stored_path, kind, mime_type, size_bytes, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, chat_id, message_id, original_name, stored_path, kind, mime_type, size_bytes, now_ts()),
            )
            return int(cursor.lastrowid)
