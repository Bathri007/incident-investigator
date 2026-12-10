"""Investigation storage: SQLite for local runs, Postgres in Docker Compose.

Same SQL for both (placeholders are converted). JSON is stored as text so the
schema stays portable and simple.
"""

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

TERMINAL = {
    "reported", "escalated", "no_action", "rejected", "resolved", "resolved_unverified",
    "fix_failed", "blocked", "error",
}  # fmt: skip

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS investigations (
        id TEXT PRIMARY KEY, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        status TEXT NOT NULL, source TEXT NOT NULL, scenario_id TEXT NOT NULL DEFAULT '',
        alert TEXT NOT NULL, report TEXT, proposal TEXT, cost_usd REAL NOT NULL DEFAULT 0,
        steps INTEGER NOT NULL DEFAULT 0, client_ip TEXT NOT NULL DEFAULT '',
        error TEXT NOT NULL DEFAULT '')""",
    """CREATE TABLE IF NOT EXISTS events (
        seq {serial} PRIMARY KEY, investigation_id TEXT NOT NULL, at TEXT NOT NULL,
        node TEXT NOT NULL, kind TEXT NOT NULL, message TEXT NOT NULL, data TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS events_by_inv ON events (investigation_id, seq)",
    """CREATE TABLE IF NOT EXISTS approvals (
        investigation_id TEXT NOT NULL, action_hash TEXT NOT NULL, approved INTEGER NOT NULL,
        approver TEXT NOT NULL, comment TEXT NOT NULL, decided_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS audit (
        investigation_id TEXT NOT NULL, at TEXT NOT NULL, action TEXT NOT NULL,
        executed INTEGER NOT NULL, detail TEXT NOT NULL)""",
]


def now() -> str:
    return datetime.now(UTC).isoformat()


class Investigation(BaseModel):
    id: str
    created_at: str
    updated_at: str
    status: str
    source: str
    scenario_id: str = ""
    alert: dict[str, Any]
    report: dict[str, Any] | None = None
    proposal: dict[str, Any] | None = None
    cost_usd: float = 0.0
    steps: int = 0
    error: str = ""


class Store:
    def __init__(self, database_url: str = "", sqlite_path: Path | None = None) -> None:
        self.lock = threading.Lock()
        if database_url.startswith("postgres"):
            import psycopg

            self.pg = True
            self.conn: Any = psycopg.connect(database_url, autocommit=True)
            serial = "BIGSERIAL"
        else:
            self.pg = False
            path = sqlite_path or Path("data") / "incidents.db"
            path.parent.mkdir(parents=True, exist_ok=True)
            self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
            self.conn.execute("PRAGMA journal_mode=WAL")
            serial = "INTEGER"
        for statement in SCHEMA:
            self._exec(statement.replace("{serial}", serial))

    def _exec(self, sql: str, params: tuple = ()) -> list[tuple]:
        if self.pg:
            sql = sql.replace("?", "%s")
        with self.lock:
            cur = self.conn.cursor()
            cur.execute(sql, params)
            rows = cur.fetchall() if cur.description else []
            cur.close()
        return rows

    # ------------------------------------------------------------ investigations

    def create(
        self, inv_id: str, source: str, alert: dict, scenario_id: str = "", client_ip: str = ""
    ) -> None:
        t = now()
        self._exec(
            "INSERT INTO investigations (id, created_at, updated_at, status, source, scenario_id,"
            " alert, client_ip) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (inv_id, t, t, "queued", source, scenario_id, json.dumps(alert), client_ip),
        )

    def update(self, inv_id: str, **fields: Any) -> None:
        cols, values = [], []
        for key, value in fields.items():
            cols.append(f"{key} = ?")
            values.append(json.dumps(value) if key in {"report", "proposal"} else value)
        cols.append("updated_at = ?")
        values.append(now())
        self._exec(f"UPDATE investigations SET {', '.join(cols)} WHERE id = ?", (*values, inv_id))

    _COLUMNS = (
        "id, created_at, updated_at, status, source, scenario_id, alert, report, "
        "proposal, cost_usd, steps, error"
    )

    def _row(self, row: tuple) -> Investigation:
        keys = [c.strip() for c in self._COLUMNS.split(",")]
        data = dict(zip(keys, row, strict=True))
        for key in ("alert", "report", "proposal"):
            data[key] = json.loads(data[key]) if data[key] else None
        data["alert"] = data["alert"] or {}
        return Investigation(**data)

    def get(self, inv_id: str) -> Investigation | None:
        rows = self._exec(f"SELECT {self._COLUMNS} FROM investigations WHERE id = ?", (inv_id,))
        return self._row(rows[0]) if rows else None

    def recent(self, limit: int = 50) -> list[Investigation]:
        rows = self._exec(
            f"SELECT {self._COLUMNS} FROM investigations ORDER BY created_at DESC LIMIT ?",
            (limit,),
        )
        return [self._row(r) for r in rows]

    def count_active(self) -> int:
        rows = self._exec(
            "SELECT COUNT(*) FROM investigations WHERE status IN ('queued', 'investigating',"
            " 'executing')"
        )
        return int(rows[0][0])

    def cost_since(self, since_iso: str) -> float:
        rows = self._exec(
            "SELECT COALESCE(SUM(cost_usd), 0) FROM investigations WHERE created_at >= ?",
            (since_iso,),
        )
        return float(rows[0][0])

    # -------------------------------------------------------------------- events

    def add_event(
        self, inv_id: str, at: str, node: str, kind: str, message: str, data: dict
    ) -> None:
        self._exec(
            "INSERT INTO events (investigation_id, at, node, kind, message, data)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (inv_id, at, node, kind, message, json.dumps(data, default=str)),
        )

    def events(self, inv_id: str, after_seq: int = 0) -> list[dict[str, Any]]:
        rows = self._exec(
            "SELECT seq, at, node, kind, message, data FROM events"
            " WHERE investigation_id = ? AND seq > ? ORDER BY seq",
            (inv_id, after_seq),
        )
        return [
            {
                "seq": r[0],
                "at": r[1],
                "node": r[2],
                "kind": r[3],
                "message": r[4],
                "data": json.loads(r[5]),
            }
            for r in rows
        ]

    # ----------------------------------------------------------- approvals/audit

    def add_approval(
        self, inv_id: str, action_hash: str, approved: bool, approver: str, comment: str
    ) -> None:
        self._exec(
            "INSERT INTO approvals (investigation_id, action_hash, approved, approver, comment,"
            " decided_at) VALUES (?, ?, ?, ?, ?, ?)",
            (inv_id, action_hash, int(approved), approver, comment, now()),
        )

    def add_audit(self, inv_id: str, at: str, action: str, executed: bool, detail: str) -> None:
        self._exec(
            "INSERT INTO audit (investigation_id, at, action, executed, detail)"
            " VALUES (?, ?, ?, ?, ?)",
            (inv_id, at, action, int(executed), detail),
        )

    def audit(self, inv_id: str) -> list[dict[str, Any]]:
        rows = self._exec(
            "SELECT at, action, executed, detail FROM audit WHERE investigation_id = ? ORDER BY at",
            (inv_id,),
        )
        return [{"at": r[0], "action": r[1], "executed": bool(r[2]), "detail": r[3]} for r in rows]
