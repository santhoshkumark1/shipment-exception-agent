"""Rule-based exception detectors. Each finding carries the events that prove it."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .synth import Event, Shipment

STALE_AFTER = timedelta(hours=48)
CARRIER_CODES = {"ADDR_UNDELIVERABLE": "address_issue", "DAMAGED": "damaged", "WEATHER": "weather_delay", "CUSTOMS": "customs_hold"}
SEVERITY = {"damaged": "high", "sla_breach": "high", "stale_tracking": "high", "address_issue": "medium",
            "customs_hold": "medium", "failed_attempts": "medium", "weather_delay": "low"}


@dataclass
class Finding:
    tracking: str
    type: str
    severity: str
    summary: str
    evidence: list[Event] = field(default_factory=list)
    facts: dict = field(default_factory=dict)


def detect(s: Shipment, now: datetime) -> list[Finding]:
    out: list[Finding] = []
    delivered = any(e.code == "DELIVERED" for e in s.events)
    last = s.events[-1]
    for e in s.events:
        if e.code == "EXCEPTION":
            prefix = e.detail.split(":", 1)[0]
            kind = CARRIER_CODES.get(prefix)
            if kind:
                out.append(Finding(s.tracking, kind, SEVERITY[kind], e.detail.split(":", 1)[-1].strip(), [e],
                                   {"location": e.location, "at": e.ts.isoformat()}))
    fails = [e for e in s.events if e.code == "ATTEMPT_FAILED"]
    if len(fails) >= 2 and not delivered:
        out.append(Finding(s.tracking, "failed_attempts", SEVERITY["failed_attempts"],
                           f"{len(fails)} failed delivery attempts", fails, {"attempts": len(fails), "reasons": [e.detail for e in fails]}))
    if not delivered and now > s.promised:
        late_days = (now - s.promised).days + 1
        out.append(Finding(s.tracking, "sla_breach", SEVERITY["sla_breach"], f"not delivered; promised {s.promised:%b %d}",
                           [last], {"promised": s.promised.date().isoformat(), "days_late": late_days}))
    # Silence after an exception or a failed attempt is expected (waiting on paperwork or the customer), not "lost".
    if not delivered and now - last.ts > STALE_AFTER and last.code not in ("EXCEPTION", "ATTEMPT_FAILED"):
        hours = int((now - last.ts).total_seconds() // 3600)
        out.append(Finding(s.tracking, "stale_tracking", SEVERITY["stale_tracking"], f"no scan for {hours}h since {last.code} at {last.location}",
                           [last], {"hours_since_scan": hours, "last_location": last.location}))
    return out
