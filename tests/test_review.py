from datetime import date

from app import review
from app.plan import generate

TODAY = date(2026, 10, 16)

# km splits as stored (cumulative distance and seconds), from the 16 Oct run
SPLITS = [{"distance": 1.0, "seconds": 426, "heartRate": 126}, {"distance": 2.0, "seconds": 819, "heartRate": 137},
          {"distance": 3.0, "seconds": 1184, "heartRate": 146}, {"distance": 4.0, "seconds": 1562, "heartRate": 150},
          {"distance": 5.0, "seconds": 1972, "heartRate": 152}, {"distance": 5.9259, "seconds": 2372, "heartRate": 153}]


def planned(settings, week, kind):
    return next(x for x in generate(settings, TODAY)[week - 1]["workouts"] if x["type"] == kind)


def test_splits_turn_cumulative_into_per_km_pace():
    s = review.splits(SPLITS)
    assert [round(x["pace"]) for x in s[:3]] == [426, 393, 365]
    assert abs(s[-1]["km"] - 0.9259) < 1e-6 and round(s[-1]["pace"]) == 432


def test_drift_compares_efficiency_of_the_two_halves():
    flat = [{"distance": i, "seconds": 400 * i, "heartRate": 140} for i in range(1, 9)]
    assert review.drift(review.splits(flat)) == 0
    rising = [{"distance": i, "seconds": 400 * i, "heartRate": 140 if i <= 4 else 154} for i in range(1, 9)]
    assert abs(review.drift(review.splits(rising)) - 10) < 0.5
    assert review.drift(review.splits(SPLITS[:2])) is None  # too short to say


def test_easy_run_too_fast_is_flagged(settings):
    easy = planned(settings, 1, "easy")
    fast = [{"distance": i, "seconds": 350 * i, "heartRate": 150} for i in range(1, 7)]
    r = review.review(easy, {"km": 6, "seconds": 2100}, {"splits": fast, "laps": []}, settings["paces"])
    assert r["verdict"] == "warn" and "easy" in r["headline"].lower()
    ok = [{"distance": i, "seconds": 400 * i, "heartRate": 140} for i in range(1, 7)]
    r = review.review(easy, {"km": 6, "seconds": 2400}, {"splits": ok, "laps": []}, settings["paces"])
    assert r["verdict"] == "good"


def test_rep_check_from_work_laps(settings):
    q = next(x for x in generate(settings, TODAY)[7]["workouts"] if "steps" in x)  # week 8: 4 x 1 km at 5:25
    laps, dur, dist = [], 0, 0
    laps.append({"lapType": "warmup", "endDuration": (dur := dur + 800), "endDistance": (dist := dist + 2)})
    for pace in (322, 326, 330, 345):
        laps.append({"lapType": "work", "endDuration": (dur := dur + pace), "endDistance": (dist := dist + 1)})
        laps.append({"lapType": "recovery", "endDuration": (dur := dur + 60), "endDistance": (dist := dist + 0.15)})
    laps.append({"lapType": "cooldown", "endDuration": dur + 400, "endDistance": dist + 1})
    r = review.review(q, {"km": 7.6, "seconds": dur + 400}, {"splits": [], "laps": laps}, settings["paces"])
    assert [x["verdict"] for x in r["reps"]] == ["on", "on", "on", "slow"]
    assert r["headline"].startswith("3 of 4 reps on pace")


def test_structured_run_without_work_laps_says_so(settings):
    q = next(x for x in generate(settings, TODAY)[7]["workouts"] if "steps" in x)
    r = review.review(q, {"km": 7.5, "seconds": 2700}, {"splits": SPLITS, "laps": [{"lapType": "general", "endDuration": 600, "endDistance": 1.5}]}, settings["paces"])
    assert r["reps"] == [] and "watch workout" in r["note"]


