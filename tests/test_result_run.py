"""A run that matches a logged result is shown as the result, never reviewed as the planned easy run."""
import json
from datetime import date

from fastapi.testclient import TestClient

from app import db, main, view
from tests.test_view_pure import day, facts, splits

RESULT = [{"date": "2026-12-05", "km": 5.0, "seconds": 1610}]


def saturday(actual, details, results=RESULT, t=date(2026, 12, 8)):
    _, weeks = view.build_view(facts(actual=actual, details=details, results=results), t)
    return next(x for w in weeks for x in w["workouts"] if x["date"] == date.fromisoformat(next(iter(actual))))


def test_result_run_is_not_reviewed_as_easy():
    sat = saturday({"2026-12-05": day((1, 5.0, 1626), (2, 4.5, 1918))}, {1: splits(5, 325), 2: splits(4, 426)})
    assert sat["review"]["headline"].startswith("Easy at 7:06")
    assert sat["result_run"] == {"km": 5.0, "seconds": 1626}
    assert sat["actual_km"] == 9.5  # both runs count


def test_only_run_is_the_result():
    sat = saturday({"2026-12-05": day((1, 5.0, 1626))}, {1: splits(5, 325)})
    assert sat["review"] is None and sat["result_run"] == {"km": 5.0, "seconds": 1626}


def test_no_result_reviews_the_longest_run_as_before():
    sat = saturday({"2026-12-05": day((1, 5.0, 1626), (2, 4.5, 1918))}, {1: splits(5, 325), 2: splits(4, 426)},
                   results=[])
    assert sat["review"]["headline"].startswith("5:25/km is quicker than easy") and sat.get("result_run") is None


def test_parkrun_day_reviews_the_5k():
    p = saturday({"2027-01-02": day((1, 5.0, 1591), (2, 6.0, 2600))}, {1: splits(5, 318), 2: splits(6, 433)},
                 results=[], t=date(2027, 1, 3))
    assert p["type"] == "parkrun" and p["review"]["five_k"] == 1591


def test_actual_by_date_lists_every_run():
    db.init()
    with db.conn() as c:
        c.execute("DELETE FROM activities")
        c.execute("INSERT INTO activities VALUES (1, '2026-12-05', 5.0, 1626, 158)")
        c.execute("INSERT INTO activities VALUES (2, '2026-12-05', 4.5, 1918, 129)")
    d = db.actual_by_date()["2026-12-05"]
    assert [r["id"] for r in d["runs"]] == [1, 2] and d["main"]["id"] == 1
    with db.conn() as c:
        c.execute("DELETE FROM activities")


def test_page_shows_the_result_line(monkeypatch):
    db.init()
    with db.conn() as c:
        for tbl in ("activities", "run_details", "results"):
            c.execute(f"DELETE FROM {tbl}")
        c.execute("INSERT INTO activities VALUES (1, '2026-12-05', 5.0, 1626, 158)")
        c.execute("INSERT INTO activities VALUES (2, '2026-12-05', 4.5, 1918, 129)")
        for rid, km, pace in ((1, 5, 325), (2, 4, 426)):
            c.execute("INSERT INTO run_details VALUES (?, ?, ?)", (rid, json.dumps(splits(km, pace)["splits"]), "[]"))
    db.save_result("2026-12-05", 5.0, 1610)
    monkeypatch.setattr(main, "today", lambda: date(2026, 12, 6))
    try:
        with TestClient(main.app) as client:
            page = client.get("/").text
        assert "5 km in 27:06, logged as a result." in page and "Easy at 7:06" in page
    finally:
        with db.conn() as c:
            for tbl in ("activities", "run_details", "results"):
                c.execute(f"DELETE FROM {tbl}")


def test_page_offers_the_parkrun_time(monkeypatch):
    db.init()
    with db.conn() as c:
        for tbl in ("activities", "run_details", "results"):
            c.execute(f"DELETE FROM {tbl}")
        c.execute("INSERT INTO activities VALUES (1, '2027-01-02', 5.0, 1580, 165)")
        c.execute("INSERT INTO run_details VALUES (1, ?, '[]')", (json.dumps(splits(5, 316)["splits"]),))
    monkeypatch.setattr(main, "today", lambda: date(2027, 1, 3))
    try:
        with TestClient(main.app) as client:
            page = client.get("/").text
        assert "Log 26:20 as a result" in page and 'name="time" value="26:20"' in page
    finally:
        with db.conn() as c:
            for tbl in ("activities", "run_details"):
                c.execute(f"DELETE FROM {tbl}")


def test_recovery_reads_the_reviewed_run_not_the_result():
    f = facts(actual={"2026-12-05": day((1, 5.0, 1626), (2, 4.5, 1918))}, details={1: splits(5, 325), 2: splits(4, 426)},
              results=RESULT)
    s, weeks = view.build_view(f, date(2026, 12, 8))
    run = next(r for r in view.recovery_runs(weeks, f, s) if r["date"] == date(2026, 12, 5))
    assert {round(sp["pace"]) for sp in run["splits"]} == {426}


def test_details_are_loaded_only_for_runs_that_can_be_reviewed():
    db.init()
    with db.conn() as c:
        for tbl in ("activities", "run_details", "results"):
            c.execute(f"DELETE FROM {tbl}")
        rows = [(1, "2026-12-01", 6.0), (2, "2026-12-01", 3.0),  # a plain two-run day: only the longest
                (3, "2026-12-05", 5.0), (4, "2026-12-05", 4.5),  # a result day: both
                (5, "2027-01-02", 6.0), (6, "2027-01-02", 5.0)]  # a parkrun date: both
        for rid, d, km in rows:
            c.execute("INSERT INTO activities VALUES (?, ?, ?, ?, 140)", (rid, d, km, int(km * 400)))
            c.execute("INSERT INTO run_details VALUES (?, ?, '[]')", (rid, json.dumps(splits(int(km), 400)["splits"])))
    db.save_result("2026-12-05", 5.0, 1610)
    try:
        assert set(view.load_facts().details) == {1, 3, 4, 5, 6}
    finally:
        with db.conn() as c:
            for tbl in ("activities", "run_details", "results"):
                c.execute(f"DELETE FROM {tbl}")
