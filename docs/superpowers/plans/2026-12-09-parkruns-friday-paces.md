# Parkruns, Friday run and past paces Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Parkrun Saturdays and an extra Friday run in the generated plan, past runs judged against the paces in force on their date, and a result's run never reviewed as an easy run.

**Architecture:** The plan stays computed per request (never stored). `plan.generate()` gains two settings-driven additions after each week is sized. `view.build_view()` stamps each workout with its date's paces and picks which of a day's runs is reviewed. `review.review()` gets a parkrun branch.

**Tech Stack:** Python 3, FastAPI + Jinja2, SQLite, pytest, fit-tool.

**Spec:** `docs/superpowers/specs/2026-12-09-parkruns-friday-paces-design.md`

## Global Constraints

- Units: km, seconds per km, seconds. Format only at display time (`pace`, `clock` filters).
- Planned km rounded to 0.5 km (`plan._half`).
- `extra_runs` default `[{"day": "fri", "km": 5, "from_week": 12}]`; km by phase: Build/Peak = setting km, Cutback/Taper = 4, Race week = none. Added to `REPLACE_KEYS`.
- `parkruns` default `["2027-01-02", "2027-01-30", "2027-02-27"]`, added to `REPLACE_KEYS`.
- Parkrun day: 1.5 km easy warm-up, 5 km at `interval` pace, easy cool-down filling the day; day ≥ 7.5 km.
- Wednesday's quality session is never changed by a parkrun.
- A matching run: same date, `garmin_sync._close(km, result_km)` (3% or 0.2 km).
- Wording in the app's existing plain style; no new dependencies.
- Before pushing: full `pytest`, branch not already merged (`gh pr view <branch> --json state`).

## Review Focus

- A parkrun date on a day that isn't a planned run day (e.g. a date edited to a Thursday): expect it ignored, no crash. → Task 2 test `test_parkrun_date_off_a_run_day_is_ignored`.
- A parkrun Saturday moved with `/move`: the moved item keeps type `parkrun` and its steps. → Task 2 test `test_moved_parkrun_keeps_its_steps`.
- A result logged on a day with only one run (the result run itself) on a non-parkrun planned day: expect no review of that day's easy run, and the result line shown. → Task 5 test `test_only_run_is_the_result`.
- A result dated before `plan_start` or two results on the same date: expect the latest on-or-before each workout's date, no crash. → Task 4 test `test_paces_on_uses_latest_result_on_or_before`.
- Check-in trim (factor 0.8/0.9) on a week with a Friday run and a parkrun: the parkrun keeps its 5 km (only warm-up/cool-down shrink), the Friday run scales like other easy runs. → Task 2 test `test_trim_keeps_the_parkrun_5k`.

---

### Task 0: Branch

- [ ] **Step 1:** `git checkout main && git pull && git checkout -b parkruns-friday-paces`
- [ ] **Step 2:** `git add docs/superpowers/specs/2026-12-09-parkruns-friday-paces-design.md docs/superpowers/plans/2026-12-09-parkruns-friday-paces.md && git commit -m "Design and plan: parkrun Saturdays, Friday run, past runs keep their paces"`

### Task 1: Friday extra run

**Files:**
- Modify: `app/config.py` (DEFAULTS, `REPLACE_KEYS`)
- Modify: `app/plan.py` (`generate()`, new `_extra_km()`)
- Test: `tests/test_generate.py`

**Interfaces:**
- Produces: `plan._extra_km(phase: str, km: float) -> float` ; workouts with `"extra": True` on extra runs.

- [ ] **Step 1: Write the failing tests** in `tests/test_generate.py`:

```python
def test_friday_run_from_week_12(settings):
    weeks = generate(settings, TODAY)
    fri = lambda w: [x for x in w["workouts"] if x["date"].weekday() == 4]
    assert all(not fri(w) for w in weeks[:11])
    assert [x["km"] for x in fri(weeks[11])] == [5] and fri(weeks[11])[0]["type"] == "easy"
    assert fri(weeks[14])[0]["km"] == 4          # week 15 cutback
    assert fri(weeks[18])[0]["km"] == 4          # week 19 taper
    assert not fri(weeks[20])                    # race week

def test_friday_run_is_on_top(settings):
    plain = generate({**settings, "extra_runs": []}, TODAY)
    extra = generate(settings, TODAY)
    for a, b in zip(plain[11:18], extra[11:18]):
        assert b["target_km"] == a["target_km"] + (4 if a["phase"] == "Cutback" else 5)
        assert [x["km"] for x in a["workouts"]] == [x["km"] for x in b["workouts"] if not x.get("extra")]
```

