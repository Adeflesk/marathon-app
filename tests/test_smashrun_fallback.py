"""Smashrun as the fallback when Garmin fails: runs only, never a run Garmin already holds."""
from datetime import date

import httpx
import pytest

from app import db, garmin_api, garmin_sync, main, smashrun

REAL_CLIENT = httpx.Client
RUNS = [{"activityId": 11, "startDateTimeLocal": "2026-12-01T07:00:00+00:00", "distance": 6.0, "duration": 2400,
         "heartRateAverage": 140},
        {"activityId": 12, "startDateTimeLocal": "2026-12-03T07:00:00+00:00", "distance": 7.5, "duration": 2700,
         "heartRateAverage": 150}]


def _activities():
    with db.conn() as c:
        return [dict(r) for r in c.execute("SELECT id FROM activities")]


def _clear():
    db.init()
    with db.conn() as c:
        for table in ("activities", "run_details", "run_source", "meta"):
            c.execute(f"DELETE FROM {table}")


@pytest.fixture
def fake_smashrun(monkeypatch):
    calls = []

    def handler(req):
        path = req.url.path
        calls.append(path)
        if path.endswith("/activities/search"):
            return httpx.Response(200, json=RUNS if req.url.params["page"] == "0" else [])
        if path.endswith("/splits/km"):
            return httpx.Response(200, json=[{"distance": 1.0, "seconds": 400, "heartRate": 140}])
        return httpx.Response(200, json={"laps": [{"lapType": "general", "endDuration": 600, "endDistance": 1.5}]})

    monkeypatch.setattr(smashrun.httpx, "Client", lambda **kw: REAL_CLIENT(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setenv("SMASHRUN_TOKEN", "fake")
    _clear()
    yield calls
    _clear()


def garmin_down(monkeypatch, why="Garmin token exchange returned 500: "):
    def fail(*a, **kw):
        raise garmin_api.SyncError(why)
    monkeypatch.setattr(garmin_sync, "sync", fail)


def test_sync_stores_runs_with_splits_and_laps(fake_smashrun):
    assert smashrun.sync(date(2026, 11, 1)) == 2
    assert {a["id"] for a in _activities()} == {11, 12}
    details = db.run_details([11, 12])
    assert details[12]["splits"][0]["seconds"] == 400 and details[12]["laps"][0]["endDistance"] == 1.5
    assert db.get_meta("last_sync")


def test_a_run_garmin_already_has_is_skipped(fake_smashrun):
    with db.conn() as c:  # Garmin's copy of the 1 Dec run, a touch longer
        c.execute("INSERT INTO activities (id, date, km, seconds, avg_hr) VALUES (900, '2026-12-01', 6.05, 2400, 141)")
        c.execute("INSERT INTO run_source (id, source) VALUES (900, 'garmin')")
    assert smashrun.sync(date(2026, 11, 1)) == 1
    assert sorted(a["id"] for a in _activities()) == [12, 900]
    assert not any(p.endswith("/11") or "/11/" in p for p in fake_smashrun)


def test_garmin_takes_over_a_smashrun_run_once_it_works_again(fake_smashrun):
    smashrun.sync(date(2026, 11, 1))
    with db.conn() as c:
        c.execute("INSERT INTO activities (id, date, km, seconds, avg_hr) VALUES (900, '2026-12-03', 7.5, 2700, 150)")
        c.execute("INSERT INTO run_source (id, source) VALUES (900, 'garmin')")
        garmin_sync._replace_smashrun(c, [(900, "2026-12-03", 7.5)])
    assert sorted(a["id"] for a in _activities()) == [11, 900]
    smashrun.sync(date(2026, 11, 1))  # a later fallback doesn't bring the 3 Dec run back
    assert sorted(a["id"] for a in _activities()) == [11, 900]


def test_run_sync_falls_back_to_smashrun_when_garmin_fails(fake_smashrun, monkeypatch):
    garmin_down(monkeypatch)
    msg = main.run_sync()
    assert msg == ("Garmin failed (Garmin token exchange returned 500), so 2 runs came from Smashrun. "
                   "HRV, sleep and run cadence wait for Garmin.")
    assert {a["id"] for a in _activities()} == {11, 12}


def test_both_failing_says_both(fake_smashrun, monkeypatch):
    garmin_down(monkeypatch)
    monkeypatch.setattr(smashrun, "sync", lambda *a, **kw: (_ for _ in ()).throw(smashrun.SyncError("Smashrun rejected the token (401).")))
    assert main.run_sync() == ("Sync failed: Garmin token exchange returned 500. "
                               "Smashrun too: Smashrun rejected the token (401).")


def test_no_smashrun_token_keeps_the_garmin_message(monkeypatch):
    garmin_down(monkeypatch)
    assert main.run_sync() == "Sync failed: Garmin token exchange returned 500: "


def test_a_long_garmin_error_is_cut_to_its_reason(fake_smashrun, monkeypatch):
    garmin_down(monkeypatch, "Garmin returned 503: <html><body>Service Unavailable</body></html>")
    assert main.run_sync().startswith("Garmin failed (Garmin returned 503), so 2 runs came from Smashrun.")
