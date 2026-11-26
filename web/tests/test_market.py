"""Time online on the Marché page (dash/market.py): publication dates that cannot be believed, the two clocks of an
observation, and how far the time axis of the survival curve may go. Synthetic timelines only."""
from __future__ import annotations

import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dash import market  # noqa: E402

T0 = datetime(2026, 11, 12, 0, 0, tzinfo=timezone.utc)          # the day the watch began
iso = lambda dt: dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def listing(key, first_h, *, pub_days=None, removed_h=None, source="seloger", group=None, last_h=48):
    """A listing first seen `first_h` hours after T0, published `pub_days` days before that sighting (None: no date),
    removed `removed_h` hours after T0 (None: still online, last seen at T0 + last_h)."""
    first = T0 + timedelta(hours=first_h)
    return {"key": f"{source}:{key}", "source": source, "dup_group": group, "first_seen": iso(first), "last_seen": iso(T0 + timedelta(hours=removed_h or last_h)),
            "published_at": iso(first - timedelta(days=pub_days)) if pub_days is not None else None,
            "status": "removed" if removed_h else "active", "removed_at": iso(T0 + timedelta(hours=removed_h)) if removed_h else None}


# ---- a publication date older than 180 days before the first sighting is not believed
def test_a_publication_date_older_than_180_days_is_implausible_and_the_flat_is_undated_stock():
    assert market.PUBLISHED_MAX_DAYS == 180
    ls = [listing("old", 1, pub_days=2348),          # "published" in 2020: the record of the agency, not the flat's return on the market
          listing("edge", 1, pub_days=181), listing("ok", 1, pub_days=179), listing("recent", 30, pub_days=0.5),
          listing("epoch", 1), listing("none", 1)]
    ls[4]["published_at"] = "1970-01-01T00:00:00.000Z"
    market.classify(ls, {"seloger": iso(T0 + timedelta(hours=2))})
    by = {l["key"].split(":")[1]: (l["entry"], l["entry_basis"]) for l in ls}
    assert by["old"] == by["edge"] == ("initial", "published_implausible")
    assert by["ok"] == ("initial", "published_before") and by["recent"] == ("new", "published_recent")
    assert by["epoch"] == by["none"] == ("initial", "onboarding")             # no date at all: the other rules, as before
    # the raw date stays in the data; the usable one is gone
    assert ls[0]["published_at"].startswith("2020-06") and market.site_date(ls[0]).year == 2020 and market.published(ls[0]) is None and market.implausible(ls[0])
    assert market.published(ls[2]) is not None and not market.implausible(ls[2]) and not market.implausible(ls[5]) and not market.implausible(ls[4])
    flats = {f["first_seen"] + str(f["published_raw"]): f for f in market.flats(ls)}
    old = next(f for f in flats.values() if f["published_raw"] and f["published_raw"].startswith("2020"))
    assert old["published"] is None and old["implausible"] is True and old["entry_basis"] == "published_implausible"
    kinds = sorted(o["kind"] for o in market.observations(market.flats(ls), now=T0 + timedelta(hours=48)))
    assert kinds == ["dated", "implausible", "implausible", "new", "undated", "undated"]


def test_an_implausible_flat_is_left_out_by_default_and_counted_from_our_first_sighting_on_request():
    ls = [listing("old", 0, pub_days=900, removed_h=24), listing("dated", 0, pub_days=10), listing("new", 30, pub_days=0.1)]
    market.classify(ls, {"seloger": iso(T0 + timedelta(hours=1))})
    obs = market.observations(market.flats(ls), now=T0 + timedelta(hours=48))
    old = next(o for o in obs if o["kind"] == "implausible")
    assert old["age"] is None and old["age_entry"] is None and old["seen"] == pytest.approx(1.0) and old["removed"]
    # default view (what our own observation supports): the flat that arrived while we watched, from its first sighting
    assert [(round(o["days"], 2), o["entry"]) for o in market.clocked(obs, "observed")] == [(0.75, 0.0)]
    # age of the listing: the dated stock enters at the age it had when first seen; never an age of 900 days
    age = market.clocked(obs, "age")
    assert sorted((round(o["days"], 2), round(o["entry"], 2)) for o in age) == [(0.75, 0.0), (12.0, 10.0)]
    with_stock = market.clocked(obs, "age", with_stock=True)
    assert len(with_stock) == 3 and max(o["days"] for o in with_stock) == pytest.approx(12.0) and sum(o["removed"] for o in with_stock) == 1
    assert len(market.clocked(obs, "observed", with_stock=True)) == 3 and max(o["days"] for o in market.clocked(obs, "observed", with_stock=True)) == pytest.approx(2.0)


