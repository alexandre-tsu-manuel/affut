"""Core analyzers of the criteria (appart/analyzers.py, docs/ARCHITECTURE-K.md §12.2.3). No network, no real model:
`llm.call` is a fake; pictures are small files written in the test's own photo folder."""
import json
from pathlib import Path

import pytest

from appart import analyzers as an, customcrit, critrun, llm
from appart.features import gallery

from test_customcrit import LONG, NOW, crit, dash, enable_model, enrich, listing


# ------------------------------------------------------------------------------------------------ helpers
def with_photos(cfg, conn, lid, n=4, kinds=None, cached=True, info=None):
    """Gives a listing `n` pictures; `kinds` their photo_gallery kind; `cached` writes the files in its folder."""
    urls = [f"https://img.example.org/{lid}/{i}.jpg" for i in range(1, n + 1)]
    conn.execute("UPDATE listings SET photos = ? WHERE id = ?", (json.dumps(urls), lid))
    if kinds:
        for u, k in zip(urls, kinds):
            conn.execute("INSERT OR REPLACE INTO photo_gallery(listing_id, url, state, checked_at, kind, kind_info) "
                         "VALUES (?, ?, 'ok', ?, ?, ?)", (lid, u, NOW, k, json.dumps(info) if k == "plan" and info
                                                           else None))
    conn.commit()
    if cached:
        folder = gallery.photo_folder(cfg, lid)
        folder.mkdir(parents=True, exist_ok=True)
        manifest = {}
        for i, u in enumerate(urls, 1):
            (folder / f"p{i}.jpg").write_bytes(b"\xff\xd8\xff\xe0 fake jpeg")
            manifest[u] = f"p{i}.jpg"
        (folder / "manifest.json").write_text(json.dumps(manifest))
    return urls


class PhotoModel:
    """Stand-in for llm.call on the photos and plan analyzers: records the call, answers each criterion."""

    def __init__(self, answer=None, tools=("Read",)):
        self.calls = []
        self.answer = answer or (lambda c: {"id": c["id"], "value": "yes", "score": None, "confidence": 0.9,
                                            "evidence": "photo 1: parquet clair"})
        self.tools = list(tools)

    def __call__(self, cfg, *, system, prompt, schema, section="enrich", read_tool=False, workdir=None, images=(),
                 **kw):
        assert section == "criteria"
        nonce = prompt.split("BEGIN_CRITERIA ")[1].split("\n")[0]
        crits = json.loads(prompt.split(f"BEGIN_CRITERIA {nonce}\n")[1].split(f"\nEND_CRITERIA {nonce}")[0])
        docs = json.loads(prompt.split(f"BEGIN_LISTINGS {nonce}\n")[1].split(f"\nEND_LISTINGS {nonce}")[0])
        self.calls.append({"crits": crits, "docs": docs, "workdir": workdir, "images": list(images),
                           "read_tool": read_tool, "system": system, "schema": schema})
        return llm.Result(structured={"results": [{"ref": d["ref"], "answers": [self.answer(c) for c in crits]}
                                                  for d in docs]},
                          model_resolved="fake-model", tools_used=list(self.tools))


def photo_crit(cfg, label="Sol clair", phrase="Le sol des pièces de vie est clair"):
    """A page criterion asked on the photos (uses_photos is refused by the page: written as the database holds it)."""
    d = dash(cfg)
    out = customcrit.add(d, crit(label=label, phrase=phrase), "alice", now=NOW)["criterion"]
    d.execute("UPDATE custom_criteria SET uses_photos = 1 WHERE id = ?", (out["id"],))
    d.commit()
    d.close()
    return out["id"]


def doc(ref, text):
    return {"ref": ref, "title": "Appartement", "description": text, "sheet": None}


def res(results, tools=()):
    return llm.Result(structured={"results": results}, model_resolved="m", tools_used=list(tools))


def one(ref, cid, **kw):
    a = {"id": cid, "value": "yes", "score": None, "confidence": 0.9, "evidence": ""}
    a.update(kw)
    return {"ref": ref, "answers": [a]}


# ------------------------------------------------------------------------------------------------ text
def test_text_in_batches_of_five(cfg, conn, monkeypatch):
    from test_customcrit import FakeModel
    enable_model(cfg)
    d = dash(cfg)
    customcrit.add(d, crit(), "alice", now=NOW)
    d.close()
    for i in range(7):
        enrich(conn, listing(conn, f"t{i}", n=i, description=f"Annonce numéro {i} : {LONG}"))
    f = FakeModel()
    monkeypatch.setattr(llm, "call", f)
    out = critrun.run(cfg)
    assert [len(c["docs"]) for c in f.calls] == [5, 2] and out["calls"] == 2 and out["evaluated"] == 7
    assert out["by_analyzer"]["text"]["calls"] == 2


