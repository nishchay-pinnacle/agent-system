"""Durable operator inbox; independent of the runtime's single-writer lock."""

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Iterator

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from research_agent.storage import local_path, save_json


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    text: str = Field(min_length=1, max_length=16000)


@contextmanager
def database(directory: Path) -> Iterator[sqlite3.Connection]:
    path = local_path(directory, "conversation/inbox.sqlite")
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path, timeout=10) as connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS messages (seq INTEGER PRIMARY KEY, id TEXT UNIQUE, text TEXT, time TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), request INTEGER)"
        )
        yield connection


def submit(directory: Path, message: Message) -> bool:
    with database(directory) as connection:
        inserted = connection.execute(
            "INSERT OR IGNORE INTO messages(id,text) VALUES (?,?)",
            (message.id, message.text),
        )
        row = connection.execute(
            "SELECT text FROM messages WHERE id=?", (message.id,)
        ).fetchone()
        if row[0] != message.text:
            raise ValueError("Message ID already used with different text")
        return inserted.rowcount == 1


def messages(directory: Path) -> list[dict[str, JsonValue]]:
    path = local_path(directory, "conversation/inbox.sqlite")
    if not path.exists():
        return []
    # Viewing historical runs must not create or rewrite conversation storage.
    with closing(
        sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    ) as connection:
        return [
            dict(zip(("id", "text", "time", "request"), row))
            for row in connection.execute(
                "SELECT id,text,time,request FROM messages ORDER BY seq"
            )
        ]


def pending(directory: Path) -> bool:
    return any(m["request"] is None for m in messages(directory))


def include_pending(directory: Path, history: list[str]) -> list[str]:
    result = list(history)
    for message in messages(directory):
        reference = f"conversation/operator-{message['id']}.json"
        if reference not in result:
            save_json(
                directory,
                reference,
                {"items": [{"role": "user", "content": message["text"]}]},
            )
            result.append(reference)
    return result


def mark_included(directory: Path, history: list[str], call: int) -> None:
    with database(directory) as connection:
        for message in messages(directory):
            if f"conversation/operator-{message['id']}.json" in history:
                connection.execute(
                    "UPDATE messages SET request=COALESCE(request,?) WHERE id=?",
                    (call, message["id"]),
                )


class Stopped(RuntimeError):
    pass


def check_stop(directory: Path) -> None:
    if local_path(directory, "conversation/stop").exists():
        raise Stopped("Stopped at a safe boundary; progress saved")
