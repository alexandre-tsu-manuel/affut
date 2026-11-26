"""Real monthly cost (energy on top of the rent) and effective surface. Shape in SCHEMA.md ("Real cost and
effective surface"). Pure functions of one listing row, its AI sheet (`ai.home`, optional) and config.toml
(`[energy]`, `[surface_eff]`): every coefficient and unit price is there, with its source.

Nothing here guesses a missing fact silently: a default or an assumption is written in `assumptions`
(energy) or flagged `assumed` (surface), and a missing input means no adjustment.
"""
from __future__ import annotations

import json
import re

DPE_LETTERS = "ABCDEFG"
ENERGIES = ("electricite", "gaz", "reseau_chaleur", "fioul", "pompe_a_chaleur", "bois", "autre")
OUTDOOR_KINDS = ("jardin", "terrasse", "balcon", "loggia")
LAYOUT_KEYS = ("main_bedroom_m2", "main_bedroom_ok", "bedroom_cupboard", "office_room", "living_m2",
               "living_fits_sofa", "living_reason", "wc_separate", "wc_count", "bedroom_count")
OUTDOOR_KEYS = ("kind", "m2", "ground_floor", "private", "enclosed", "cat_safe")
ENERGY_DETAIL_KEYS = ("annual_low", "annual_high", "annual_used", "method", "heating_collective", "heating_energy",
                      "heating_in_charges", "assumptions", "hot_water_inferred", "hot_water_basis",
                      "hot_water_removed", "charges_m2", "stated_month", "dpe_month", "discrepancy")