def test_a_duplicate_group_keeps_its_believable_date_and_ignores_the_other():
    ls = [listing("a", 0, pub_days=700, group="dup-1"), listing("b", 0, pub_days=20, group="dup-1", source="leboncoin")]
    market.classify(ls, {})
    (f,) = market.flats(ls)
    assert f["entry"] == "initial" and f["implausible"] and f["published"] == iso(T0 - timedelta(days=20)) and f["published_raw"] == iso(T0 - timedelta(days=700))
    (o,) = market.observations([f], now=T0 + timedelta(hours=48))
    assert o["kind"] == "dated" and o["age_entry"] == pytest.approx(20.0) and o["age"] == pytest.approx(22.0)


# ---- the time axis: only the ages at which at least 20 flats are watched, never beyond 90 days by default
def test_axis_bound_two_days_of_watch_over_a_stock_of_every_age():
    # two days of watch: 10 flats that appeared at the start, a stock aged 0 to 59 days (10 flats per day of age), and
    # 3 records "published" years ago
    new = [{"days": 2.0, "entry": 0.0}] * 10
    stock = lambda ages: [{"days": age + 2.0, "entry": float(age)} for age in ages for _ in range(10)]
    old = [{"days": 2348.0, "entry": 2346.0}, {"days": 1400.0, "entry": 1398.0}, {"days": 500.0, "entry": 498.0}]
    # at an age t the stock watched is two days of ages, 20 flats, up to 60 days; 10 only at 61
    b = market.axis_bound(new + stock(range(60)) + old)
    assert b["supported"] == pytest.approx(60.0) and b["days"] == pytest.approx(60.0) and b["window"] == pytest.approx(2.0) and b["full"] == 2348.0
    assert market.axis_bound(new + stock(range(60)) + old, cap=30)["days"] == 30                    # the cap wins
    assert market.axis_bound(new + stock(range(60)) + old, min_risk=10)["supported"] == pytest.approx(61.0)
    # nobody of 30 or 31 days: 10 flats only between 30 and 33 days. The axis stops there, the ages beyond that
    # have 20 flats again do not carry it further
    gap = market.axis_bound(new + stock([a for a in range(60) if a not in (30, 31)]) + old)
    assert gap["supported"] == pytest.approx(30.0) and gap["days"] == pytest.approx(30.0)
    # without the flats that appeared at the start, the first day has 10 flats only: nothing is supported, the axis
    # is the length of the watch, never the age of the oldest record
    none = market.axis_bound(stock(range(60)) + old)
    assert none["supported"] == 0 and none["days"] == pytest.approx(2.0) and none["full"] == 2348.0


def test_axis_bound_follows_the_number_at_risk_not_the_oldest_listing():
    fresh = [{"days": d, "entry": 0.0} for d in [1.0] * 30 + [3.0] * 25 + [8.0] * 19]              # 74 watched from their first day
    b = market.axis_bound(fresh)
    assert b["supported"] == 3.0 and b["days"] == 3.0 and b["full"] == 8.0                           # 44 at 3 days, 19 at 8
    assert market.axis_bound(fresh + [{"days": 8.0, "entry": 0.0}])["supported"] == 8.0            # the 20th makes 8 days readable
    long = [{"days": 200.0, "entry": 0.0}] * 40
    assert market.axis_bound(long) == {"supported": 200.0, "window": 200.0, "full": 200.0, "days": 90}
    assert market.axis_bound([]) == {"supported": 0.0, "window": 0.0, "full": 0.0, "days": 0.0}
    # a delayed entry is not at risk at its entry age (it could not have been seen leaving before)
    assert market.axis_bound([{"days": 5.0, "entry": 5.0}] * 30)["supported"] == 0
    assert market.axis_bound([{"days": 7.0, "entry": 5.0}] * 30)["supported"] == 0                 # nobody watched before 5 days


