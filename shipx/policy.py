"""Pinewhistle Parcel's (fictional) customer-communication policy, as code.

What each exception type allows us to offer, and the checks every draft must
pass before a human even sees it. The model writes the words; this file
decides what we're allowed to promise.
"""
from __future__ import annotations

import re

from .detect import Finding

REMEDIES = {
    "address_issue": {"address_confirmation"},
    "damaged": {"reship", "none"},
    "weather_delay": {"none"},
    "customs_hold": {"document_request"},
    "sla_breach": {"shipping_refund", "none"},
    "stale_tracking": {"none"},
    "failed_attempts": {"redelivery_options"},
}
# A shipping refund is only allowed when the parcel is at least 2 days late.
MIN_DAYS_LATE_FOR_REFUND = 2
INTERNAL_CODES = re.compile(r"\b(ADDR_UNDELIVERABLE|DAMAGED|WEATHER|CUSTOMS|EXCEPTION|ATTEMPT_FAILED|ARRIVED_HUB|DEPARTED_HUB|SLA)\b")
DATE = re.compile(r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? \d{1,2}\b|\b\d{4}-\d{2}-\d{2}\b")
MONEY = re.compile(r"[$€£]\s?\d")
BLAME = re.compile(r"\b(your fault|you failed|you didn't|you did not provide)\b", re.I)
GUARANTEE = re.compile(r"\b(guarantee[ds]?|definitely|will arrive (?:on|by|tomorrow))\b", re.I)


def allowed_remedies(f: Finding) -> set[str]:
    allowed = set(REMEDIES[f.type])
    if f.type == "sla_breach" and f.facts.get("days_late", 0) < MIN_DAYS_LATE_FOR_REFUND:
        allowed.discard("shipping_refund")
    return allowed


def check(message, f: Finding, tracking: str) -> list[dict]:
    """Returns check results; any failed check blocks approval until the draft is fixed."""
    text = f"{message.subject}\n{message.body}"
    out = []

    def add(name, ok, detail):
        out.append({"check": name, "passed": bool(ok), "detail": detail})

    add("remedy_allowed", message.offered_remedy in allowed_remedies(f),
        f"{message.offered_remedy!r} allowed: {sorted(allowed_remedies(f))}")
    add("mentions_tracking", tracking in text, "tracking number must appear so the customer can follow up")
    leaks = sorted(set(INTERNAL_CODES.findall(text)))
    add("no_internal_codes", not leaks, f"internal codes in text: {leaks}" if leaks else "ok")
    allowed_dates = {f.facts.get("promised", "")} - {""}
    dates = [d for d in DATE.findall(text) if d not in allowed_dates]
    add("no_invented_dates", not dates, f"dates not in the facts: {dates}" if dates else "ok")
    add("no_money_amounts", not MONEY.search(text), "amounts are set by billing, not the message")
    add("no_guarantees", not GUARANTEE.search(text), "don't promise delivery times we can't control")
    add("no_blame", not BLAME.search(text), "never blame the customer")
    add("length", 40 <= len(message.body) <= 1200, f"{len(message.body)} chars")
    return out