def _num(v, lo: float, hi: float) -> float | None:
    """A number inside [lo, hi], else None (source payloads hold zeros and typing mistakes)."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if lo <= x <= hi else None


def _first(*values):
    return next((v for v in values if v is not None), None)


def _true(v) -> bool | None:
    """Source flags that default to false/0 when not filled: only a true value is information."""
    return True if v in (True, 1, "1", "true") else None


# ---- structured facts of the raw source payloads -----------------------------------------------
COST_RE = re.compile(
    r"d[ée]penses?\s+annuelles?\s+d\W?\s?[ée]nergie[^€\d]{0,120}?(?:entre\s+)?(\d[\d\s.,]*?)\s*(?:€|euros?|eur)?\s*"
    r"(?:et|à|a|-)\s*(\d[\d\s.,]*?)\s*(?:€|euros?|eur)", re.I | re.S)


def _euros(s: str) -> float | None:
    s = re.sub(r"\s", "", s)
    s = re.sub(r"[.,]\d{2}$", "", s)          # "1370.00" / "1 370,00"
    s = re.sub(r"[.,]", "", s)                # thousands separator
    return _num(s, 1, 1e6)


def stated_cost_in_text(text: str | None) -> dict | None:
    """The legal mention "montant estimé des dépenses annuelles d'énergie ... entre X € et Y €" of an ad."""
    m = COST_RE.search(text or "")
    if not m:
        return None
    lo, hi = _euros(m.group(1)), _euros(m.group(2))
    if lo is None or hi is None:
        return None
    tail = re.split(r"[.!?]\s", (text or "")[m.end():m.end() + 160])[0]      # "... sur les années 2021, 2022 et 2023"
    years = re.findall(r"\b20[12]\d\b", tail) if re.search(r"ann[ée]e|prix", tail, re.I) else []
    return {"low": lo, "high": hi, "ref_year": int(years[-1]) if years else None,
            "ref_years": sorted({int(y) for y in years})}


def source_facts(l: dict) -> dict:
    """Facts the source publishes in its payload (`raw_json`) that the normalized columns do not hold:
    DPE value and date, stated annual energy cost, WC / bathroom counts, cellar, outdoor flags.
    No value is derived from the description here. Keys are present only when known."""
    raw = l.get("raw_json") or {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = {}
    s, d = raw.get("search") or {}, raw.get("detail") or {}
    if not isinstance(s, dict):
        s = {}
    if not isinstance(d, dict):
        d = {}
    out: dict = {}
    src = l.get("source")
    feats: list[str] = []
    if src == "bienici":
        out["dpe_value"] = _num(s.get("energyValue"), 1, 1000)
        out["dpe_date"] = (s.get("energyPerformanceDiagnosticDate") or "")[:10] or None
        out["energy_cost_low"] = s.get("minEnergyConsumption")
        out["energy_cost_high"] = s.get("maxEnergyConsumption")
        out["energy_cost_ref_year"] = _num((s.get("energySimulationReferenceDate") or "")[:4], 2010, 2100)
        out["wc_count"] = _num(s.get("toiletQuantity"), 1, 6)
        out["wc_separate"] = _true(s.get("hasSeparateToilet"))
        baths = [_num(s.get(k), 0, 6) for k in ("bathroomsQuantity", "showerRoomsQuantity")]
        out["bathroom_count"] = sum(b for b in baths if b) or None
        out["cellar"] = _true(s.get("hasCellar")) or (True if _num(s.get("cellarsOrUndergroundsQuantity"), 1, 9) else None)
        out["garden"] = _true(s.get("hasGarden"))
        out["terrace"] = _true(s.get("hasTerrace")) or (True if _num(s.get("terracesQuantity"), 1, 9) else None)
        out["balcony"] = _true(s.get("hasBalcony")) or (True if _num(s.get("balconyQuantity"), 1, 9) else None)
        out["balcony_m2"] = _num(s.get("balconySurfaceArea"), 0.5, 200)
        out["veranda"] = _true(s.get("hasConservatory"))
    elif src == "jinka":
        info = s.get("dpe_infos") if isinstance(s.get("dpe_infos"), dict) else {}
        out["dpe_value"] = _num(info.get("valeur_energie"), 1, 1000)
        m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", str(info.get("dpe_infos_date_done") or ""))
        out["dpe_date"] = f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else None
        amounts = info.get("amounts") if isinstance(info.get("amounts"), list) else []
        if len(amounts) == 2:
            out["energy_cost_low"], out["energy_cost_high"] = amounts
        years = re.findall(r"20\d\d", str(info.get("years_ref") or ""))
        out["energy_cost_ref_year"] = int(years[-1]) if years else None
        out["energy_cost_ref_years"] = sorted({int(y) for y in years}) or None
        f = s.get("features") if isinstance(s.get("features"), dict) else {}
        baths = [_num(f.get(k), 1, 6) for k in ("bath", "shower")]
        out["bathroom_count"] = sum(b for b in baths if b) or None
        out["cellar"], out["garden"] = _true(f.get("cave")), _true(f.get("garden"))
        out["terrace"], out["balcony"] = _true(f.get("terracy")), _true(f.get("balcony"))
    elif src in ("inli", "cdchabitat"):
        out["dpe_value"] = _num(d.get("dpe_value"), 1, 1000)
        feats = [str(x) for x in d.get("features")] if isinstance(d.get("features"), list) else []
        low = [x.lower() for x in feats]
        out["cellar"] = True if any(x in ("cave", "cellier") for x in low) else None
        out["garden"] = True if any(x == "jardin" for x in low) else None
        out["terrace"] = True if any(x == "terrasse" for x in low) else None
        out["balcony"] = True if any(x == "balcon" for x in low) else None
        out["loggia"] = True if any(x == "loggia" for x in low) else None
        out["hot_water_in_charges"] = True if "eau chaude comprise" in low else None
        out["heating_in_charges"] = True if any("chauffage compris" in x for x in low) else None
        out["features"] = feats
    elif src in ("leboncoin", "seloger", "pap"):
        # browser captures (appart/captures.py): the facts were normalised by the capture parser
        cap = raw.get("capture") if isinstance(raw.get("capture"), dict) else {}
        f = cap.get("facts") if isinstance(cap.get("facts"), dict) else {}
        out["energy_cost_low"], out["energy_cost_high"] = f.get("energy_cost_low"), f.get("energy_cost_high")
        out["bathroom_count"] = _num(f.get("bathroom_count"), 1, 6)
        for k in ("cellar", "garden", "terrace", "balcony", "hot_water_in_charges", "heating_in_charges"):
            out[k] = _true(f.get(k))
        # stated by a SeLoger ad page only (absent from the other captures: nothing changes for them)
        out["dpe_value"] = _num(f.get("dpe_value"), 1, 1000)
        out["energy_cost_ref_year"] = _num(f.get("energy_cost_ref_year"), 2010, 2100)
        out["wc_count"] = _num(f.get("wc_count"), 1, 6)
        out["wc_separate"] = f.get("wc_separate") if isinstance(f.get("wc_separate"), bool) else None
        out["balcony_m2"] = _num(f.get("balcony_m2"), 0.5, 200)
    lo, hi = _num(out.get("energy_cost_low"), 100, 9000), _num(out.get("energy_cost_high"), 100, 9000)
    if lo is None or hi is None or lo > hi:          # both or nothing; a range of 10 000 EUR is a typing mistake
        out.pop("energy_cost_low", None), out.pop("energy_cost_high", None), out.pop("energy_cost_ref_year", None)
        out.pop("energy_cost_ref_years", None)
    else:
        out["energy_cost_low"], out["energy_cost_high"] = lo, hi
    for k in ("wc_count", "bathroom_count", "energy_cost_ref_year"):
        if out.get(k) is not None:
            out[k] = int(out[k])
    return {k: v for k, v in out.items() if v is not None}


# ---- heating facts ---------------------------------------------------------------------------
def parse_heating(text: str | None) -> dict:
    """{"collective": bool|None, "energy": str|None} from a source heating string ("gaz collectif", ...)."""
    t = (text or "").lower()
    coll, ind = "collecti" in t, "individuel" in t
    energy = None
    for pat, name in ((r"pompe\s+[àa]\s+chaleur|\bpac\b", "pompe_a_chaleur"), (r"urbain|r[ée]seau de chaleur", "reseau_chaleur"),
                      (r"fioul|fuel", "fioul"), (r"\bgaz\b", "gaz"), (r"[ée]lectri", "electricite"),
                      (r"\bbois\b|granul", "bois")):
        if re.search(pat, t):
            energy = name
            break
    return {"collective": None if coll == ind else coll, "energy": energy}


HEAT_COLL_RE = re.compile(r"chauffage[^.\n]{0,40}?collecti|collecti[^.\n]{0,20}?chauffage", re.I)
HEAT_IND_RE = re.compile(r"chauffage[^.\n]{0,40}?individuel|chaudi[èe]re individuelle", re.I)
ECS_COLL_RE = re.compile(r"eau chaude[^.\n]{0,40}?collecti|chauffage et (?:l')?eau chaude[^.\n]{0,20}collecti|"
                         r"eau chaude[^.\n]{0,30}?(?:comprise|incluse)", re.I)


def heating_facts(l: dict, facts: dict, home: dict) -> dict:
    """Heating mode and energy: the source's structured field first, then the AI sheet, then plain rules on
    the description. `origin` tells which one answered for the mode."""
    src = parse_heating(" ".join([l.get("heating") or ""] + facts.get("features", [])))
    desc = l.get("description") or ""
    txt_coll = True if HEAT_COLL_RE.search(desc) else (False if HEAT_IND_RE.search(desc) else None)
    ai_coll = {"collectif": True, "individuel": False}.get(home.get("heating_mode"))
    collective = _first(src["collective"], ai_coll, txt_coll)
    origin = ("source" if src["collective"] is not None else "ai" if ai_coll is not None
              else "text" if txt_coll is not None else None)
    ai_energy = home.get("heating_energy") if home.get("heating_energy") in ENERGIES else None
    hot_water = _first(home.get("hot_water_collective"), facts.get("hot_water_in_charges"),
                       home.get("hot_water_in_charges"), True if ECS_COLL_RE.search(desc) else None)
    in_charges = _first(home.get("heating_in_charges"), facts.get("heating_in_charges"), collective)
    return {"collective": collective, "origin": origin, "energy": _first(src["energy"], ai_energy),
            "hot_water_collective": hot_water, "in_charges": in_charges}


# ---- hot water when heating is collective and the listing does not say --------------------------
# Production of one's own hot water named in the description ("compteur d'eau chaude individuel" is a meter of a
# collective production: not a clue).
ECS_IND_RE = re.compile(r"eau chaude[^.\n]{0,40}?individuel|production d.eau chaude[^.\n]{0,30}?(?:[ée]lectrique|individuel)|"
                        r"ballon d.eau chaude|ballon (?:[ée]lectrique|thermodynamique)|cumulus|chauffe[- ]eau", re.I)
HEAT_LABEL = {"gaz": "au gaz", "reseau_chaleur": "par réseau de chaleur", "fioul": "au fioul",
              "electricite": "électrique", "pompe_a_chaleur": "par pompe à chaleur", "bois": "au bois"}


def _fr(x: float, nd: int = 1) -> str:
    return f"{x:.{nd}f}".replace(".", ",")


def infer_hot_water(l: dict, energy: str | None, conf: dict) -> dict:
    """Collective heating, hot water not stated: {"outcome": "collective" | "individual" | "uncertain",
    "removed": share of the hot-water part taken out (1 / 0 / `uncertain_removed`), "why": French reason,
    "charges_m2"}. Rules and their calibration in config.toml `[energy.hot_water]` and SCHEMA.md."""
    hw = conf.get("hot_water") or {}
    surface, charges = _num(l.get("surface"), 9, 1000), _num(l.get("charges"), 1, 5000)
    cpm = charges / surface if surface and charges else None
    out = {"charges_m2": round(cpm, 2) if cpm is not None else None}
    desc = l.get("description") or ""
    clue = next((m for m in ECS_IND_RE.finditer(desc)
                 if "compteur" not in desc[max(0, m.start() - 30):m.end()].lower()), None)
    heat = "chauffage collectif " + HEAT_LABEL.get(energy, "(énergie non précisée)")
    threshold = hw.get("collective_charges_m2")
    charge_energies = hw.get("charges_rule_energies") or []
    if clue:
        return {**out, "outcome": "individual", "removed": 0.0,
                "why": f"l'annonce mentionne « {clue.group(0).strip()} » → supposée individuelle, part comptée"}
    if energy in (hw.get("collective_energies") or []):
        return {**out, "outcome": "collective", "removed": 1.0,
                "why": f"{heat} (il produit presque toujours l'eau chaude aussi) → supposée collective, part retirée"}
    if (cpm is not None and threshold is not None and cpm >= threshold
            and (energy if energy is not None else "inconnue") in charge_energies):
        return {**out, "outcome": "collective", "removed": 1.0,
                "why": f"charges de {_fr(cpm)} €/m²/mois et {heat} → supposée collective, part retirée"}
    half = float(hw.get("uncertain_removed", 0.5))
    if cpm is None:
        basis = "charges inconnues"
    elif threshold is not None and cpm < threshold:
        basis = f"charges de {_fr(cpm)} €/m²/mois (sous {_fr(threshold)} €/m²)"
    else:
        basis = f"charges de {_fr(cpm)} €/m²/mois mais {heat}"
    return {**out, "outcome": "uncertain", "removed": half,
            "why": f"{basis} → incertain : {round((1 - half) * 100)} % de la part comptée, fourchette élargie"}


def default_ref_years(dpe_date: str | None, index: dict) -> tuple[list[int], str]:
    """Reference years of a stated amount whose years are not given, and the reason (French). DPE dated from
    `dpe_prices_switch` on: mean prices of `years_new_dpe`; before: `years_old_dpe`; undated: `years_no_dpe_date`.
    Older config (only `default_year`): that year."""
    if dpe_date and index.get("dpe_prices_switch") and index.get("years_new_dpe") and index.get("years_old_dpe"):
        new = dpe_date >= index["dpe_prices_switch"]
        return ([int(y) for y in index["years_new_dpe" if new else "years_old_dpe"]],
                f"DPE du {dpe_date}" + (" établi après juin 2024" if new else " établi avant juillet 2024"))
    if not dpe_date and index.get("years_no_dpe_date"):
        return [int(y) for y in index["years_no_dpe_date"]], "DPE non daté"
    if index.get("default_year"):
        return [int(index["default_year"])], ""
    return [], ""


def _years_label(years: list[int]) -> str:
    return (f"{years[0]}-{years[-1]}" if len(years) > 2 and years == list(range(years[0], years[-1] + 1))
            else ", ".join(str(y) for y in years))


# ---- energy cost ---------------------------------------------------------------------------------
PERIOD_OF_YEAR = ((1950, "before_1950"), (1975, "1950_1975"), (2000, "1975_2000"), (2015, "2000_2015"))


def building_period(year_built, ai: dict | None) -> str | None:
    y = _num(year_built, 1500, 2100)
    if y is not None:
        return next((name for limit, name in PERIOD_OF_YEAR if y < limit), "after_2015")
    p = ((ai or {}).get("building_period") or {}).get("value")
    return p if p and p != "unknown" else None


def _unit_cost(ep_kwh: float, energy: str, coef_elec: float, conf: dict) -> float:
    """Euros for `ep_kwh` of primary energy delivered by `energy` (consumption part only)."""
    if energy in ("electricite", "pompe_a_chaleur"):
        return ep_kwh / coef_elec * conf["elec_kwh"]
    if energy == "gaz":                      # the DPE counts kWh PCI, the bill counts kWh PCS
        return ep_kwh * conf["gas_pcs_per_pci"] * conf["gas_kwh"]
    return ep_kwh * conf[{"reseau_chaleur": "district_kwh", "fioul": "fuel_kwh", "bois": "wood_kwh"}.get(energy, "district_kwh")]


def _then(years: list[int], key: str, conf: dict) -> float | None:
    """Mean value of table `[energy.index].<key>` over the reference years (a year outside the table uses
    the nearest one); None when the table is missing."""
    table = (conf.get("index") or {}).get(key) or {}
    if not table or not years:
        return None
    known = sorted(int(y) for y in table)
    values = [table[str(min(max(int(y), known[0]), known[-1]))] for y in years]
    return sum(values) / len(values)


def price_index(years: list[int], energy: str, conf: dict) -> float:
    """Today's kWh price / mean kWh price of the reference years, for "elec" or "gas"; 1.0 without a table."""
    then = _then(years, energy, conf)
    return 1.0 if not then else conf["elec_kwh" if energy == "elec" else "gas_kwh"] / then


