"""Persistent SQLite (WAL) outbox for edge event durability across restarts."""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from contracts import LineEvent


@dataclass(frozen=True)
class OutboxRecord:
    """One serialized event stored in the SQLite outbox awaiting broker ACK."""

    row_id: int
    event_id: str
    topic: str
    seq: int
    ts: int
    payload_json: str


class SqliteOutbox:
    """Thread-safe SQLite WAL outbox guaranteeing write-before-publish and delete-on-ACK."""

    def __init__(self, db_path: str | Path) -> None:
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(
            str(self._db_path),
            check_same_thread=False,
            isolation_level=None,
        )
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._conn.execute("PRAGMA busy_timeout=5000;")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS outbox (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT NOT NULL UNIQUE,
                topic TEXT NOT NULL,
                seq INTEGER NOT NULL,
                ts INTEGER NOT NULL,
                payload_json TEXT NOT NULL,
                created_at_ms INTEGER NOT NULL
            );
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS rejected_messages (
                rejection_id INTEGER PRIMARY KEY AUTOINCREMENT,
                received_at_ms INTEGER NOT NULL,
                payload BLOB NOT NULL,
                error TEXT NOT NULL
            );
            """
        )
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_outbox_id ON outbox(id);")
        self._acked_since_checkpoint = 0

    @property
    def db_path(self) -> Path:
        return self._db_path

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def enqueue(self, topic: str, event: LineEvent) -> OutboxRecord:
        """Persist event to SQLite WAL before attempting network delivery."""
        payload_json = event.model_dump_json(by_alias=True)
        now_ms = int(time.time() * 1000)
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                cur.execute(
                    """
                    INSERT INTO outbox (event_id, topic, seq, ts, payload_json, created_at_ms)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event.event_id,
                        topic,
                        event.seq,
                        event.ts,
                        payload_json,
                        now_ms,
                    ),
                )
                row_id = int(cur.lastrowid or 0)
                cur.execute("COMMIT;")
            except Exception:
                cur.execute("ROLLBACK;")
                raise
        return OutboxRecord(
            row_id=row_id,
            event_id=event.event_id,
            topic=topic,
            seq=event.seq,
            ts=event.ts,
            payload_json=payload_json,
        )

    def pending_count(self) -> int:
        """Return number of unacknowledged events currently held in the outbox."""
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM outbox;").fetchone()
        return int(row[0]) if row else 0

    def record_rejected_message(self, payload: bytes, error: str) -> None:
        """Persist malformed raw telemetry for diagnosis without stopping the edge loop."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                cur.execute(
                    """
                    INSERT INTO rejected_messages (received_at_ms, payload, error)
                    VALUES (?, ?, ?);
                    """,
                    (int(time.time() * 1000), sqlite3.Binary(payload), error),
                )
                cur.execute(
                    """
                    DELETE FROM rejected_messages
                    WHERE rejection_id NOT IN (
                        SELECT rejection_id FROM rejected_messages
                        ORDER BY rejection_id DESC LIMIT 500
                    );
                    """
                )
                cur.execute("COMMIT;")
            except Exception:
                cur.execute("ROLLBACK;")
                raise

    def list_rejected_messages(self) -> list[dict[str, str]]:
        """Return rejected telemetry payloads in arrival order."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT payload, error FROM rejected_messages
                ORDER BY rejection_id ASC;
                """
            ).fetchall()
        return [
            {
                "payload": bytes(row[0]).decode("utf-8", errors="replace"),
                "error": str(row[1]),
            }
            for row in rows
        ]

    def peek_batch(self, limit: int = 100) -> list[OutboxRecord]:
        """Return the oldest unacknowledged events in insertion order."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, event_id, topic, seq, ts, payload_json
                FROM outbox
                ORDER BY id ASC
                LIMIT ?;
                """,
                (limit,),
            ).fetchall()
        return [
            OutboxRecord(
                row_id=int(r[0]),
                event_id=str(r[1]),
                topic=str(r[2]),
                seq=int(r[3]),
                ts=int(r[4]),
                payload_json=str(r[5]),
            )
            for r in rows
        ]

    def delete_acked(self, event_id: str) -> bool:
        """Delete one event only after the MQTT broker confirms QoS 1 PUBACK."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                cur.execute("DELETE FROM outbox WHERE event_id = ?;", (event_id,))
                deleted = cur.rowcount > 0
                cur.execute("COMMIT;")
            except Exception:
                cur.execute("ROLLBACK;")
                raise
            if deleted:
                self._acked_since_checkpoint += 1
                if self._acked_since_checkpoint >= 500:
                    self._acked_since_checkpoint = 0
                    self._conn.execute("PRAGMA wal_checkpoint(PASSIVE);")
        return deleted
