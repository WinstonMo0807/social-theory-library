import hashlib
import json
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from rest_framework.exceptions import PermissionDenied, ValidationError

from catalog.models import IntelligentStep
from distribution import intelligent_budget as budget, intelligent_monitor as m


@pytest.fixture
def ledger(tmp_path, settings):
    settings.STL_EDGE_STATE = str(tmp_path)
    (tmp_path / "budget.lock").touch()
    now = m.ledger.today()
    path = tmp_path / "budget.json"

    def write(row=None):
        path.write_text(json.dumps(dict(schema=1, day=now, usage={} if row is None else {str(now):row})))
        return path
    return write


def read(actor, **values):
    return m.query(actor, {"version":1, "kind":"snapshot", **values})


@pytest.mark.django_db
def test_empty_legacy_gap_and_isolation(ledger, admin_user, superadmin_user, reader_user):
    ledger()
    out = read(admin_user)
    assert out["quota"]["used"] == 0 and not out["quota"]["today_recorded"]
    assert "used" not in out["quota"]["history"][1]
    key = "admin:"+str(admin_user.pk)
    path = ledger({"ai":5, key:2, "admin:old":1, "admin:"+str(superadmin_user.pk):1})
    before = hashlib.sha256(path.read_bytes()).digest()
    for u in (admin_user, superadmin_user):
        IntelligentStep.objects.create(owner=u, operation="fork", request_id=uuid4(),
                                       request_hash="a"*64, state={"secret":"no-body"})
    data = read(admin_user)
    assert data["quota"]["used"] == 5*budget.MAX_COST/budget.UNIT
    assert data["quota"]["history"][0]["unmatched"] == 2
    assert data["activity"]["total"] == 1 and data["activity"]["rows"][0]["steps"] == 1
    assert data["activity"]["rows"][0]["calls"] == 2 and "no-body" not in str(data)
    assert read(superadmin_user, days=30)["activity"]["total"] == 2
    with pytest.raises(PermissionDenied):
        read(reader_user)
    for params in ({"owner":superadmin_user.pk}, {"days":-1}, {"page":True}, {"version":5}):
        with pytest.raises(ValidationError):
            read(admin_user, **params)
    assert hashlib.sha256(path.read_bytes()).digest() == before


@pytest.mark.django_db
@pytest.mark.parametrize("row", [
    {"ai":-1}, {"ai":True}, {"ai_counted":1}, {"ai":2,"dialog":3},
    {"ai_stop":"yes"}, {"ai_pending":{"n":"fake"}}, {"ai":1,"admin:1":2},
    {"ai":1,"ai_units":-1}, {"ai":1,"dialog:admin:1":1},
])
def test_invalid(ledger, admin_user, row):
    ledger(row)
    assert read(admin_user)["quota"] is None


@pytest.mark.django_db
def test_no_creation_oversize_corruption_and_lock(ledger, admin_user, tmp_path):
    assert read(admin_user)["quota"] is None and not (tmp_path/"budget.json").exists()
    path = ledger()
    for blob in (b"[]", b"garbage", b"x"*2000001, b'{"schema":1,"schema":1}'):
        path.write_bytes(blob)
        assert read(admin_user)["quota"] is None
    ledger()
    with m.ledger.lock("budget"):
        assert read(admin_user)["quota"] is None


def test_lane_caps_midnight_stop_and_pending():
    now = datetime(2026, 12, 1, 23, 57, tzinfo=timezone.utc)
    day = int(now.timestamp()//86400)
    row = dict(ai=2, ai_counted=2, ai_units=6000*budget.UNIT-budget.MAX_COST,
               ai_pending={"x":"dialog"}, dialog=1)
    state = {"schema":1, "day":day, "usage":{str(day):row}}

    def snap(at=now):
        return m.snapshot(state, 0, at, 1, 7, 80)[0]
    q = snap()
    assert len(q["lanes"]) == 9 and q["pending"] == 1 and q["lanes"][0]["calls"] == 1
    row["ai_units"] += 1
    assert snap()["lanes"][0]["calls"] == 0 and snap()["lanes"][-1]["calls"] > 0
    assert all(x["calls"] == 0 for x in snap(now.replace(minute=58))["lanes"])
    row["ai_stop"] = True
    assert all(x["calls"] == 0 for x in snap()["lanes"])
    assert snap(now.replace(day=2, hour=0))["used"] == 0