def reindex_stated(amount: float, years: list[int], gas: bool, electric_heat: bool, w_gas: float, conf: dict) -> tuple:
    """A stated yearly amount (subscriptions included, prices of `years`) at today's prices:
    (amount - subscriptions of then, floored at 0) x kWh factor + subscriptions of today.
    `gas`: individual gas heating (gas + electricity contracts; kWh factor weighted by what gas, on the share
    `w_gas` of the primary energy, and electricity cost at the prices of then). Returns (amount, kWh factor)."""
    k_elec = price_index(years, "elec", conf)
    ratio_9 = conf["elec_sub_9kva"] / conf["elec_sub_6kva"] if electric_heat else 1.0
    sub_then = (_then(years, "elec_sub", conf) or 0.0) * ratio_9
    sub_now = (conf["elec_sub_9kva"] if electric_heat else conf["elec_sub_6kva"]) if sub_then else 0.0
    factor = k_elec
    if gas:
        k_gas = price_index(years, "gas", conf)
        cost_gas = w_gas * conf["gas_pcs_per_pci"] * (_then(years, "gas", conf) or 0.0)
        cost_elec = (1 - w_gas) / conf["elec_coef_old"] * (_then(years, "elec", conf) or 0.0)
        if cost_gas + cost_elec > 0:
            factor = (cost_gas * k_gas + cost_elec * k_elec) / (cost_gas + cost_elec)
        gas_then = _then(years, "gas_sub", conf)
        if gas_then:
            sub_then, sub_now = sub_then + gas_then, sub_now + conf["gas_sub"]
    return max(0.0, amount - sub_then) * factor + sub_now, factor