def test_mp_finish_checked_from_last_splits(settings):
    lr = next(x for w in generate(settings, TODAY) for x in w["workouts"] if x["type"] == "long" and x.get("mp_km") == 6)
    n = int(lr["km"])
    sp, t = [], 0
    for i in range(1, n + 1):
        t += 341 if i > n - 6 else 390
        sp.append({"distance": i, "seconds": t, "heartRate": 150})
    r = review.review(lr, {"km": n, "seconds": t}, {"splits": sp, "laps": []}, settings["paces"])
    assert "5:41" in r["headline"] and r["verdict"] == "good"


# The 28 Oct strides run as its laps were stored: 2 km warm-up, 6 strides with 60 s jogs, cool-down
STRIDE_LAPS = [(  "warmup", 419, 1.00301), ("warmup", 818, 2.00325),
               ("work", 837, 2.06132), ("general", 897, 2.21875), ("work", 917, 2.29273), ("general", 977, 2.44898),
               ("work", 997, 2.52071), ("general", 1057, 2.67997), ("work", 1077, 2.75177), ("general", 1137, 2.90535),
               ("work", 1157, 2.97045), ("general", 1217, 3.13793), ("work", 1237, 3.20571), ("general", 1297, 3.35239),
               ("general", 1685, 4.35305), ("general", 2106, 5.35332), ("general", 2309, 5.85152), ("general", 2313, 5.85929)]
STRIDE_SPLITS = [{"distance": i + 1, "seconds": t, "heartRate": hr} for i, (t, hr) in
                 enumerate([(418, 151), (817, 149), (1168, 151), (1548, 153), (1951, 153)])] + \
                [{"distance": 5.85929, "seconds": 2313, "heartRate": 152}]


def stride_review(settings, laps=STRIDE_LAPS):
    st = planned(settings, 2, "strides")
    detail = {"splits": STRIDE_SPLITS, "laps": [{"lapType": t, "endDuration": d, "endDistance": km} for t, d, km in laps]}
    return review.review(st, {"km": 5.86, "seconds": 2313}, detail, settings["paces"])


def test_strides_listed_one_by_one_without_drift(settings):
    r = stride_review(settings)
    assert r["drift"] is None
    assert [x["label"] for x in r["reps"]] == ["Stride"] * 6
    assert [round(x["actual"]) for x in r["reps"]] == [327, 270, 279, 279, 307, 295]
    assert r["headline"].startswith("6 strides, 4:30–5:27/km")
    assert "6:47" in r["headline"]  # the easy running around them
    assert r["verdict"] == "good"


def test_strides_with_quick_easy_running_warn_but_never_bad(settings):
    quick = [(t, round(d * 0.8), km) for t, d, km in STRIDE_LAPS]  # the whole run a fifth quicker
    r = stride_review(settings, quick)
    assert r["verdict"] == "warn" and "easy" in r["headline"].lower()


def test_strides_without_work_laps_say_so(settings):
    r = stride_review(settings, [("general", 2313, 5.85929)])
    assert r["reps"] == [] and r["drift"] is None and "watch workout" in r["note"]
    assert r["verdict"] != "bad"


def steady(n, pace, hr=145):
    return [{"distance": i, "seconds": pace * i, "heartRate": hr} for i in range(1, n + 1)]


def test_long_run_without_mp_names_planned_long_pace(settings):
    lr = {"type": "long", "km": 12}
    r = review.review(lr, {"km": 12, "seconds": 12 * 373}, {"splits": steady(12, 373), "laps": []}, settings["paces"])
    assert r["headline"].startswith("Long run at 6:13/km (planned 6:30)")
    assert r["verdict"] == "good"


def test_long_run_quicker_than_mp_plus_20_warns(settings):
    lr = {"type": "long", "km": 12}
    r = review.review(lr, {"km": 12, "seconds": 12 * 355}, {"splits": steady(12, 355), "laps": []}, settings["paces"])
    assert r["verdict"] == "warn" and "quicker than long-run pace" in r["headline"]


def test_tiny_last_split_dropped():
    raw = steady(12, 373) + [{"distance": 12.01, "seconds": 12 * 373 + 6, "heartRate": 143}]
    assert len(review.splits(raw)) == 12


