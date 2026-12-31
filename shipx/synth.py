"""Synthetic shipments with tracking events and labelled exceptions.

Each shipment gets a normal scan history; some get one injected problem.
`labels` records what was injected, so detection can be scored.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
HUBS = ["Reno NV", "Sacramento CA", "Salt Lake City UT", "Denver CO", "Boise ID", "Portland OR"]
FIRST = ["Maya", "Tomas", "Priya", "Jonah", "Lena", "Omar", "Grace", "Wen", "Ruth", "Diego"]
LAST = ["Okafor", "Lindqvist", "Raman", "Ellis", "Brandt", "Haddad", "Kim", "Zhou", "Abara", "Morales"]
KINDS = ["none", "none", "none", "address_issue", "damaged", "weather_delay", "customs_hold", "sla_breach", "stale_tracking", "failed_attempts"]


@dataclass
class Event:
    ts: datetime
    code: str          # LABEL_CREATED, PICKED_UP, ARRIVED_HUB, DEPARTED_HUB, OUT_FOR_DELIVERY, DELIVERED, ATTEMPT_FAILED, EXCEPTION
    location: str
    detail: str = ""


@dataclass
class Shipment:
    tracking: str
    customer_name: str
    customer_email: str
    destination: str
    service: str
    promised: datetime
    events: list[Event] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)


def generate(n: int = 200, seed: int = 0, now: datetime = NOW) -> list[Shipment]:
    rng = random.Random(seed)
    out = []
    for i in range(n):
        kind = rng.choice(KINDS)
        service = rng.choice(["ground", "ground", "express"])
        days = 2 if service == "express" else rng.choice([3, 4, 5])
        start = now - timedelta(days=rng.randint(1, 6), hours=rng.randint(0, 20))
        promised = (start + timedelta(days=days)).replace(hour=20, minute=0)
        name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        s = Shipment(f"PW{seed:02d}{i:06d}", name, f"{name.split()[0].lower()}.{i}@example.com",
                     rng.choice(HUBS[2:]), service, promised)
        t = start
        s.events.append(Event(t, "LABEL_CREATED", "Reno NV"))
        t += timedelta(hours=rng.randint(2, 8)); s.events.append(Event(t, "PICKED_UP", "Reno NV"))
        hubs = rng.sample(HUBS[1:], 2)
        for hub in hubs:
            if t + timedelta(hours=14) > now:
                break
            t += timedelta(hours=rng.randint(6, 14)); s.events.append(Event(t, "ARRIVED_HUB", hub))
            t += timedelta(hours=rng.randint(1, 4)); s.events.append(Event(t, "DEPARTED_HUB", hub))
        last_hub = s.events[-1].location

        def add(dt, code, loc, detail=""):
            if s.events[-1].ts + dt <= now:
                s.events.append(Event(s.events[-1].ts + dt, code, loc, detail))
                return True
            return False

        if kind == "address_issue" and add(timedelta(hours=8), "EXCEPTION", s.destination, "ADDR_UNDELIVERABLE: unit number missing"):
            s.labels.append("address_issue")
        elif kind == "damaged" and add(timedelta(hours=3), "EXCEPTION", last_hub, "DAMAGED: carton crushed in sort, contents inspected"):
            s.labels.append("damaged")
        elif kind == "weather_delay" and add(timedelta(hours=4), "EXCEPTION", last_hub, "WEATHER: winter storm, linehaul held"):
            s.labels.append("weather_delay")
        elif kind == "customs_hold" and add(timedelta(hours=5), "EXCEPTION", last_hub, "CUSTOMS: commercial invoice required"):
            s.labels.append("customs_hold")
        elif kind == "failed_attempts":
            ok = add(timedelta(hours=9), "OUT_FOR_DELIVERY", s.destination) and \
                 add(timedelta(hours=6), "ATTEMPT_FAILED", s.destination, "no access to building") and \
                 add(timedelta(hours=18), "OUT_FOR_DELIVERY", s.destination) and \
                 add(timedelta(hours=6), "ATTEMPT_FAILED", s.destination, "recipient not available")
            if ok:
                s.labels.append("failed_attempts")
        elif kind == "stale_tracking":
            # Move the whole history so the last scan is 60-90h old while still in transit.
            shift = (now - timedelta(hours=rng.randint(60, 90))) - s.events[-1].ts
            for e in s.events:
                e.ts += shift
            s.promised = max(s.promised, now + timedelta(days=1))
            s.labels.append("stale_tracking")
        elif kind == "sla_breach":
            s.promised = now - timedelta(days=rng.randint(1, 3))
            s.labels.append("sla_breach")
        elif kind == "none" and add(timedelta(hours=10), "OUT_FOR_DELIVERY", s.destination):
            add(timedelta(hours=5), "DELIVERED", s.destination, "left at front door")
        if kind != "sla_breach" and s.events[-1].code != "DELIVERED" and s.promised < now and "sla_breach" not in s.labels:
            s.promised = now + timedelta(days=1)  # keep non-SLA scenarios clean: their promise is still in the future
        # Only the stale_tracking scenario may have an old last scan; give every other in-transit parcel a recent one.
        if kind != "stale_tracking" and s.events[-1].code in ("ARRIVED_HUB", "DEPARTED_HUB", "PICKED_UP", "LABEL_CREATED") \
                and now - s.events[-1].ts > timedelta(hours=40):
            s.events.append(Event(now - timedelta(hours=rng.randint(2, 20)), "ARRIVED_HUB", s.destination))
        out.append(s)
    return out
