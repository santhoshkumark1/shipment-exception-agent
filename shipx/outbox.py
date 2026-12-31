"""Approval queue and outbox. Nothing reaches a customer without a named human approval.

    pending --approve--> approved --send--> sent
       |  ^                                      (send is idempotent: a sent message is never sent again)
       |  +--edit (re-runs policy checks)
       +--reject

One open message per (shipment, exception type): a second detection run doesn't queue a duplicate.
A draft with a failing policy check can't be approved until it's edited.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Callable

from .drafting import CustomerMessage

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tracking TEXT NOT NULL, exception TEXT NOT NULL, severity TEXT NOT NULL, recipient TEXT NOT NULL,
    content TEXT NOT NULL, checks TEXT NOT NULL, drafter TEXT NOT NULL,
    status TEXT NOT NULL, approved_by TEXT, sent_at TEXT, created_at TEXT NOT NULL,
    UNIQUE (tracking, exception)
);
CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY AUTOINCREMENT, message_id INTEGER NOT NULL, action TEXT NOT NULL, actor TEXT NOT NULL, note TEXT NOT NULL, at TEXT NOT NULL
);
"""


class OutboxError(Exception):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Outbox:
    def __init__(self, path: str = ":memory:"):
        self.conn = sqlite3.connect(path, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def _log(self, mid: int, action: str, actor: str, note: str = "") -> None:
        self.conn.execute("INSERT INTO history (message_id, action, actor, note, at) VALUES (?,?,?,?,?)", (mid, action, actor, note, _now()))

    def queue(self, tracking: str, exception: str, severity: str, recipient: str, msg: CustomerMessage, checks: list[dict], drafter: str) -> int | None:
        """Returns the new id, or None if this shipment already has a message for this exception."""
        try:
            cur = self.conn.execute("INSERT INTO messages (tracking, exception, severity, recipient, content, checks, drafter, status, created_at) "
                                    "VALUES (?,?,?,?,?,?,?,?,?)", (tracking, exception, severity, recipient, msg.model_dump_json(),
                                                                    json.dumps(checks), drafter, "pending", _now()))
        except sqlite3.IntegrityError:
            return None
        self._log(cur.lastrowid, "queued", drafter)
        return cur.lastrowid

    def get(self, mid: int) -> dict:
        r = self.conn.execute("SELECT * FROM messages WHERE id=?", (mid,)).fetchone()
        if r is None:
            raise OutboxError(f"message {mid} not found")
        d = dict(r)
        d["content"], d["checks"] = json.loads(d["content"]), json.loads(d["checks"])
        d["history"] = [dict(h) for h in self.conn.execute("SELECT action, actor, note FROM history WHERE message_id=? ORDER BY id", (mid,))]
        return d

    def list(self, status: str | None = None) -> list[dict]:
        order = "CASE severity WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, id"
        q = "SELECT id FROM messages" + (" WHERE status=?" if status else "") + f" ORDER BY {order}"
        return [self.get(r[0]) for r in self.conn.execute(q, (status,) if status else ())]

    def approve(self, mid: int, reviewer: str) -> dict:
        if not reviewer.strip():
            raise OutboxError("a reviewer name is required")
        m = self.get(mid)
        if m["status"] != "pending":
            raise OutboxError(f"message {mid} is {m['status']}")
        failing = [c["check"] for c in m["checks"] if not c["passed"]]
        if failing:
            raise OutboxError(f"policy checks fail: {', '.join(failing)}; edit the draft first")
        self.conn.execute("UPDATE messages SET status='approved', approved_by=? WHERE id=?", (reviewer, mid))
        self._log(mid, "approved", reviewer)
        return self.get(mid)

    def reject(self, mid: int, reviewer: str, note: str) -> dict:
        m = self.get(mid)
        if m["status"] not in ("pending", "approved"):
            raise OutboxError(f"message {mid} is {m['status']}")
        self.conn.execute("UPDATE messages SET status='rejected' WHERE id=?", (mid,))
        self._log(mid, "rejected", reviewer, note)
        return self.get(mid)

    def edit(self, mid: int, editor: str, msg: CustomerMessage, checks: list[dict]) -> dict:
        m = self.get(mid)
        if m["status"] not in ("pending", "approved"):
            raise OutboxError(f"message {mid} is {m['status']}")
        self.conn.execute("UPDATE messages SET content=?, checks=?, status='pending', approved_by=NULL WHERE id=?",
                          (msg.model_dump_json(), json.dumps(checks), mid))
        self._log(mid, "edited", editor, "back to pending; approval cleared")
        return self.get(mid)

    def send_approved(self, sender: Callable[[str, str, str], None]) -> list[int]:
        """Send every approved message once. A send failure leaves the message approved for the next run."""
        sent = []
        for m in self.list("approved"):
            cur = self.conn.execute("UPDATE messages SET status='sending' WHERE id=? AND status='approved'", (m["id"],))
            if cur.rowcount != 1:
                continue  # another worker claimed it
            try:
                sender(m["recipient"], m["content"]["subject"], m["content"]["body"])
            except Exception as exc:  # noqa: BLE001 - any transport error
                self.conn.execute("UPDATE messages SET status='approved' WHERE id=?", (m["id"],))
                self._log(m["id"], "send_failed", "outbox", str(exc))
                continue
            self.conn.execute("UPDATE messages SET status='sent', sent_at=? WHERE id=?", (_now(), m["id"]))
            self._log(m["id"], "sent", "outbox")
            sent.append(m["id"])
        return sent
