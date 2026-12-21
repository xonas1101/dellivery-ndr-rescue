"""Contract tests: the adapter against responses recorded from the real TMS sandbox (B-02),
and the mock TMS against the same shapes.

Fixtures: backend/tests/fixtures/tms/NN_*.json, wrapper {"request", "status", "headers", "body"}.
See FINDINGS.md next to them.
"""
import json
from datetime import datetime
from pathlib import Path

import pytest

from app.models import Shipment
from app.tms import adapter

FIX = Path(__file__).parent / "fixtures" / "tms"


def fx(prefix: str) -> dict:
    (path,) = FIX.glob(f"{prefix}_*.json")
    return json.loads(path.read_text(encoding="utf-8"))


def all_fixtures() -> list[tuple[str, dict]]:
    return [(p.name, json.loads(p.read_text(encoding="utf-8"))) for p in sorted(FIX.glob("[0-9][0-9]_*.json"))]


def ndr_items() -> list[dict]:
    """Every NDR item in any fixture: list pages, ?awb= lookups and sandbox creates."""
    out = []
    for name, f in all_fixtures():
        body = f["body"]
        if not isinstance(body, dict) or f["status"] >= 400:
            continue
        if f["request"]["path_template"].startswith("/v1/ndr"):
            out.extend(body["data"])
        elif f["request"]["path_template"] == "/v1/sandbox/ndr":
            out.append(body)
    return out


# ------------------------------------------------------------------ requests we send

def test_fixture_set_is_complete():
    assert len(all_fixtures()) >= 29


def test_auth_header_is_bearer():
    assert adapter.auth_headers("k1") == {"Authorization": "Bearer k1"}


def test_feed_request_matches_recorded():
    req = fx("03")["request"]
    path, params = adapter.ndr_page(1, 50, status="open")
    assert (path, params) == (req["path"], req["params"])


def test_ndr_by_awb_request_matches_recorded():
    req = fx("09")["request"]
    assert adapter.ndr_by_awb("DLVSA3C87753") == (req["path"], req["params"])


def test_sandbox_ndr_request_matches_recorded():
    req = fx("04")["request"]
    method, path, body = adapter.sandbox_ndr_request("CUSTOMER_NOT_REACHABLE", "hinglish", "NAME_45")
    assert (method, path, body) == (req["method"], req["path"], req["body"])


@pytest.mark.parametrize(
    "prefix,action,payload",
    [
        ("14", "reattempt", {"date": "2026-12-22", "slot": "morning", "note": "B-02 probe"}),
        ("17", "reattempt", {"date": "2026-12-23", "slot": "afternoon", "note": "B-02 probe second"}),
        ("20", "address", {"line1": "LINE1_51", "landmark": "LANDMARK_1", "city": "Mumbai", "pincode": "PIN_1"}),
        ("22", "prepaid", {}),
        ("25", "rto", {"reason": "Customer refused delivery (B-02 probe)"}),
        ("29", "opt_out", {}),
    ],
)
def test_write_requests_match_recorded(prefix, action, payload):
    req = fx(prefix)["request"]
    awb = req["path"].split("/")[3]
    assert adapter.write_request(action, awb, payload) == (req["method"], req["path"], req["body"])


def test_address_always_sends_city_and_landmark_keys():
    _, _, body = adapter.write_request("address", "A1", {"line1": "x", "pincode": "400013"})
    assert set(body) == {"line1", "landmark", "city", "pincode"}


def test_paths_quote_outside_values():
    assert adapter.shipment_path("A/B?x#y") == "/v1/shipments/A%2FB%3Fx%23y"
    assert adapter.shipment_path("..") == "/v1/shipments/%2E%2E"
    assert adapter.pincode_path("56/0038") == "/v1/pincodes/56%2F0038"
    assert adapter.write_request("rto", "A/B", {"reason": "r"})[1] == "/v1/shipments/A%2FB/rto"
    assert adapter.log_path(adapter.shipment_path("A/B") + "/rto") == "/v1/shipments/{awb}/rto"