def test_survival_summary_of_a_synthetic_timeline():
    # watch begun at T0; first complete read of the site one hour later. Stock: 30 dated flats (10 to 39 days old),
    # 4 with a date years old, 6 without a date. Then 25 flats appear, one per hour; 3 of them leave.
    ls = [listing(f"d{i}", 0.5, pub_days=10 + i) for i in range(30)]
    ls += [listing(f"x{i}", 0.5, pub_days=400 + 500 * i) for i in range(4)] + [listing(f"u{i}", 0.5) for i in range(6)]
    ls += [listing(f"n{i}", 4 + i, pub_days=0.05, removed_h=40 if i < 3 else None) for i in range(25)]
    cov = {"seloger": iso(T0 + timedelta(hours=1))}
    market.classify(ls, cov)
    now = T0 + timedelta(hours=48, minutes=30)
    m = market.stats(ls, today=date(2026, 11, 14), now=now)
    sv = m["survival"]
    assert sv["window_start"] == iso(T0 + timedelta(minutes=30)) and sv["window_days"] == pytest.approx(2.0) and sv["published_max_days"] == 180 and sv["min_risk"] == 20 and sv["axis_cap_days"] == 90
    assert sv["kinds"] == {"new": 25, "dated": 30, "undated": 6, "implausible": 4} and m["n_new"] == 25 and m["n_initial"] == 40
    # what our own observation supports: 25 flats, the 20th longest watched for 25 h; nothing beyond two days
    assert sv["observed"]["n"] == 25 and sv["observed"]["removed"] == 3 and sv["observed"]["supported"] == pytest.approx(25 / 24, abs=1e-3)
    assert sv["observed"]["days"] == sv["observed"]["supported"] and sv["observed"]["full"] < 2
    # age of the listing: 55 flats; ages up to 41 days exist but never 20 flats at one age beyond the first two days
    assert sv["age"]["n"] == 55 and sv["age"]["full"] == pytest.approx(41.0, abs=0.05) and sv["age"]["days"] == sv["observed"]["days"] and sv["age"]["full"] < 180
    # no flat: the block is still there, empty
    assert market.stats([], today=date(2026, 11, 14))["survival"]["observed"] == {"n": 0, "removed": 0, "supported": 0.0, "window": 0.0, "full": 0.0, "days": 0.0}


# ---- the unit is the flat, removed only when it is gone everywhere; twin lots are flats of their own
def pub(key, source, first_h, *, last_h, removed_h=None, status=None, group=None, dup=None, pub_days=None):
    """A publication: first seen `first_h` hours after T0, last seen online at `last_h`, its removal found at `removed_h`."""
    first = T0 + timedelta(hours=first_h)
    return {"key": f"{source}:{key}", "source": source, "dup_group": group, "dup": dup, "first_seen": iso(first), "last_seen": iso(T0 + timedelta(hours=last_h)),
            "published_at": iso(first - timedelta(days=pub_days)) if pub_days is not None else None,
            "status": status or ("removed" if removed_h else "active"), "removed_at": iso(T0 + timedelta(hours=removed_h)) if removed_h else None}


COV = {s: iso(T0 + timedelta(hours=1)) for s in ("inli", "seloger", "leboncoin", "bienici")}


def test_a_flat_is_removed_only_when_every_publication_is_and_at_the_last_removal():
    ls = [pub("s", "inli", 0, last_h=1), pub("s2", "seloger", 0, last_h=1),                                  # the stock that makes both sources watched
          pub("a1", "inli", 30, last_h=40, removed_h=41, group="g1"), pub("a2", "seloger", 31, last_h=50, group="g1"),                    # gone from in'li, online on SeLoger
          pub("b1", "inli", 30, last_h=40, removed_h=41, group="g2"), pub("b2", "seloger", 31, last_h=50, status="missing", group="g2"),  # ... not found at the last walk, not confirmed
          pub("c1", "inli", 30, last_h=40, removed_h=41, group="g3"), pub("c2", "seloger", 31, last_h=50, removed_h=74, group="g3")]      # gone everywhere, the last one found at 74 h
    market.classify(ls, COV)
    fl = {f["first_seen"] + f["status"]: f for f in market.flats(ls) if f["n_publications"] == 2}
    assert sorted(f["status"] for f in fl.values()) == ["active", "missing", "removed"]
    gone = next(f for f in fl.values() if f["status"] == "removed")
    assert gone["removed_at"] == iso(T0 + timedelta(hours=74)) and gone["last_seen"] == iso(T0 + timedelta(hours=50))
    obs = [o for o in market.observations(market.flats(ls), now=T0 + timedelta(hours=96)) if o["kind"] == "new"]
    assert len(obs) == 3 and sum(o["removed"] for o in obs) == 1
    # one publication gone, the other not: no removal, and the flat counts up to its last confirmed sighting (50 h), not to now
    assert sorted(round(o["seen"] * 24, 2) for o in obs if not o["removed"]) == [20.0, 20.0]
    m = market.stats(ls, today=date(2026, 11, 16), now=T0 + timedelta(hours=96))
    assert m["n_listings"] == 5 and m["n_removed"] == 1 and m["n_missing"] == 1 and sum(e["removed"] for e in m["events"]) == 1 and sum(d["removed"] for d in m["days"]) == 1
    assert [e["t"] for e in m["events"] if e["removed"]] == [iso(T0 + timedelta(hours=74))]                 # in the flow, at the moment the last one was found gone
    assert m["survival"]["observed"]["removed"] == 1 and m["survival"]["summary"]["removed"] == 1 and m["survival"]["age"]["removed"] == 1


