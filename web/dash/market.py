"""Market statistics computed from dashboard listings (adapter output shape only)."""
from __future__ import annotations

import math
from bisect import bisect_left
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")


def _day(iso: str | None) -> date | None:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(PARIS).date()


ORDER = {"active": 0, "missing": 1, "removed": 2}

# ---- was a listing already online when we started to watch its source ("initial"), or did it appear since ("new")?
WINDOW_HOURS = 24        # a source without any complete coverage yet: everything seen in its first 24 h is its stock
PUBLISHED_HOURS = 36     # published more than 36 h before we first saw it: it was there before us
BURST_FACTOR = 5         # an hour bringing 5 times the source's usual hourly arrivals is a backfill (wider search, new zone)
BURST_MIN = 10           # ... and at least 10 listings
BURST_STOCK_SHARE = 0.5  # ... and, once the source's first day is over, at least half of what it had online just before: a
                         # search made wider multiplies the stock; a site that publishes in batches (in'li: 10 to 20 flats at
                         # 11 h and 18 h, as many withdrawn) replaces a fraction of it, and those are genuine arrivals
COVER_SLACK = timedelta(seconds=90)      # listings of the first complete run are stamped a little before its end
# A "publication date" more than 180 days before our first sighting is not the day the flat was put on the market: it
# is the day the record was created (an agency reuses one record for successive tenants, a programme page keeps its
# date). The sites that expire or renew their ads never show more than about 60 days; a rental flat that stays online
# more than six months is the exception, a recycled record the rule. Such a flat is initial stock WITHOUT a date.
PUBLISHED_MAX_DAYS = 180
# ---- time online (the page's survival curve): what the time axis may show
MIN_RISK = 20            # an age at which fewer than 20 flats are watched says nothing (static/js/survival.js: MIN_RISK)
AXIS_CAP_DAYS = 90       # the axis never goes further by default