def energy_cost(l: dict, facts: dict, home: dict, ai: dict | None, conf: dict) -> dict:
    """`energy_cost_detail` plus `month`. Method, in order: the range stated by the ad, the DPE value, the
    DPE letter (class midpoint), the construction period; null when nothing is known."""
    heat = heating_facts(l, facts, home)
    notes: list[str] = []
    out = {"month": None, "annual_low": None, "annual_high": None, "annual_used": None, "method": None,
           "heating_collective": heat["collective"], "heating_energy": heat["energy"],
           "heating_in_charges": heat["in_charges"], "hot_water_collective": heat["hot_water_collective"],
           "heating_origin": heat["origin"], "assumptions": notes, "hot_water_inferred": None,
           "hot_water_basis": None, "hot_water_removed": None, "charges_m2": None, "stated_month": None,
           "dpe_month": None, "discrepancy": None}
    surface = _num(l.get("surface"), 9, 1000)
    letter = l.get("dpe") if l.get("dpe") in tuple(DPE_LETTERS) else None
    value = _first(facts.get("dpe_value"), _num(home.get("dpe_value"), 1, 1000))
    period = building_period(l.get("year_built"), ai)
    out["dpe"], out["dpe_value"] = letter, value

    # the listing's own statement: source payload, then the legal mention in the text, then the AI sheet
    stated = None
    if facts.get("energy_cost_low") is not None:
        stated = {"low": facts["energy_cost_low"], "high": facts["energy_cost_high"],
                  "ref_year": facts.get("energy_cost_ref_year"), "origin": "source"}
        if facts.get("energy_cost_ref_years"):
            stated["ref_years"] = facts["energy_cost_ref_years"]
    else:
        t = stated_cost_in_text(l.get("description"))
        if t and _num(t["low"], 100, 9000) and _num(t["high"], 100, 9000) and t["low"] <= t["high"]:
            stated = {**t, "origin": "text"}
        elif (_num(home.get("energy_cost_low"), 100, 9000) and _num(home.get("energy_cost_high"), 100, 9000)
              and home["energy_cost_low"] <= home["energy_cost_high"]):
            stated = {"low": home["energy_cost_low"], "high": home["energy_cost_high"],
                      "ref_year": home.get("energy_cost_ref_year"), "origin": "ai"}
    out["stated"] = stated

    # which class do the usage shares come from
    share_letter = letter
    if share_letter is None and value is not None:
        share_letter = next((k for k in DPE_LETTERS if value < (conf["class_bounds"][k][1])), "G")
    if share_letter is None and period:
        share_letter = next((k for k in DPE_LETTERS if conf["period_kwh"][period] < conf["class_bounds"][k][1]), "G")
    shares = conf["shares"][share_letter or "D"]
    s_heat, s_ecs = shares["heating"], shares["hot_water"]
    s_other = max(0.0, 1 - s_heat - s_ecs)

    collective = heat["collective"] is True
    ecs_collective = heat["hot_water_collective"] is True
    # share of the hot-water part already in the charges: 1 known collective, 0 known individual or individual
    # heating; collective heating with hot water not stated: inferred (infer_hot_water), the range spans 0..1
    # when the inference is "uncertain"
    w_ecs = w_lo = w_hi = 1.0 if ecs_collective else 0.0
    if collective:
        notes.append(f"chauffage collectif : déjà payé dans les charges, part retirée ({round(s_heat * 100)} % "
                     f"des 5 usages du DPE en classe {share_letter or 'D'})")
    elif heat["collective"] is None:
        notes.append("mode de chauffage non précisé : compté comme individuel (à la charge du locataire)")
    if ecs_collective:
        notes.append(f"eau chaude collective ou comprise : part retirée ({round(s_ecs * 100)} %)")
    elif collective and heat["hot_water_collective"] is False:
        notes.append("eau chaude individuelle (annonce)")
    elif collective:
        inf = infer_hot_water(l, heat["energy"], conf)
        w_ecs = w_lo = w_hi = inf["removed"]
        if inf["outcome"] == "uncertain":
            w_lo, w_hi = 1.0, 0.0
        out.update(hot_water_inferred=inf["outcome"], hot_water_basis=inf["why"], charges_m2=inf["charges_m2"])
        notes.append(f"eau chaude : non précisée ; {inf['why']} ({round(s_ecs * 100)} % des 5 usages)")
    out["hot_water_removed"] = w_ecs if collective or ecs_collective else 0.0
    paid_share = (s_heat if collective else 0.0) + s_ecs * w_ecs           # already in the charges

    # estimate from the DPE (also computed next to a stated amount, as a cross-check)
    ep_m2, basis, lo_hi = None, None, None
    if value is not None:
        ep_m2, basis = value, "dpe_valeur"
        lo_hi = (value * (1 - conf["range_pct"]), value * (1 + conf["range_pct"]))
    elif letter:
        ep_m2, basis = conf["class_mid"][letter], "dpe_classe"
        lo_hi = tuple(conf["class_bounds"][letter])
    elif period:
        ep_m2, basis = conf["period_kwh"][period], "periode"
        lo_hi = (ep_m2 * (1 - conf["period_range_pct"]), ep_m2 * (1 + conf["period_range_pct"]))

    def from_dpe(kwh_m2: float, explain: bool = False, w: float | None = None) -> tuple[float, dict]:
        w = w_ecs if w is None else w
        energy = heat["energy"]
        if energy is None or energy == "autre":
            energy = "electricite"
            if explain and not collective:
                notes.append("énergie de chauffage non précisée : électricité supposée")
        ecs_energy = energy if not collective else "electricite"
        if explain and collective and w < 1:
            notes.append("eau chaude individuelle supposée électrique")
        date = facts.get("dpe_date") or home.get("dpe_date")
        recent = (date >= conf["elec_coef_switch"]) if date else (_num(l.get("year_built"), 2026, 2100) is not None)
        coef = conf["elec_coef_new"] if recent else conf["elec_coef_old"]
        ep = kwh_m2 * surface
        parts = {"heating": 0.0 if collective else _unit_cost(ep * s_heat, energy, coef, conf),
                 "hot_water": (1 - w) * _unit_cost(ep * s_ecs, ecs_energy, coef, conf),
                 "other": _unit_cost(ep * s_other, "electricite", coef, conf)}
        electric_heat = not collective and energy in ("electricite", "pompe_a_chaleur")
        subs = conf["elec_sub_9kva"] if electric_heat else conf["elec_sub_6kva"]
        if not collective and energy == "gaz":
            subs += conf["gas_sub"]
        parts["subscriptions"] = subs
        if explain:
            notes.append(f"coefficient électricité {coef} ("
                         + (f"DPE du {date}" if date else "logement neuf" if recent else "date du DPE inconnue : ancien coefficient")
                         + ")")
            notes.append("abonnement électricité " + ("9 kVA" if electric_heat else "6 kVA")
                         + (" + abonnement gaz" if not collective and energy == "gaz" else "") + " compris")
        return sum(parts.values()), {k: round(v) for k, v in parts.items()}

    dpe_estimate = None
    if ep_m2 is not None and surface:
        dpe_estimate = from_dpe(ep_m2)[0]
        out["annual_dpe_estimate"] = round(dpe_estimate)

    if stated and conf.get("prefer_stated", True):
        # The stated amount covers the 5 usages, subscriptions included, whoever pays them. What is already in
        # the charges is removed from the part above the electricity subscription, which the tenant always pays.
        heat_paid = s_heat if collective else 0.0
        sub = conf["elec_sub_6kva"] if (collective or ecs_collective) else 0.0
        # ... and it is at the prices of its reference year(s): re-indexed to today's prices first; years not
        # given: deduced from the DPE date (default_ref_years)
        index = conf.get("index") or {}
        years = stated.get("ref_years") or ([stated["ref_year"]] if stated.get("ref_year") else [])
        year_known, why_years = bool(years), ""
        if not years:
            years, why_years = default_ref_years(facts.get("dpe_date") or home.get("dpe_date"), index)
        gas_ind = not collective and heat["energy"] == "gaz"
        electric_ind = not collective and heat["energy"] in ("electricite", "pompe_a_chaleur")
        mid = (stated["low"] + stated["high"]) / 2

        def rest(amount: float, w: float = w_ecs) -> float:
            amount = reindex_stated(amount, years, gas_ind, electric_ind, s_heat + s_ecs, conf)[0]
            return min(amount, sub) + max(0.0, amount - sub) * (1 - heat_paid - s_ecs * w)

        mid_now, factor = reindex_stated(mid, years, gas_ind, electric_ind, s_heat + s_ecs, conf)
        stated["index_factor"], stated["index_total"] = round(factor, 3), round(mid_now / mid, 3)
        out.update(method="annonce", annual_low=round(rest(stated["low"], w_lo)),
                   annual_high=round(rest(stated["high"], w_hi)), annual_used=round(rest(mid)))
        stated["ref_years_used"] = years
        label = (("prix " + ", ".join(str(y) for y in years)) if year_known else
                 (f"année de prix inconnue, {years[0]} supposée" if len(years) == 1 else
                  f"année de prix inconnue, prix moyens {_years_label(years)} supposés")
                 + (f", {why_years}" if why_years else "") if years else "année de prix inconnue")
        notes.insert(0, f"montant de l'annonce ({label}, abonnements compris)"
                     + ((f" réindexé aux prix {conf.get('price_year', 2026)} : consommation ×{factor:.2f}, "
                         f"abonnements actualisés, soit ×{mid_now / mid:.2f}").replace(".", ",")
                        if index else ", non réévalué"))
    elif dpe_estimate is not None:
        used, breakdown = from_dpe(ep_m2, explain=True)
        low, high = from_dpe(lo_hi[0], w=w_lo)[0], from_dpe(lo_hi[1], w=w_hi)[0]
        out.update(method=basis, annual_low=round(low), annual_high=round(high), annual_used=round(used),
                   breakdown=breakdown)
        if basis == "dpe_valeur":
            first = f"estimé d'après le DPE : {value:g} kWh/m²/an × {surface:g} m²"
        elif basis == "dpe_classe":
            first = (f"estimé d'après la classe DPE {letter} (milieu de classe {conf['class_mid'][letter]:g} "
                     f"kWh/m²/an) × {surface:g} m²")
        else:
            first = (f"pas de DPE : estimé d'après la période de construction ({ep_m2:g} kWh/m²/an supposés), "
                     f"très incertain")
        notes.insert(0, first)
    else:
        notes.append("ni montant annoncé, ni DPE, ni période de construction : coût d'énergie inconnu"
                     if surface else "surface inconnue : coût d'énergie non calculable")
    if out["method"] == "annonce" and dpe_estimate is not None and out["annual_used"] and dpe_estimate > 0:
        # consistency guard: both figures after the same removals; the stated amount stays the one used
        out["stated_month"], out["dpe_month"] = round(out["annual_used"] / 12), round(dpe_estimate / 12)
        ratio = max(out["annual_used"], dpe_estimate) / min(out["annual_used"], dpe_estimate)
        out["discrepancy"] = round(ratio, 2)
        if ratio > conf.get("discrepancy_ratio", 1.6):
            notes.append(f"écart à vérifier : montant de l'annonce {out['stated_month']} €/mois contre "
                         f"{out['dpe_month']} €/mois d'après le DPE (×{_fr(ratio, 2)}) ; montant de l'annonce retenu")
    if out["annual_used"] is not None:
        out["month"] = round(out["annual_used"] / 12)
        notes.append("hors électroménager et cuisson (non couverts par le DPE, identiques pour tous les logements)")
    return out


