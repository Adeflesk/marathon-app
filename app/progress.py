"""The progress page: am I on course for the goal, and why.

Pure: callers pass what build_view() computed (weeks with reviews, guard, strength and ankle state, the
settings with the goal and the latest result). Nothing here is stored; like the plan, it's recomputed.
"""
import math
from datetime import date, timedelta
from statistics import median

from . import ankle

PACE_BAND = 15  # s/km either side of the reference pace for a split to count
MIN_SPLITS = 3  # fewer than this in a week is a gap, not a guess
DRIFT_WARN, DRIFT_BAD = 5, 10


def _to_date(weeks: list[dict]) -> list[dict]:
    return [w for w in weeks if w["is_past"] or w["is_current"]]


def fitness_trend(weeks: list[dict], ref_pace: float) -> list[dict]:
    """Per week to now: median heart rate on easy runs' km splits near `ref_pace`. Lower is fitter.

    Each run's first km is left out (warming up), as are part-km splits, quality days and long runs (their later km
    drift up at the same pace, which would read as lost fitness; drift has its own row)."""
    out = []
    for w in _to_date(weeks):
        hrs = []
        for wo in w["workouts"]:
            if wo["type"] != "easy" or "steps" in wo or not wo.get("review"):
                continue
            for sp in wo["review"]["splits"][1:]:
                if sp["km"] >= 0.9 and sp["hr"] and abs(sp["pace"] - ref_pace) <= PACE_BAND:
                    hrs.append(sp["hr"])
        out.append({"week": w["week"], "hr": median(hrs) if len(hrs) >= MIN_SPLITS else None, "n": len(hrs)})
    return out


def fitness_note(trend: list[dict]) -> str | None:
    """A line for the latest week when it has too few easy km to give a figure, else None."""
    if not trend or trend[-1]["hr"] is not None:
        return None
    last = trend[-1]
    return (f"Week {last['week']}: {last['n']} easy km near easy pace so far, not enough to count "
            f"(it needs {MIN_SPLITS}).")


CADENCE_STEADY = 3  # steps/min: the last 4 weeks' median within this of the 4 before reads as steady


def cadence_trend(weeks: list[dict], ref_pace: float) -> list[dict]:
    """Per week to now: median cadence (steps/min) and step length (m) on the splits fitness_trend uses, so pace
    doesn't move it. None for a week with too few splits carrying cadence."""
    out = []
    for w in _to_date(weeks):
        cad, stride = [], []
        for wo in w["workouts"]:
            if wo["type"] not in ("easy", "long") or "steps" in wo or not wo.get("review"):
                continue
            for sp in wo["review"]["splits"][1:]:
                if sp["km"] >= 0.9 and sp.get("cadence") and abs(sp["pace"] - ref_pace) <= PACE_BAND:
                    cad.append(sp["cadence"])
                    if sp.get("stride"):
                        stride.append(sp["stride"])
        ok = len(cad) >= MIN_SPLITS
        out.append({"week": w["week"], "cadence": median(cad) if ok else None,
                    "stride": median(stride) if ok and stride else None, "n": len(cad)})
    return out


def cadence_reading(trend: list[dict]) -> str | None:
    """"steady", "rising" or "falling": the last 4 weeks' median cadence against the 4 before (2+ weeks in each)."""
    last = [w["cadence"] for w in trend[-4:] if w["cadence"] is not None]
    before = [w["cadence"] for w in trend[-8:-4] if w["cadence"] is not None]
    if len(last) < 2 or len(before) < 2:
        return None
    diff = median(last) - median(before)
    return "steady" if abs(diff) <= CADENCE_STEADY else ("rising" if diff > 0 else "falling")


HEAVY_PCTL = 0.8  # a heavy day beats the top fifth of the user's own recent days (20k+ is their normal)
BASELINE_DAYS = 28
BASELINE_MIN = 14  # days with on-feet steps needed in the baseline before any day is called heavy
PATTERN_DAYS = 28
PATTERN_MIN = 2  # heavy days followed by ankle trouble needed before the page says anything
PATTERN_GAP = 3  # days between two trouble days for them to be separate episodes, not one bad spell
STEPS_DAYS = 56