def test_by_site_a_publication_leaves_its_site_while_the_flat_stays_online_elsewhere():
    ls = [pub("s", "inli", 0, last_h=1), pub("s2", "seloger", 0, last_h=1),
          pub("a1", "inli", 30, last_h=40, removed_h=41, group="g1"), pub("a2", "seloger", 31, last_h=50, group="g1"),
          pub("r1", "inli", 30, last_h=35, removed_h=36, group="g4"), pub("r2", "inli", 37, last_h=60, group="g4")]      # put back on the same site under another id
    market.classify(ls, COV)
    assert len(market.site_flats(ls)) == 5
    by = {}
    for f in market.site_flats(ls):
        by.setdefault(f["source"], []).append(f)
    inli = sorted((f["n_publications"], f["status"]) for f in by["inli"])
    assert inli == [(1, "active"), (1, "removed"), (2, "active")]             # g1 has left in'li; g4 is still there (its second publication)
    assert sorted(f["status"] for f in by["seloger"]) == ["active", "active"]
    sites = {s["source"]: s for s in market.stats(ls, today=date(2026, 11, 16), now=T0 + timedelta(hours=96))["survival"]["sites"]}
    assert sites["inli"]["n"] == 2 and sites["inli"]["removed"] == 1 and sites["seloger"]["n"] == 1 and sites["seloger"]["removed"] == 0
    # ... while the flat itself (the headline) is not removed
    assert market.stats(ls, today=date(2026, 11, 16), now=T0 + timedelta(hours=96))["n_removed"] == 0


def test_twin_lots_of_a_programme_are_flats_of_their_own():
    lot = lambda k, flat, **kw: pub(k, "bienici", 30, group="prg", dup={"kind": "lots", "flat": flat}, **kw)
    ls = [pub("s", "bienici", 0, last_h=1), lot("l1", 1, last_h=40, removed_h=41), lot("l1b", 1, last_h=40, removed_h=43), lot("l2", 2, last_h=60),
          pub("x1", "bienici", 30, last_h=40, removed_h=41, group="same", dup={"kind": "same", "flat": 7}), pub("x2", "bienici", 30, last_h=60, group="same", dup={"kind": "same", "flat": 8})]
    market.classify(ls, COV)
    fl = market.flats(ls)
    assert sorted((f["n_publications"], f["status"]) for f in fl) == [(1, "active"), (1, "active"), (2, "active"), (2, "removed")]
    assert market.stats(ls, today=date(2026, 11, 16))["n_removed"] == 1       # lot 1 (both publications gone); lot 2 and the "same" group are online


# ---- a flat still online is censored at its last confirmed sighting; a removal is placed between two sightings
def test_a_flat_nobody_looked_at_again_counts_up_to_its_last_confirmed_sighting():
    ls = [pub("s", "seloger", 0, last_h=1), pub("mail", "seloger", 30, last_h=30), pub("walked", "seloger", 30, last_h=126), pub("lost", "seloger", 30, last_h=54, status="missing")]
    market.classify(ls, COV)
    obs = sorted(o["seen"] for o in market.observations(market.flats(ls), now=T0 + timedelta(hours=200)) if o["kind"] == "new")
    assert obs == pytest.approx([0.0, 1.0, 4.0])              # never (200 - 30) h: what happened after the last sighting is not known