def test_reattempt_without_note_sends_default_note():
    _, _, body = adapter.write_request("reattempt", "A1", {"date": "2026-12-22", "slot": "morning"})
    assert body["note"] and body["date"] == "2026-12-22" and body["slot"] == "morning"


# ------------------------------------------------------------------ responses we parse

def test_normalize_ndr_yields_every_shipment_field():
    items = ndr_items()
    assert len(items) >= 50
    for raw in items:
        data = adapter.normalize_ndr(raw)
        items_list = data.pop("items")
        assert isinstance(items_list, list) and items_list
        assert set(data) <= set(Shipment.model_fields), set(data) - set(Shipment.model_fields)
        for field in ("ndr_id", "awb", "brand", "reason_code", "courier_remark", "payment_mode",
                      "customer_name", "customer_phone", "address_line1", "address_city", "address_pincode"):
            assert isinstance(data[field], str) and data[field], (field, raw.get("awb"))
        assert isinstance(data["attempt_no"], int)
        assert isinstance(data["attempted_at"], datetime) and data["attempted_at"].tzinfo is not None
        assert isinstance(data["cod_amount"], float)
        assert data["preferred_language"] in (None, "en", "hi", "ta", "hinglish")
        Shipment(tenant="t", items_json="[]", **data)  # model accepts it


def test_parse_ndr_page_and_meta():
    items, nxt = adapter.parse_ndr_page(fx("03")["body"])
    assert len(items) == 50 and nxt == 2 and isinstance(nxt, int)
    items, nxt = adapter.parse_ndr_page(fx("10")["body"])
    assert len(items) == 4 and nxt is None
    assert adapter.page_meta(fx("10")["body"]) == {"page": 41, "per_page": 50, "total": 2004, "next_page": None}
    # paged-feed items carry no status field
    assert all("status" not in i for i in items)


def test_parse_ndr_by_awb_and_status():
    for prefix, status in (("08", "open"), ("09", "open"), ("19", "closed"), ("27", "closed")):
        body = fx(prefix)["body"]
        awb = fx(prefix)["request"]["params"]["awb"]
        item = adapter.parse_ndr_by_awb(body, awb)
        assert item is not None and item["awb"] == awb
        assert adapter.ndr_status(item) == status
    assert adapter.parse_ndr_by_awb({"data": [], "next_page": None}, "X") is None
    assert adapter.parse_ndr_by_awb(fx("08")["body"], "SOMETHING_ELSE") is None


def test_parse_serviceable():
    assert adapter.parse_serviceable(fx("12")["body"]) is True
    assert adapter.parse_serviceable(fx("13")["body"]) is False
    assert adapter.parse_serviceable({"pincode": "1", "valid": False, "serviceable": True}) is False
    assert adapter.parse_pincode(fx("13")["body"]) == {"pincode": "744101", "valid": True, "serviceable": False}


POST_WRITE = [
    ("16", "reattempt", {"date": "2026-12-22", "slot": "morning"}),
    ("18", "reattempt", {"date": "2026-12-23", "slot": "afternoon"}),
    ("21", "address", {"line1": "LINE1_51", "landmark": "LANDMARK_1", "city": "Mumbai", "pincode": "PIN_1"}),
    ("24", "prepaid", {}),
    ("26", "rto", {"reason": "Customer refused delivery (B-02 probe)"}),
    ("30", "opt_out", {}),
    # write responses carry the same summary fields
    ("14", "reattempt", {"date": "2026-12-22", "slot": "morning"}),
    ("20", "address", {"line1": "LINE1_51", "pincode": "PIN_1"}),
    ("22", "prepaid", {}),
    ("25", "rto", {}),
    ("29", "opt_out", {}),
]


@pytest.mark.parametrize("prefix,action,payload", POST_WRITE)
def test_write_landed_true_after_write(prefix, action, payload):
    assert adapter.write_landed(action, payload, fx(prefix)["body"]) is True


