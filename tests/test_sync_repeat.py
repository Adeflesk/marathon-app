"""Syncing again with the same Garmin data never duplicates or rewrites what is stored. Runs and steps are
complete after one sync. FIT files (newest few per sync) and resting HR (capped calls per sync) fill in over several
syncs; once they are complete, a sync changes nothing."""
import io
import zipfile
from datetime import date, timedelta

import httpx
import pytest

from app import db, garmin_sync

REAL_CLIENT = httpx.Client
TODAY = date.today()
DAYS = [(TODAY - timedelta(days=i)).isoformat() for i in range(10, -1, -1)]  # oldest first, today last
CHANGES = {"last_sync"}  # meta keys a sync is meant to move on every run


def _zip(i):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(f"{i}_ACTIVITY.fit", b"FIT" + str(i).encode())
    return buf.getvalue()


def _details(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        i = int(z.namelist()[0].split("_")[0])
    return {"splits": [{"distance": float(k), "seconds": 300 * k + i % 7, "heartRate": 140, "cadence": 170,
                        "stepLength": 1.0, "contact": 250} for k in (1, 2, 3)], "laps": []}


RUNS = [{"activityId": 100 + n, "startTimeLocal": f"{d} 07:00:00", "distance": 8000 + 500 * n, "duration": 2900.4,
         "averageHR": 141.6, "steps": 7000 + n, "activityType": {"typeId": 1, "typeKey": "running"}}
        for n, d in enumerate(DAYS[::2])]


def handler(req):
    p, q = req.url.path, dict(req.url.params)
    if "token" in p:
        return httpx.Response(200, json={"access_token": "t", "expires_in": 86400})
    if p.endswith("/search/activities"):
        start, limit = int(q["start"]), int(q["limit"])
        return httpx.Response(200, json=RUNS[start:start + limit])
    if p.startswith("/download-service/files/activity/"):
        return httpx.Response(200, content=_zip(int(p.rsplit("/", 1)[1])))
    if p.startswith("/hrv-service/hrv/daily/"):
        return httpx.Response(200, json={"hrvSummaries": [
            {"calendarDate": d, "lastNightAvg": 40 + i % 5, "weeklyAvg": 41,
             "baseline": {"balancedLow": 34, "balancedUpper": 47}} for i, d in enumerate(DAYS)]})
    if p == "/sleep-service/sleep/dailySleepSummariesByDate":
        return httpx.Response(200, json=[{"calendarDate": d, "sleepTimeSeconds": 25000 + i,
                                          "sleepScores": {"overall": {"value": 70}}, "avgSleepStress": 18}
                                         for i, d in enumerate(DAYS)])
    if p.startswith("/weight-service/weight/range/"):
        return httpx.Response(200, json={"dailyWeightSummaries": [
            {"summaryDate": d, "latestWeight": {"weight": 76000.0}} for d in DAYS[::3]]})
    if p.startswith("/usersummary-service/stats/steps/daily/"):
        s, e = p.rsplit("/", 2)[1:]
        return httpx.Response(200, json=[{"calendarDate": d, "totalSteps": 15000 + i, "stepGoal": 8000}
                                         for i, d in enumerate(DAYS) if s <= d <= e])
    if p == "/wellness-service/wellness/dailyHeartRate":
        return httpx.Response(200, json={"calendarDate": q["date"], "restingHeartRate": 50})
    return httpx.Response(404)


@pytest.fixture
def garmin(monkeypatch):
    monkeypatch.setenv("GARMIN_API_KEY", "k")
    monkeypatch.setattr(garmin_sync.fitfile, "details", _details)
    monkeypatch.setattr(garmin_sync.httpx, "Client",
                        lambda timeout: REAL_CLIENT(transport=httpx.MockTransport(handler), timeout=timeout))
    db.init()
    with db.conn() as c:
        tables = [t for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        for t in tables:
            c.execute(f"DELETE FROM {t}")
        # a run from before Garmin (Smashrun) that the matching Garmin run replaces, with its splits
        c.execute("INSERT INTO activities (id, date, km, seconds, avg_hr) VALUES (1, ?, 8.0, 2900, 140)", (DAYS[0],))
        c.execute("INSERT INTO run_details (id, splits, laps) VALUES (1, '[]', '[]')")


def state():
    """Every table's rows, in a fixed order, minus the meta keys a sync always rewrites."""
    with db.conn() as c:
        tables = sorted(t for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'"))
        out = {t: sorted(tuple(r) for r in c.execute(f"SELECT * FROM {t}")) for t in tables}
    out["meta"] = [r for r in out["meta"] if r[0] not in CHANGES]
    return out


def settle(kind, since, limit=15):
    """Sync until a sync changes nothing; returns the settled state (fails if it never settles)."""
    before = state()
    for _ in range(limit):
        garmin_sync.sync(since, **kind)
        after = state()
        if after == before:
            return after
        before = after
    pytest.fail(f"still changing after {limit} syncs")


UNCAPPED = ("activities", "run_source", "run_steps", "steps")  # complete after one sync


@pytest.mark.parametrize("kind", [{}, garmin_sync.QUICK], ids=["full", "quick"])
def test_second_sync_leaves_runs_and_steps_as_they_were(garmin, kind):
    since = date.fromisoformat(DAYS[0])
    garmin_sync.sync(since, **kind)
    once = state()
    assert len(once["activities"]) == len(RUNS)  # the Smashrun row was replaced, not kept alongside
    assert once["wellness"] and once["steps"] and once["run_steps"] and once["run_files"]
    garmin_sync.sync(since, **kind)
    twice = state()
    assert {t: twice[t] for t in UNCAPPED} == {t: once[t] for t in UNCAPPED}
    assert set(once["run_files"]) <= set(twice["run_files"])  # files only added, never replaced


@pytest.mark.parametrize("kind", [{}, garmin_sync.QUICK], ids=["full", "quick"])
def test_syncs_settle_and_then_change_nothing(garmin, kind):
    since = date.fromisoformat(DAYS[0])
    settled = settle(kind, since)
    garmin_sync.sync(since, **kind)
    assert state() == settled


def test_full_and_quick_syncs_settle_to_the_same_state(garmin):
    since = date.fromisoformat(DAYS[0])
    settled = settle({}, since)
    garmin_sync.sync(since, **garmin_sync.QUICK)
    garmin_sync.sync(since)
    assert state() == settled


def test_a_fit_backfill_cant_read_is_tried_once_not_every_sync(garmin, monkeypatch):
    """A stored FIT the decoder fails on is recorded once, then left alone: it doesn't come round every Sync,
    nor hold up the older runs behind it."""
    def no_cadence(data):
        d = _details(data)
        return {**d, "splits": [{k: v for k, v in s.items() if k not in ("cadence", "stepLength", "contact")}
                                for s in d["splits"]]}

    def unreadable(data):
        raise ValueError("corrupt")
    monkeypatch.setattr(garmin_sync.fitfile, "details", no_cadence)  # as stored before splits carried cadence
    monkeypatch.setattr(garmin_sync.fitfile, "details_from_fit", unreadable)
    since = date.fromisoformat(DAYS[0])
    garmin_sync.sync(since, backfill=0)
    for _ in range(3):
        garmin_sync.sync(since)
    import json
    failures = json.loads(db.get_meta(garmin_sync.FIT_FAILURES))
    assert failures["count"] == len(RUNS)  # each run tried once, over two Syncs of 4
    once = state()
    garmin_sync.sync(since)
    assert state() == once