def steps_view(steps: list[dict], checks: list[dict], logs: list[dict], t: date) -> dict:
    """Daily on-feet steps (Garmin's total less the day's runs) over 8 weeks to `t`, each marked heavy (above the
    80th percentile of the previous 28 days' on-feet steps, from 14 or more of them) and trouble (an ankle-flag
    row that day). `pattern`: heavy days in the last 28 days followed the next day by trouble, one per episode,
    when there are 2 or more; else empty. Nothing is said about cause."""
    trouble = ankle.trouble_dates(checks, logs)
    on_feet = {}
    for r in steps:  # unknown when a run has no step count yet, or Garmin's total hasn't caught up with the runs
        v = r["total"] - r["run"] if r["run"] is not None else None
        on_feet[date.fromisoformat(r["date"])] = v if v is not None and v >= 0 else None
    days = []
    for n in range(STEPS_DAYS - 1, -1, -1):
        d = t - timedelta(days=n)
        if d not in on_feet:
            continue
        v = on_feet[d]
        base = sorted(x for k in range(1, BASELINE_DAYS + 1)
                      if (x := on_feet.get(d - timedelta(days=k))) is not None)
        heavy = (v is not None and len(base) >= BASELINE_MIN
                 and v > base[math.ceil(HEAVY_PCTL * len(base)) - 1])
        days.append({"date": d, "on_feet": v, "heavy": heavy, "trouble": d in trouble})
    pattern, last = [], None
    for x in days:
        nxt = x["date"] + timedelta(days=1)
        if x["heavy"] and (t - x["date"]).days < PATTERN_DAYS and nxt in trouble:
            if last is None or (nxt - last).days >= PATTERN_GAP:
                pattern.append(x["date"])
                last = nxt
    return {"days": days, "pattern": pattern if len(pattern) >= PATTERN_MIN else []}


TREND_DAYS = 56
TREND_KEYS = ("hrv_night", "hrv_week_avg", "hrv_low", "hrv_high", "rhr", "sleep_s")


def recovery_trend(wellness: list[dict], t: date) -> list[dict]:
    """Per day with a wellness row, the last 8 weeks up to `t`: HRV (night, 7-day average, band), resting HR, sleep."""
    lo = (t - timedelta(days=TREND_DAYS - 1)).isoformat()
    return [{"date": r["date"], **{k: r.get(k) for k in TREND_KEYS}}
            for r in sorted(wellness, key=lambda r: r["date"]) if lo <= r["date"] <= t.isoformat()]


def _colour(drift: float | None) -> str:
    if drift is None:
        return "none"
    return "good" if drift < DRIFT_WARN else "warn" if drift <= DRIFT_BAD else "bad"


def long_runs(weeks: list[dict]) -> list[dict]:
    """Each long run done: its km, its drift and whether it had a marathon-pace finish."""
    out = []
    for w in weeks:
        for wo in w["workouts"]:
            if wo["type"] == "long" and wo.get("actual_km") is not None and not wo.get("skipped"):
                drift = (wo.get("review") or {}).get("drift")
                out.append({"week": w["week"], "date": wo["date"], "km": wo["actual_km"], "drift": drift,
                            "mp": bool(wo.get("mp_km")), "colour": _colour(drift),
                            "fuel": bool(wo.get("fuel")), "fuelled": bool(wo.get("fuelled"))})
    return out


def plan_bars(weeks: list[dict]) -> list[dict]:
    """Km planned (after trims) against km done, for past weeks and this one."""
    return [{"week": w["week"], "planned": w["target_km"], "done": w["actual_km"], "held": bool(w.get("guard"))}
            for w in _to_date(weeks)]


# --- the verdict and the goals that fit ---

STATES = {"on track": "on course", "within reach": "within reach", "ambitious": "stretch"}
WEEKLY_GAIN = 0.01 / 4  # about 1% faster per 4 weeks of training left
MAX_GAIN = 0.04
NEAR = 60  # goal options within a minute of each other (or the goal) are the same option


def verdict(s: dict) -> dict:
    r = s.get("result")
    return {"state": STATES[r["verdict"]] if r else "none", "predicted": r["predicted"] if r else None,
            "goal": s["goal_time"]}