def test_a_removal_found_days_after_the_last_sighting_is_placed_in_the_middle_of_the_interval():
    ls = [pub("s", "seloger", 0, last_h=1), pub("gone", "seloger", 24, last_h=38, removed_h=134), pub("hourly", "seloger", 24, last_h=47, removed_h=48)]
    market.classify(ls, COV)
    o = {round(x["seen_max"], 2): x for x in market.observations(market.flats(ls), now=T0 + timedelta(hours=200)) if x["kind"] == "new"}
    wide, tight = o[round(110 / 24, 2)], o[1.0]
    assert wide["removed"] and wide["seen_min"] == pytest.approx(14 / 24) and wide["seen"] == pytest.approx((14 + 110) / 2 / 24)     # seen at 38 h, found gone at 134 h: 86 h
    assert tight["seen"] == pytest.approx(23.5 / 24) and tight["seen_min"] == pytest.approx(23 / 24)
    # a removal found without any sighting in between stays at the moment it was found; a last sighting after it is ignored
    odd = market.observations([{"first_seen": iso(T0), "last_seen": iso(T0 + timedelta(hours=99)), "removed_at": iso(T0 + timedelta(hours=10)), "status": "removed", "entry": "new"},
                               {"first_seen": iso(T0), "last_seen": None, "removed_at": iso(T0 + timedelta(hours=10)), "status": "removed", "entry": "new"}])
    assert [x["seen"] for x in odd] == pytest.approx([10 / 24, 10 / 24])


def test_removals_found_after_a_walk_do_not_fall_on_an_empty_risk_set():
    """The owner's alarm, in small: 40 SeLoger flats arrive on day 0; walks on day 1 and day 6 see them all, except 6
    that the day-6 walk no longer lists; their pages are opened half an hour after that walk and found gone. Dated at
    the discovery, those 6 removals fall when the 34 others have just stopped counting (censored at the walk): the
    curve dives to 0. Placed between the two sightings they are 6 removals among 40: 85 % still online."""
    walk1, walk6 = 24, 144
    ls = [pub("s", "seloger", 0, last_h=1)] + [pub(f"k{i}", "seloger", 2, last_h=walk6, pub_days=0.02) for i in range(34)] + [pub(f"g{i}", "seloger", 2, last_h=walk1, removed_h=walk6 + 0.5, pub_days=0.02) for i in range(6)]
    market.classify(ls, COV)
    obs = market.clocked(market.observations(market.flats(ls), now=T0 + timedelta(hours=150)), "observed")
    km = market.kaplan_meier(obs)
    assert km["n"] == 40 and km["events"] == 6 and [round(st["s"], 3) for st in km["steps"]] == [0.85] and km["steps"][0]["at_risk"] == 40
    assert km["steps"][0]["t"] == pytest.approx(((walk1 + walk6 + 0.5) / 2 - 2) / 24) and 0.69 < km["steps"][0]["lo"] < 0.85 < km["steps"][0]["hi"] < 0.94
    naive = market.kaplan_meier([{**o, "days": (walk6 + 0.5 - 2) / 24} if o["removed"] else o for o in obs])            # what the page did before
    assert naive["steps"][0]["at_risk"] == 6 and naive["steps"][0]["s"] == 0.0


# ---- each curve is read only where at least 20 of ITS flats are watched
def test_the_minimum_at_risk_applies_to_each_curve_not_to_the_total():
    big = [{"days": 6.0, "entry": 0.0, "removed": False}] * 60 + [{"days": 1.0, "entry": 0.0, "removed": True}] * 6
    # a small site: 31 flats, 20 still watched at 2 days, 2 at 3 days, and a removal among those 2
    small = [{"days": 0.5, "entry": 0.0, "removed": True}] * 6 + [{"days": 1.5, "entry": 0.0, "removed": False}] * 5 + [{"days": 2.0, "entry": 0.0, "removed": False}] * 18 + [{"days": 3.0, "entry": 0.0, "removed": True}, {"days": 5.0, "entry": 0.0, "removed": False}]
    assert market.axis_bound(big + small)["supported"] == 6.0                                      # the total is watched six days
    km = market.kaplan_meier(small)
    assert km["supported"] == 2.0 and km["median"] == 3.0                                          # the raw curve halves at 3 days, on 2 flats
    assert market.survival_at(km, 2)["s"] == pytest.approx(25 / 31) and market.survival_at(km, 3) is None and market.survival_at(km, 4) is None
    sm = market.summary(small)
    assert sm["supported"] == 2.0 and sm["median"] is None and sm["at"]["2"]["at_risk"] == 20 and sm["at"]["4"] is None and sm["at"]["7"] is None
    assert sm["at"]["1"]["share"] == pytest.approx(25 / 31, abs=1e-4) and sm["at"]["1"]["lo"] < sm["at"]["1"]["share"] < sm["at"]["1"]["hi"]
    assert market.summary(big)["at"]["4"]["share"] == pytest.approx(60 / 66, abs=1e-4) and market.summary(big)["at"]["7"] is None
    # no flat at all, or never 20 together: nothing is measurable
    assert market.summary([])["supported"] == 0 and all(v is None for v in market.summary(small[:15])["at"].values())