# ---- effective surface ---------------------------------------------------------------------------
def surface_eff(l: dict, facts: dict, home: dict, conf: dict, bedrooms: int | None, cellar: bool | None) -> tuple:
    """(surface_eff, surface_eff_detail). Stated surface corrected for what is worth less (or more) to the
    household; a missing input gives no line. `assumed`: the area of the line is a default, not a stated one."""
    surface = _num(l.get("surface"), 9, 1000)
    if surface is None:
        return None, []
    lines: list[dict] = []

    def line(label: str, delta: float, assumed: bool) -> None:
        if abs(delta) >= 0.05:
            lines.append({"label": label, "m2_delta": round(delta, 1), "assumed": assumed})

    wc = _first(home.get("wc_count"), facts.get("wc_count"))
    if wc is not None and wc >= 2:
        n = int(wc) - 1
        line(f"{n} WC supplémentaire{'s' if n > 1 else ''} (surface perdue)", -n * conf["extra_wc_m2"], True)
    ent_m2 = _num(home.get("entrance_m2"), 0.5, 40)
    if ent_m2 is not None:
        line(f"entrée de {ent_m2:g} m² comptée à {conf['entrance_factor']:g}", -(1 - conf["entrance_factor"]) * ent_m2, False)
    elif home.get("has_entrance") is True:
        line(f"entrée (taille inconnue, {conf['entrance_default_m2']:g} m² supposés) comptée à {conf['entrance_factor']:g}",
             -(1 - conf["entrance_factor"]) * conf["entrance_default_m2"], True)
    needed = int(conf["needed_bedrooms"])
    if bedrooms is not None and bedrooms > needed:
        areas = sorted((a for a in (home.get("bedrooms_m2") or []) if _num(a, 4, 60)), reverse=True)
        extra = int(bedrooms) - needed
        known = areas[needed:needed + extra] if len(areas) >= bedrooms else []      # the smallest ones are the extra
        for i in range(extra):
            if i < len(known):
                line(f"chambre en plus de {known[i]:g} m² comptée à {conf['extra_bedroom_factor']:g}",
                     -(1 - conf["extra_bedroom_factor"]) * known[i], False)
            else:
                line(f"chambre en plus (taille inconnue, {conf['extra_bedroom_default_m2']:g} m² supposés) "
                     f"comptée à {conf['extra_bedroom_factor']:g}",
                     -(1 - conf["extra_bedroom_factor"]) * conf["extra_bedroom_default_m2"], True)
    if cellar is True:
        c_m2 = _num(home.get("cellar_m2"), 0.5, 60)
        line(f"cave de {c_m2:g} m² comptée à {conf['cellar_factor']:g}" if c_m2 is not None else
             f"cave (taille inconnue, {conf['cellar_default_m2']:g} m² supposés) comptée à {conf['cellar_factor']:g}",
             conf["cellar_factor"] * (c_m2 if c_m2 is not None else conf["cellar_default_m2"]), c_m2 is None)
    if _first(home.get("loggia"), facts.get("loggia")) is True:
        g_m2 = _num(home.get("loggia_m2"), 0.5, 60)
        area = g_m2 if g_m2 is not None else conf["loggia_default_m2"]
        size = f"de {g_m2:g} m²" if g_m2 is not None else f"(taille inconnue, {area:g} m² supposés)"
        if home.get("loggia_in_surface") is True:
            line(f"loggia {size} incluse dans la surface, comptée à {conf['loggia_factor']:g}",
                 -(1 - conf["loggia_factor"]) * area, g_m2 is None)
        else:
            line(f"loggia {size} hors surface, comptée à {conf['loggia_factor']:g}"
                 + ("" if home.get("loggia_in_surface") is False else " (supposée hors surface)"),
                 conf["loggia_factor"] * area, g_m2 is None or home.get("loggia_in_surface") is None)
    return round(surface + sum(x["m2_delta"] for x in lines), 1), lines


