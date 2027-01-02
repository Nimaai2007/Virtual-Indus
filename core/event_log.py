"""Append-only SQLite (WAL) event log, snapshots, and unit_visits persistence."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from contracts import (
    IncidentRecord,
    InspectionVerdict,
    LineEvent,
    RecommendationDecisionRecord,
    RecommendationDecisionRequest,
    UnitVisitRecord,
    parse_event_json,
)

OrderKey = tuple[int, str, int]


@dataclass(frozen=True)
class StoredEventRecord:
    """One deduplicated event persisted in the core SQLite log."""

    event_id: str
    ts: int
    machine_id: str
    seq: int
    boot_id: str
    event_type: str
    ingest_ts: int | None
    event: LineEvent


@dataclass(frozen=True)
class StoredSnapshot:
    """Serialized twin state checkpoint at an exact event ordering boundary."""

    snapshot_id: int
    at_ts: int
    at_machine_id: str
    at_seq: int
    events_applied: int
    state_json: str

    @property
    def order_key(self) -> OrderKey:
        return (self.at_ts, self.at_machine_id, self.at_seq)


class SqliteEventLog:
    """Durable WAL-backed event log with idempotent append and ordered replay."""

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
        self._gaps_dirty: bool = True
        self._cached_gaps: list[dict[str, int | str]] = []
        self._cached_event_count: int | None = None
        self._prune_calls: int = 0
        self._create_tables()

    def _create_tables(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS event_log (
                event_id TEXT PRIMARY KEY,
                ts INTEGER NOT NULL,
                machine_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                boot_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                data_source TEXT NOT NULL,
                ingest_ts INTEGER,
                raw_json TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_event_log_order
                ON event_log(ts ASC, machine_id ASC, seq ASC);
            CREATE INDEX IF NOT EXISTS idx_event_log_gaps
                ON event_log(machine_id ASC, boot_id ASC, seq ASC);

            CREATE TABLE IF NOT EXISTS twin_snapshots (
                snapshot_id INTEGER PRIMARY KEY AUTOINCREMENT,
                at_ts INTEGER NOT NULL,
                at_machine_id TEXT NOT NULL,
                at_seq INTEGER NOT NULL,
                events_applied INTEGER NOT NULL,
                state_json TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_snapshots_order
                ON twin_snapshots(at_ts ASC, at_machine_id ASC, at_seq ASC);

            CREATE TABLE IF NOT EXISTS unit_visits (
                visit_seq INTEGER PRIMARY KEY AUTOINCREMENT,
                unit_id TEXT NOT NULL,
                machine_id TEXT NOT NULL,
                in_ts INTEGER NOT NULL,
                out_ts INTEGER,
                inferred INTEGER NOT NULL,
                verdict TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_unit_visits_unit
                ON unit_visits(unit_id, machine_id);

            CREATE TABLE IF NOT EXISTS incidents (
                incident_id TEXT PRIMARY KEY,
                opened_ts INTEGER NOT NULL,
                updated_ts INTEGER NOT NULL,
                status TEXT NOT NULL,
                affected_machine_id TEXT NOT NULL,
                trigger TEXT NOT NULL,
                raw_json TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_incidents_opened
                ON incidents(opened_ts DESC);

            CREATE TABLE IF NOT EXISTS recommendation_decisions (
                decision_id TEXT PRIMARY KEY,
                recommendation_id TEXT NOT NULL,
                incident_id TEXT NOT NULL,
                decision TEXT NOT NULL,
                note TEXT NOT NULL,
                decided_by TEXT NOT NULL,
                decided_at_ts INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_rec_decisions_rec
                ON recommendation_decisions(recommendation_id, decided_at_ts DESC);

            CREATE TABLE IF NOT EXISTS rejected_messages (
                rejection_id INTEGER PRIMARY KEY AUTOINCREMENT,
                received_at_ms INTEGER NOT NULL,
                payload BLOB NOT NULL,
                error TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sequence_watermarks (
                machine_id TEXT NOT NULL,
                boot_id TEXT NOT NULL,
                next_expected_seq INTEGER NOT NULL,
                PRIMARY KEY (machine_id, boot_id)
            );

            CREATE TABLE IF NOT EXISTS pruned_sequence_gaps (
                gap_id INTEGER PRIMARY KEY AUTOINCREMENT,
                machine_id TEXT NOT NULL,
                boot_id TEXT NOT NULL,
                missing_from INTEGER NOT NULL,
                missing_to INTEGER NOT NULL
            );
            """
        )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def append(self, event: LineEvent, *, ingest_ts: int | None = None) -> bool:
        """Append event if unseen. Returns True if inserted, False if duplicate event_id."""
        raw_json = event.model_dump_json(by_alias=True)
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                cur.execute(
                    """
                    INSERT OR IGNORE INTO event_log (
                        event_id, ts, machine_id, seq, boot_id,
                        event_type, data_source, ingest_ts, raw_json
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        event.event_id,
                        event.ts,
                        event.machine_id,
                        event.seq,
                        event.boot_id,
                        event.type.value,
                        event.data_source.value,
                        ingest_ts,
                        raw_json,
                    ),
                )
                inserted = cur.rowcount > 0
                cur.execute("COMMIT;")
            except Exception:
                cur.execute("ROLLBACK;")
                raise
            if inserted:
                self._gaps_dirty = True
                if self._cached_event_count is not None:
                    self._cached_event_count += 1
        return inserted

    def count_events(self) -> int:
        with self._lock:
            if self._cached_event_count is None:
                row = self._conn.execute("SELECT COUNT(*) FROM event_log;").fetchone()
                self._cached_event_count = int(row[0]) if row else 0
            return self._cached_event_count

    def record_rejected_message(self, payload: bytes, error: str) -> None:
        """Persist an unparseable or invalid MQTT payload for later diagnosis."""
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO rejected_messages (received_at_ms, payload, error)
                VALUES (?, ?, ?);
                """,
                (int(time.time() * 1000), sqlite3.Binary(payload), error),
            )

    def list_rejected_messages(self) -> list[dict[str, str]]:
        """Return rejected MQTT payloads in arrival order."""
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

    def sequence_gaps(self) -> list[dict[str, int | str]]:
        """Return missing sequence ranges grouped by machine and edge boot session."""
        with self._lock:
            if not self._gaps_dirty:
                return [dict(g) for g in self._cached_gaps]
            pruned_rows = self._conn.execute(
                """
                SELECT machine_id, boot_id, missing_from, missing_to
                FROM pruned_sequence_gaps
                ORDER BY gap_id ASC;
                """
            ).fetchall()
            watermark_rows = self._conn.execute(
                """
                SELECT machine_id, boot_id, next_expected_seq
                FROM sequence_watermarks;
                """
            ).fetchall()
            watermarks: dict[tuple[str, str], int] = {
                (str(r[0]), str(r[1])): int(r[2]) for r in watermark_rows
            }
            gaps: list[dict[str, int | str]] = [
                {
                    "machine_id": str(r[0]),
                    "boot_id": str(r[1]),
                    "missing_from": int(r[2]),
                    "missing_to": int(r[3]),
                }
                for r in pruned_rows
            ]

            cur = self._conn.execute(
                """
                SELECT machine_id, boot_id, seq
                FROM event_log
                ORDER BY machine_id ASC, boot_id ASC, seq ASC;
                """
            )
            active_key: tuple[str, str] | None = None
            expected_seq = 1
            for row in cur:
                machine_id, boot_id, seq = str(row[0]), str(row[1]), int(row[2])
                key = (machine_id, boot_id)
                if key != active_key:
                    active_key = key
                    expected_seq = watermarks.get(key, 1)
                if seq > expected_seq:
                    gaps.append(
                        {
                            "machine_id": machine_id,
                            "boot_id": boot_id,
                            "missing_from": expected_seq,
                            "missing_to": seq - 1,
                        }
                    )
                expected_seq = max(expected_seq, seq + 1)
            self._cached_gaps = gaps
            self._gaps_dirty = False
            return [dict(g) for g in gaps]

    def iter_ordered_events_stream(
        self,
        *,
        after_key: OrderKey | None = None,
        batch_size: int = 500,
    ) -> Iterator[StoredEventRecord]:
        """Yield logged events in canonical `(ts, machine_id, seq)` order in bounded chunks."""
        cursor_key = after_key
        while True:
            with self._lock:
                if cursor_key is None:
                    rows = self._conn.execute(
                        """
                        SELECT event_id, ts, machine_id, seq, boot_id,
                               event_type, ingest_ts, raw_json
                        FROM event_log
                        ORDER BY ts ASC, machine_id ASC, seq ASC
                        LIMIT ?;
                        """,
                        (batch_size,),
                    ).fetchall()
                else:
                    a_ts, a_mid, a_seq = cursor_key
                    rows = self._conn.execute(
                        """
                        SELECT event_id, ts, machine_id, seq, boot_id,
                               event_type, ingest_ts, raw_json
                        FROM event_log
                        WHERE (ts > ?)
                           OR (ts = ? AND machine_id > ?)
                           OR (ts = ? AND machine_id = ? AND seq > ?)
                        ORDER BY ts ASC, machine_id ASC, seq ASC
                        LIMIT ?;
                        """,
                        (a_ts, a_ts, a_mid, a_ts, a_mid, a_seq, batch_size),
                    ).fetchall()
            if not rows:
                break
            for r in rows:
                rec = StoredEventRecord(
                    event_id=str(r[0]),
                    ts=int(r[1]),
                    machine_id=str(r[2]),
                    seq=int(r[3]),
                    boot_id=str(r[4]),
                    event_type=str(r[5]),
                    ingest_ts=int(r[6]) if r[6] is not None else None,
                    event=parse_event_json(str(r[7])),
                )
                cursor_key = (rec.ts, rec.machine_id, rec.seq)
                yield rec
            if len(rows) < batch_size:
                break

    def latest_snapshot(self) -> StoredSnapshot | None:
        """Return the newest persisted state snapshot or None."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT snapshot_id, at_ts, at_machine_id, at_seq, events_applied, state_json
                FROM twin_snapshots
                ORDER BY at_ts DESC, at_machine_id DESC, at_seq DESC
                LIMIT 1;
                """
            ).fetchone()
        if row is None:
            return None
        return StoredSnapshot(
            snapshot_id=int(row[0]),
            at_ts=int(row[1]),
            at_machine_id=str(row[2]),
            at_seq=int(row[3]),
            events_applied=int(row[4]),
            state_json=str(row[5]),
        )

    def has_unit_visits(self) -> bool:
        """Return True if at least one row exists in `unit_visits`."""
        with self._lock:
            row = self._conn.execute("SELECT 1 FROM unit_visits LIMIT 1;").fetchone()
        return row is not None

    def prune_old_records(
        self,
        *,
        max_events: int = 5_000,
        keep_events: int = 3_500,
        keep_resolved_incidents: int = 100,
        max_rejected: int = 500,
    ) -> int:
        """Prune old SQLite rows strictly preceding the latest snapshot safely across restarts."""
        pruned_events = 0
        with self._lock:
            self._prune_calls += 1
            if self._cached_event_count is not None:
                total_events = self._cached_event_count
            else:
                count_row = self._conn.execute("SELECT COUNT(*) FROM event_log;").fetchone()
                total_events = int(count_row[0]) if count_row else 0
                self._cached_event_count = total_events

            cut_key: OrderKey | None = None
            if total_events > max_events:
                snap_row = self._conn.execute(
                    """
                    SELECT at_ts, at_machine_id, at_seq
                    FROM twin_snapshots
                    ORDER BY at_ts DESC, at_machine_id DESC, at_seq DESC
                    LIMIT 1;
                    """
                ).fetchone()
                keep_row = self._conn.execute(
                    """
                    SELECT ts, machine_id, seq
                    FROM event_log
                    ORDER BY ts DESC, machine_id DESC, seq DESC
                    LIMIT 1 OFFSET ?;
                    """,
                    (max(0, keep_events - 1),),
                ).fetchone()
                if snap_row is not None and keep_row is not None:
                    snap_key: OrderKey = (int(snap_row[0]), str(snap_row[1]), int(snap_row[2]))
                    keep_key: OrderKey = (int(keep_row[0]), str(keep_row[1]), int(keep_row[2]))
                    cut_key = min(snap_key, keep_key)

            if cut_key is None and self._prune_calls % 5 != 0:
                return 0

            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                if cut_key is not None:
                    c_ts, c_mid, c_seq = cut_key
                    wm_rows = cur.execute(
                        "SELECT machine_id, boot_id, next_expected_seq FROM sequence_watermarks;"
                    ).fetchall()
                    watermarks: dict[tuple[str, str], int] = {
                        (str(r[0]), str(r[1])): int(r[2]) for r in wm_rows
                    }
                    victim_rows = cur.execute(
                        """
                        SELECT machine_id, boot_id, seq
                        FROM event_log
                        WHERE (ts < ?)
                           OR (ts = ? AND machine_id < ?)
                           OR (ts = ? AND machine_id = ? AND seq < ?)
                        ORDER BY machine_id ASC, boot_id ASC, seq ASC;
                        """,
                        (c_ts, c_ts, c_mid, c_ts, c_mid, c_seq),
                    ).fetchall()

                    active_key: tuple[str, str] | None = None
                    expected_seq = 1
                    new_gaps: list[tuple[str, str, int, int]] = []
                    updated_wm: dict[tuple[str, str], int] = {}
                    for r in victim_rows:
                        mid, bid, seq = str(r[0]), str(r[1]), int(r[2])
                        key = (mid, bid)
                        if key != active_key:
                            active_key = key
                            expected_seq = watermarks.get(key, 1)
                        if seq > expected_seq:
                            new_gaps.append((mid, bid, expected_seq, seq - 1))
                        expected_seq = max(expected_seq, seq + 1)
                        updated_wm[key] = expected_seq

                    if new_gaps:
                        cur.executemany(
                            """
                            INSERT INTO pruned_sequence_gaps (
                                machine_id, boot_id, missing_from, missing_to
                            )
                            VALUES (?, ?, ?, ?);
                            """,
                            new_gaps,
                        )
                    if updated_wm:
                        cur.executemany(
                            """
                            INSERT INTO sequence_watermarks (machine_id, boot_id, next_expected_seq)
                            VALUES (?, ?, ?)
                            ON CONFLICT(machine_id, boot_id) DO UPDATE SET
                                next_expected_seq = MAX(
                                    sequence_watermarks.next_expected_seq,
                                    excluded.next_expected_seq
                                );
                            """,
                            [(mid, bid, seq_val) for (mid, bid), seq_val in updated_wm.items()],
                        )
                    cur.execute(
                        """
                        DELETE FROM event_log
                        WHERE (ts < ?)
                           OR (ts = ? AND machine_id < ?)
                           OR (ts = ? AND machine_id = ? AND seq < ?);
                        """,
                        (c_ts, c_ts, c_mid, c_ts, c_mid, c_seq),
                    )
                    pruned_events = cur.rowcount

                cur.execute(
                    """
                    DELETE FROM unit_visits
                    WHERE visit_seq NOT IN (
                        SELECT visit_seq FROM unit_visits
                        ORDER BY visit_seq DESC LIMIT ?
                    );
                    """,
                    (keep_events,),
                )
                cur.execute(
                    """
                    DELETE FROM rejected_messages
                    WHERE rejection_id NOT IN (
                        SELECT rejection_id FROM rejected_messages
                        ORDER BY rejection_id DESC LIMIT ?
                    );
                    """,
                    (max_rejected,),
                )
                old_resolved = cur.execute(
                    """
                    SELECT incident_id FROM incidents
                    WHERE status = 'resolved'
                    ORDER BY opened_ts DESC, incident_id DESC
                    LIMIT -1 OFFSET ?;
                    """,
                    (keep_resolved_incidents,),
                ).fetchall()
                if old_resolved:
                    old_ids = [(str(r[0]),) for r in old_resolved]
                    cur.executemany(
                        "DELETE FROM recommendation_decisions WHERE incident_id = ?;",
                        old_ids,
                    )
                    cur.executemany(
                        "DELETE FROM incidents WHERE incident_id = ?;",
                        old_ids,
                    )
                cur.execute("COMMIT;")
            except Exception:
                cur.execute("ROLLBACK;")
                raise
            if pruned_events > 0:
                self._gaps_dirty = True
                self._cached_event_count = None
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        return pruned_events

    def iter_ordered_events(
        self,
        *,
        after_key: OrderKey | None = None,
    ) -> list[StoredEventRecord]:
        """Return all logged events in canonical `(ts, machine_id, seq)` order."""
        with self._lock:
            if after_key is None:
                rows = self._conn.execute(
                    """
                    SELECT event_id, ts, machine_id, seq, boot_id,
                           event_type, ingest_ts, raw_json
                    FROM event_log
                    ORDER BY ts ASC, machine_id ASC, seq ASC;
                    """
                ).fetchall()
            else:
                a_ts, a_mid, a_seq = after_key
                rows = self._conn.execute(
                    """
                    SELECT event_id, ts, machine_id, seq, boot_id,
                           event_type, ingest_ts, raw_json
                    FROM event_log
                    WHERE (ts > ?)
                       OR (ts = ? AND machine_id > ?)
                       OR (ts = ? AND machine_id = ? AND seq > ?)
                    ORDER BY ts ASC, machine_id ASC, seq ASC;
                    """,
                    (a_ts, a_ts, a_mid, a_ts, a_mid, a_seq),
                ).fetchall()

        return [
            StoredEventRecord(
                event_id=str(r[0]),
                ts=int(r[1]),
                machine_id=str(r[2]),
                seq=int(r[3]),
                boot_id=str(r[4]),
                event_type=str(r[5]),
                ingest_ts=int(r[6]) if r[6] is not None else None,
                event=parse_event_json(str(r[7])),
            )
            for r in rows
        ]

    def save_snapshot(
        self,
        *,
        order_key: OrderKey,
        events_applied: int,
        state_payload: dict[str, object],
    ) -> None:
        """Persist a state snapshot at an exact ordering boundary."""
        at_ts, at_mid, at_seq = order_key
        state_json = json.dumps(state_payload, separators=(",", ":"), sort_keys=True)
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                cur.execute(
                    """
                    INSERT INTO twin_snapshots (
                        at_ts, at_machine_id, at_seq, events_applied, state_json
                    )
                    VALUES (?, ?, ?, ?, ?);
                    """,
                    (at_ts, at_mid, at_seq, events_applied, state_json),
                )
                cur.execute(
                    """
                    DELETE FROM twin_snapshots
                    WHERE snapshot_id NOT IN (
                        SELECT snapshot_id FROM twin_snapshots
                        ORDER BY snapshot_id DESC LIMIT 10
                    );
                    """
                )
                cur.execute("COMMIT;")
            except Exception:
                cur.execute("ROLLBACK;")
                raise

    def latest_snapshot_before(self, target_key: OrderKey) -> StoredSnapshot | None:
        """Return latest snapshot strictly preceding `target_key`, deleting newer stale ones."""
        t_ts, t_mid, t_seq = target_key
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                # Prune any snapshots at or after target_key since out-of-order replay invalidates them.
                cur.execute(
                    """
                    DELETE FROM twin_snapshots
                    WHERE (at_ts > ?)
                       OR (at_ts = ? AND at_machine_id > ?)
                       OR (at_ts = ? AND at_machine_id = ? AND at_seq >= ?);
                    """,
                    (t_ts, t_ts, t_mid, t_ts, t_mid, t_seq),
                )
                row = cur.execute(
                    """
                    SELECT snapshot_id, at_ts, at_machine_id, at_seq, events_applied, state_json
                    FROM twin_snapshots
                    ORDER BY at_ts DESC, at_machine_id DESC, at_seq DESC
                    LIMIT 1;
                    """
                ).fetchone()
                cur.execute("COMMIT;")
            except Exception:
                cur.execute("ROLLBACK;")
                raise

        if row is None:
            return None
        return StoredSnapshot(
            snapshot_id=int(row[0]),
            at_ts=int(row[1]),
            at_machine_id=str(row[2]),
            at_seq=int(row[3]),
            events_applied=int(row[4]),
            state_json=str(row[5]),
        )

    def append_unit_visits(self, visits: list[UnitVisitRecord]) -> None:
        """Incrementally append newly created `unit_visits` rows."""
        if not visits:
            return
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                cur.executemany(
                    """
                    INSERT INTO unit_visits (unit_id, machine_id, in_ts, out_ts, inferred, verdict)
                    VALUES (?, ?, ?, ?, ?, ?);
                    """,
                    [
                        (
                            v.unit_id,
                            v.machine_id,
                            v.in_ts,
                            v.out_ts,
                            1 if v.inferred else 0,
                            v.verdict.value if v.verdict is not None else None,
                        )
                        for v in visits
                    ],
                )
                cur.execute("COMMIT;")
            except Exception:
                cur.execute("ROLLBACK;")
                raise

    def update_visit_verdict(
        self, unit_id: str, machine_id: str, verdict: InspectionVerdict
    ) -> None:
        """Update verdict on an existing unit visit row."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                cur.execute(
                    """
                    UPDATE unit_visits
                    SET verdict = ?
                    WHERE unit_id = ? AND machine_id = ?;
                    """,
                    (verdict.value, unit_id, machine_id),
                )
                cur.execute("COMMIT;")
            except Exception:
                cur.execute("ROLLBACK;")
                raise

    def replace_unit_visits(self, visits: list[UnitVisitRecord]) -> None:
        """Synchronize the SQLite `unit_visits` table with current twin state."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                cur.execute("DELETE FROM unit_visits;")
                cur.executemany(
                    """
                    INSERT INTO unit_visits (unit_id, machine_id, in_ts, out_ts, inferred, verdict)
                    VALUES (?, ?, ?, ?, ?, ?);
                    """,
                    [
                        (
                            v.unit_id,
                            v.machine_id,
                            v.in_ts,
                            v.out_ts,
                            1 if v.inferred else 0,
                            v.verdict.value if v.verdict is not None else None,
                        )
                        for v in visits
                    ],
                )
                cur.execute("COMMIT;")
            except Exception:
                cur.execute("ROLLBACK;")
                raise

    def query_unit_visits(self, unit_id: str | None = None) -> list[UnitVisitRecord]:
        """Read `unit_visits` rows from SQLite for genealogy and inspection queries."""
        with self._lock:
            if unit_id is None:
                rows = self._conn.execute(
                    """
                    SELECT unit_id, machine_id, in_ts, out_ts, inferred, verdict
                    FROM unit_visits
                    ORDER BY in_ts ASC, visit_seq ASC;
                    """
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT unit_id, machine_id, in_ts, out_ts, inferred, verdict
                    FROM unit_visits
                    WHERE unit_id = ?
                    ORDER BY in_ts ASC, visit_seq ASC;
                    """,
                    (unit_id,),
                ).fetchall()
        from contracts import InspectionVerdict

        return [
            UnitVisitRecord(
                unit_id=str(r[0]),
                machine_id=str(r[1]),
                in_ts=int(r[2]),
                out_ts=int(r[3]) if r[3] is not None else None,
                inferred=bool(r[4]),
                verdict=InspectionVerdict(str(r[5])) if r[5] is not None else None,
            )
            for r in rows
        ]

    def query_events(
        self,
        *,
        limit: int = 100,
        machine_id: str | None = None,
        event_type: str | None = None,
        start_ts: int | None = None,
        end_ts: int | None = None,
    ) -> list[LineEvent]:
        """Search events by machine, type, and inclusive timestamp range."""
        conditions: list[str] = []
        params: list[object] = []
        if machine_id is not None:
            conditions.append("machine_id = ?")
            params.append(machine_id)
        if event_type is not None:
            conditions.append("event_type = ?")
            params.append(event_type)
        if start_ts is not None:
            conditions.append("ts >= ?")
            params.append(start_ts)
        if end_ts is not None:
            conditions.append("ts <= ?")
            params.append(end_ts)
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT raw_json
                FROM event_log
                {where}
                ORDER BY ts DESC, machine_id DESC, seq DESC
                LIMIT ?;
                """,
                params,
            ).fetchall()
        events = [parse_event_json(str(r[0])) for r in rows]
        events.reverse()
        return events

    def recent_events(self, limit: int = 100) -> list[LineEvent]:
        """Return the latest `limit` events in chronological order."""
        return self.query_events(limit=limit)

    def upsert_incident(self, incident: IncidentRecord) -> None:
        """Persist or update an incident record in SQLite WAL."""
        raw_json = incident.model_dump_json()
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                cur.execute(
                    """
                    INSERT INTO incidents (
                        incident_id, opened_ts, updated_ts, status,
                        affected_machine_id, trigger, raw_json
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(incident_id) DO UPDATE SET
                        updated_ts = excluded.updated_ts,
                        status = excluded.status,
                        raw_json = excluded.raw_json;
                    """,
                    (
                        incident.incident_id,
                        incident.opened_ts,
                        incident.updated_ts,
                        incident.status.value,
                        incident.affected_machine_id,
                        incident.trigger.value,
                        raw_json,
                    ),
                )
                cur.execute("COMMIT;")
            except Exception:
                cur.execute("ROLLBACK;")
                raise

    def list_incidents(self) -> list[IncidentRecord]:
        """Return all stored incidents ordered newest first."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT raw_json
                FROM incidents
                ORDER BY opened_ts DESC, incident_id DESC;
                """
            ).fetchall()
        return [IncidentRecord.model_validate_json(str(r[0])) for r in rows]

    def get_incident(self, incident_id: str) -> IncidentRecord | None:
        """Return one stored incident by ID or None."""
        with self._lock:
            row = self._conn.execute(
                "SELECT raw_json FROM incidents WHERE incident_id = ?;",
                (incident_id,),
            ).fetchone()
        if row is None:
            return None
        return IncidentRecord.model_validate_json(str(row[0]))

    def record_decision(
        self,
        *,
        recommendation_id: str,
        req: RecommendationDecisionRequest,
        decided_at_ts: int,
    ) -> RecommendationDecisionRecord | None:
        """Record an operator approve/reject/defer decision without machine actuation."""
        incidents = self.list_incidents()
        target_incident: IncidentRecord | None = None
        target_idx: int | None = None
        for inc in incidents:
            for idx, rec in enumerate(inc.recommendations):
                if rec.recommendation_id == recommendation_id:
                    target_incident = inc
                    target_idx = idx
                    break
            if target_incident is not None:
                break

        if target_incident is None or target_idx is None:
            return None

        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM recommendation_decisions;").fetchone()
            seq_num = (int(row[0]) if row else 0) + 1
            decision_rec = RecommendationDecisionRecord(
                decision_id=f"DEC-{seq_num:06d}",
                recommendation_id=recommendation_id,
                incident_id=target_incident.incident_id,
                decision=req.decision,
                note=req.note,
                decided_by=req.decided_by,
                decided_at_ts=decided_at_ts,
            )
            updated_recs = list(target_incident.recommendations)
            updated_recs[target_idx] = updated_recs[target_idx].model_copy(
                update={"latest_decision": decision_rec}
            )
            updated_incident = target_incident.model_copy(
                update={
                    "recommendations": updated_recs,
                    "updated_ts": max(target_incident.updated_ts, decided_at_ts),
                }
            )
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                cur.execute(
                    """
                    INSERT INTO recommendation_decisions (
                        decision_id, recommendation_id, incident_id,
                        decision, note, decided_by, decided_at_ts
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        decision_rec.decision_id,
                        decision_rec.recommendation_id,
                        decision_rec.incident_id,
                        decision_rec.decision.value,
                        decision_rec.note,
                        decision_rec.decided_by,
                        decision_rec.decided_at_ts,
                    ),
                )
                cur.execute(
                    """
                    UPDATE incidents
                    SET updated_ts = ?, raw_json = ?
                    WHERE incident_id = ?;
                    """,
                    (
                        updated_incident.updated_ts,
                        updated_incident.model_dump_json(),
                        updated_incident.incident_id,
                    ),
                )
                cur.execute("COMMIT;")
            except Exception:
                cur.execute("ROLLBACK;")
                raise
        return decision_rec