def test_greenwood_interval_matches_a_hand_computation():
    obs = [{"days": 1.0, "entry": 0.0, "removed": True}] * 10 + [{"days": 3.0, "entry": 0.0, "removed": False}] * 90
    st = market.kaplan_meier(obs)["steps"][0]
    assert st["s"] == pytest.approx(0.9) and (st["lo"], st["hi"]) == pytest.approx((0.8221, 0.9449), abs=2e-3)       # log(-log) interval of 90 % on 100 flats


# ---- initial stock or new: what an incomplete first walk missed, and a site that publishes in batches
def test_stock_missed_by_an_incomplete_first_walk_is_not_an_arrival():
    # 12 Nov: two incomplete walks (started at page 6, then page 2) see part of the stock; 13 Nov 00:25 - 00:32: the first
    # complete walk reads the rest. Coverage is the END of that walk: what it reads on the way is the stock.
    cov = {"seloger": "2026-11-13T00:32:23Z"}
    l = lambda k, first, published=None: {"key": f"seloger:{k}", "source": "seloger", "first_seen": first, "published_at": published, "dup_group": None, "status": "active", "removed_at": None}
    ls = [l(f"p{i}", "2026-11-12T22:45:00Z") for i in range(30)]                     # the incomplete walks
    ls += [l("w1", "2026-11-13T00:25:40Z"), l("w2", "2026-11-13T00:27:10Z"), l("w3", "2026-11-13T00:32:00Z"),    # the first complete walk, page after page
           l("old", "2026-11-13T14:05:00Z", "2026-10-20T10:00:00Z"),               # found by the second walk, dated by the site: stock
           l("fresh", "2026-11-13T14:05:00Z", "2026-11-13T09:00:00Z"), l("mail", "2026-11-14T06:10:00Z")]
    market.classify(ls, cov)
    by = {x["key"].split(":")[1]: (x["entry"], x["entry_basis"]) for x in ls}
    assert all(by[f"p{i}"] == ("initial", "onboarding") for i in range(30))
    assert by["w1"] == by["w2"] == by["w3"] == ("initial", "onboarding")             # w2 and w3 were "new" when coverage was the walk's first page
    assert by["old"] == ("initial", "published_before") and by["fresh"] == ("new", "published_recent") and by["mail"] == ("new", "watching")


def test_a_batch_that_replaces_part_of_the_stock_is_an_arrival_not_a_backfill():
    l = lambda k, first, removed=None: {"key": f"inli:{k}", "source": "inli", "first_seen": first, "published_at": None, "dup_group": None,
                                        "status": "removed" if removed else "active", "removed_at": removed}
    stock = [l(f"s{i}", "2026-11-12T00:36:00Z", "2026-11-16T07:08:00Z" if i < 20 else None) for i in range(80)]
    batch = [l(f"b{i}", "2026-11-16T07:08:00Z") for i in range(19)]                  # Monday morning: 19 published, 20 withdrawn; 19 of 80 online
    widened = [l(f"w{i}", "2026-11-17T20:10:00Z") for i in range(60)]                # a zone added: 60 at once on 94 online
    first_day = [l(f"d{i}", "2026-11-12T11:07:00Z") for i in range(15)]              # the day the source was set up: still read as a backfill
    ls = stock + batch + widened + first_day
    market.classify(ls, {"inli": "2026-11-12T00:36:43Z"})
    by = lambda p: {(x["entry"], x["entry_basis"]) for x in ls if x["key"].startswith("inli:" + p)}
    assert by("s") == {("initial", "onboarding")} and by("b") == {("new", "watching")} and by("w") == {("initial", "burst")} and by("d") == {("initial", "burst")}