# ---- layout and outdoor space ------------------------------------------------------------------------
def layout(home: dict, facts: dict, ai: dict | None, bedrooms: int | None) -> dict:
    ai = ai or {}
    office = {"yes": True, "no": False}.get((ai.get("second_room_office") or {}).get("value"))
    if office is None and bedrooms is not None:
        office = bedrooms >= 2
    return {
        "main_bedroom_m2": _num(home.get("main_bedroom_m2"), 4, 60),
        "main_bedroom_ok": home.get("main_bedroom_fits_double_and_wardrobe"),
        "bedroom_cupboard": home.get("bedroom_cupboard"),
        "office_room": office,
        "living_m2": _first(_num(home.get("living_m2"), 5, 200), _num((ai.get("living_room") or {}).get("area_m2"), 5, 200)),
        "kitchen_open": _first(home.get("kitchen_open"),
                               {"open": True, "closed": False}.get((ai.get("kitchen_layout") or {}).get("value"))),
        "living_fits_sofa": home.get("living_fits_4m_sofa"),
        "living_reason": home.get("living_sofa_reason") or None,
        "wc_separate": _first(home.get("wc_separate"), facts.get("wc_separate")),
        "wc_count": _first(home.get("wc_count"), facts.get("wc_count")),
        "bathroom_count": _first(home.get("bathroom_count"), facts.get("bathroom_count")),
        "bedroom_count": bedrooms,
    }


