import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

DB_PATH = os.environ.get("DB_PATH", str(Path(__file__).resolve().parent.parent / "data" / "marathon.db"))


@contextmanager
def conn() -> Iterator[sqlite3.Connection]:
    """A connection that commits on success, rolls back on error, and is always closed.

    (`with sqlite3.connect()` alone commits but leaves the connection open.)
    """
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    try:
        with c:
            yield c
    finally:
        c.close()


SECRET_META = ("garmin_token", "garmin_token_exp")  # left out of a backup


def backup_file() -> str:
    """A consistent snapshot of the whole database in a temp SQLite file (the caller removes it), without the
    cached Garmin access token. Vacuumed, so the deleted rows don't linger in free pages."""
    import tempfile

    fd, target = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        src = sqlite3.connect(DB_PATH)
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)
            dst.execute(f"DELETE FROM meta WHERE key IN ({','.join('?' * len(SECRET_META))})", SECRET_META)
            dst.commit()
            dst.execute("VACUUM")
        finally:
            dst.close()
            src.close()
    except BaseException:
        os.remove(target)
        raise
    return target


def init() -> None:
    with conn() as c:
        # WAL lets a page read while a sync writes; the setting stays with the database file
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS activities (
                id INTEGER PRIMARY KEY,
                date TEXT NOT NULL,
                km REAL NOT NULL,
                seconds INTEGER NOT NULL,
                avg_hr INTEGER
            );
            CREATE INDEX IF NOT EXISTS idx_act_date ON activities(date);
            CREATE TABLE IF NOT EXISTS run_details (
                id INTEGER PRIMARY KEY,
                splits TEXT NOT NULL,
                laps TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS run_files (
                id INTEGER PRIMARY KEY,
                fit BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS run_source (
                id INTEGER PRIMARY KEY,
                source TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS run_steps (
                id INTEGER PRIMARY KEY,
                steps INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS steps (
                date TEXT PRIMARY KEY,
                total INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS checkins (
                week INTEGER PRIMARY KEY,
                feel INTEGER NOT NULL,
                pain INTEGER NOT NULL,
                note TEXT DEFAULT '',
                created TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS strength_logs (
                date TEXT NOT NULL,
                exercise TEXT NOT NULL,
                weight_kg REAL,
                level TEXT,
                rung INTEGER DEFAULT 0,
                reps TEXT,
                target_reps INTEGER,
                rating TEXT,
                ankle_pain INTEGER,
                created TEXT,
                PRIMARY KEY (date, exercise)
            );
            CREATE TABLE IF NOT EXISTS snack_logs (
                date TEXT NOT NULL,
                item TEXT NOT NULL,
                PRIMARY KEY (date, item)
            );
            CREATE TABLE IF NOT EXISTS ankle_tests (
                date TEXT NOT NULL,
                test TEXT NOT NULL,
                injured REAL NOT NULL,
                other REAL,
                PRIMARY KEY (date, test)
            );
            CREATE TABLE IF NOT EXISTS ankle_checks (
                date TEXT PRIMARY KEY,
                worse INTEGER NOT NULL,
                note TEXT DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS results (
                date TEXT PRIMARY KEY,
                km REAL NOT NULL,
                seconds INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS goals (
                id INTEGER PRIMARY KEY,
                date TEXT NOT NULL,
                goal_time TEXT NOT NULL,
                created TEXT
            );
            CREATE TABLE IF NOT EXISTS fuel_logs (
                date TEXT PRIMARY KEY,
                created TEXT
            );
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT
            );
            CREATE TABLE IF NOT EXISTS wellness (
                date TEXT PRIMARY KEY,
                hrv_night REAL, hrv_week_avg REAL, hrv_low REAL, hrv_high REAL,
                rhr INTEGER, sleep_s INTEGER, sleep_score INTEGER, stress_avg INTEGER, weight_kg REAL,
                raw TEXT
            );
            CREATE TABLE IF NOT EXISTS moves (
                date TEXT NOT NULL,
                session TEXT NOT NULL,
                new_date TEXT,
                created TEXT,
                PRIMARY KEY (date, session)
            );
            CREATE TABLE IF NOT EXISTS recovery_trims (
                date TEXT NOT NULL,
                kind TEXT NOT NULL,
                start TEXT NOT NULL,
                created TEXT,
                PRIMARY KEY (date, kind)
            );
            """
        )


def actual_by_date() -> dict[str, dict]:
    """Synced runs summed by ISO date: {"km", "seconds", "hr": [avg HRs], "main": the day's longest run,
    "runs": every run, longest first, as {"id", "km", "seconds"}}."""
    out: dict[str, dict] = {}
    with conn() as c:
        for r in c.execute("SELECT id, date, km, seconds, avg_hr FROM activities"):
            d = out.setdefault(r["date"], {"km": 0.0, "seconds": 0, "hr": [], "main": None, "runs": []})
            d["km"] += r["km"]
            d["seconds"] += r["seconds"]
            if r["avg_hr"]:
                d["hr"].append(r["avg_hr"])
            if d["main"] is None or r["km"] > d["main"]["km"]:  # the day's longest run gets the review
                d["main"] = {"id": r["id"], "km": r["km"], "seconds": r["seconds"]}
            d["runs"].append({"id": r["id"], "km": r["km"], "seconds": r["seconds"]})
    for d in out.values():
        d["runs"].sort(key=lambda r: -r["km"])
    return out


def steps() -> list[dict]:
    """Garmin's daily step totals, oldest first: {"date", "total", "run"}. `run` is the steps of that day's runs
    (0 with none), worked out on every read so a run added or replaced later counts; None when one of the day's
    runs has no step count yet."""
    with conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT s.date, s.total, CASE WHEN COUNT(a.id) > COUNT(rs.id) THEN NULL "
            "ELSE COALESCE(SUM(rs.steps), 0) END AS run "
            "FROM steps s LEFT JOIN activities a ON a.date = s.date LEFT JOIN run_steps rs ON rs.id = a.id "
            "GROUP BY s.date ORDER BY s.date")]


def wellness() -> list[dict]:
    """Daily wellness rows (HRV, resting HR, sleep, stress, weight), oldest first, without `raw`. NULL = missing."""
    with conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT date, hrv_night, hrv_week_avg, hrv_low, hrv_high, rhr, sleep_s, sleep_score, stress_avg, "
            "weight_kg FROM wellness ORDER BY date")]


def checkins() -> dict[int, dict]:
    """Weekly check-ins by week number."""
    with conn() as c:
        return {r["week"]: dict(r) for r in c.execute("SELECT * FROM checkins")}


def run_details(ids: list[int]) -> dict[int, dict]:
    """Stored km splits and laps by activity id: {id: {"splits": [...], "laps": [...]}}."""
    if not ids:
        return {}
    with conn() as c:
        rows = c.execute(f"SELECT id, splits, laps FROM run_details WHERE id IN ({','.join('?' * len(ids))})", ids)
        return {r["id"]: {"splits": json.loads(r["splits"]), "laps": json.loads(r["laps"])} for r in rows}


def save_log(row: dict) -> None:
    """Insert or replace one exercise log; `reps` is a list stored as JSON."""
    with conn() as c:
        c.execute(
            "INSERT OR REPLACE INTO strength_logs (date, exercise, weight_kg, level, rung, reps, target_reps,"
            " rating, ankle_pain, created) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (row["date"], row["exercise"], row.get("weight_kg"), row.get("level"), row.get("rung", 0),
             json.dumps(row.get("reps", [])), row.get("target_reps"), row.get("rating"),
             row.get("ankle_pain"), row.get("created")),
        )


def logs(exercise: str | None = None) -> list[dict]:
    """Strength logs, newest first, optionally for one exercise."""
    sql, args = "SELECT * FROM strength_logs", ()
    if exercise is not None:
        sql, args = sql + " WHERE exercise = ?", (exercise,)
    with conn() as c:
        rows = c.execute(sql + " ORDER BY date DESC, exercise", args).fetchall()
    return [{**dict(r), "reps": json.loads(r["reps"] or "[]")} for r in rows]


def toggle_snack(day: str, item: str) -> None:
    with conn() as c:
        if c.execute("DELETE FROM snack_logs WHERE date = ? AND item = ?", (day, item)).rowcount == 0:
            c.execute("INSERT INTO snack_logs (date, item) VALUES (?, ?)", (day, item))


def snacks() -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT date, item FROM snack_logs ORDER BY date, item")]


def save_test(day: str, test: str, injured: float, other: float | None) -> None:
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO ankle_tests (date, test, injured, other) VALUES (?,?,?,?)",
                  (day, test, injured, other))


def tests() -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM ankle_tests ORDER BY date, test")]


def save_check(day: str, worse: bool, note: str = "") -> None:
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO ankle_checks (date, worse, note) VALUES (?,?,?)",
                  (day, int(worse), note))


def checks() -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM ankle_checks ORDER BY date")]


def save_move(day: str, session: str, new_date: str | None) -> None:
    """A session ("run", "A" or "B") planned on `day` moved to `new_date`, or skipped when it is None."""
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO moves (date, session, new_date, created) VALUES (?,?,?,?)",
                  (day, session, new_date, datetime.now().isoformat(timespec="seconds")))


def delete_move(day: str, session: str) -> None:
    with conn() as c:
        c.execute("DELETE FROM moves WHERE date = ? AND session = ?", (day, session))


def moves() -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM moves ORDER BY date, session")]


def save_result(day: str, km: float, seconds: int) -> None:
    """A race or time trial; one per day."""
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO results (date, km, seconds) VALUES (?,?,?)", (day, km, seconds))


def delete_result(day: str) -> None:
    with conn() as c:
        c.execute("DELETE FROM results WHERE date = ?", (day,))


def results() -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM results ORDER BY date")]


def set_meta(key: str, value: str) -> None:
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?,?)", (key, value))


def get_meta(key: str) -> str | None:
    with conn() as c:
        row = c.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def save_goal(day: str, goal_time: str) -> None:
    """The goal the user picked on `day` ("H:MM:SS"). The latest one is the goal."""
    with conn() as c:
        c.execute("INSERT INTO goals (date, goal_time, created) VALUES (?,?,?)",
                  (day, goal_time, datetime.now().isoformat(timespec="seconds")))


def goals() -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM goals ORDER BY id")]


def toggle_fuel(day: str) -> None:
    """Tick (or untick) "fuelled as planned" for the long run on `day`."""
    with conn() as c:
        if c.execute("DELETE FROM fuel_logs WHERE date = ?", (day,)).rowcount == 0:
            c.execute("INSERT INTO fuel_logs (date, created) VALUES (?,?)",
                      (day, datetime.now().isoformat(timespec="seconds")))


def fuel_days() -> set[str]:
    with conn() as c:
        return {r["date"] for r in c.execute("SELECT date FROM fuel_logs")}


def add_trim(day: str, kind: str, start: str) -> None:
    """The user took the recovery advice on `day`: kind "trim" (`start` to Sunday at 0.9) or "easy" (the next run
    from `start` easy). `start` is fixed here, so a run syncing later never moves the choice on."""
    with conn() as c:
        c.execute("INSERT OR IGNORE INTO recovery_trims (date, kind, start, created) VALUES (?,?,?,?)",
                  (day, kind, start, datetime.now().isoformat(timespec="seconds")))


def trims() -> list[dict]:
    """Recovery choices taken, oldest first: [{"date", "kind", "start"}]."""
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT date, kind, start FROM recovery_trims ORDER BY date, kind")]