Also change `test_week_totals_match` to compare `w["target_km"]` against `v["km"]` plus the week's extra and parkrun km (sum of `x["km"]` for `x.get("extra")`, and the parkrun day's growth over its sized km, stored as `x["added_km"]` from Task 2; until Task 2, only extra).

- [ ] **Step 2:** `pytest tests/test_generate.py -q` → the two new tests FAIL.
- [ ] **Step 3: Implement.** In `config.DEFAULTS` add `"extra_runs": [{"day": "fri", "km": 5, "from_week": 12}]` with a one-line comment (why: the long run is ~half the week on four runs); add `"extra_runs"` to `REPLACE_KEYS`. In `generate()`, after the mid-week loop and before the long run, for each entry with `i + 1 >= from_week` and `_extra_km(v["phase"], km) > 0` and day before race: append `_w(day, "easy", km, "easy", EASY_NOTE)` with `wk["extra"] = True`. `_extra_km`: `0` for "Race week", `min(4, km)` for "Cutback"/"Taper", else `km`. `target_km` is already the sum of workouts.
- [ ] **Step 4:** `pytest -q` → all pass (fix any other test assuming 4 runs a week by excluding `extra` items, not by changing the rule).
- [ ] **Step 5:** `git commit -am "Friday easy run from week 12, on top of the week's km"`

### Task 2: Parkrun Saturdays in the plan and the watch files

**Files:**
- Modify: `app/config.py`, `app/sessions.py` (new `parkrun_steps()`), `app/plan.py`, `app/garmin.py` (only if `steps_for` needs it; structured steps already work)
- Test: `tests/test_generate.py`, `tests/test_garmin.py`, `tests/test_moves_view.py`

**Interfaces:**
- Produces: `sessions.parkrun_steps(day_km: float, paces: dict) -> list` (steps: `_st("Warm up", 1.5, "easy", "warmup")`, `_st("parkrun", 5, "interval", "active")`, `_st("CD", cd, "easy", "cooldown")` where `cd = max(1.0, day_km - 6.5)` rounded to 0.5); `PARKRUN_KM = 5`, `PARKRUN_MIN_DAY = 7.5`. Workout fields: `type "parkrun"`, `pace "interval"`, `steps`, `hard True`, `added_km` (day km minus the sized easy km, ≥ 0).

- [ ] **Step 1: Write the failing tests:**

```python
def test_parkrun_saturdays(settings):
    weeks = generate(settings, TODAY)
    days = {x["date"].isoformat(): x for w in weeks for x in w["workouts"] if x["type"] == "parkrun"}
    assert sorted(days) == ["2027-01-02", "2027-01-30", "2027-02-27"]
    p = days["2027-01-02"]
    assert p["km"] >= 7.5 and [st["km"] for st in p["steps"]][:2] == [1.5, 5]
    assert p["steps"][1]["pace"] == "interval"

def test_parkrun_week_keeps_its_wednesday(settings):
    plain = generate({**settings, "parkruns": []}, TODAY)
    park = generate(settings, TODAY)
    wed = lambda w: next(x for x in w["workouts"] if x["date"].weekday() == 2)
    assert wed(plain[10]) == wed(park[10])

def test_parkrun_date_off_a_run_day_is_ignored(settings):
    weeks = generate({**settings, "parkruns": ["2027-01-07"]}, TODAY)  # a Thursday
    assert not any(x["type"] == "parkrun" for w in weeks for x in w["workouts"])

def test_trim_keeps_the_parkrun_5k():  # in tests/test_view_pure.py, using facts()
    ci = {10: {"week": 10, "feel": 3, "pain": 5, "note": ""}}  # 0.8 on week 11
    _, weeks = view.build_view(facts(checkins=ci), date(2026, 12, 30))
    p = next(x for x in weeks[10]["workouts"] if x["type"] == "parkrun")
    assert any(st.get("km") == 5 and st["intensity"] == "active" for st in p["steps"])
```

In `tests/test_garmin.py`: `build_fit` on the 2 Jan parkrun workout yields 3 steps, the middle one a SPEED target around `paces["interval"]`. In `tests/test_moves_view.py`: `test_moved_parkrun_keeps_its_steps` — a move of the 2 Jan run by +1 keeps `type == "parkrun"` and `steps`.