def outdoor(l: dict, home: dict, facts: dict) -> dict:
    o = home.get("outdoor") if isinstance(home.get("outdoor"), dict) else {}
    kind = o.get("kind") if o.get("kind") in OUTDOOR_KINDS else None
    none_stated = o.get("kind") == "aucun"
    m2 = _num(o.get("m2"), 0.5, 5000)
    if kind is None and not none_stated:               # source flags as a fallback, largest kind first
        if facts.get("garden"):
            kind = "jardin"
        elif l.get("terrace") or facts.get("terrace"):
            kind = "terrasse"
        elif l.get("balcony") or facts.get("balcony"):
            kind, m2 = "balcon", _first(m2, facts.get("balcony_m2"))
        elif facts.get("loggia") or home.get("loggia"):
            kind = "loggia"
    floor = _first(home.get("floor"), l.get("floor"))
    ground = o.get("ground_floor")
    if ground is None and floor is not None and kind in ("jardin", "terrasse"):
        ground = floor == 0                            # deduced from the floor of the flat
    if ground is None and kind == "jardin" and l.get("property_type") == "house":
        ground = True
    private, enclosed = o.get("private"), o.get("enclosed")
    if none_stated or kind in ("balcon", "loggia"):
        cat_safe = False
    elif kind is None:
        cat_safe = None
    elif ground is True and private is True and enclosed is True:
        cat_safe = True
    elif False in (ground, private, enclosed):
        cat_safe = False
    else:
        cat_safe = None
    return {"kind": kind, "m2": m2, "ground_floor": ground if kind else None, "private": private if kind else None,
            "enclosed": enclosed if kind else None, "cat_safe": cat_safe}


