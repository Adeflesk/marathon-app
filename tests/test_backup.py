import sqlite3

from fastapi.testclient import TestClient

from app import db, main


def test_backup_downloads_a_readable_copy(tmp_path):
    db.init()
    db.toggle_snack("2026-10-22", "backup_probe")
    try:
        with TestClient(main.app) as c:
            r = c.get("/backup.db")
        assert r.status_code == 200
        assert "attachment" in r.headers["content-disposition"]
        copy = tmp_path / "copy.db"
        copy.write_bytes(r.content)
        rows = sqlite3.connect(copy).execute(
            "SELECT item FROM snack_logs WHERE item = 'backup_probe'"
        ).fetchall()
        assert rows == [("backup_probe",)]
    finally:
        db.toggle_snack("2026-10-22", "backup_probe")


def test_backup_leaves_out_the_garmin_token_and_its_temp_file(tmp_path, monkeypatch):
    import tempfile

    db.init()
    db.set_meta("garmin_token", "secret-token")
    db.set_meta("garmin_token_exp", "1999999999")
    db.set_meta("backup_probe", "kept")
    made = []
    real = tempfile.mkstemp
    monkeypatch.setattr(tempfile, "mkstemp", lambda *a, **k: made.append(real(*a, **k)) or made[-1])
    try:
        with TestClient(main.app) as c:
            r = c.get("/backup.db")
        assert r.status_code == 200
        copy = tmp_path / "copy.db"
        copy.write_bytes(r.content)
        keys = {k for (k,) in sqlite3.connect(copy).execute("SELECT key FROM meta")}
        assert "backup_probe" in keys and not keys & {"garmin_token", "garmin_token_exp"}
        assert b"secret-token" not in r.content  # not left behind in a free page either
        assert db.get_meta("garmin_token") == "secret-token"  # the live database keeps it
        assert made and all(not __import__("os").path.exists(p) for _, p in made)  # removed after sending
    finally:
        with db.conn() as c:
            c.execute("DELETE FROM meta WHERE key IN ('garmin_token', 'garmin_token_exp', 'backup_probe')")


# --- restoring a backup ---

DATES = {"date", "start", "new_date", "created"}
TEXT = {"splits": "[]", "laps": "[]", "raw": "{}", "goal_time": "3:45:00", "session": "run", "kind": "trim",
        "source": "garmin", "exercise": "box_squat", "test": "single_leg_hop", "item": "calf_raise",
        "reps": "[8, 8]", "rating": "right", "level": "", "note": "probe", "value": "probe", "key": "probe"}


def _row(cols):
    """A plausible value for each column: dates as dates, JSON as JSON, numbers as numbers."""
    out = []
    for _, name, kind, *_ in cols:
        if name in DATES:
            out.append("2026-11-10")
        elif kind == "BLOB":
            out.append(b"FIT")
        elif kind == "INTEGER":
            out.append(1)
        elif kind == "REAL":
            out.append(1.0)
        else:
            out.append(TEXT.get(name, "probe"))
    return out


def _tables(path):
    with sqlite3.connect(path) as c:
        names = sorted(t for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'"))
        return {t: sorted(c.execute(f"SELECT * FROM {t}").fetchall()) for t in names}


def test_backup_restores_every_table_into_a_working_app(tmp_path, monkeypatch):
    """A row in every table (read from the schema, so a new table is covered too) survives backup and restore,
    the restored file is all the app needs, and the token stays behind."""
    live = tmp_path / "live" / "marathon.db"
    monkeypatch.setattr(db, "DB_PATH", str(live))
    db.init()
    with db.conn() as c:
        tables = [t for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        for t in tables:
            cols = c.execute(f"PRAGMA table_info({t})").fetchall()
            c.execute(f"INSERT INTO {t} VALUES ({','.join('?' * len(cols))})", _row(cols))
    db.set_meta("garmin_token", "secret-token")
    db.set_meta("garmin_token_exp", "1999999999")
    want = _tables(live)
    want["meta"] = [r for r in want["meta"] if r[0] not in db.SECRET_META]
    assert all(want[t] for t in tables)  # every table really has a row

    with TestClient(main.app) as c:
        backup = c.get("/backup.db").content

    # restore as on the Fly volume: the file put in place of a database that is gone, then the app started
    restored = tmp_path / "restored" / "marathon.db"
    restored.parent.mkdir()
    restored.write_bytes(backup)
    monkeypatch.setattr(db, "DB_PATH", str(restored))
    with TestClient(main.app) as c:  # startup runs db.init() over the restored file
        pages = {p: c.get(p).status_code for p in ("/", "/plan", "/progress", "/strength", "/race")}
    assert _tables(restored) == want
    assert pages == {p: 200 for p in pages}
    assert db.get_meta("garmin_token") is None