@pytest.mark.parametrize("prefix,action,payload", POST_WRITE[:6])
def test_write_landed_false_before_write(prefix, action, payload):
    assert adapter.write_landed(action, payload, fx("11")["body"]) is False


def test_write_landed_false_for_overwritten_reattempt():
    # After the deliberate second booking (18), the first booking is no longer next_attempt.
    assert adapter.write_landed("reattempt", {"date": "2026-12-22", "slot": "morning"}, fx("18")["body"]) is False


def test_existing_reattempt_from_next_attempt_and_timeline():
    assert adapter.existing_reattempt(fx("11")["body"]) is None
    for prefix in ("21", "24", "26", "30"):
        assert adapter.existing_reattempt(fx(prefix)["body"]) is None, prefix
    one = adapter.existing_reattempt(fx("16")["body"])
    assert one["date"] == "2026-12-22" and one["slot"] == "morning" and one["count"] == 1
    two = adapter.existing_reattempt(fx("18")["body"])
    assert two["date"] == "2026-12-23" and two["slot"] == "afternoon" and two["count"] == 2


def test_existing_reattempt_timeline_only_and_new_failure():
    base = fx("16")["body"]
    # next_attempt missing but the timeline shows a booking: still a booking (parsed from detail).
    timeline_only = {**base, "next_attempt": None}
    got = adapter.existing_reattempt(timeline_only)
    assert got["date"] == "2026-12-22" and got["slot"] == "morning"
    # A later DELIVERY_FAILED starts a new NDR cycle: the old booking no longer counts,
    # even if next_attempt was left stale with a date on or before the failure.
    later = {**base, "timeline": base["timeline"] + [{"at": "2026-12-22T09:00:00.000Z", "event": "DELIVERY_FAILED", "detail": "CUSTOMER_NOT_REACHABLE"}]}
    assert adapter.existing_reattempt(later) is None
    # ...but a next_attempt dated after the latest failure with no event to explain it is treated as booked.
    odd = {**later, "next_attempt": {"date": "2026-12-24", "slot": "evening"}}
    assert adapter.existing_reattempt(odd)["date"] == "2026-12-24"
    # No timeline at all: next_attempt decides.
    assert adapter.existing_reattempt({"next_attempt": {"date": "2026-12-22", "slot": "morning"}})["slot"] == "morning"


@pytest.mark.parametrize("prefix,code", [("02", "UNAUTHORIZED"), ("28", "NOT_FOUND"), ("23", "INTERNAL")])
def test_error_bodies_parse(prefix, code):
    err = adapter.parse_error(fx(prefix)["body"])
    assert err["code"] == code and err["message"]


def test_parse_error_tolerates_other_shapes():
    assert adapter.parse_error({"raw": "<html>"}) == {"code": None, "message": None}
    assert adapter.parse_error({"error": "x"}) == {"code": "x", "message": None}


def test_replay_header():
    assert adapter.is_replay(fx("15")["headers"]) is True
    assert adapter.is_replay(fx("14")["headers"]) is False


def test_log_path_hides_identifiers():
    assert adapter.log_path("/v1/pincodes/560038") == "/v1/pincodes/{pincode}"
    assert adapter.log_path("/v1/shipments/DLV1/reattempt") == "/v1/shipments/{awb}/reattempt"
    assert adapter.log_path("/v1/ndr") == "/v1/ndr"


# ------------------------------------------------------------------ the mock mirrors the real shapes

def _mock_tenant(mock_tms):
    srv, http = mock_tms
    key = http.post("/v1/sandbox/tenants", json={"name": "contract"}).json()["api_key"]
    return srv, http, {"Authorization": f"Bearer {key}"}, key


