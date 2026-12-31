from datetime import timedelta

import pytest

from shipx.detect import detect
from shipx.synth import NOW, Event, Shipment, generate


def ship(events, promised_in_days=1):
    s = Shipment("PW00TEST01", "Maya Okafor", "maya@example.com", "Denver CO", "ground", NOW + timedelta(days=promised_in_days))
    s.events = [Event(NOW - timedelta(hours=h), code, loc, detail) for h, code, loc, detail in events]
    return s


def types(s):
    return {f.type for f in detect(s, NOW)}


def test_carrier_exception_codes_map_to_types():
    for detail, kind in [("ADDR_UNDELIVERABLE: unit missing", "address_issue"), ("DAMAGED: crushed", "damaged"),
                         ("WEATHER: storm", "weather_delay"), ("CUSTOMS: invoice needed", "customs_hold")]:
        assert types(ship([(30, "PICKED_UP", "Reno NV", ""), (5, "EXCEPTION", "Boise ID", detail)])) == {kind}


def test_delivered_parcel_has_no_findings_even_if_late():
    assert types(ship([(50, "PICKED_UP", "Reno NV", ""), (3, "DELIVERED", "Denver CO", "")], promised_in_days=-2)) == set()


def test_sla_breach_with_days_late():
    f = detect(ship([(20, "ARRIVED_HUB", "Boise ID", "")], promised_in_days=-2), NOW)
    assert [x.type for x in f] == ["sla_breach"] and f[0].facts["days_late"] >= 2


def test_stale_tracking_and_its_exemptions():
    assert types(ship([(70, "DEPARTED_HUB", "Boise ID", "")])) == {"stale_tracking"}
    assert types(ship([(30, "DEPARTED_HUB", "Boise ID", "")])) == set()                       # 30h is normal
    assert types(ship([(70, "ATTEMPT_FAILED", "Denver CO", "no access")])) == set()           # waiting on the customer


def test_two_failed_attempts():
    s = ship([(40, "ATTEMPT_FAILED", "Denver CO", "no access"), (10, "ATTEMPT_FAILED", "Denver CO", "not home")])
    (f,) = detect(s, NOW)
    assert f.type == "failed_attempts" and f.facts["attempts"] == 2 and len(f.evidence) == 2


@pytest.mark.parametrize("seed", [100, 101, 102])
def test_detection_matches_labels_on_unseen_seeds(seed):
    for s in generate(150, seed=seed):
        assert {f.type for f in detect(s, NOW)} == set(s.labels), s.tracking