def _hms(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 3600}:{(s % 3600) // 60:02d}:{s % 60:02d}"


def goal_options(predicted: float | None, goal_s: float, settings_goal_s: float, weeks_left: int) -> list[dict]:
    """Goals that fit where you are: a realistic stretch, today's prediction, and the way back to the
    settings' goal once it has been changed. Without a prediction, only the way back."""
    picks = []
    if predicted is not None:
        stretch = round(predicted * (1 - min(MAX_GAIN, WEEKLY_GAIN * weeks_left)) / 60) * 60
        today = -(-int(predicted) // 60) * 60  # rounded up to the minute
        picks = [(stretch, "stretch", f"A realistic stretch: needs the next {weeks_left} weeks done well."),
                 (today, "prediction", "What today's fitness predicts.")]
    if goal_s != settings_goal_s:
        picks.append((settings_goal_s, "back", "Your original goal."))
    out, taken = [], [goal_s]
    for seconds, kind, why in picks:
        if kind != "back" and (seconds < goal_s or any(abs(seconds - x) < NEAR for x in taken)):
            continue  # never harder than the goal you have, nor a near-copy of another option
        taken.append(seconds)
        out.append({"seconds": seconds, "time": _hms(seconds), "mp": round(seconds / 42.195), "kind": kind,
                    "why": why})
    return out


# --- why: plan, fitness, long runs, ankle ---

WINDOW = 4  # completed weeks the plan row looks back on
PLAN_OK = 0.8
PAIN_WARN = 3


def why_rows(weeks: list[dict], t: date, ref_pace: float) -> list[dict]:
    """The four reasons behind the verdict: [{key, ok, text}]. `ok` is None when there's nothing to judge yet,
    so the page shows no tick for it."""
    window = [w for w in weeks if w["is_past"]][-WINDOW:]
    done = [w for w in window if w["synced"]]  # a week no sync has covered may be missing runs
    unsynced = [w["week"] for w in window if not w["synced"]]
    if done:
        share = sum(w["actual_km"] for w in done) / (sum(w["target_km"] for w in done) or 1)
        sessions = [x for w in done for x in w.get("strength", []) if not x.get("skipped")]
        held = [w["week"] for w in done if w.get("guard")]
        span = "last week" if len(done) == 1 else f"over the last {len(done)} weeks"
        text = (f"{round(100 * share)}% of planned km {span}, "
                f"{sum(1 for x in sessions if x['done'])} of {len(sessions)} strength sessions")
        if held:
            text += ", week " + ", ".join(map(str, held)) + " held"
        if unsynced:
            text += "; week " + ", ".join(map(str, unsynced)) + " not synced yet"
        plan = {"key": "plan", "ok": share >= PLAN_OK, "text": text}
    elif unsynced:
        plan = {"key": "plan", "ok": None, "text": "not synced since last week ended: sync to see it."}
    else:
        plan = {"key": "plan", "ok": None, "text": "Nothing to judge yet: week 1 is still under way."}

    hrs = [x for x in fitness_trend(weeks, ref_pace) if x["hr"] is not None]
    if len(hrs) >= 2:
        first, last = hrs[0], hrs[-1]
        fitness = {"key": "fitness", "ok": last["hr"] <= first["hr"],
                   "text": f"heart rate at easy pace {first['hr']:g} in week {first['week']}, {last['hr']:g} now"}
    else:
        fitness = {"key": "fitness", "ok": None, "text": "not enough easy-pace splits yet for a trend"}

    recent = [r for r in long_runs(weeks) if r["drift"] is not None][-3:]
    drifted = sum(1 for r in recent if r["drift"] >= DRIFT_WARN)
    long = {"key": "long", "ok": drifted < 2 if recent else None,
            "text": (f"{drifted} of the last {len(recent)} drifted" if drifted else
                     ("the last one held steady" if len(recent) == 1 else f"the last {len(recent)} held steady")
                     if recent else "none with heart-rate data yet")}

    st = weeks[0]["ankle_state"]
    since = (t - timedelta(days=28)).isoformat()
    pains = [lg["ankle_pain"] for lg in st["logs"] if lg.get("ankle_pain") is not None and lg["date"] >= since]
    flag = st["flag_until"]
    hop = "hops not started" if st["hop_stage"] is None else f"hops at stage {st['hop_stage']}"
    text = (f"flag up until {flag.strftime('%-d %b')}" if flag else "no flag") + f", {hop}"
    if pains:
        text += f", pain {min(pains)}–{max(pains)} over 4 weeks"
    ankle = {"key": "ankle", "ok": not flag and not any(p >= PAIN_WARN for p in pains), "text": text}
    return [plan, fitness, long, ankle]



# --- ankle tests against their targets ---

ANKLE_ROWS = [("Calf raises", ("calf_raises",), "25", lambda v: v >= 25),
              ("Eyes-closed balance", ("eyes_closed_balance",), "30 s", lambda v: v >= 30),
              ("Y-balance (worst reach)", ("y_balance_ant", "y_balance_pm", "y_balance_pl"), "90%", lambda v: v >= 90)]


def ankle_table(weeks: list[dict], tests: list[dict]) -> dict:
    """Injured-side results per test week: calf raises and balance as logged, Y-balance as the worst reach in
    % of the other side."""
    def week_of(day: str) -> int | None:
        d = date.fromisoformat(day)
        return next((w["week"] for w in weeks if w["start"] <= d < w["start"] + timedelta(days=7)), None)

    by_week: dict[int, dict] = {}
    for x in sorted(tests, key=lambda r: r["date"]):
        n = week_of(x["date"])
        if n is not None:
            by_week.setdefault(n, {})[x["test"]] = x
    columns = sorted(n for n, got in by_week.items() if any(k in got for _, keys, _, _ in ANKLE_ROWS for k in keys))
    rows = []
    for name, keys, target, met in ANKLE_ROWS:
        cells = []
        for n in columns:
            got = [by_week[n].get(k) for k in keys]
            if not all(got):
                cells.append(None)
                continue
            if len(keys) == 1:
                value = got[0]["injured"]
            elif all(g.get("other") for g in got):
                value = min(round(100 * g["injured"] / g["other"], 1) for g in got)
            else:
                cells.append(None)
                continue
            cells.append({"value": value, "met": met(value)})
        rows.append({"name": name, "target": target, "cells": cells})
    return {"columns": columns, "rows": rows}


# --- weekly summaries ---

EASY_QUICK = 10  # easy runs this much quicker than easy pace, on average, get the easy-pace focus
SNACK_DAYS = 4
TYPE_NAMES = {"parkrun": "parkrun", "strides": "Strides", "fartlek": "Fartlek", "threshold": "Threshold session",
              "strength": "Strength session", "specific": "Marathon-pace session", "mp": "Marathon-pace session"}


def _pace(sec: float) -> str:
    s = int(round(sec))
    return f"{s // 60}:{s % 60:02d}"


def _in(day: str, w: dict) -> bool:
    return w["start"] <= date.fromisoformat(day) <= w["start"] + timedelta(days=6)


def _summary(w: dict, weeks: list[dict], s: dict, st: dict, results: list[dict]) -> dict:
    runs = [wo for wo in w["workouts"] if not wo.get("skipped") and wo["km"] > 0]
    ran = [wo for wo in runs if wo.get("actual_km") is not None]
    sentences = [f"Ran {w['actual_km']:g} of {w['target_km']:g} km: {len(ran)} of {len(runs)} runs."]
    if not w.get("synced"):
        sentences.append("Not synced since this week ended, so runs may be missing.")
    for wo in runs:
        r = wo.get("review")
        if r and r.get("headline"):
            if wo["type"] == "long":
                sentences.append(f"Long run: {r['headline']}")
            elif "steps" in wo:
                sentences.append(f"{TYPE_NAMES.get(wo['type'], 'Session')}: {r['headline']}")

    fuel = None  # the done long run with a fuelling note, so the summary can offer its tick after the week
    for wo in ran:
        if wo["type"] == "long" and wo.get("fuel"):
            sentences.append("Fuelled as planned." if wo.get("fuelled") else "No fuel logged on the long run.")
            fuel = {"date": wo["date"], "fuelled": bool(wo.get("fuelled"))}
    sessions = [x for x in w.get("strength", []) if not x.get("skipped")]
    pains = [ex["log"]["ankle_pain"] for x in sessions for ex in x["exercises"]
             if ex.get("log") and ex["log"].get("ankle_pain") is not None]
    done = sum(1 for x in sessions if x["done"])
    text = f"Strength: {done} of {len(sessions)} sessions"
    sentences.append(text + (f", ankle pain {min(pains)}–{max(pains)}." if pains else "."))

    snack_days = len({x["date"] for x in st["snacks"] if _in(x["date"], w)})
    worse = [c for c in st["checks"] if c.get("worse") and _in(c["date"], w)]
    sentences.append(f"Ankle snacks on {snack_days} day{'' if snack_days == 1 else 's'}" +
                     (f"; morning check worse on {len(worse)} day{'s' if len(worse) > 1 else ''}." if worse else "."))
    ci = w.get("checkin")
    sentences.append(f"Check-in: feel {ci['feel']}, ankle pain {ci['pain']}." if ci else "No check-in.")
    for r in results:
        if _in(r["date"], w):
            sentences.append(f"Logged a {r['km']:g} km in {_pace(r['seconds']) if r['seconds'] < 3600 else _hms(r['seconds'])}.")
    for g in s.get("goal_changes", []):
        if _in(g["date"], w):
            sentences.append(f"Goal changed from {g['from']} to {g['to']}.")
    if w.get("guard"):
        sentences.append(f"Held at {w['target_km']:g} km after missed running.")

    # "Next week": the first rule that applies
    triggers = ankle._triggers(st["checks"], st["logs"], st["checkins"], weeks)
    # easy days without a run logged as a result (a parkrun on an easy day is the result, not easy running)
    easy = [(wo, km, secs) for wo, km, secs in (_easy_part(wo) for wo in ran if wo["type"] == "easy") if km > 0]
    easy_km = sum(km for _, km, _ in easy)
    easy_pace = sum(secs for _, _, secs in easy) / easy_km if easy_km else None
    # each run against the easy pace in force when it was run, so a later result doesn't re-judge the week
    easy_ref = sum((wo.get("paces") or s["paces"])["easy"] * km for wo, km, _ in easy) / easy_km \
        if easy_km else None
    long = next((wo for wo in ran if wo["type"] == "long"), None)
    drift = (long.get("review") or {}).get("drift") if long else None
    next_n = w["week"] + 1
    nxt = next((x for x in weeks if x["week"] == next_n), None)
    rules = [
        (any(_in(d.isoformat(), w) for d in triggers),
         "Ankle first: stop any exercise that takes the ankle above 3 out of 10, and keep up the morning check."),
        (bool(nxt and (nxt.get("guard") or {}).get("why") == "hold"),
         "Ease back in: the plan holds next week's volume, so just get the runs done."),
        (easy_pace is not None and easy_pace < easy_ref - EASY_QUICK,
         f"Keep easy runs at {_pace(easy_ref or 0)}/km or slower: they averaged {_pace(easy_pace or 0)}/km."),
        (drift is not None and drift >= DRIFT_WARN,
         f"Start the long run slower: heart rate drifted {drift}%."),
        (snack_days < SNACK_DAYS, f"Tick {SNACK_DAYS} snack days next week: {snack_days} this week."),
        (done < len(sessions), "Fit both strength sessions in: use Move to tomorrow if a day goes wrong."),
        (next_n in ankle.test_weeks(weeks),
         "Test week next: do the ankle tests on a non-strength day, calf raise first."),
    ]
    focus = next((text for hit, text in rules if hit), "Keep doing what you're doing.")
    return {"week": w["week"], "start": w["start"], "end": w["start"] + timedelta(days=6),
            "planned": w["target_km"], "done": w["actual_km"], "sentences": sentences, "next": focus,
            "fuel": fuel}


def _easy_part(wo: dict) -> tuple[dict, float, float]:
    """(wo, km, seconds) of a done easy day's running, less any run logged as a result."""
    if not wo.get("actual_pace"):
        return wo, 0.0, 0.0
    km, secs = wo["actual_km"], wo["actual_pace"] * wo["actual_km"]
    if wo.get("result_run"):
        km, secs = km - wo["result_run"]["km"], secs - wo["result_run"]["seconds"]
    return (wo, km, secs) if km >= 0.5 else (wo, 0.0, 0.0)


def summaries(weeks: list[dict], s: dict, st: dict, results: list[dict], t: date,
              ref_pace: float | None = None) -> list[dict]:
    """One per completed plan week, newest first, each with its scorecard (`card`). `ref_pace` is the fixed easy
    pace the fitness rows compare at (the settings' easy pace, as the Progress page uses); None means today's."""
    from . import scorecard  # scorecard imports this module
    ref = s["paces"]["easy"] if ref_pace is None else ref_pace
    return [{**_summary(w, weeks, s, st, results), "card": scorecard.card(weeks, i, s, st, ref)}
            for i, w in reversed(list(enumerate(weeks))) if w["start"] + timedelta(days=6) < t]