def form_run(n, cad, stride=lambda k: 1.0, pace=lambda k: 400):
    """Stored splits for an n km run; cad/stride/pace give each km's value (km counted from 1)."""
    out, t = [], 0
    for k in range(1, n + 1):
        t += pace(k)
        out.append({"distance": k, "seconds": t, "heartRate": 145, "cadence": cad(k), "stepLength": stride(k),
                    "contact": 250})
    return out


def test_form_note_cadence_drop():
    sp = review.splits(form_run(12, lambda k: 176 if k <= 8 else 170))
    assert review.form_note({"type": "easy"}, sp) == "Cadence fell from 176 to 170 steps/min in the last 4 km."


def test_form_note_stride_up_without_quicker_pace():
    sp = review.splits(form_run(12, lambda k: 176, stride=lambda k: 1.0 if k <= 8 else 1.06))
    assert review.form_note({"type": "easy"}, sp) == "Your stride lengthened in the last 4 km (1.00 → 1.06 m)."


def test_form_note_none_under_8_km_or_without_cadence():
    assert review.form_note({"type": "easy"}, review.splits(form_run(7, lambda k: 176 if k < 5 else 168))) == ""
    assert review.form_note({"type": "easy"}, review.splits(form_run(12, lambda k: None))) == ""
    old = [{"distance": i, "seconds": 400 * i, "heartRate": 140} for i in range(1, 13)]  # stored before cadence
    assert review.form_note({"type": "easy"}, review.splits(old)) == ""


def test_form_note_mp_long_run_uses_part_before_finish():
    sp = review.splits(form_run(18, lambda k: 176 if k <= 14 else 184, pace=lambda k: 390 if k <= 14 else 341))
    assert review.form_note({"type": "long", "mp_km": 4}, sp) == ""
    sp = review.splits(form_run(18, lambda k: 176 if k <= 10 else 170))
    assert "Cadence fell" in review.form_note({"type": "long", "mp_km": 4}, sp)


def test_form_note_skipped_for_sessions_and_strides(settings):
    raw = form_run(12, lambda k: 176 if k <= 8 else 170)
    q = next(x for x in generate(settings, TODAY)[7]["workouts"] if "steps" in x)
    r = review.review(q, {"km": 12, "seconds": 4800}, {"splits": raw, "laps": []}, settings["paces"])
    assert "Cadence" not in r["note"]
    st = planned(settings, 2, "strides")
    r = review.review(st, {"km": 12, "seconds": 4800}, {"splits": raw, "laps": []}, settings["paces"])
    assert "Cadence" not in r["note"]


def test_form_note_does_not_change_verdict(settings):
    raw = form_run(12, lambda k: 176 if k <= 8 else 170)
    r = review.review(planned(settings, 1, "easy"), {"km": 12, "seconds": 4800}, {"splits": raw, "laps": []},
                      settings["paces"])
    assert r["verdict"] == "good" and r["note"].startswith("Cadence fell")
    assert r["splits"][0]["cadence"] == 176 and r["splits"][0]["stride"] == 1.0


def test_long_run_mp_finish_sets_mp_on(settings):
    lr = next(x for w in generate(settings, TODAY) for x in w["workouts"] if x["type"] == "long" and x.get("mp_km") == 6)
    n = int(lr["km"])

    def run(mp_pace):
        sp, t = [], 0
        for i in range(1, n + 1):
            t += mp_pace if i > n - 6 else 390
            sp.append({"distance": i, "seconds": t, "heartRate": 150})
        return review.review(lr, {"km": n, "seconds": t}, {"splits": sp, "laps": []}, settings["paces"])

    assert run(settings["paces"]["marathon"])["mp_on"] is True
    assert run(settings["paces"]["marathon"] + 30)["mp_on"] is False


def test_easy_run_has_no_mp_on(settings):
    r = review.review(planned(settings, 1, "easy"), {"km": 6, "seconds": 6 * 405},
                      {"splits": steady(6, 405), "laps": []}, settings["paces"])
    assert r["mp_on"] is None