- [ ] **Step 2:** run them → FAIL.
- [ ] **Step 3: Implement.** `config`: `"parkruns": [...]` with a comment, add to `REPLACE_KEYS`. In `generate()`, when a sized easy run's date is in `s["parkruns"]`: `day_km = max(km, PARKRUN_MIN_DAY)`, build via `parkrun_steps`, set fields above, note from `sessions.describe(steps, paces)`. Make `sessions.scale_session` leave the `active` 5 km step alone for `type == "parkrun"` (scale warm-up/cool-down only, never below 1 km each). Confirm `garmin.steps_for` handles it through the `"steps"` path; `main.band_segments` already does.
- [ ] **Step 4:** `pytest -q` → all pass; update `test_week_totals_match` to add `x.get("added_km", 0)`.
- [ ] **Step 5:** `git commit -am "Parkrun Saturdays on 2 Jan, 30 Jan and 27 Feb: warm-up, 5 km at 5 km pace, cool-down"`

### Task 3: Parkrun review and "Log as result"

**Files:**
- Modify: `app/review.py` (new `_parkrun()`), `app/templates/index.html` (card), `app/view.py` (`dashboard` passes `unlock`)
- Test: `tests/test_review.py`, `tests/test_view_pure.py`

**Interfaces:**
- Consumes: workout `type "parkrun"` (Task 2); `s["result"]["unlock"]` (seconds for 5 km, or None).
- Produces: `review.five_k_seconds(run: dict, sp: list[dict]) -> int | None` — the run's own seconds when `_close(run["km"], 5.0)`, else the fastest 5 consecutive full-km splits, else None. Parkrun review fields: `verdict "good"`, `headline "5 km in 26:31."`, `"five_k": seconds`.

- [ ] **Step 1: Failing tests:**

```python
def test_parkrun_review_reads_the_5k_from_a_5k_run():
    wo = {"type": "parkrun", "km": 7.5, "steps": [...]}  # from sessions.parkrun_steps(7.5, PACES)
    r = review.review(wo, {"km": 5.0, "seconds": 1591}, {"splits": [], "laps": []}, PACES)
    assert r["five_k"] == 1591 and r["headline"] == "5 km in 26:31." and r["verdict"] == "good"

def test_parkrun_review_finds_the_fastest_5km_in_splits():
    # 8 splits: 1 km at 7:00, 5 at 5:20, 2 at 7:00 → 5 × 320 = 1600
    ...
    assert r["five_k"] == 1600

def test_parkrun_card_names_the_unlock_time():  # dashboard, with a result whose unlock is 1591
    ...
    assert "26:31" in rendered next_run card text  # or the dashboard field it reads
```

- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3: Implement.** In `review.review`, before the `"steps"` branch: `if workout["type"] == "parkrun": return _parkrun(run, sp, out)`. Card (next run and the day row in index.html): planned parkrun shows "26:31 or quicker brings marathon pace to goal pace" from `unlock` (or "Your goal pace is already in reach" when None); a reviewed parkrun with `five_k` and no result logged that day shows a one-button form posting to `/result` with hidden `date`, `km=5`, `time` (`five_k|clock`), labelled "Log as result".
- [ ] **Step 4:** `pytest -q` → pass.
- [ ] **Step 5:** `git commit -am "Parkrun review gives the 5 km time and offers it as a result"`

### Task 4: Past runs keep the paces in force on their date

**Files:**
- Modify: `app/view.py` (new `paces_on()`, use in `join_actuals`), `app/templates/_ui.html`, `app/templates/plan.html`, `app/templates/index.html`
- Test: `tests/test_view_pure.py`

**Interfaces:**
- Produces: `view.paces_on(settings: dict, goals: list[dict], results: list[dict], day: date) -> dict` — a deep copy of `settings` with `apply_goal(…, day, goals)` and `apply_result(…, day, results)` applied, returning its `"paces"`. Each workout gets `wo["paces"]`. Cache by `(latest goal on/before day, latest result on/before day)` inside `join_actuals`.

- [ ] **Step 1: Failing tests:**

```python
def test_past_runs_keep_their_paces():
    res = [{"date": "2026-12-05", "km": 5.0, "seconds": 1610}]
    s, weeks = view.build_view(facts(results=res), date(2026, 12, 8))
    before = next(x for x in weeks[6]["workouts"] if x["date"] == date(2026, 12, 2))
    after = next(x for x in weeks[7]["workouts"] if x["date"] == date(2026, 12, 9))
    assert before["paces"] == load_settings()["paces"]
    assert after["paces"] == s["paces"] != before["paces"]

def test_review_uses_the_runs_own_paces():
    # a Mon 30 Nov easy run at 6:15/km: fine against settings paces (MP 5:41 + 20 = 6:01), while today's
    # paces (MP 6:05 + 20 = 6:25) would call it too quick
    ...
    assert wo["review"]["verdict"] == "good"

def test_paces_on_uses_latest_result_on_or_before():
    res = [{"date": "2026-10-01", "km": 5.0, "seconds": 1700},   # before plan_start
           {"date": "2026-12-05", "km": 5.0, "seconds": 1650},
           {"date": "2026-12-05", "km": 5.0, "seconds": 1610}]
    p = view.paces_on(load_settings(), [], res, date(2026, 12, 6))
    assert p == view.paces_on(load_settings(), [], res[2:], date(2026, 12, 6))
```

- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3: Implement.** `join_actuals` sets `wo["paces"] = paces_on(f.settings, f.goals, f.results, wo["date"])` for past workouts (`wo["date"] < t`) and `s["paces"]` otherwise; the review call uses `wo["paces"]`. Templates: `band(w, w.paces or paces)` in `_ui.html` macros and `plan.html` (`x.paces or s.paces`). FIT files, notes, fuel and future weeks keep `s["paces"]`.
- [ ] **Step 4:** `pytest -q` → pass.
- [ ] **Step 5:** `git commit -am "Past runs are judged against the paces in force on their date"`

### Task 5: A result's run isn't reviewed as an easy run

**Files:**
- Modify: `app/db.py` (`actual_by_date` adds `"runs"`), `app/view.py` (`load_facts` loads details for all runs; new `review_run()`; `join_actuals` uses it), `app/templates/index.html` (result line)
- Test: `tests/test_view_pure.py`, `tests/test_db_*.py` as fits

**Interfaces:**
- Produces: `db.actual_by_date()` day dict gains `"runs": [{"id", "km", "seconds"}]` (longest first; `"main"` unchanged). `view.review_run(day: dict, results_today: list[dict], kind: str) -> tuple[dict | None, dict | None]` → (the run to review, the result-matching run). For `kind == "parkrun"`: the matching run, else a ~5 km run, else the longest. Otherwise: the longest run that doesn't match a result; None if none is left. Workout gets `wo["result_run"] = {"km", "seconds"}` when one matched.

- [ ] **Step 1: Failing tests:**

```python
def two_runs():  # Sat 5 Dec 2026: a 5.0 km result run and a 4.5 km easy run
    ...

def test_result_run_is_not_reviewed_as_easy():
    sat = ...  # build_view(facts(actual=two_runs(), details=..., results=[{"date": "2026-12-05", "km": 5.0, "seconds": 1610}]), date(2026, 12, 8))
    assert sat["review"]["headline"].startswith("Easy at 7:06")
    assert sat["result_run"]["seconds"] in (1610, 1626)
    assert sat["actual_km"] == 9.5  # both runs count

def test_only_run_is_the_result():
    ...  # only the 5.0 km run that day
    assert sat["review"] is None and sat["result_run"]

def test_parkrun_day_reviews_the_5k():
    ...  # on 2 Jan with a 5.0 km run and a 3 km warm-up run
    assert p["review"]["five_k"] == 1591
```

- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3: Implement** as in Interfaces, using `garmin_sync._close` (import it, or move `_close` to a shared helper in `pace_engine` if importing `garmin_sync` into `view` pulls in the HTTP client; prefer the move). `load_facts` loads `run_details` for every run id in `runs`. Template: under the day's review, `{{ wo.result_run.km|km }} km in {{ wo.result_run.seconds|clock }}, logged as a result.`
- [ ] **Step 4:** `pytest -q` → pass.
- [ ] **Step 5:** `git commit -am "A run that matches a logged result is shown as the result, not reviewed as the easy run"`

### Task 6: Docs, full check, push

- [ ] **Step 1:** README: Friday run, parkrun Saturdays (what the day is, the unlock line, "Log as result"), past runs keep their paces. CLAUDE.md: `extra_runs`, `parkruns` in config/plan bullets; `paces_on`, `review_run`, `"runs"` in view/db bullets; `five_k_seconds` in review. Tick nothing in `docs/roadmap.md` unless it lists these.
- [ ] **Step 2:** `pytest -q` → all pass (no linter or formatter in this project).
- [ ] **Step 3:** Check against the real data: `DB_PATH=data/marathon-2026-12-07.db python -c "…build_view(load_facts(), date(2026,12,9))…"` and print week 5's fartlek verdict (expect `warn`, as before the 5 Dec result) and Sat 5 Dec's review (expect the 4.5 km easy run, plus the result line).
- [ ] **Step 4:** `git commit -am "Docs: parkruns, Friday run, paces in force on each date"`; `gh pr view parkruns-friday-paces --json state` (expect no PR); push and open a PR.
