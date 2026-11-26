"""Nature of a sale (features/buyrules.py, docs/ARCHITECTURE.md §10.1): text rules, quoted sentence, sales only."""
import pytest

from appart.features import buyrules
from appart.store import upsert_listing

T0 = "2026-11-10T08:00:00Z"


@pytest.mark.parametrize("text, kind", [
    ("Appartement 3 pièces lumineux, cave et parking.", "standard"),
    ("Vente en viager occupé sur une tête, bouquet de 60 000 €.", "viager"),
    ("Viager libre : rente mensuelle de 700 €.", "viager"),
    ("Vente de la nue-propriété, usufruitière de 82 ans.", "bare_ownership"),
    ("Vente aux enchères en ligne, mise à prix 120 000 €.", "auction"),
    ("Vente notariale interactive, offres sur 36h.", "auction"),
    ("Cession de parts de SCI propriétaire du lot.", "share"),
    ("Vente d'une quote-part indivise de 50 %.", "share"),
    ("Investissement locatif : vendu loué 850 € par mois.", "occupied"),
    ("Appartement vendu avec locataire en place, bail en cours jusqu'en 2028.", "occupied"),
    ("Pas de viager ni d'enchères : vente classique.", "standard"),
    ("Appartement libre de toute occupation, bien occupé par le propriétaire jusqu'à la vente.", "standard"),
    ("Viager occupé, locataire en place.", "viager"),                  # the order: viager first
])
def test_kind_of_a_sale(text, kind):
    v = buyrules.classify("Appartement 3 pièces", text)
    assert v["kind"] == kind
    if kind == "standard":
        assert v["reason"] is None
    else:
        assert v["reason"].startswith("« ") and v["reason"].endswith(" »") and len(v["reason"]) <= 200


def _store(conn, sid, **rec):
    run = conn.execute("INSERT INTO runs(source, started_at, status, search_complete) VALUES ('bienici', ?, 'ok', 1)",
                       (T0,)).lastrowid
    lid, _ = upsert_listing(conn, run, T0, "bienici", sid, {"title": "Appartement 3 pièces", "surface": 64.0, "rooms": 3,
                                                           "city": "Ville-Exemple", "postal_code": "99000", **rec})
    conn.commit()
    return lid


def test_stored_for_a_sale_only_and_refreshed_when_the_text_changes(conn):
    sale = _store(conn, "v1", deal="buy", price=150000.0, description="Vente en viager occupé.")
    rental = _store(conn, "l1", rent_cc=1450.0, description="Vente en viager occupé.")
    kinds = {r[0]: r[1] for r in conn.execute("SELECT listing_id, kind FROM sale_kinds")}
    assert kinds == {sale: "viager"} and rental not in kinds
    _store(conn, "v1", deal="buy", price=150000.0, description="Appartement libre, vente classique.")
    assert tuple(conn.execute("SELECT kind, reason FROM sale_kinds WHERE listing_id=?", (sale,)).fetchone()) == ("standard", None)
    assert buyrules.refresh_one(conn, rental) is None and buyrules.refresh_one(conn, 999) is None
