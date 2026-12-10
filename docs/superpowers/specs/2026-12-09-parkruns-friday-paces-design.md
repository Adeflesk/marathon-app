# Parkrun Saturdays, a Friday run, and past runs keeping their paces

Agreed on 8–9 Dec 2026, after the week 8 review (a third of the plan done).

## Why

- **Parkruns:** a 5 km at the end of each block shows how fitness is moving and resets the paces. The first, on
  5 Dec (26:50), worked but the app treated it as an over-quick easy run. 26:31 or quicker brings marathon pace
  to the 4:13 goal pace.
- **Friday run:** with four runs a week, the long run is about half of every week's km (53% in week 18). A short
  easy Friday run adds easy volume and lowers that share without touching the long run.
- **Past paces:** after the 5 Dec result, earlier weeks were judged against the new, slower paces (week 5's fartlek
  went from a warning to bad). A run should be judged against the paces in force when it was run.

## Goals

1. Parkrun Saturdays on **2 Jan, 30 Jan and 27 Feb 2027** as a run type of their own.
2. A short easy **Friday run from week 12**, on top of the planned km.
3. Each run's review and its shown paces use **the paces in force on its date**.
4. A run that matches a logged result is **not reviewed as an easy run**.

## Non-goals

- Wednesday is not made easier in parkrun weeks: it is the week's only quality run (the user's call).
- Past weeks' km are not regenerated with old paces; only reviews and shown paces change.
- No automatic result logging: the result is still logged by the user (one tap, prefilled).
- No change to the long run, the strength days or the ankle routine.

## Approaches (chosen in **bold**)

| Change | Options | Chosen, and why |
|---|---|---|
| Friday run | **`extra_runs` setting added after sizing** / Friday in `run_days` | `run_days` would split the same weekly km over five days and take Friday's km from Monday and Saturday; the user wants it on top. |
| Parkruns | **fixed dates in settings** / a rule ("cutback Saturday of each block") | 27 Feb isn't a cutback Saturday, so a rule needs an exception; dates are clearer and easy to edit. |
| Past paces | **paces per workout from goals and results on or before its date** / regenerate past weeks with old paces | Only reviews and shown paces are wrong; regenerating would also move past km. |
| Result run | **skip a result-matching run for the planned review; show it as its own line** | One sensible way. |

## Design

### 1. Friday run (`plan.py`, `config.py`)
- New setting `extra_runs`, default `[{"day": "fri", "km": 5, "from_week": 12}]`, replacing wholesale like
  `run_days` (add it to `REPLACE_KEYS`).
- `generate()` adds each extra run as an `easy` workout after the week is sized, so `target_km` grows by its km and
  every other day stays as it was. Km by phase: Build and Peak the setting's km (5), Cutback and Taper 4, Race
  week none.
- The missed-week guard and the check-in scaling apply to the week as a whole, as now.

### 2. Parkrun Saturdays (`plan.py`, `sessions.py`, `garmin.py`, `review.py`, templates)
- New setting `parkruns`, default `["2027-01-02", "2027-01-30", "2027-02-27"]`.
- In `generate()`, a planned run on a parkrun date becomes type `parkrun` with steps: 1.5 km easy warm-up, 5 km at
  `interval` pace (about current 5 km pace), then an easy cool-down to fill the day. At least 7.5 km for the day;
  the week's `target_km` grows by any difference.
- Its FIT file comes from the steps, like a quality session.
- The card names the 5 km time that brings marathon pace to goal pace (`result.unlock`, today 26:31), or says the
  goal is already in reach.
- Its review reads the 5 km from the work lap (or the fastest 5 km of splits) and gives the time, and the card
  offers "Log as result" with date, 5 km and that time prefilled (the existing `/result` POST).
- The following long run is unchanged (weeks 11, 15 and 19 have no MP finish already).

### 3. Paces in force on each date (`view.py`)
- A helper gives the paces (and goal) on a date, from the settings with the goals and results dated on or before
  it applied (the same steps as `apply_goal` and `apply_result`).
- Each workout carries its date's `paces`. Its review (`review.review(...)`) and its displayed pace band and
  targets use them, not `s["paces"]`. A new result changes only runs from its date onwards.
- Planned km, notes for future weeks and watch files keep using today's paces (`s["paces"]`).

### 4. A result's run (`view.py`, `db.py`)
- On a day with a logged result, a run matching it (same date, km within 3% or 0.2 km, the sync's existing
  `_close` rule) is not the run reviewed for a non-parkrun planned workout; the day's other run is, if there is
  one. On a parkrun day it is the run reviewed.
- The result's run shows as its own line on the day ("5 km in 26:50, logged as a result"). Its km still count in
  the week's actual km.

## Left to the builder

- Where exactly the per-date paces are cached (there are only a few distinct goal/result states).
- Wording on the cards, in the app's existing plain style.
- Tests for each rule, as in `tests/`; README and CLAUDE.md updated to match.