def test_mock_shapes_match_recorded(mock_tms):
    srv, http, h, key = _mock_tenant(mock_tms)
    created = http.post("/v1/sandbox/ndr", json={"reason_code": "CUSTOMER_NOT_REACHABLE", "language": "hinglish", "customer_name": "X"}, headers=h)
    assert created.status_code == 201
    item = created.json()
    assert set(item) == set(fx("04")["body"])
    assert set(item["customer"]) == set(fx("04")["body"]["customer"])
    awb = item["awb"]

    by_awb = http.get("/v1/ndr", params={"awb": awb, "status": "closed"}, headers=h).json()
    assert set(by_awb) == set(fx("08")["body"])
    assert set(by_awb["data"][0]) == set(fx("08")["body"]["data"][0])  # incl. status
    assert by_awb["data"][0]["status"] == "open"  # status param ignored with ?awb=

    page = http.get("/v1/ndr", params={"status": "open", "page": 1, "per_page": 50}, headers=h).json()
    assert set(page) == set(fx("03")["body"]) and len(page["data"]) == 50 and page["next_page"] == 2
    assert all("status" not in i for i in page["data"])

    ship = http.get(f"/v1/shipments/{awb}", headers=h).json()
    assert set(ship) == set(fx("11")["body"])
    assert ship["timeline"][0]["event"] == "DELIVERY_FAILED"

    w = http.post(f"/v1/shipments/{awb}/reattempt", json={"date": _day(1), "slot": "morning", "note": "n"}, headers={**h, "Idempotency-Key": "k1"})
    assert w.status_code == 200 and set(w.json()) == set(fx("14")["body"])
    assert "idempotent-replay" not in w.headers
    r = http.post(f"/v1/shipments/{awb}/reattempt", json={"date": _day(1), "slot": "morning", "note": "n"}, headers={**h, "Idempotency-Key": "k1"})
    assert r.status_code == 200 and r.headers["idempotent-replay"] == "true" and r.json() == w.json()

    assert set(http.get("/v1/pincodes/400013", headers=h).json()) == set(fx("12")["body"])

    for resp, code in (
        (http.get("/v1/ndr", params={"status": "open"}), "UNAUTHORIZED"),
        (http.get("/v1/shipments/NOPE", headers=h), "NOT_FOUND"),
    ):
        assert set(resp.json()) == {"error"} and set(resp.json()["error"]) == {"code", "message"}
        assert resp.json()["error"]["code"] == code


def test_mock_rejects_old_api(mock_tms):
    srv, http, h, key = _mock_tenant(mock_tms)
    assert http.get("/v1/ndr", params={"status": "open"}, headers={"X-API-Key": key}).status_code == 401