def test_form_flag_follows_form_note(settings):
    def r(cad):
        return review.review(planned(settings, 1, "easy"), {"km": 12, "seconds": 4800},
                             {"splits": form_run(12, cad), "laps": []}, settings["paces"])
    assert r(lambda k: 176 if k <= 8 else 170)["form"] is True
    assert r(lambda k: 176)["form"] is False


def parkrun_day(settings):
    from app.sessions import parkrun_steps
    return {"type": "parkrun", "km": 7.5, "steps": parkrun_steps(7.5, settings["paces"])}


def test_parkrun_review_reads_the_5k_from_a_5k_run(settings):
    r = review.review(parkrun_day(settings), {"km": 5.0, "seconds": 1591}, {"splits": [], "laps": []},
                      settings["paces"])
    assert r["five_k"] == 1591 and r["headline"] == "5 km in 26:31." and r["verdict"] == "good"


def test_parkrun_review_finds_the_fastest_5km_in_splits(settings):
    # 8 km: 1 km at 7:00, 5 km at 5:20, 2 km at 7:00 → 5 × 320 = 1600
    paces = [420] + [320] * 5 + [420] * 2
    sp = [{"distance": float(i + 1), "seconds": sum(paces[:i + 1]), "heartRate": 150} for i in range(8)]
    r = review.review(parkrun_day(settings), {"km": 8.0, "seconds": sum(paces)}, {"splits": sp, "laps": []},
                      settings["paces"])
    assert r["five_k"] == 1600 and r["headline"] == "5 km in 26:40."


def test_parkrun_review_without_5_km_says_so(settings):
    sp = [{"distance": float(i + 1), "seconds": 400 * (i + 1), "heartRate": 140} for i in range(3)]
    r = review.review(parkrun_day(settings), {"km": 3.0, "seconds": 1200}, {"splits": sp, "laps": []},
                      settings["paces"])
    assert r["five_k"] is None and r["verdict"] == "neutral"


def test_parkrun_review_reads_the_5_km_lap_of_a_whole_morning(settings):
    # one recording: 1.5 km warm-up at 6:45, 5 km at 5:20, 2 km at 6:45; the 5 km lap is 1600 s, while whole-km
    # splits would mix in half a km of warm-up
    segs = [(1.5, 405), (5.0, 320), (2.0, 405)]
    laps, d, s = [], 0.0, 0.0
    for km, pace in segs:
        d, s = d + km, s + km * pace
        laps.append({"endDistance": d, "endDuration": s, "lapType": None})
    pace_at = lambda x: sum(min(max(x - a, 0), km) * p for (km, p), a in zip(segs, (0, 1.5, 6.5)))
    sp = [{"distance": float(i), "seconds": pace_at(i), "heartRate": 150} for i in range(1, 9)]
    r = review.review(parkrun_day(settings), {"km": 8.5, "seconds": s}, {"splits": sp, "laps": laps},
                      settings["paces"])
    assert r["five_k"] == 1600


def test_specific_session_is_judged_at_the_marathon_pace_it_is_given(settings):
    # a Peak session reviewed with a marathon pace 20 s slower than the one it was generated with (a later goal
    # change): its MP reps are judged at the new MP - 3, not at numbers fixed when the plan was generated
    wo = next(x for w in generate(settings, TODAY) for x in w["workouts"] if x["type"] == "specific")
    paces = {**settings["paces"], "marathon": settings["paces"]["marathon"] + 20}
    mp = paces["marathon"] - 3
    work = [st for st in wo["steps"] if st["intensity"] == "active"]
    laps, d, s = [], 0.0, 0.0
    for st in work:
        pace = mp if st["label"] == "MP" else paces["marathon"] / 0.95
        d, s = d + st["km"], s + st["km"] * pace
        laps.append({"endDistance": d, "endDuration": s, "lapType": "work"})
    r = review.review(wo, {"km": d, "seconds": s}, {"splits": [], "laps": laps}, paces)
    assert [x["verdict"] for x in r["reps"]] == ["on"] * len(work)