def test_text_number_and_enum_use_the_full_schema():
    num = {"id": "n", "question": "Surface du séjour en m² ?", "answer": "number"}
    ch = {"id": "c", "question": "Sol ?", "answer": "enum", "choices": ["parquet", "carrelage"]}
    assert an.schema_for([{"id": "t", "answer": "tri"}]) is an.EVAL_SCHEMA
    assert an.schema_for([num]) is an.ANSWER_SCHEMA
    batch = [{"ref": "L1", "listing_id": 1, "doc": doc("L1", "Séjour de 28 m² en parquet."), "crits": [num, ch]}]
    got = an.accept(batch, res([{"ref": "L1", "answers": [
        {"id": "n", "value": "yes", "score": None, "num": 28, "choice": None, "confidence": 0.9,
         "evidence": "Séjour de 28 m²"},
        {"id": "c", "value": "yes", "score": None, "num": None, "choice": "moquette", "confidence": 0.9,
         "evidence": "en parquet"}]}]), 0.4)
    assert got[(1, "n")]["num"] == 28.0 and got[(1, "n")]["value"] == "yes"
    # a choice outside `choices`: unknown, error bad_choice
    assert got[(1, "c")]["value"] == "unknown" and got[(1, "c")]["choice"] is None
    assert got[(1, "c")]["error"] == "bad_choice"


def test_evidence_absent_or_from_another_listing_is_unknown():
    c = {"id": "x", "phrase": "Au calme", "answer": "tri"}
    batch = [{"ref": "L1", "listing_id": 1, "doc": doc("L1", "Rue animée, bars en bas."), "crits": [c]},
             {"ref": "L2", "listing_id": 2, "doc": doc("L2", "Très calme, sur jardin."), "crits": [c]}]
    got = an.accept(batch, res([one("L1", "x", evidence="Très calme, sur jardin"),     # L2's text, given for L1
                                one("L2", "x", evidence="")]), 0.4)
    assert got[(1, "x")]["value"] == "unknown" and got[(1, "x")]["error"] == "evidence_not_found"
    assert got[(2, "x")]["value"] == "unknown" and got[(2, "x")]["error"] == "evidence_not_found"
    ok = an.accept(batch, res([one("L1", "x", value="no", evidence="Rue animée"),
                               one("L2", "x", evidence="Très calme")]), 0.4)
    assert ok[(1, "x")]["value"] == "no" and ok[(2, "x")]["value"] == "yes"


# ------------------------------------------------------------------------------------------------ photos, plan
def test_photo_evidence_must_name_a_file_sent():
    c = {"id": "x", "question": "Parquet ?", "answer": "tri"}
    item = {"ref": "L1", "listing_id": 1, "doc": {"ref": "L1", "photos": []}, "crits": [c], "photos": 4,
            "plan": False}
    for ev, want in (("photo 9: parquet", "unknown"), ("photo 4: parquet", "yes"), ("plan: parquet", "unknown"),
                     ("parquet au séjour", "unknown")):
        got = an.accept([item], res([one("L1", "x", evidence=ev)], tools=["Read"]), 0.4, allow_tools=("Read",))
        assert got[(1, "x")]["value"] == want, ev
    # a tool other than Read rejects the whole call
    with pytest.raises(an.Rejected):
        an.accept([item], res([one("L1", "x", evidence="photo 1")], tools=["Bash"]), 0.4, allow_tools=("Read",))


def test_photos_one_listing_per_call_read_confined_to_its_folder(cfg, conn, monkeypatch):
    enable_model(cfg)
    cid = photo_crit(cfg)
    ids = []
    for i in range(3):
        lid = listing(conn, f"p{i}", n=i, description=f"Annonce {i} : {LONG}")
        enrich(conn, lid)
        with_photos(cfg, conn, lid, n=6, kinds=["photo", "plan", "photo", "photo", "photo", "photo"])
        ids.append(lid)
    m = PhotoModel()
    monkeypatch.setattr(llm, "call", m)
    out = critrun.run(cfg)
    assert out["calls"] == 3 and len(m.calls) == 3 and out["evaluated"] == 3
    for call in m.calls:
        assert len(call["docs"]) == 1 and call["read_tool"] is True and call["system"] == an.PHOTO_SYSTEM
        folder = Path(call["workdir"])
        lid = int(folder.name)
        assert folder == gallery.photo_folder(cfg, lid)
        assert len(call["images"]) == 4                                      # max_photos, the plan left out
        assert all(Path(p).resolve().parent == folder for p in call["images"])
        assert [p["file"] for p in call["docs"][0]["photos"]] == ["p1.jpg", "p3.jpg", "p4.jpg", "p5.jpg"]
    served = customcrit.served(conn, customcrit.household_now(cfg))
    assert served == {i: {cid: 1.0} for i in ids}
    rows = an.stored(conn, [customcrit.criteria_of(customcrit.household_now(cfg))[0]["version"]])
    assert {r["analyzer"] for r in rows.values()} == {"photos"}


