# shipment-exception-agent

Watches parcel tracking events for **Pinewhistle Parcel**, a fictional regional carrier. It detects shipments in trouble and drafts a proactive email to each affected customer. **A person approves every message before it's sent.**

- **Detection** (rules, each with the scan events that prove it): carrier exceptions (address problem, damage, weather, customs), missed delivery promises, tracking that's gone quiet for more than 48 hours, and repeated failed delivery attempts.
- **Drafting:** Claude writes the email with structured output. An offline template drafter produces the same structure.
- **Policy as code:** what each problem allows us to offer, and the checks every draft must pass.
- **Outbox:** an approval queue with high-severity items first, one message per shipment and problem, and sends that happen exactly once.

All companies, people and tracking data are synthetic.

## The design decision that matters most

**The model writes the words; code decides what we're allowed to promise.** `policy.py` encodes the communication policy:

| Problem | Allowed remedy |
|---|---|
| address issue | ask the customer to confirm the address |
| damaged | reship (or nothing) |
| weather delay, stale tracking | none |
| customs hold | request a document |
| missed promise | shipping refund, **only if 2 or more days late** |
| failed attempts | offer redelivery options |

Claude is told which remedies are allowed for this case. Then every draft, from Claude or the template, is checked by code:
- the remedy is one of the allowed ones;
- the tracking number is included;
- no internal scan codes;
- no dates that aren't in the facts;
- no money amounts;
- no guarantees;
- no blaming the customer;
- a sensible length.

**A draft with a failing check can't be approved until it's edited.** An edit clears any earlier approval. A reviewer is still required for every message, because the checks catch the things that must never happen and the human judges tone and accuracy.

## How it works

```mermaid
flowchart LR
    E[tracking events] --> D["detectors: carrier codes, SLA, stale > 48h, 2+ failed attempts"]
    D --> F["finding + evidence events + facts"]
    F --> W{drafter}
    W -->|API key| C["Claude: CustomerMessage (subject, body, offered_remedy), allowed remedies in prompt"]
    W -->|offline| T[reviewed templates]
    C --> P["policy checks"]
    T --> P
    P --> Q[("outbox: pending, high severity first")]
    Q -->|"approve (blocked if checks fail)"| A[approved]
    A -->|send once| S[sent]
```

Two detector details make a big difference in practice:
- **A quiet tracking history isn't always "lost".** After a carrier exception or a failed attempt, silence is expected: the parcel is waiting on paperwork or the customer. The stale-tracking rule ignores those cases. Without this, the first version had 39 false alarms on 300 shipments.
- **A delivered parcel raises no alarms**, even if it arrived late, because there's nothing left to tell the customer proactively.

## Run it

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

python -m shipx scan --drafter template      # detect + queue drafts (or --drafter claude)
python -m shipx queue
python -m shipx show 1
python -m shipx approve 1 --by dana
python -m shipx send                          # prints approved messages; no real email is sent
python -m shipx eval
pytest -q                                     # 29 tests, no network

ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
python -m shipx scan --drafter claude
```

## Sample output

```
$ python -m shipx scan --drafter template
36 exceptions found, 36 new messages queued for review (template drafter)

$ python -m shipx queue
#3    high   sla_breach       PW00000005  Your parcel PW00000005 is running late
#7    high   stale_tracking   PW00000011  We're checking on your parcel PW00000011
#9    high   damaged          PW00000014  An update on your parcel PW00000014
...

$ python -m shipx show 1
PW00000000 customs_hold (medium) -> wen.0@example.com [pending]
Subject: Customs needs a document for PW00000000

Hi Wen,

Your parcel PW00000000 is waiting at customs, which has asked for a commercial invoice. If you arranged the
shipment, please reply with the invoice or ask the sender to send it to us. We'll release the parcel as soon as it's approved.

Pinewhistle Parcel Support

remedy: document_request  customer action: True
  PASS remedy_allowed / mentions_tracking / no_internal_codes / no_invented_dates / no_money_amounts / no_guarantees / no_blame / length
```

## Evaluation

The generator injects one labelled problem into some shipments. The eval scores the unseen seeds 100–104 (1,500 shipments); seeds 0–4 were used while building.

| Problem | Precision | Recall | Cases |
|---|---|---|---|
| address issue | 1.00 | 1.00 | 138 |
| customs hold | 1.00 | 1.00 | 121 |
| damaged | 1.00 | 1.00 | 144 |
| failed attempts | 1.00 | 1.00 | 84 |
| missed promise | 1.00 | 1.00 | 135 |
| stale tracking | 1.00 | 1.00 | 157 |
| weather delay | 1.00 | 1.00 | 155 |

All 934 template drafts pass every policy check.

How to read these numbers:
- **Perfect detection is expected, not impressive.** The rules and the generator share the same definitions. What the eval proved was the debugging: it caught a generator bug (stale scenarios silently not being created) and the over-eager stale rule described above. Real carrier feeds have late, duplicated and out-of-order scans, which this data doesn't model.
- **The policy checker is tested against known-bad drafts.** `tests/test_policy_drafting.py` feeds it messages that leak internal codes, invent a delivery date, quote a refund amount, guarantee delivery, blame the customer, leave out the tracking number or offer a disallowed remedy. Each one is caught.
- **Claude drafts aren't scored here** because the eval hasn't been run with an API key: `python -m shipx eval --drafter claude`. The question to answer is how often Claude's drafts fail a check. That's the review burden.

## Layout

```
shipx/
  synth.py       synthetic shipments + labelled exceptions
  detect.py      rule-based detectors with evidence
  policy.py      allowed remedies per problem + draft checks
  drafting.py    CustomerMessage schema, ClaudeDrafter, TemplateDrafter
  outbox.py      approval queue, dedupe, edit/reject, exactly-once send
  evaluation.py  detection P/R per type, draft policy pass rate
  __main__.py    scan / queue / show / approve / reject / send / eval
```

## Production notes

- **Claude call.** `client.beta.messages.parse(output_format=CustomerMessage)` on `claude-opus-5-5` at `effort: "low"`, since these are short emails. Server-side refusal fallbacks are on. The model gets the customer's first name and the shipment facts, never their email address. A refusal or unparseable output raises, and that finding is simply not queued.
- **Sending.** `send_approved` claims each message with a compare-and-set (`approved` → `sending`) before calling the email provider, so two workers can't double-send. A transport failure puts it back to `approved` for the next run. Pass the provider's idempotency key, the message id, if it supports one.
- **Thresholds are policy.** The 48-hour stale threshold and the 2-days-late refund rule live in code with tests. Changing them is a reviewed pull request, not a prompt edit.
- **Next steps.** Merge multiple findings for one shipment into a single email, and add an SMS channel with a much shorter length check.