def _dt(iso, naive=timezone.utc) -> datetime | None:
    """A time stamp of the database or of a site ("2026-11-12T13:08:20Z", "2026-11-12 10:31:26") as an aware datetime."""
    if not iso or not isinstance(iso, str):
        return None
    try:
        dt = datetime.fromisoformat(iso.strip().replace(" ", "T").replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.replace(tzinfo=naive) if dt.tzinfo is None else dt


def site_date(l: dict) -> datetime | None:
    """Publication date given by the site, as it is (kept in `published_at`), when it can be read: sites that give
    none store nothing, some store 1970-01-01. A date without time zone is the site's local time (Paris). A date
    after our first sighting is not a publication date we can use."""
    p, first = _dt(l.get("published_at"), PARIS), _dt(l.get("first_seen"))
    if not p or p.year < 2005 or (first and p > first + timedelta(hours=1)):
        return None
    return p


def implausible(l: dict) -> bool:
    """The site dates the listing more than PUBLISHED_MAX_DAYS before we first saw it: not a publication date."""
    p, first = site_date(l), _dt(l.get("first_seen"))
    return bool(p and first and first - p > timedelta(days=PUBLISHED_MAX_DAYS))


def published(l: dict) -> datetime | None:
    """Publication date given by the site, when it is usable (see site_date) and plausible (see implausible)."""
    return None if implausible(l) else site_date(l)


def classify(listings: list[dict], coverage: dict | None = None) -> list[dict]:
    """Sets on every listing `entry` ("initial" | "new") and `entry_basis` (the rule that decided):

      published_before  the site dates it before our first sighting of the source, or more than 36 h before we saw it
      published_recent  the site dates it within 36 h of our first sighting of it, the source being already watched  -> new
      published_implausible  the site dates it more than 180 days before our first sighting: the date is not believed
                        (it stays in `published_at`); the flat is initial stock without a date                      -> initial
      onboarding        first seen up to the source's first complete coverage (`coverage[source]`: end of the first
                        complete collection run, or of the first complete walk of the browser extension)
      window            the source has no complete coverage yet: first seen within 24 h of its first sighting
      burst             first seen in an hour that brought at least 10 listings and 5 times the source's usual hourly
                        arrivals: a search made wider, a zone added, a backfill. After the source's first 24 h the hour
                        must also bring at least half of the stock the source had online just before: a batch that
                        replaces a fraction of the stock is how some sites publish, not a backfill
      watching          none of the above: it appeared while we were watching                                       -> new
      unknown           no date of first sighting                                                                    -> initial

    The publication date, when the site gives one, decides alone. Returns the same list."""
    coverage = coverage or {}
    by_source: dict[str, list[dict]] = {}
    for l in listings:
        by_source.setdefault(l.get("source") or "", []).append(l)
    for source, ls in by_source.items():
        firsts = [d for d in (_dt(l.get("first_seen")) for l in ls) if d]
        start = min(firsts) if firsts else None
        covered = _dt(coverage.get(source))
        rest = []                                             # no publication date, after the onboarding
        for l in ls:
            first, pub = _dt(l.get("first_seen")), published(l)
            if not first:
                l["entry"], l["entry_basis"] = "initial", "unknown"
            elif implausible(l):
                l["entry"], l["entry_basis"] = "initial", "published_implausible"
            elif pub:
                old = pub < start or first - pub > timedelta(hours=PUBLISHED_HOURS)
                l["entry"], l["entry_basis"] = ("initial", "published_before") if old else ("new", "published_recent")
            elif covered and first <= covered + COVER_SLACK:
                l["entry"], l["entry_basis"] = "initial", "onboarding"
            elif not covered and first - start <= timedelta(hours=WINDOW_HOURS):
                l["entry"], l["entry_basis"] = "initial", "window"
            else:
                l["entry"], l["entry_basis"] = "new", "watching"
                rest.append((first, l))
        # bursts: arrivals per clock hour of the source since its first sighting (every listing, dated or not)
        if rest:
            hours: dict[datetime, int] = {}
            for d in firsts:
                h = d.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
                hours[h] = hours.get(h, 0) + 1
            first_h, last_h = min(hours), max(hours)
            counts = sorted(hours.get(first_h + timedelta(hours=k), 0) for k in range(int((last_h - first_h).total_seconds() // 3600) + 1))
            typical = counts[len(counts) // 2]                # median, the empty hours included
            gone = [d for d in (_dt(l.get("removed_at")) for l in ls if l.get("status") == "removed") if d]
            for first, l in rest:
                h = first.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
                n = hours[h]
                if n < max(BURST_MIN, BURST_FACTOR * typical):
                    continue
                if first - start > timedelta(hours=WINDOW_HOURS):
                    online = sum(1 for d in firsts if d < h) - sum(1 for d in gone if d < h)      # the source's stock just before that hour
                    if n < BURST_STOCK_SHARE * online:
                        continue
                l["entry"], l["entry_basis"] = "initial", "burst"
    return listings


def flat_key(l: dict):
    """The flat a publication belongs to: its duplicate group; in a group of twin lots (kind "lots": several flats of
    one programme) each lot is a flat of its own; a publication without a group is its own flat."""
    g, d = l.get("dup_group"), l.get("dup") if isinstance(l.get("dup"), dict) else {}
    if not g:
        return ("single", l.get("key") or id(l))
    return (g, d.get("flat") if d.get("kind") == "lots" else None)


def _flat(members: list[dict]) -> dict:
    """The publications of one flat (or the ones it has on one site) as one entry: see flats()."""
    seen = sorted((m for m in members if m.get("first_seen")), key=lambda m: m["first_seen"])
    lead = next((m for m in members if m.get("entry_basis") == "published_before"), seen[0] if seen else members[0])
    status = min((m.get("status") for m in members), key=lambda s: ORDER.get(s, 3))
    removed = [m["removed_at"] for m in members if m.get("removed_at")]
    pubs = [p for p in (published(m) for m in members) if p]
    raw = [p for p in (site_date(m) for m in members) if p]
    last = [m["last_seen"] for m in members if m.get("last_seen")]
    utc = lambda ds: min(ds).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if ds else None
    return {"status": status, "first_seen": seen[0]["first_seen"] if seen else None,
            "removed_at": max(removed) if status == "removed" and removed else None,
            "source": (seen[0] if seen else members[0]).get("source"), "entry": lead.get("entry"), "entry_basis": lead.get("entry_basis"),
            "published": utc(pubs), "published_raw": utc(raw), "implausible": any(implausible(m) for m in members),
            "last_seen": max(last) if last else None, "n_publications": len(members)}


def flats(listings: list[dict]) -> list[dict]:
    """One entry per FLAT, the unit of every figure of the page: the publications of a duplicate group count once
    (twin lots of a programme are flats of their own, see flat_key). The flat is seen from its first publication, and
    REMOVED ONLY WHEN EVERY PUBLICATION IS: one publication gone while another is online, missing or not checked
    again yet is no removal. `removed_at`: the evidence that the last publication is gone (the latest removal);
    `last_seen`: the last confirmed sighting of any publication. The removal itself happened between the two (see
    observations). Its entry is the one of the publication seen first: a flat already known that turns up on a second
    site is not a new flat. A publication the site dates from before we watched makes the flat initial stock whatever
    was seen first. `published`: the earliest plausible publication date; `published_raw`: the earliest date a site
    gives, believed or not; `implausible`: a publication has a date that is not believed; `source`: the site that
    showed the flat first."""
    if any("entry" not in l for l in listings):
        classify(listings)
    groups: dict = {}
    for l in listings:
        groups.setdefault(flat_key(l), []).append(l)
    return [_flat(members) for members in groups.values()]


def site_flats(listings: list[dict]) -> list[dict]:
    """One entry per flat AND per site: the presence of a flat on one site (all the publications it has there), for
    the breakdown by site. It leaves the site when all its publications there are removed, whatever the other sites
    still show: the lifetime of a publication on that site, not of the flat. Same shape as flats(); `source` is the site."""
    if any("entry" not in l for l in listings):
        classify(listings)
    groups: dict = {}
    for l in listings:
        groups.setdefault((flat_key(l), l.get("source") or ""), []).append(l)
    out = []
    for (_, source), members in groups.items():
        out.append({**_flat(members), "source": source})
    return out


def _minute(iso: str | None) -> str | None:
    """A time stamp cut to the minute, in UTC: "2026-11-12T13:08:00Z" (None when unreadable)."""
    dt = _dt(iso)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:00Z") if dt else None


def events(flat_list: list[dict]) -> list[dict]:
    """What was seen, minute by minute: [{"t", "new", "initial", "removed"}], oldest first. `new`: flats that appeared
    while we were watching; `initial`: stock discovered (onboarding of a source, wider search, backfill). The page
    builds its finer charts (per collection run, per hour) from it, in the reader's time zone."""
    out: dict[str, dict] = {}
    at = lambda t: out.setdefault(t, {"t": t, "new": 0, "initial": 0, "removed": 0})
    for l in flat_list:
        t = _minute(l.get("first_seen"))
        if not t:
            continue
        at(t)["new" if l.get("entry") == "new" else "initial"] += 1
        r = _minute(l.get("removed_at")) if l.get("status") == "removed" else None
        if r:
            at(r)["removed"] += 1
    return [out[t] for t in sorted(out)]


def onboarding(flat_list: list[dict]) -> list[dict]:
    """Per source (the one that showed the flat first): how many flats were initial stock and how many are new, with
    the rule that decided, and when the stock was discovered (first and last sighting of an initial flat)."""
    by: dict[str, dict] = {}
    for l in flat_list:
        if not l.get("first_seen"):
            continue
        s = by.setdefault(l.get("source") or "", {"source": l.get("source") or "", "initial": 0, "new": 0, "basis": {}, "from": None, "to": None})
        s[l["entry"]] += 1
        s["basis"][l["entry_basis"]] = s["basis"].get(l["entry_basis"], 0) + 1
        if l["entry"] == "initial":
            s["from"] = min(s["from"] or l["first_seen"], l["first_seen"]); s["to"] = max(s["to"] or l["first_seen"], l["first_seen"])
    return sorted(by.values(), key=lambda s: s["from"] or "9")


# ---- time online: one observation per flat, on two clocks, and the range of ages the data says something about
def observations(flat_list: list[dict], now: datetime | None = None) -> list[dict]:
    """One observation per flat (output of flats() or site_flats()), in days:
      seen       how long we have watched it, from our first sighting. Still online (or one publication gone but not
                 all, or not found at the last passage and not confirmed): up to its LAST CONFIRMED SIGHTING, censored
                 there: a flat nobody has looked at since says nothing about the days since. Removed: we only know it
                 left between its last confirmed sighting and the moment its removal was found (an hour apart on a
                 site read every hour, several days on a site read through the owner's browser): the removal is
                 placed in the MIDDLE of that interval, never at the moment of the discovery, which would count the
                 flat as online during days nobody saw it, and after the flats seen online at the same passage have
                 stopped counting
      seen_min, seen_max   the two ends of that interval (equal to `seen` when still online)
      age        its age at that moment, from the publication date of the site; None when there is no plausible date
      age_entry  its age when we first saw it (delayed entry: it says nothing about younger ages); None likewise
      kind       "new" (appeared while watched: first sighting = publication), "dated" (initial stock with a plausible
                 publication date), "undated" (initial stock without), "implausible" (initial stock whose date is not
                 believed: handled like "undated")
      source     the site of the entry (flats(): the one that showed the flat first; site_flats(): the site)
    """
    now = now or datetime.now(timezone.utc)
    out = []
    for f in flat_list:
        first = _dt(f.get("first_seen"))
        if not first:
            continue
        removed = f.get("status") == "removed" and bool(f.get("removed_at"))
        last = _dt(f.get("last_seen"))
        if removed:
            upper = max(first, _dt(f.get("removed_at")) or first)
            lower = min(max(last or upper, first), upper)
            end = lower + (upper - lower) / 2
        else:
            end = lower = upper = last or now
        pub = _dt(f.get("published")) if f.get("entry") == "initial" else None
        if pub and pub >= first:
            pub = None
        days = lambda a, b: max(0.0, (b - a).total_seconds() / 86400)
        kind = "new" if f.get("entry") != "initial" else "dated" if pub else "implausible" if f.get("implausible") else "undated"
        out.append({"removed": removed, "kind": kind, "seen": days(first, end), "seen_min": days(first, lower), "seen_max": days(first, upper),
                    "age": days(pub, end) if pub else None, "age_entry": days(pub, first) if pub else None, "source": f.get("source")})
    return out


def clocked(obs: list[dict], clock: str, with_stock: bool = False) -> list[dict]:
    """The observations a curve is made of, as {"days", "entry", "removed"}.
      clock "observed"  time watched by us: the flats that appeared while watched, from their first sighting
                        (with_stock: the whole initial stock too, from our first sighting: durations too short)
      clock "age"       age of the listing: the same flats, plus the initial stock that has a plausible publication
                        date, from that date and entering at the age it had when first seen
                        (with_stock: the rest of the stock too, from our first sighting)"""
    out = []
    for o in obs:
        if clock == "age" and o["kind"] == "dated":
            out.append({"days": o["age"], "entry": o["age_entry"], "removed": o["removed"]})
        elif o["kind"] == "new" or with_stock:
            out.append({"days": o["seen"], "entry": 0.0, "removed": o["removed"]})
    return out


def axis_bound(obs: list[dict], min_risk: int = MIN_RISK, cap: float = AXIS_CAP_DAYS) -> dict:
    """How far the time axis of a survival curve may go. obs: [{"days", "entry"?}] (clocked()).
      supported  the age up to which at least `min_risk` flats are watched at EVERY age (in the risk set at age t:
                 entry < t <= days); 0 when the very first ages have fewer. With delayed entries the number watched
                 goes up and down with the age: a later age that happens to have enough flats again (a batch of
                 listings published the same day) does not carry the axis over the ages in between that have not
      window     the longest time a flat was watched (days - entry): what stands in when `supported` is 0
      full       the oldest age reached by any flat (what "show everything" draws)
      days       the default right end of the axis: `supported` (else `window`), never beyond `cap`
    The same rule as axisBound in static/js/survival.js."""
    ok = [o for o in obs if isinstance(o.get("days"), (int, float)) and o["days"] >= 0]
    ends = sorted(o["days"] for o in ok)
    entries = sorted((o.get("entry") or 0.0) for o in ok)
    n, supported = len(ok), 0.0
    for t in sorted(set(ends) | set(entries)):  # the number watched is constant between two of these ages
        if t <= 0:
            continue
        if (n - bisect_left(ends, t)) - (n - bisect_left(entries, t)) < min_risk:
            break
        supported = t
    window = max((o["days"] - (o.get("entry") or 0.0) for o in ok), default=0.0)
    full = ends[-1] if ends else 0.0
    return {"supported": supported, "window": window, "full": full, "days": min(cap, supported or window)}


# ---- the estimator (the same as kaplanMeier in static/js/survival.js)
HORIZONS = (1, 2, 4, 7, 14, 30)      # days at which the summaries of the API read a curve


def kaplan_meier(obs: list[dict], min_risk: int = MIN_RISK) -> dict:
    """Kaplan-Meier on [{"days", "entry"?, "removed"}] (clocked()): {"n", "events", "steps": [{"t", "s", "at_risk", "d",
    "lo", "hi"}], "median", "max_t", "supported"}.
      steps      the curve, one step per age with a removal; lo, hi: its 95 % interval (Greenwood's variance on the
                 log(-log) scale, so that it stays between 0 and 1)
      supported  the age up to which at least `min_risk` of THESE observations are watched at every age (axis_bound):
                 the curve of a group is read up to there and no further, however many flats the other groups have
      median     the first age at which the curve is at 50 % or under, None when not reached
    With delayed entries a removal at an age where fewer than `min_risk` flats are watched is counted in `events` and
    not applied to the curve."""
    data = sorted((o for o in obs if isinstance(o.get("days"), (int, float)) and o["days"] >= 0), key=lambda o: o["days"])
    n = len(data)
    delayed = any((o.get("entry") or 0) > 0 for o in data)
    steps, s, i, events, median, var = [], 1.0, 0, 0, None, 0.0
    while i < n:
        t, d, j = data[i]["days"], 0, i
        while j < n and data[j]["days"] == t:
            d += 1 if data[j]["removed"] else 0
            j += 1
        at_risk = n - i
        if delayed and d:
            at_risk = sum(1 for k in range(i, n) if not ((data[k].get("entry") or 0) >= t))
        if d and delayed and at_risk < min_risk:
            events += d
        elif d:
            s *= 1 - d / at_risk
            events += d
            if at_risk > d:
                var += d / (at_risk * (at_risk - d))
            lo, hi = _interval(s, var)
            steps.append({"t": t, "s": s, "at_risk": at_risk, "d": d, "lo": lo, "hi": hi})
            if median is None and s <= 0.5:
                median = t
        i = j
    return {"n": n, "events": events, "steps": steps, "median": median, "max_t": data[-1]["days"] if n else 0.0,
            "supported": axis_bound(data, min_risk)["supported"]}


def _interval(s: float, var: float) -> tuple[float, float]:
    """95 % interval of a survival value from Greenwood's sum, on the log(-log) scale."""
    if not (0 < s < 1):
        return (s, s)
    w = math.exp(1.96 * math.sqrt(var) / abs(math.log(s)))
    return (s ** w, s ** (1 / w))


def survival_at(km: dict, t: float) -> dict | None:
    """The curve at age t: {"s", "lo", "hi", "at_risk"}; None beyond the age the curve supports ("pas mesurable")."""
    if not (0 <= t <= km["supported"]):
        return None
    out = {"s": 1.0, "lo": 1.0, "hi": 1.0}
    for st in km["steps"]:
        if st["t"] > t:
            break
        out = {"s": st["s"], "lo": st["lo"], "hi": st["hi"]}
    return out


def summary(obs: list[dict], min_risk: int = MIN_RISK) -> dict:
    """What one curve says, in figures: flats, removals, how far it can be read, and the share still online at each
    horizon it supports (None: not measurable), with its interval and the number of flats watched that long."""
    km = kaplan_meier(obs, min_risk)
    ends = [o["days"] for o in obs]
    at = {}
    for h in HORIZONS:
        v = survival_at(km, h)
        at[str(h)] = None if v is None else {"share": round(v["s"], 4), "lo": round(v["lo"], 4), "hi": round(v["hi"], 4),
                                             "at_risk": sum(1 for o in obs if o["days"] >= h and not ((o.get("entry") or 0) >= h))}
    med = km["median"] if km["median"] is not None and km["median"] <= km["supported"] else None
    return {"n": len(ends), "removed": sum(1 for o in obs if o["removed"]), "supported": round(km["supported"], 3),
            "median": None if med is None else round(med, 3), "at": at}


def survival(flat_list: list[dict], now: datetime | None = None, by_site: list[dict] | None = None) -> dict:
    """What the page needs to draw the time online honestly: since when we watch, the rules, how many flats feed
    each clock and how far its axis may go. `summary`: the headline curve in figures (flats, removed only when gone
    everywhere). `sites` (by_site: output of site_flats()): the same per site, for the presence of a flat on that
    site, on the default clock (arrived on the site while it was watched, timed from our first sighting there)."""
    now = now or datetime.now(timezone.utc)
    obs = observations(flat_list, now)
    firsts = [d for d in (_dt(f.get("first_seen")) for f in flat_list) if d]
    start = min(firsts) if firsts else None
    kinds = {k: sum(1 for o in obs if o["kind"] == k) for k in ("new", "dated", "undated", "implausible")}
    out = {"window_start": start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if start else None,
           "window_days": round(max(0.0, (now - start).total_seconds() / 86400), 3) if start else 0.0,
           "published_max_days": PUBLISHED_MAX_DAYS, "min_risk": MIN_RISK, "axis_cap_days": AXIS_CAP_DAYS, "kinds": kinds,
           "event_time": "midpoint"}
    for clock in ("observed", "age"):
        sel = clocked(obs, clock)
        out[clock] = {"n": len(sel), "removed": sum(1 for o in sel if o["removed"]), **{k: round(v, 3) for k, v in axis_bound(sel).items()}}
    out["summary"] = summary(clocked(obs, "observed"))
    if by_site is not None:
        per: dict[str, list[dict]] = {}
        for o in observations(by_site, now):
            per.setdefault(o["source"] or "", []).append(o)
        out["sites"] = [{"source": src, **summary(clocked(os_, "observed"))} for src, os_ in sorted(per.items())]
    return out


def stats(listings: list[dict], today: date | None = None, now: datetime | None = None) -> dict:
    """Per day (Paris time): flats online at the end of the day, new flats, initial stock discovered, removals.
    A flat published several times (duplicate group) counts once.

    The unit is the flat everywhere: it is removed (`removed`, `n_removed`, the events) only when every publication
    is, at the moment the last one was found gone.
    `new` counts only the flats that appeared while their source was watched; the stock found when a source is
    first collected (or its search made wider) is in `initial` (see classify). A listing is online from first_seen
    until removed_at; "missing" listings (not yet confirmed removed) still count as online.
    """
    today = today or datetime.now(PARIS).date()
    raw, listings = listings, flats(listings)
    firsts = [(d, l) for l in listings if (d := _day(l.get("first_seen")))]
    if not firsts:
        return {"days": [], "events": [], "onboarding": [], "n_listings": 0, "n_removed": 0, "n_active": 0, "n_missing": 0, "n_new": 0, "n_initial": 0,
                "first_day": None, "last_day": None, "history_days": 0, "survival": survival([], now)}
    start = min(d for d, _ in firsts)
    new, stock, removed = {}, {}, {}
    for d, l in firsts:
        which = new if l.get("entry") == "new" else stock
        which[d] = which.get(d, 0) + 1
        r = _day(l.get("removed_at")) if l.get("status") == "removed" else None
        if r:
            removed[r] = removed.get(r, 0) + 1
    days, online, d = [], 0, start
    while d <= today:
        online += new.get(d, 0) + stock.get(d, 0) - removed.get(d, 0)
        days.append({"day": d.isoformat(), "online": online, "new": new.get(d, 0), "stock": stock.get(d, 0), "removed": removed.get(d, 0),
                     "initial": False})         # kept for older pages: no day is left out of the flow any more
        d += timedelta(days=1)
    return {"days": days, "events": events(listings), "onboarding": onboarding(listings), "n_listings": len(firsts), "n_removed": sum(removed.values()),
            "n_new": sum(new.values()), "n_initial": sum(stock.values()),
            "n_active": sum(1 for _, l in firsts if l.get("status") == "active"),
            "n_missing": sum(1 for _, l in firsts if l.get("status") == "missing"),
            "first_day": start.isoformat(), "last_day": today.isoformat(), "history_days": (today - start).days,
            "survival": survival(listings, now, site_flats(raw))}
