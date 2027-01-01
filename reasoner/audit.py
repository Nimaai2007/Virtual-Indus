"""SQLite WAL audit logging, per-incident caching, and rate limiting for the reasoner."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from contracts import ReasonerOutput


@dataclass(frozen=True)
class AuditRecord:
    """One logged LLM reasoning attempt (prompt, tool calls, output, rejections)."""

    audit_id: int
    created_ts: int
    incident_id: str | None
    question: str
    cache_hit: bool
    status: str
    prompts: list[dict[str, Any]]
    tool_calls: list[dict[str, Any]]
    output: dict[str, Any] | None
    rejected_reasons: list[str]
    latency_ms: float


class ReasonerAuditStore:
    """Persistent WAL store for reasoner audit logs, per-incident cache, and rate limits."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        min_incident_interval_ms: int = 5000,
        max_calls_per_minute: int = 30,
    ) -> None:
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._min_incident_interval_ms = min_incident_interval_ms
        self._max_calls_per_minute = max_calls_per_minute

        self._lock = threading.Lock()
        self._incident_last_call_ms: dict[str, int] = {}
        self._recent_call_ms: deque[int] = deque()
        self._audits_since_prune = 0

        self._conn = sqlite3.connect(
            str(self._db_path),
            check_same_thread=False,
            isolation_level=None,
        )
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._conn.execute("PRAGMA busy_timeout=5000;")
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS incident_cache (
                incident_id TEXT PRIMARY KEY,
                incident_updated_ts INTEGER NOT NULL,
                status TEXT NOT NULL,
                output_json TEXT NOT NULL,
                cached_at_ms INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS reasoner_audit (
                audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_ts INTEGER NOT NULL,
                incident_id TEXT,
                question TEXT NOT NULL,
                cache_hit INTEGER NOT NULL,
                status TEXT NOT NULL,
                prompts_json TEXT NOT NULL,
                tool_calls_json TEXT NOT NULL,
                output_json TEXT,
                rejected_reasons_json TEXT NOT NULL,
                latency_ms REAL NOT NULL
            );
            """
        )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def get_cached_incident(
        self, incident_id: str, incident_updated_ts: int
    ) -> tuple[str, ReasonerOutput] | None:
        """Return cached `(status, ReasonerOutput)` when incident has not updated."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT incident_updated_ts, status, output_json
                FROM incident_cache
                WHERE incident_id = ?;
                """,
                (incident_id,),
            ).fetchone()
        if row is None or int(row[0]) != incident_updated_ts:
            return None
        return str(row[1]), ReasonerOutput.model_validate_json(str(row[2]))

    def put_cached_incident(
        self,
        *,
        incident_id: str,
        incident_updated_ts: int,
        status: str,
        output: ReasonerOutput,
    ) -> None:
        now_ms = int(time.time() * 1000)
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                cur.execute(
                    """
                    INSERT INTO incident_cache (
                        incident_id, incident_updated_ts, status, output_json, cached_at_ms
                    )
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(incident_id) DO UPDATE SET
                        incident_updated_ts = excluded.incident_updated_ts,
                        status = excluded.status,
                        output_json = excluded.output_json,
                        cached_at_ms = excluded.cached_at_ms;
                    """,
                    (
                        incident_id,
                        incident_updated_ts,
                        status,
                        output.model_dump_json(),
                        now_ms,
                    ),
                )
                cur.execute(
                    """
                    DELETE FROM incident_cache
                    WHERE incident_id NOT IN (
                        SELECT incident_id FROM incident_cache
                        ORDER BY cached_at_ms DESC LIMIT 500
                    );
                    """
                )
                cur.execute("COMMIT;")
            except Exception:
                cur.execute("ROLLBACK;")
                raise

    def check_and_consume_rate_limit(self, incident_id: str | None) -> bool:
        """Return True if within per-incident cooldown and global per-minute budget."""
        now_ms = int(time.time() * 1000)
        with self._lock:
            while self._recent_call_ms and (now_ms - self._recent_call_ms[0]) > 60_000:
                self._recent_call_ms.popleft()
            if len(self._recent_call_ms) >= self._max_calls_per_minute:
                return False
            if incident_id is not None:
                if len(self._incident_last_call_ms) > 1000:
                    cutoff = now_ms - 3_600_000
                    self._incident_last_call_ms = {
                        k: v for k, v in self._incident_last_call_ms.items() if v >= cutoff
                    }
                last_ms = self._incident_last_call_ms.get(incident_id)
                if last_ms is not None and (now_ms - last_ms) < self._min_incident_interval_ms:
                    return False
                self._incident_last_call_ms[incident_id] = now_ms
            self._recent_call_ms.append(now_ms)
            return True

    def log_audit(
        self,
        *,
        incident_id: str | None,
        question: str,
        cache_hit: bool,
        status: str,
        prompts: list[dict[str, Any]],
        tool_calls: list[dict[str, Any]],
        output: ReasonerOutput | None,
        rejected_reasons: list[str],
        latency_ms: float,
    ) -> int:
        now_ms = int(time.time() * 1000)
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                cur.execute(
                    """
                    INSERT INTO reasoner_audit (
                        created_ts, incident_id, question, cache_hit, status,
                        prompts_json, tool_calls_json, output_json,
                        rejected_reasons_json, latency_ms
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        now_ms,
                        incident_id,
                        question,
                        1 if cache_hit else 0,
                        status,
                        json.dumps(prompts),
                        json.dumps(tool_calls),
                        output.model_dump_json() if output is not None else None,
                        json.dumps(rejected_reasons),
                        latency_ms,
                    ),
                )
                audit_id = int(cur.lastrowid or 0)
                self._audits_since_prune += 1
                if self._audits_since_prune >= 50:
                    self._audits_since_prune = 0
                    cur.execute(
                        """
                        DELETE FROM reasoner_audit
                        WHERE audit_id NOT IN (
                            SELECT audit_id FROM reasoner_audit
                            ORDER BY audit_id DESC LIMIT 1000
                        );
                        """
                    )
                cur.execute("COMMIT;")
            except Exception:
                cur.execute("ROLLBACK;")
                raise
        return audit_id

    def list_audits(self, limit: int = 50) -> list[AuditRecord]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT audit_id, created_ts, incident_id, question, cache_hit, status,
                       prompts_json, tool_calls_json, output_json,
                       rejected_reasons_json, latency_ms
                FROM reasoner_audit
                ORDER BY audit_id DESC
                LIMIT ?;
                """,
                (limit,),
            ).fetchall()
        return [
            AuditRecord(
                audit_id=int(r[0]),
                created_ts=int(r[1]),
                incident_id=str(r[2]) if r[2] is not None else None,
                question=str(r[3]),
                cache_hit=bool(r[4]),
                status=str(r[5]),
                prompts=json.loads(str(r[6])),
                tool_calls=json.loads(str(r[7])),
                output=json.loads(str(r[8])) if r[8] is not None else None,
                rejected_reasons=json.loads(str(r[9])),
                latency_ms=float(r[10]),
            )
            for r in rows
        ]
