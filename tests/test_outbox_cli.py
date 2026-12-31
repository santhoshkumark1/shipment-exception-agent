import pytest

from shipx.__main__ import main
from shipx.detect import Finding
from shipx.drafting import CustomerMessage
from shipx.evaluation import evaluate
from shipx.outbox import Outbox, OutboxError
from shipx.policy import check

T = "PW00TEST01"
F = Finding(T, "weather_delay", "low", "storm", [], {})
GOOD = CustomerMessage(subject=f"Weather delay for {T}", body=f"Hi, weather is delaying your parcel {T}; it's safe and will move when roads reopen. Pinewhistle Parcel Support",
                       offered_remedy="none", needs_customer_action=False)


@pytest.fixture
def box():
    return Outbox()


def test_queue_dedupes_per_shipment_and_exception(box):
    assert box.queue(T, "weather_delay", "low", "a@example.com", GOOD, check(GOOD, F, T), "template") == 1
    assert box.queue(T, "weather_delay", "low", "a@example.com", GOOD, check(GOOD, F, T), "template") is None


def test_nothing_is_sent_without_approval_and_sending_is_once(box):
    mid = box.queue(T, "weather_delay", "low", "a@example.com", GOOD, check(GOOD, F, T), "template")
    outbox = []
    assert box.send_approved(lambda *a: outbox.append(a)) == [] and outbox == []
    box.approve(mid, "dana")
    assert box.send_approved(lambda *a: outbox.append(a)) == [mid] and len(outbox) == 1
    assert box.send_approved(lambda *a: outbox.append(a)) == [] and len(outbox) == 1
    assert box.get(mid)["status"] == "sent" and box.get(mid)["approved_by"] == "dana"


def test_failing_checks_block_approval_until_edited(box):
    bad = GOOD.model_copy(update={"body": GOOD.body + " We guarantee it arrives tomorrow."})
    mid = box.queue(T, "weather_delay", "low", "a@example.com", bad, check(bad, F, T), "claude")
    with pytest.raises(OutboxError, match="no_guarantees"):
        box.approve(mid, "dana")
    box.edit(mid, "dana", GOOD, check(GOOD, F, T))
    assert box.approve(mid, "dana")["status"] == "approved"


def test_edit_after_approval_clears_it(box):
    mid = box.queue(T, "weather_delay", "low", "a@example.com", GOOD, check(GOOD, F, T), "template")
    box.approve(mid, "dana")
    assert box.edit(mid, "lee", GOOD, check(GOOD, F, T))["status"] == "pending"
    assert box.send_approved(lambda *a: None) == []


def test_send_failure_keeps_message_for_retry(box):
    mid = box.queue(T, "weather_delay", "low", "a@example.com", GOOD, check(GOOD, F, T), "template")
    box.approve(mid, "dana")

    def broken(*a):
        raise OSError("smtp down")

    assert box.send_approved(broken) == [] and box.get(mid)["status"] == "approved"
    assert box.send_approved(lambda *a: None) == [mid]


def test_reviewer_required_and_reject(box):
    mid = box.queue(T, "weather_delay", "low", "a@example.com", GOOD, check(GOOD, F, T), "template")
    with pytest.raises(OutboxError):
        box.approve(mid, " ")
    assert box.reject(mid, "dana", "duplicate of phone call")["status"] == "rejected"


def test_eval_on_unseen_seeds():
    from shipx.drafting import TemplateDrafter
    r = evaluate(TemplateDrafter(), seeds=range(100, 102), n=150)
    assert all(v["precision"] == 1.0 and v["recall"] == 1.0 for v in r["detection"].values())
    assert r["drafts"]["pass_all_checks"] == r["drafts"]["count"]


def test_cli_flow(tmp_path, capsys):
    db = str(tmp_path / "o.db")
    assert main(["--db", db, "scan", "--drafter", "template"]) == 0
    assert "new messages queued" in capsys.readouterr().out
    assert main(["--db", db, "scan", "--drafter", "template"]) == 0
    assert "0 new messages queued" in capsys.readouterr().out
    main(["--db", db, "queue"])
    first = capsys.readouterr().out.split()[0].lstrip("#")
    assert main(["--db", db, "approve", first, "--by", "dana"]) == 0
    capsys.readouterr()
    assert main(["--db", db, "send"]) == 0 and "sent 1 message(s)" in capsys.readouterr().out