def test_no_cached_file_no_call(cfg, conn, monkeypatch):
    enable_model(cfg)
    photo_crit(cfg)
    lid = listing(conn, "nc", description=LONG)
    enrich(conn, lid)
    with_photos(cfg, conn, lid, n=3, cached=False)
    m = PhotoModel()
    monkeypatch.setattr(llm, "call", m)
    out = critrun.run(cfg)
    assert m.calls == [] and out["calls"] == 0
    ev = {r["listing_id"]: dict(r) for r in conn.execute("SELECT * FROM criteria_evals")}
    assert ev[lid]["value"] == "unknown" and ev[lid]["status"] == "ok"   # answered unknown: no photo to read
    cid = customcrit.criteria_of(customcrit.household_now(cfg))[0]["id"]
    assert customcrit.served(conn, customcrit.household_now(cfg)) == {lid: {cid: None}}


def test_plan_question_without_a_plan_no_call(cfg, monkeypatch, conn):
    l = {"id": 1, "photos": json.dumps(["https://img.example.org/1/1.jpg"]), "surface": 50, "rooms": 2}
    assert an.pick_photos(cfg, conn, l, "plan", 4) == []
    enable_model(cfg)
    lid = listing(conn, "pl", description=LONG)
    enrich(conn, lid)
    with_photos(cfg, conn, lid, n=3, kinds=["photo", "photo", "photo"])
    m = PhotoModel()
    monkeypatch.setattr(llm, "call", m)
    ask = {"id": "plan_ok", "analyzer": "plan", "question": "Le plan montre-t-il une entrée séparée ?",
           "answer": "tri", "select": "plan"}
    l = customcrit.load_listings(conn, ids=[lid])[0]
    assert an.pick_photos(cfg, conn, l, "plan", 4) == []
    with_photos(cfg, conn, lid, n=3, kinds=["photo", "plan", "photo"], info={"surface": 70, "rooms": 3})
    l = customcrit.load_listings(conn, ids=[lid])[0]
    files = an.pick_photos(cfg, conn, l, "plan", 4)
    assert [f.name for f in files] == ["p2.jpg"]
    got, err, _ = an.ask_photos(cfg, l, [ask], files, "plan", 0.4)
    assert err is None and len(m.calls) == 1
    assert got[(lid, "plan_ok")]["value"] == "yes"                      # photo 1 of the files sent: the plan
    m.answer = lambda c: {"id": c["id"], "value": "yes", "score": None, "confidence": 0.9, "evidence": "photo 2: x"}
    got, err, _ = an.ask_photos(cfg, l, [ask], files, "plan", 0.4)
    assert got[(lid, "plan_ok")]["value"] == "unknown"                  # one file sent: no photo 2


def test_plain_analyzers_number_and_enum(cfg, conn):
    lid = listing(conn, "f1", description=LONG, floor=3)
    l = customcrit.load_listings(conn, ids=[lid])[0]
    ctx = customcrit.Ctx(conn, cfg)
    r = an.plain({"analyzer": "field", "path": "surface", "answer": "number"}, l, ctx)
    assert r["value"] == "yes" and r["num"] == 70.0
    r = an.plain({"analyzer": "field", "path": "floor", "answer": "enum", "choices": ["0", "3"]}, l, ctx)
    assert r["choice"] == "3"
    r = an.plain({"analyzer": "field", "path": "floor", "answer": "enum", "choices": ["0", "1"]}, l, ctx)
    assert r["value"] == "unknown" and r["choice"] is None
    conn.execute("UPDATE listings SET description = '' WHERE id = ?", (lid,))
    l = customcrit.load_listings(conn, ids=[lid])[0]
    r = an.plain({"analyzer": "keyword", "any": ["calme"], "answer": "tri"}, l, ctx)
    assert r["value"] == "unknown" and r["reason"] == "no_text"


def test_ask_fp_ignores_spaces_and_follows_the_question():
    a = {"analyzer": "text", "question": "Une  pièce   bureau ?"}
    assert an.ask_fp(a, "tri") == an.ask_fp({"analyzer": "text", "question": "Une pièce bureau ?"}, "tri")
    assert an.ask_fp(a, "tri") != an.ask_fp(a, "scale")
    assert an.ask_fp(a, "tri") != an.ask_fp(dict(a, guidance="Une pièce fermée."), "tri")
    assert an.ask_fp(dict(a, id="x"), "tri") == an.ask_fp(dict(a, id="y"), "tri")     # the id is a local name
