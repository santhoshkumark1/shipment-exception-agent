from datetime import timedelta
from types import SimpleNamespace

import pytest

from shipx.detect import Finding, detect
from shipx.drafting import MODEL, ClaudeDrafter, CustomerMessage, TemplateDrafter
from shipx.policy import allowed_remedies, check
from shipx.synth import NOW, generate

T = "PW00TEST01"


def finding(kind="sla_breach", **facts):
    return Finding(T, kind, "high", "summary", [], {"promised": "2026-12-16", "days_late": 3, **facts})


def msg(body, remedy="none", subject="Update on your parcel"):
    return CustomerMessage(subject=subject, body=body, offered_remedy=remedy, needs_customer_action=False)


def failed(m, f=None):
    return {c["check"] for c in check(m, f or finding(), T) if not c["passed"]}


GOOD = f"Hi Maya, your parcel {T} didn't arrive by 2026-12-16 as promised. We're tracing it and will update you within one business day. Pinewhistle Parcel Support"


def test_good_message_passes():
    assert failed(msg(GOOD, "shipping_refund")) == set()


@pytest.mark.parametrize("body, remedy, expected", [
    (GOOD.replace(T, "your order"), "none", "mentions_tracking"),
    (GOOD + " Scan code DEPARTED_HUB logged.", "none", "no_internal_codes"),
    (GOOD + " It will arrive by Dec 22.", "none", "no_invented_dates"),
    (GOOD + " We'll credit you $15.", "none", "no_money_amounts"),
    (GOOD + " We guarantee delivery tomorrow.", "none", "no_guarantees"),
    (GOOD + " This happened because you didn't provide a unit number.", "none", "no_blame"),
    (GOOD, "reship", "remedy_allowed"),
])
def test_bad_messages_are_caught(body, remedy, expected):
    assert expected in failed(msg(body, remedy))


def test_refund_only_when_two_days_late():
    assert "shipping_refund" not in allowed_remedies(finding(days_late=1))
    assert "remedy_allowed" in failed(msg(GOOD, "shipping_refund"), finding(days_late=1))


def test_every_template_draft_passes_policy():
    for s in generate(200, seed=7):
        for f in detect(s, NOW):
            m = TemplateDrafter().draft(s, f)
            assert {c["check"] for c in check(m, f, s.tracking) if not c["passed"]} == set(), (f.type, m.body)


class FakeMessages:
    def __init__(self, resp):
        self.resp, self.calls = resp, []

    def parse(self, **kw):
        self.calls.append(kw)
        return self.resp


def fake(parsed, stop="end_turn"):
    m = FakeMessages(SimpleNamespace(parsed_output=parsed, stop_reason=stop))
    return SimpleNamespace(beta=SimpleNamespace(messages=m)), m


def test_claude_drafter_request_lists_only_allowed_remedies():
    s = next(x for x in generate(100, seed=3) if "damaged" in x.labels)
    f = next(x for x in detect(s, NOW) if x.type == "damaged")
    out = msg(f"Hi, your parcel {s.tracking} was damaged; we'll reship it. Pinewhistle Parcel Support", "reship")
    client, m = fake(out)
    assert ClaudeDrafter(client=client).draft(s, f) == out
    call = m.calls[0]
    assert call["model"] == MODEL == "claude-opus-5-5" and call["output_format"] is CustomerMessage and call["fallbacks"] == "default"
    content = call["messages"][0]["content"]
    assert "<allowed_remedies>none, reship</allowed_remedies>" in content and s.tracking in content
    assert s.customer_email not in content  # the model gets a first name, not contact details


@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
def test_claude_unusable_output_raises(stop):
    s = generate(5, seed=3)[0]
    client, _ = fake(None, stop)
    with pytest.raises(RuntimeError):
        ClaudeDrafter(client=client).draft(s, finding())