def test_mock_sandbox_ndr_clones_seed_one(mock_tms):
    srv, http, h, key = _mock_tenant(mock_tms)
    seed1 = http.get("/v1/ndr", params={"page": 1, "per_page": 1}, headers=h).json()["data"][0]
    made = []
    for lang in ("en", "hi", "ta", "hinglish"):
        r = http.post("/v1/sandbox/ndr", json={"reason_code": "ADDRESS_ISSUE", "language": lang, "customer_name": "N"}, headers=h)
        assert r.status_code == 201, r.text
        made.append(r.json())
    assert http.post("/v1/sandbox/ndr", json={"reason_code": "ADDRESS_ISSUE", "language": "fr", "customer_name": "N"}, headers=h).status_code == 422
    for m in made:
        assert m["customer"]["phone"] == seed1["customer"]["phone"]
        assert m["address"] == seed1["address"] and m["brand"] == seed1["brand"]
        assert m["courier_remark"] == seed1["courier_remark"]
        assert m["reason_code"] == "ADDRESS_ISSUE" and m["awb"] != seed1["awb"]
    assert [m["customer"]["preferred_language"] for m in made] == ["en", "hi", "ta", "hinglish"]
    # fresh NDRs are appended to the last page
    meta = http.get("/v1/ndr", params={"status": "open", "page": 1, "per_page": 50}, headers=h).json()
    last = http.get("/v1/ndr", params={"status": "open", "page": (meta["total"] + 49) // 50, "per_page": 50}, headers=h).json()
    assert [i["awb"] for i in last["data"][-4:]] == [m["awb"] for m in made]


def test_mock_rate_limit_from_config_returns_429_with_retry_after(mock_tms, monkeypatch):
    srv, http, h, key = _mock_tenant(mock_tms)
    monkeypatch.setattr(srv, "RATE_LIMIT_PER_MIN", 2)
    assert http.get("/v1/pincodes/400013", headers=h).status_code == 200
    assert http.get("/v1/pincodes/400013", headers=h).status_code == 200
    r = http.get("/v1/pincodes/400013", headers=h)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
    assert r.json()["error"]["code"] == "RATE_LIMITED"


def test_mock_chaos_control_endpoint(mock_tms, monkeypatch):
    srv, http, h, key = _mock_tenant(mock_tms)
    for name in ("FORCE_REPLAY_409", "FAIL_READBACK", "CHAOS_LOST_WRITE_RATE"):
        monkeypatch.setattr(srv, name, getattr(srv, name))  # restored after the test
    got = http.post("/v1/_debug/chaos", json={"force_replay_409": "true", "fail_readback": False, "chaos_lost_write_rate": 0.25}).json()
    assert got["force_replay_409"] is True and got["fail_readback"] is False and got["chaos_lost_write_rate"] == 0.25
    assert srv.FORCE_REPLAY_409 is True
    assert http.post("/v1/_debug/chaos", json={"force_replay_409": "false"}).json()["force_replay_409"] is False


def test_shape_checks_accept_every_recorded_body():
    for prefix in ("11", "16", "18", "21", "24", "26", "30"):
        f = fx(prefix)
        adapter.check_shipment(f["body"], f["request"]["path"].split("/")[3])
    for prefix in ("12", "13"):
        adapter.parse_pincode(fx(prefix)["body"])


@pytest.mark.parametrize("fn,args", [
    (adapter.check_shipment, ({"awb": "A"}, "A")),
    (adapter.check_shipment, ([], "A")),
    (adapter.parse_ndr_page, ({"data": {}, "next_page": None},)),
    (adapter.parse_ndr_page, ({"data": [1], "next_page": None},)),
    (adapter.parse_ndr_page, ({"data": [], "next_page": "2"},)),
    (adapter.parse_pincode, ({"valid": True},)),
])
def test_shape_errors(fn, args):
    with pytest.raises(adapter.ShapeError):
        fn(*args)


def test_guard_helpers_tolerate_non_dict_entries():
    odd = {"awb": "A", "next_attempt": "x", "address": None, "timeline": ["junk", {"event": "DELIVERY_FAILED", "at": "2026-12-21T00:00:00Z"}]}
    assert adapter.existing_reattempt(odd) is None
    assert adapter.write_landed("reattempt", {"date": "2026-12-22", "slot": "morning"}, odd) is False
    assert adapter.write_landed("address", {"line1": "x", "pincode": "1"}, odd) is False


def test_mock_replay_409_has_its_own_code(mock_tms, monkeypatch):
    srv, http, h, key = _mock_tenant(mock_tms)
    monkeypatch.setattr(srv, "FORCE_REPLAY_409", True)
    awb = http.post("/v1/sandbox/ndr", json={"reason_code": "CUSTOMER_REFUSED", "language": "en", "customer_name": "X"}, headers=h).json()["awb"]
    hk = {**h, "Idempotency-Key": "k"}
    assert http.post(f"/v1/shipments/{awb}/rto", json={"reason": "r"}, headers=hk).status_code == 200
    r = http.post(f"/v1/shipments/{awb}/rto", json={"reason": "r"}, headers=hk)
    assert r.status_code == 409 and r.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    rto_conflict = http.post(f"/v1/shipments/{awb}/reattempt", json={"date": _day(1), "slot": "morning"}, headers=h)
    assert rto_conflict.status_code == 409 and rto_conflict.json()["error"]["code"] == "CONFLICT"


def _day(offset: int) -> str:
    from tests.conftest import next_valid_day

    return next_valid_day(offset)
