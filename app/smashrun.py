"""Smashrun: the fallback when a Garmin sync fails. Runs only (no HRV, sleep, steps or FIT files).

Reads SMASHRUN_TOKEN from the environment. GET /v1/my/activities/search (fromDate in local unix seconds) for
run summaries, then for each new run GET /v1/my/activities/{id} (laps) and /splits/km, stored once in
run_details in the same cumulative shape the Garmin FIT gives. A run Garmin already holds (same day, distance
within `garmin_sync._close`) is skipped, so the fallback never doubles a run; when Garmin works again its runs
replace these rows (`garmin_sync._replace_smashrun`). A personal token comes from Smashrun's API Explorer with
client id "client" and lasts about 60 days; user tokens allow 250 requests an hour.
"""
import json
import os
import time
from datetime import date, datetime

import httpx

from . import db
from .garmin_sync import _close

BASE = "https://api.smashrun.com/v1"
MAX_DETAILS_PER_SYNC = 40  # two calls each; keeps a sync well inside 250 requests an hour
MAX_PAGES = 20
TIMEOUT = 20  # seconds per request
QUICK = {"max_details": 4, "timeout": 8}  # sync on open: the page waits
TOKEN_REJECTED = ("Smashrun rejected the token (401). Generate a fresh one in its API Explorer and set "
                  "SMASHRUN_TOKEN.")


class SyncError(Exception):
    pass


def _get(client, url, headers, params=None):
    r = client.get(url, headers=headers, params=params)
    if r.status_code == 401:
        raise SyncError(TOKEN_REJECTED)
    return r


def _garmin_has(c, day: str, km: float) -> bool:
    return any(_close(km, r["km"]) for r in c.execute(
        "SELECT km FROM activities WHERE date = ? AND id IN (SELECT id FROM run_source)", (day,)))


def _fetch_details(client, headers, ids: list[int], limit: int) -> None:
    """Km splits and laps for runs that don't have them yet, newest first. A run that fails is retried next sync."""
    have = db.run_details(ids)
    for i in sorted((i for i in set(ids) if i not in have), reverse=True)[:limit]:
        detail = _get(client, f"{BASE}/my/activities/{i}", headers)
        splits = _get(client, f"{BASE}/my/activities/{i}/splits/km", headers)
        if detail.status_code >= 400 or splits.status_code >= 400:
            continue
        with db.conn() as c:
            c.execute("INSERT OR REPLACE INTO run_details(id, splits, laps) VALUES (?,?,?)",
                      (i, json.dumps(splits.json()), json.dumps(detail.json().get("laps") or [])))


def sync(since: date, max_details: int = MAX_DETAILS_PER_SYNC, timeout: float = TIMEOUT) -> int:
    """Save runs from `since` on that Garmin doesn't already hold; returns how many. Sets `last_sync`."""
    token = os.environ.get("SMASHRUN_TOKEN", "").strip()
    if not token:
        raise SyncError("SMASHRUN_TOKEN is not set.")
    from_ts = int(time.mktime(datetime(since.year, since.month, since.day).timetuple()))
    headers = {"Authorization": f"Bearer {token}"}
    ids: list[int] = []
    with httpx.Client(timeout=timeout) as client:
        for page in range(MAX_PAGES):
            r = _get(client, f"{BASE}/my/activities/search", headers,
                     {"fromDate": from_ts, "count": 100, "page": page})
            if r.status_code >= 400:
                raise SyncError(f"Smashrun returned {r.status_code}: {r.text[:200]}")
            rows = r.json()
            if not rows:
                break
            with db.conn() as c:
                for a in rows:
                    km = float(a.get("distance") or 0)
                    day = str(a.get("startDateTimeLocal") or a.get("startDateTimeUtc") or "")[:10]
                    if km <= 0 or a.get("activityId") is None or len(day) < 10 or _garmin_has(c, day, km):
                        continue
                    hr = a.get("heartRateAverage")
                    c.execute("INSERT OR REPLACE INTO activities(id, date, km, seconds, avg_hr) VALUES (?,?,?,?,?)",
                              (int(a["activityId"]), day, km, int(a.get("duration") or 0), round(hr) if hr else None))
                    ids.append(int(a["activityId"]))
        _fetch_details(client, headers, ids, max_details)
    db.set_meta("last_sync", datetime.now().isoformat(timespec="seconds"))  # weeks before this are known
    return len(ids)