# ---- one entry point -----------------------------------------------------------------------------
def compute_home(l: dict, ai: dict | None, cfg_raw: dict, merged: dict | None = None) -> dict:
    """The `features.home` object. `ai`: the validated AI sheet or None. `merged`: `features.merged`
    (source-then-text values of bedrooms and cellar), used when the AI sheet does not say."""
    home = (ai or {}).get("home") or {}
    facts = source_facts(l)
    merged = merged or {}
    bedrooms = _first(home.get("bedroom_count"), ((ai or {}).get("bedrooms") or {}).get("value"),
                      l.get("bedrooms"), (merged.get("bedrooms") or {}).get("value"))
    cellar = _first(home.get("cellar"), None if l.get("cellar") is None else bool(l["cellar"]), facts.get("cellar"),
                    {"yes": True, "no": False}.get(((ai or {}).get("cellar") or {}).get("value")),
                    (merged.get("cellar") or {}).get("value"))
    eff, detail = surface_eff(l, facts, home, cfg_raw["surface_eff"], bedrooms, cellar)
    return {"energy": energy_cost(l, facts, home, ai, cfg_raw["energy"]),
            "surface_eff": eff, "surface_eff_detail": detail,
            "layout": layout(home, facts, ai, bedrooms),
            "outdoor": outdoor(l, home, facts)}
