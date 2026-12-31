"""CLI.

  python -m shipx scan [--drafter template|claude|auto]     detect exceptions and queue customer messages
  python -m shipx queue                                      pending messages, high severity first
  python -m shipx show ID
  python -m shipx approve ID --by NAME
  python -m shipx reject ID --by NAME --note ...
  python -m shipx send                                       send approved messages (prints them; no real email)
  python -m shipx eval [--drafter ...]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .detect import detect
from .drafting import ClaudeDrafter, TemplateDrafter
from .evaluation import evaluate
from .outbox import Outbox, OutboxError
from .policy import check
from .synth import NOW, generate


def make_drafter(kind: str):
    if kind == "auto":
        has_creds = bool(os.environ.get("ANTHROPIC_API_KEY")) or (Path.home() / ".config" / "anthropic").exists()
        kind = "claude" if has_creds else "template"
    return ClaudeDrafter() if kind == "claude" else TemplateDrafter()


def console_sender(to: str, subject: str, body: str) -> None:
    print(f"--- to: {to}\nsubject: {subject}\n\n{body}\n")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="shipx")
    p.add_argument("--db", default="outbox.db")
    sub = p.add_subparsers(dest="cmd", required=True)
    sc = sub.add_parser("scan"); sc.add_argument("--drafter", choices=["auto", "claude", "template"], default="auto")
    sc.add_argument("--seed", type=int, default=0); sc.add_argument("--shipments", type=int, default=60)
    sub.add_parser("queue")
    s = sub.add_parser("show"); s.add_argument("id", type=int)
    a = sub.add_parser("approve"); a.add_argument("id", type=int); a.add_argument("--by", required=True)
    r = sub.add_parser("reject"); r.add_argument("id", type=int); r.add_argument("--by", required=True); r.add_argument("--note", default="")
    sub.add_parser("send")
    e = sub.add_parser("eval"); e.add_argument("--drafter", choices=["auto", "claude", "template", "none"], default="template")
    args = p.parse_args(argv)

    if args.cmd == "eval":
        print(json.dumps(evaluate(None if args.drafter == "none" else make_drafter(args.drafter)), indent=2))
        return 0
    box = Outbox(args.db)
    try:
        if args.cmd == "scan":
            drafter = make_drafter(args.drafter)
            found = queued = 0
            for shp in generate(args.shipments, seed=args.seed):
                for f in detect(shp, NOW):
                    found += 1
                    msg = drafter.draft(shp, f)
                    if box.queue(shp.tracking, f.type, f.severity, shp.customer_email, msg, check(msg, f, shp.tracking), drafter.name):
                        queued += 1
            print(f"{found} exceptions found, {queued} new messages queued for review ({drafter.name} drafter)")
        elif args.cmd == "queue":
            for m in box.list("pending"):
                bad = [c["check"] for c in m["checks"] if not c["passed"]]
                print(f"#{m['id']:<4} {m['severity']:<6} {m['exception']:<16} {m['tracking']}  {m['content']['subject']}"
                      + (f"  FAILS: {bad}" if bad else ""))
        elif args.cmd == "show":
            m = box.get(args.id)
            print(f"{m['tracking']} {m['exception']} ({m['severity']}) -> {m['recipient']} [{m['status']}]\n")
            print(f"Subject: {m['content']['subject']}\n\n{m['content']['body']}\n")
            print(f"remedy: {m['content']['offered_remedy']}  customer action: {m['content']['needs_customer_action']}")
            for c in m["checks"]:
                print(f"  {'PASS' if c['passed'] else 'FAIL'} {c['check']}: {c['detail']}")
        elif args.cmd == "approve":
            print(box.approve(args.id, args.by)["status"])
        elif args.cmd == "reject":
            print(box.reject(args.id, args.by, args.note)["status"])
        elif args.cmd == "send":
            print(f"sent {len(box.send_approved(console_sender))} message(s)")
    except OutboxError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
