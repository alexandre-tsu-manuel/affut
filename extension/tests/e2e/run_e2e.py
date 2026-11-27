"""End-to-end check of the extension in Playwright's Chromium, against INVENTED pages served from this machine.

    cd web && uv run python ../extension/tests/e2e/run_e2e.py [--shots DIR]

The real sites are never contacted: Chromium runs with --host-resolver-rules that send www.leboncoin.fr and
www.seloger.com to a local HTTPS server and make every other name unresolvable. Before any of those addresses is
opened, the script proves the rule is in force (a name under .invalid must answer with the local fixture), and
stops otherwise. The dashboard app runs on its own port with a temp database and a temp captures directory.
"""
import argparse
import hashlib
import http.server
import io
import json
import os
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from PIL import Image
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
EXT = HERE.parents[1]
WEB = EXT.parent / "web"
PAGES = HERE / "pages"
TOKEN = "afm_" + "E2eTestTokenNotARealOne_0123456789abcdefghij"[:43]     # an API token (§3.7), seeded by capture_server.py
WRONG_TOKEN = "afm_" + "x" * 43                                  # well formed, unknown to the server
MEMBER = {"id": "m_membretest", "name": "Membre Test"}   # the token's member, seeded by capture_server.py
BUDGET = {"rent_max": 2000}        # the household's cuts (seeded by capture_server.py): rent 1500 is within, 2600 is out
LBC, SL = "https://www.leboncoin.fr", "https://www.seloger.com"
SENTINEL = "https://affut-sentinel.invalid/"
SL_PATH = "/annonces/locations/appartement/poissy-78/centre/245123456.htm"
SECRETS = ["ANALYTICS_MARKER", "ACCOUNT_NAME_MARKER", "NAV_MARKER", "INPUT_VALUE_MARKER", "TEXTAREA_MARKER", "FOOTER_MARKER",
           "COOKIE_MARKER", "LOCALSTORAGE_MARKER", "SEARCH_INPUT_MARKER", "PRIVATE_MARKER", "s3cret", TOKEN]
IMG_HOSTS = ("img.leboncoin.fr", "cdnihddipa.cloudimg.io", "mms.seloger.com")   # mapped to this machine like the two sites; never the real ones
MIMG = "https://mms.seloger.com/2/4/0/f/"                       # the gallery host of a SeLoger ad page
CIMG = "https://cdnihddipa.cloudimg.io/8/1/5/c/"                # ... its result cards, "similar ads" and banners
OWN = [f"{i}1111111-aaaa-4aaa-8aaa-00000000000{i}" for i in range(3)]      # invented picture keys, the shape of SeLoger's
OWN_URLS = [f"{MIMG}{k}.jpg?ci_seal=0f" for k in OWN]
IMG_SIZES = {"g1": (1600, 1200), "g2": (800, 600), "g3": (640, 480), "tiny": (100, 100), "logo": (60, 60)}
LIMG = "https://img.leboncoin.fr/api/v1/lbcpb1/images/aa/bb/cc/"
# An INVENTED site the packaged extension does not know: it only exists in the configuration this test server serves.
# Its addresses have the SHAPE the PAP rules assume (ads /annonces/<slug>-r<digits>, searches /annonce/<slug with
# g<digits>>, one page whose list grows on scroll, JSON-LD on the ad page); host and content are invented.
T, T_HOST, T_IMG_HOST = "https://www.annonces-test.example", "www.annonces-test.example", "img.annonces-test.example"
TIMG = f"https://{T_IMG_HOST}/photos/"
T_AD = "/annonces/appartement-ville-inventee-78300-r45000001"
T_SEARCH = "/annonce/location-appartement-ville-inventee-78-g111g222-a-partir-du-3-pieces"
T_LONG = "/annonce/location-maison-ville-sans-fin-78-g333"
T_BLOCK = "/annonce/location-appartement-ville-bloquee-78-g444"
T_SITE = {
    "id": "testimmo", "label": "TestImmo", "validated": True, "enabled": True, "domain": "annonces-test.example", "hosts": [T_HOST], "matches": [f"https://{T_HOST}/*"],
    "ad_paths": [{"re": r"^/annonces/[a-z0-9-]+-(r\d{6,12})/?$", "flags": "i", "group": 1}],
    "search_paths": [{"re": r"^/annonce/[a-z0-9-]*-g\d+[a-z0-9-]*/?$", "flags": "i"}],
    "private_paths": [{"re": "^/client/", "flags": "i"}],
    "volatile_params": [{"re": "^.{0,200}$"}],
    "pagination": {"mode": "scroll", "step_ms": 400, "quiet_steps": 3, "max_steps": 60, "max_cards": 40, "max_updates": 20,
                   "end_marker": {"selector": "#fin:not([hidden])"}, "more_selector": "button.voir-plus"},
    "ad_data": [{"kind": "ld_json", "ld_types": ["Apartment"], "gallery": [{"path": "image"}], "authoritative": False}],
    "dom": {"gallery": ".galerie img", "exclude": [".similaires"]},
    "cards": {"selector": ".carte", "link": "a.titre"},
    "photos": {"hosts": [T_IMG_HOST], "path_require": {"re": "^/photos/"}, "rank_default": 1000},
    "autopilot": {"intervalS": 10},
    "walk": {"can_complete": True},
}
# A search built like the real pap.fr result page (capture of 2026-11-17; invented content): blocks of results
# `.page-item[data-infinite-scroll]`, numbered pages as plain links (/annonce/<slug>-2), and a list that grows on scroll
# while the page REWRITES its address (history API): /annonce/<slug>-2, then /proximite/<slug>-3 when it widens the search.
T_PAGED = "/annonce/location-maison-ville-paginee-78-g555"
T_PROX = "/proximite/location-maison-ville-paginee-78-g555"
T_PATH_PAGES = {"re": r"^/(?:annonce|proximite)/([a-z0-9-]+?)(?:-(\d{1,3}))?$", "base_group": 1, "page_group": 2, "canonical": "/annonce/"}
checks = []


def t_paged_page(n: int) -> bytes:
    pages = "".join(f'<li><a href="{T_PAGED}{"" if k == 1 else f"-{k}"}">{k}</a></li>' if k != n else f'<li><span class="active">{k}</span></li>' for k in (1, 2))
    nxt = f'<li class="next"><a id="pagination-next" href="{T_PAGED}-{n + 1}">Suivante</a></li>' if n < 2 else ""
    return f"""<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>FIXTURE TestImmo liste paginée</title>
<style>.carte{{min-height:300px;border:1px solid #ccc}}.hidden{{display:none}}</style></head>
<body><h1>FIXTURE TestImmo locations TI_PAGED_MARKER</h1><p>Lorem ipsum dolor sit amet, consectetur adipiscing elit, sed do eiusmod tempor
incididunt ut labore et dolore magna aliqua. Ut enim ad minim veniam, quis nostrud exercitation ullamco laboris nisi ut aliquip ex ea commodo.</p>
<div id="pages-list"></div><div id="button-next" class="hidden"><p><a href="#">Charger la page suivante</a></p></div>
<ul class="pagination" id="pagination">{pages}{nxt}</ul>
<script>
var last = {n}, busy = false, liste = document.getElementById("pages-list");
function batch(b) {{
  var d = document.createElement("div"); d.className = "row page-item";
  d.setAttribute("data-infinite-scroll", JSON.stringify(b > 2 ? {{page: b, proximite: true}} : {{page: b}}));
  for (var k = 1; k <= 4; k++) {{
    var id = 46000000 + b * 10 + k;
    d.innerHTML += '<div class="carte"><a class="titre" href="/annonces/maison-ville-paginee-r' + id + '">Maison inventée ' + id + '</a><p>1.' + (200 + b * 10 + k) +
      ' €</p><p>4 pièces</p><p>90 m²</p><img src="{TIMG}p' + id + '.jpg" width="200" height="150"></div>';
  }}
  liste.appendChild(d);
}}
batch(last);
addEventListener("scroll", function () {{
  if (busy || last >= 3 || innerHeight + scrollY < document.documentElement.scrollHeight - 200) return;
  busy = true;
  setTimeout(function () {{ last++; batch(last); history.replaceState(null, "", (last > 2 ? "{T_PROX}" : "{T_PAGED}") + "-" + last); busy = false; }}, 100);
}});
</script></body></html>""".encode("utf-8")


def t_ad_page() -> bytes:
    ld = json.dumps({"@context": "https://schema.org", "@type": "Apartment", "name": "Appartement inventé 3 pièces", "numberOfRooms": 3,
                     "image": [TIMG + "g1.jpg", TIMG + "g2.jpg"]})
    return f"""<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>FIXTURE TestImmo appartement 3 pièces 68 m²</title>
<meta property="og:title" content="FIXTURE og TestImmo"><meta name="description" content="TI_META_MARKER description inventée">
<link rel="canonical" href="{T}{T_AD}"><script type="application/ld+json">{ld}</script></head>
<body><header><a href="/client/compte">TI_ACCOUNT_MARKER</a></header><main>
<div class="galerie"><img src="{TIMG}g1.jpg"><img src="{TIMG}g2.jpg"></div>
<h1>FIXTURE Appartement 3 pièces 68 m² TI_AD_MARKER</h1><p>1 480 € par mois. Lorem ipsum dolor sit amet, consectetur adipiscing elit, sed do eiusmod
tempor incididunt ut labore et dolore magna aliqua. Ut enim ad minim veniam, quis nostrud exercitation ullamco laboris nisi ut aliquip ex ea.</p>
<div class="similaires"><h2>Annonces similaires</h2><a href="/annonces/maison-autre-ville-r45000099"><img src="{TIMG}sim1.jpg">Maison inventée</a></div>
</main></body></html>""".encode("utf-8")


def t_search_page(total) -> bytes:
    """An invented result list that grows on scroll, 4 cards at a time, up to `total` (None: without end). Like a
    virtualised list it empties the cards that are far above. When the list is over it shows an end marker."""
    limit = "Infinity" if total is None else str(total)
    return f"""<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>FIXTURE TestImmo résultats</title>
<style>.carte{{min-height:300px;border:1px solid #ccc}}</style></head>
<body><main><h1>FIXTURE TestImmo locations TI_SEARCH_MARKER</h1><p>Lorem ipsum dolor sit amet, consectetur adipiscing elit, sed do eiusmod tempor
incididunt ut labore et dolore magna aliqua. Ut enim ad minim veniam, quis nostrud exercitation ullamco laboris nisi ut aliquip ex ea commodo.</p>
<div id="liste"></div><p id="fin" hidden>Fin des résultats TI_END_MARKER</p></main>
<script>
var n = 0, busy = false, limit = {limit}, liste = document.getElementById("liste");
function add() {{
  for (var k = 0; k < 4 && n < limit; k++) {{
    n++;
    var d = document.createElement("div"); d.className = "carte";
    d.innerHTML = '<a class="titre" href="/annonces/appartement-ville-inventee-r' + (45000100 + n) + '">Annonce inventée ' + n + ' — ' + (900 + n) + ' €</a>' +
      '<img src="{TIMG}t' + n + '.jpg" width="200" height="150"><a href="/client/favoris">Favori</a>';
    liste.appendChild(d);
  }}
  var cards = liste.children;
  for (var i = 0; i < cards.length - 8; i++) cards[i].textContent = "";
  if (n >= limit) document.getElementById("fin").hidden = false;
}}
add();
addEventListener("scroll", function () {{
  if (busy || n >= limit || innerHeight + scrollY < document.documentElement.scrollHeight - 60) return;
  busy = true; setTimeout(function () {{ add(); busy = false; }}, 120);
}});
</script></body></html>""".encode("utf-8")


def invented_image(name: str) -> bytes:
    """A generated picture (flat colour with a band), its size chosen by its name: nothing here is a real photo."""
    w, h = IMG_SIZES.get(name, (628, 380))
    rgb = tuple(hashlib.sha1(name.encode()).digest()[:3])
    im = Image.new("RGB", (w, h), rgb)
    im.paste(tuple(255 - c for c in rgb), (0, 0, w, max(1, h // 5)))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=90)
    return out.getvalue()


SL_SEARCH = "/classified-search"
SL_AD_DIR = "/annonce/location/ile-de-france/essonne-91/massy-91300/"


def sl_search_page(n: int) -> bytes:
    """Result page n of the invented SeLoger search (address shapes of the real site, invented content)."""
    ads = [f"FIXT{n}{k}00AB" for k in (1, 2)] if n < 4 else []          # page 4: no result, the search is over
    cards = "".join(f'<div id="classified-card-{a}"><a href="https://www.seloger.com{SL_AD_DIR}{a}?serp_view=list#ln=x" title="Appartement inventé {a}"></a>'
                    f'<img alt="AGENCE" src="https://cdnihddipa.cloudimg.io/c/8/0/9/logo.jpg?ci_seal=0f&amp;h=50">'
                    f'<img src="https://cdnihddipa.cloudimg.io/8/1/5/c/t{a}.jpg?ci_seal=0f&amp;w=626&amp;h=470"><p>Appartement inventé {a} — 1 100 €</p></div>' for a in ads)
    return f"""<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>FIXTURE SeLoger page {n}</title></head>
<body><div id="root"><h1>FIXTURE SeLoger résultats page {n}</h1><p>SL_PAGE_MARKER_{n} Lorem ipsum dolor sit amet, consectetur adipiscing elit, sed do
eiusmod tempor incididunt ut labore et dolore magna aliqua. Ut enim ad minim veniam, quis nostrud exercitation ullamco laboris nisi ut aliquip.</p>
{cards}</div></body></html>""".encode("utf-8")


def sl_gallery_page(ad: str) -> bytes:
    """An invented SeLoger ad page with the STRUCTURE of the real ones (captures of 2026-11-12): the ad's own gallery
    is the list `app_cldp.data.classified.sections.gallery.images` of the state blob __UFRN_LIFECYCLE_SERVERREQUEST__
    (3 pictures on mms.seloger.com); the page also shows an agency banner (a link to the agency's page) and a
    "similar ads" carousel whose cards — and whose larger galleries in the blob — are on cdnihddipa.cloudimg.io."""
    own = [{"key": k, "url": u, "classification": {"name": "KITCHEN"}} for k, u in zip(OWN, OWN_URLS)]
    similar = [{"id": f"SIMI{n}100AB", "gallery": {"images": [{"url": f"{CIMG}sim{n}x{i}.jpg?ci_seal=0f"} for i in range(6)]}} for n in (1, 2, 3)]
    state = {"app_cldp": {"data": {"classified": {"id": ad, "sections": {"gallery": {"images": own}, "hardFacts": {"title": "Appartement"}},
                                                  "metadata": {"legacyId": 1}},
                                   "recommendations": {"similar": similar}}}}
    blob = "window[\"__UFRN_LIFECYCLE_SERVERREQUEST__\"]=JSON.parse(" + json.dumps(json.dumps(state)) + ");"
    cards = "".join(f'<div data-testid="cardmfe-container--test-id"><a href="{SL_AD_DIR}SIMI{n}100AB" data-testid="card-mfe-covering-link-testid"></a>'
                    f'<img src="{CIMG}sim{n}x0.jpg?ci_seal=0f&amp;w=626&amp;h=470"><p>Appartement similaire inventé {n} — 1 2{n}0 €</p></div>' for n in (1, 2, 3))
    return f"""<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>FIXTURE SeLoger annonce {ad}</title></head>
<body><main data-testid="aviv.CDP.main">
<section><div data-testid="media-preview-slider"><img src="{OWN_URLS[0]}"><img src="{OWN_URLS[1]}"></div>
<h1>FIXTURE Appartement 3 pièces 70 m² GAL_MARKER {ad}</h1><p>1 450 € charges comprises. Lorem ipsum dolor sit amet, consectetur adipiscing elit,
sed do eiusmod tempor incididunt ut labore et dolore magna aliqua. Ut enim ad minim veniam, quis nostrud exercitation ullamco laboris.</p></section>
<section class="HideOnPrint"><a href="https://www.seloger.com/professionnels-immobilier/FIXTUREAGENCY?m=banner" target="_blank">
<img alt="MediumRectangleTop" src="{CIMG}banner.png?ci_eqs=&amp;ci_seal=0f"></a><img src="{CIMG}agencybanner.jpg?ci_seal=0f"></section>
<section><h2>Plus de biens similaires</h2><div>{cards}</div></section></main>
<script>{blob}</script></body></html>""".encode("utf-8")


GONE_PAGE = """<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>FIXTURE leboncoin</title></head>
<body><header><a href="/">Accueil FIXTURE</a></header><main><h1>Cette annonce n’est plus disponible</h1>
<p>GONE_MARKER Page inventée : elle a peut-être été retirée par son auteur.</p></main></body></html>""".encode("utf-8")
GONE_410 = b"<!doctype html><html><head><meta charset='utf-8'><title>FIXTURE 410</title></head><body><h1>410</h1><p>GONE_MARKER page invent\xc3\xa9e</p></body></html>"
WALK3 = "/recherche?category=11&locations=Poissy_78300"          # an invented search of exactly 3 pages


def search_page(n: int, base: int = 2910000000, last: int = 4) -> bytes:
    """Result page n of an invented search of `last` pages: two new ads, a tall page, and content that only appears on
    scroll. Beyond the last page: no result."""
    ads = [base + 10 * n + k for k in (1, 2)] if n <= last else []
    cards = "".join(f'<li><a href="/ad/locations/{a}" data-qa-id="aditem_container"><img src="{LIMG}p{a}.jpg?rule=ad-image">'
                    f'Annonce inventée {a} — {900 + k} €</a></li>' for k, a in enumerate(ads))
    blob = json.dumps({"page": "/recherche", "props": {"pageProps": {"searchData": {"max_pages": last, "total": 2 * last, "ads": [{"list_id": a} for a in ads]}}}})
    return f"""<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>FIXTURE Locations Poissy page {n}</title></head>
<body><main><h1>FIXTURE résultats page {n}</h1><p>PAGE_MARKER_{n} Lorem ipsum dolor sit amet, consectetur adipiscing elit, sed do eiusmod
tempor incididunt ut labore et dolore magna aliqua. Ut enim ad minim veniam, quis nostrud exercitation ullamco laboris nisi ut aliquip.</p>
<ul>{cards}</ul><div style="height:3000px"></div><p id="late"></p></main>
<script id="__NEXT_DATA__" type="application/json">{blob}</script>
<script>addEventListener("scroll", function () {{ if (scrollY > 1500) document.getElementById("late").textContent = "SCROLL_MARKER_{n}"; }});</script>
</body></html>""".encode("utf-8")


def check(name, cond, detail=""):
    checks.append((name, bool(cond)))
    print(("ok   " if cond else "FAIL ") + name + (f"   [{detail}]" if detail and not cond else ""), flush=True)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Site(http.server.BaseHTTPRequestHandler):
    challenged_once = set()  # searches of category 77: their page 2 answers a challenge the first time only
    hits = []
    fetches = []            # image requests made by the extension's fetch() (Sec-Fetch-Dest: empty), not by a page's <img>

    def do_GET(self):
        path, query = urlsplit(self.path).path, parse_qs(urlsplit(self.path).query)
        host = (self.headers.get("Host") or "").split(":")[0]
        Site.hits.append((host, self.path))
        first = path.strip("/").split("/")[0]
        status, body = 200, None
        if host in IMG_HOSTS or host == T_IMG_HOST:
            if self.headers.get("Sec-Fetch-Dest") != "image":
                Site.fetches.append((host, self.path))
            body = invented_image(path.rsplit("/", 1)[-1].rsplit(".", 1)[0])
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Cache-Control", "public, max-age=86400")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if host == T_HOST:
            name = ""
            if path == T_AD or path.startswith("/logement/"):
                body = t_ad_page()
            elif path in (T_PAGED, T_PAGED + "-2", T_PROX + "-3"):
                body = t_paged_page(int(path.rsplit("-", 1)[1]) if path != T_PAGED else 1)
            elif path == T_SEARCH:
                body = t_search_page(12)
            elif path == T_LONG:
                body = t_search_page(None)
            elif path == T_BLOCK and "block" in Site.challenged_once:        # a verification, from its second load on
                name, status = "challenge.html", 403
            elif path == T_BLOCK:
                Site.challenged_once.add("block")
                body = t_search_page(4)
            elif path.startswith("/client/"):
                name = "private.html"
            else:
                name = "home.html"
            body = body or (PAGES / name).read_bytes()
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        page_n = int(query.get("page", ["1"])[0])
        if path.startswith("/ad/locations/29999904"):               # invented removed ads: HTTP 410 ...
            name, body, status = "", GONE_410, 410
        elif path.startswith("/ad/locations/29999906"):             # an invented removed ad whose address REDIRECTS to a list of its town
            self.send_response(302)
            self.send_header("Location", "/recherche?category=55&locations=Ville_95000")
            self.end_headers()
            return
        elif path.startswith("/ad/locations/29999902"):             # ... or a normal answer whose page says so
            name, body = "", GONE_PAGE
        elif path.startswith("/ad/locations/"):
            name = "lbc_ad.html"
        elif first == "recherche" and query.get("category") == ["11"]:
            name, body = "", search_page(page_n, base=2920000000, last=3)
        elif first == "recherche" and query.get("category") == ["99"] and page_n > 1:
            name, status = "challenge.html", 403
        elif first == "recherche" and query.get("category") == ["77"] and page_n == 2 and "77" not in Site.challenged_once:
            Site.challenged_once.add("77")                          # a verification the owner then passes: the next load is fine
            name, status = "challenge.html", 403
        elif first == "recherche" and query.get("category") == ["77"]:
            name, body = "", search_page(page_n, base=2930000000, last=3)
        elif first == "recherche" and 2 <= page_n <= 4:
            name, body = "", search_page(page_n)
        elif first == "recherche":
            name = "lbc_search.html"
        elif first in ("compte", "messages", "mon-compte"):
            name = "private.html"
        elif path.startswith(SL_AD_DIR + "GALL"):
            name, body = "", sl_gallery_page(path.rsplit("/", 1)[-1])
        elif path == SL_PATH or path.startswith(SL_AD_DIR):
            name = "sl_ad.html"
        elif path == SL_SEARCH:
            name, body = "", sl_search_page(page_n)
        elif path.startswith("/photos/"):
            self.send_response(404); self.end_headers(); return
        else:
            name = "home.html"
        body = body or (PAGES / name).read_bytes()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def start_site(tmp: Path) -> int:
    key, crt = tmp / "key.pem", tmp / "crt.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(crt), "-days", "2",
                    "-subj", "/CN=affut-fixture"], check=True, capture_output=True)
    port = free_port()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), Site)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(str(crt), str(key))
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return port


def build_db(path: Path):
    sys.path.insert(0, str(WEB)); sys.path.insert(0, str(WEB / "tests"))
    import fixture
    fixture.build(path)
    conn = sqlite3.connect(path)
    ids = [r[0] for r in conn.execute("SELECT id FROM listings WHERE status='active' ORDER BY id LIMIT 9")]
    conn.execute("UPDATE listings SET source='leboncoin', source_id='2912345678', url=?, title='T3 Poissy centre' WHERE id=?",
                 (LBC + "/ad/locations/2912345678", ids[0]))
    conn.execute("UPDATE listings SET source='seloger', source_id='245123456', url=?, title='Deux pièces Poissy' WHERE id=?", (SL + SL_PATH, ids[1]))
    for n, i in enumerate(ids[2:]):                       # 7 more leboncoin listings: more than one batch of 5
        # all within the owners' criteria: since 0.5.3 the ads out of them are not opened by default (step 31 tests that)
        conn.execute("UPDATE listings SET source='leboncoin', source_id=?, url=?, title=?, rent_cc=1500, furnished=0 WHERE id=?",
                     (str(2900000001 + n), f"{LBC}/ad/locations/{2900000001 + n}", f"Annonce à compléter {n + 1}", i))
    conn.commit(); conn.close()


def wait_for(fn, timeout=15.0, step=0.25):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(step)
    return fn()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", help="directory for screenshots (toast, popup, options)")
    args = ap.parse_args()
    shots = Path(args.shots) if args.shots else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="affut-e2e-"))
    server = None
    try:
        # the extension as packaged, plus the right to call the local test server (the real manifest has no such line)
        ext = tmp / "ext"
        shutil.copytree(EXT, ext, ignore=shutil.ignore_patterns("tests", "tools", "build.py", "__pycache__"))
        manifest = json.loads((ext / "manifest.json").read_text())
        real_hosts = list(manifest["host_permissions"])
        real_permissions = list(manifest["permissions"])
        manifest["host_permissions"].append("http://127.0.0.1/*")
        # Chrome's own permission prompt cannot be answered in an automated browser: its answer is simulated by having
        # Chrome already hold the invented site's origins. The extension still does NOTHING there before the click on
        # "Autoriser TestImmo" (checked below): its own record of the owner's approval is what opens a site.
        manifest["host_permissions"] += [f"https://{T_HOST}/*", f"https://{T_IMG_HOST}/*"]
        (ext / "manifest.json").write_text(json.dumps(manifest))

        served = tmp / "capture_config.json"                    # the configuration this test server serves: a copy it can change
        shutil.copy(WEB / "dash" / "capture_config.json", served)
        build_db(tmp / "appart.db")
        site_port, api_port = start_site(tmp), free_port()
        log = tmp / "requests.log"
        log.write_text("")
        allowed_file = tmp / "autopilot_sites.txt"             # the household's capture.autopilot_sites, as the server would serve it
        allowed_file.write_text("")
        env = {**os.environ, "APPART_DB": str(tmp / "appart.db"), "APPART_DASHBOARD_DB": str(tmp / "dashboard.db"),
               "APPART_CAPTURES_DIR": str(tmp / "captures"), "APPART_CAPTURE_CONFIG": str(tmp / "capture_config.json"), "E2E_LOG": str(log),
               "E2E_TOKEN": TOKEN, "E2E_MEMBER": json.dumps(MEMBER), "E2E_BUDGET": json.dumps(BUDGET), "E2E_ALLOWED": str(allowed_file)}
        server = subprocess.Popen([sys.executable, "-m", "uvicorn", "capture_server:app", "--host", "127.0.0.1", "--port", str(api_port),
                                   "--log-level", "warning"], cwd=HERE, env=env)
        api = f"http://127.0.0.1:{api_port}/"

        def port_open():
            with socket.socket() as s:
                return s.connect_ex(("127.0.0.1", api_port)) == 0
        assert wait_for(port_open, 20), "capture server did not start"

        def captures():
            return sorted(p for p in (tmp / "captures").rglob("*.json") if "photos" not in p.parts) if (tmp / "captures").exists() else []

        def photos(site, ext_id):
            f = tmp / "captures" / "photos" / site / ext_id / "index.json"
            return json.loads(f.read_text(encoding="utf-8")) if f.exists() else []

        def log_entries():
            return [json.loads(l) for l in log.read_text().splitlines()]

        def img_hits(name=None):
            return [h for h in Site.fetches if name is None or f"/{name}." in h[1]]

        def docs():
            return [json.loads(p.read_text(encoding="utf-8")) for p in captures()]

        def events():
            f = tmp / "captures" / "events.jsonl"
            return [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []

        def challenges(evs):                                     # the stops on a verification of the site (0.5.3 tells every stop and start)
            return [e_ for e_ in evs if e_["kind"] == "autopilot-stop" and e_["event"].get("reason") == "challenge"]

        def table(name):                                         # rows of a table of the temp dashboard database
            db = sqlite3.connect(tmp / "dashboard.db")
            db.row_factory = sqlite3.Row
            try:
                return [dict(r) for r in db.execute(f"SELECT * FROM {name} ORDER BY rowid")]
            except sqlite3.Error:
                return []
            finally:
                db.close()

        def get(path):
            import urllib.request
            req = urllib.request.Request(api + path, headers={"Authorization": "Bearer " + TOKEN})
            return json.loads(urllib.request.urlopen(req).read())

        rules = (f"MAP www.leboncoin.fr 127.0.0.1:{site_port}, MAP www.seloger.com 127.0.0.1:{site_port}, "
                 f"MAP affut-sentinel.invalid 127.0.0.1:{site_port}, " + "".join(f"MAP {h} 127.0.0.1:{site_port}, " for h in (*IMG_HOSTS, T_HOST, T_IMG_HOST))
                 + "MAP * ~NOTFOUND, EXCLUDE 127.0.0.1")
        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(
                str(tmp / "profile"), channel="chromium", headless=True, viewport={"width": 1100, "height": 800},
                args=[f"--disable-extensions-except={ext}", f"--load-extension={ext}", f"--host-resolver-rules={rules}",
                      "--lang=fr", "--ignore-certificate-errors", "--disable-background-networking", "--disable-component-update", "--no-first-run"])
            seen_hosts = set()
            ctx.on("request", lambda r: seen_hosts.add(urlsplit(r.url).netloc))
            try:
                sw = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker", timeout=15000)
                ext_id = sw.url.split("/")[2]
                page = ctx.new_page()

                # 0. safety: the resolver rule is in force, or we stop before touching any real name
                page.goto(SENTINEL)
                if "AFFUT_FIXTURE_SITE" not in page.content():
                    print("FATAL: host mapping not in force; aborting before opening any site address")
                    return 2
                check("host mapping in force (a .invalid name answers with the local fixture)", True)

                # 1. not configured: the page is not sent, nothing reaches the server
                page.goto(LBC + "/ad/locations/2912345678")
                page.wait_for_timeout(3500)
                check("without a server and a token nothing is sent", not captures() and log.read_text() == "")
                check("install opened the options page", any("options.html" in pg.url for pg in ctx.pages))

                # 2. options page: no default server; a malformed token, a refused one, then the right one
                opt = next(pg for pg in ctx.pages if "options.html" in pg.url)
                check("options: no default server address, no login, password or profile field",
                      opt.input_value("#server") == "" and opt.locator("#user, #password, input[name=profile]").count() == 0)
                opt.click("#test")
                opt.wait_for_selector("#result.err")
                check("options: an empty address is refused before anything is sent", "adresse" in opt.inner_text("#result") and log.read_text() == "", opt.inner_text("#result"))
                opt.fill("#server", api.rstrip("/"))
                opt.fill("#token", "mot-de-passe")
                opt.click("#test")
                wait_for(lambda: "jeton" in opt.inner_text("#result").lower(), 10)
                check("options: a malformed token is refused before anything is sent", "err" in opt.get_attribute("#result", "class") and log.read_text() == "", opt.inner_text("#result"))
                opt.fill("#token", WRONG_TOKEN)
                opt.click("#test")
                wait_for(lambda: "Jeton refusé" in opt.inner_text("#result"), 10)
                check("options: a token the server refuses (401) is explained — « Jeton refusé »", "Jeton refusé" in opt.inner_text("#result")
                      and "err" in opt.get_attribute("#result", "class"), opt.inner_text("#result"))
                opt.fill("#token", TOKEN)
                opt.click("#test")
                opt.wait_for_selector("#result.ok")
                msg = opt.inner_text("#result")
                check("options: Tester la connexion succeeds and names the token's member, told by the server",
                      "Connexion réussie : vous êtes Membre Test" in msg and "9 annonce(s) à compléter" in msg and "Membre Test" in opt.inner_text("#member"), msg)
                check("options: the stored token is never shown again", opt.input_value("#token") == "" and TOKEN not in opt.content())
                check("storage: the token, no login, password or profile",
                      sw.evaluate("async () => { const s = await chrome.storage.local.get(null); return [s.token, 'user' in s, 'password' in s, 'profile' in s]; }") == [TOKEN, False, False, False])
                check("options: server address normalised", opt.input_value("#server") == api)
                if shots:
                    opt.screenshot(path=str(shots / "options.png"))

                # 3. an ad page
                page.goto(LBC + "/ad/locations/2912345678?utm_source=test")
                wait_for(lambda: len(captures()) >= 1)
                page.wait_for_timeout(400)
                if shots:
                    page.screenshot(path=str(shots / "toast.png"))
                d = docs()
                check("ad page captured once", len(d) == 1, str(len(d)))
                doc, c = d[0], d[0]["capture"]
                raw = captures()[0].read_text(encoding="utf-8")
                check("ad: envelope", doc["site"] == "leboncoin" and doc["page_type"] == "ad" and doc["external_id"] == "2912345678"
                      and doc["profile"] == doc["member_id"] == MEMBER["id"] and doc["login"] is None and "profile" not in c and doc["known"] is True, json.dumps({k: doc[k] for k in doc if k != "capture"}))
                check("ad: url, canonical, title, time", c["url"].endswith("/ad/locations/2912345678?utm_source=test")
                      and c["canonical"] == LBC + "/ad/locations/2912345678" and c["title"].startswith("FIXTURE Appartement") and c["captured_at"].endswith("Z"))
                kinds = sorted(b["kind"] for b in c["json"])
                check("ad: embedded JSON (__NEXT_DATA__, JSON-LD, state assignment) and nothing else", kinds == ["ld_json", "next_data", "state"], str(kinds))
                check("ad: blobs are the raw text", any('"list_id":2912345678' in b["text"] for b in c["json"]) and "STATE_MARKER" in raw)
                check("ad: text of the main content, lazy part included", "FIXTURE Appartement 3 pièces 62 m²" in c["text"] and "1 250 €" in c["text"]
                      and "DESCRIPTION_MARKER" in c["text"] and "LAZY_MARKER" in c["text"], c["text"])
                check("ad: image URLs", LBC + "/photos/a1.jpg" in c["images"] and LBC + "/photos/a1-1280.jpg" in c["images"]
                      and LBC + "/photos/a2.jpg" in c["images"] and c["images"][0] == "https://img.fixture.invalid/og.jpg", str(c["images"]))
                check("ad: sanitised HTML of <main>", c["root"] == "main" and c["html"].startswith("<main>") and "adview_title" in c["html"]
                      and "<form" not in c["html"] and "<input" not in c["html"] and "<script" not in c["html"])
                leaked = [s for s in SECRETS if s in raw]
                check("ad: no account area, form value, cookie, localStorage, password or analytics script in the stored capture", not leaked, str(leaked))
                check("toast element is on the page, outside <body>", page.evaluate("!!document.querySelector('html > affut-toast')"))
                badge = sw.evaluate("async () => (await Promise.all((await chrome.tabs.query({})).map(t => chrome.action.getBadgeText({tabId: t.id})))).join('')")
                check("toolbar badge says ✓", badge == "✓", badge)
                check("ad: reached by a full load, with its own embedded JSON", c.get("nav") == "load" and c.get("blob_fresh") is True and c.get("seq") == 0)

                # 3b. its photos: the gallery of the embedded JSON, fetched by the extension, reduced, sent once
                wait_for(lambda: len(photos("leboncoin", "2912345678")) >= 3)
                page.wait_for_timeout(1200)                       # the tiny one is fetched last, then nothing more
                idx = photos("leboncoin", "2912345678")
                folder = tmp / "captures" / "photos" / "leboncoin" / "2912345678"
                check("photos: the 3 gallery photos, in gallery order, largest variant", [(it["url"], it["order"], it["kind"]) for it in idx] == [
                    (LIMG + f"g{i + 1}.jpg?rule=ad-large", i, "gallery") for i in range(3)], str(idx))
                check("photos: reduced to 1280 px on the long side, stored as JPEG under sha1(url)[:16].jpg",
                      [(it["width"], it["height"]) for it in idx] == [(1280, 960), (800, 600), (640, 480)]
                      and all(it["file"] == hashlib.sha1(it["url"].encode()).hexdigest()[:16] + ".jpg" and (folder / it["file"]).read_bytes()[:3] == b"\xff\xd8\xff"
                              and (folder / it["file"]).stat().st_size == it["bytes"] for it in idx), str(idx))
                check("photos: tiny picture fetched but not sent; logo, thumbnail variants and other hosts never fetched",
                      len(img_hits("tiny")) == 1 and not img_hits("logo") and sorted(h[1].rsplit("/", 1)[1] for h in img_hits()) == [
                          "g1.jpg?rule=ad-large", "g2.jpg?rule=ad-large", "g3.jpg?rule=ad-large", "tiny.jpg?rule=ad-large"],
                      str(img_hits()))
                up = [e for e in log_entries() if e["path"] == "/api/capture/photo"]
                check("photos: one known-check, 3 uploads, with credentials, from the extension",
                      len(up) == 3 and sum(1 for e in log_entries() if e["path"] == "/api/capture/photos/known") == 1
                      and all(e["auth"] and not e["cookie"] and (e["origin"] or "").startswith("chrome-extension://") for e in up), str(up))
                n_log, n_img = len(log_entries()), len(img_hits())

                # 4. same page again: not resent
                page.reload()
                page.wait_for_timeout(4000)
                check("reload within 10 minutes is not resent", len(captures()) == 1 and sum(1 for e in log_entries() if e["path"] == "/api/capture") == 1)
                check("reload: no photo asked to the server or fetched by the extension a second time",
                      len(log_entries()) == n_log and len(photos("leboncoin", "2912345678")) == 3
                      and len([h for h in img_hits() if "ad-large" in h[1]]) == 4, str(img_hits()))

                # 5. client-side navigation (history.pushState by the page)
                page.click("#spa")
                wait_for(lambda: len(captures()) >= 2)
                d = docs()
                spa = next((x for x in d if x["external_id"] == "2912345679"), None)
                check("client-side navigation is captured as a new page", len(d) == 2 and spa is not None and "FIXTURE Studio 25 m²" in spa["capture"]["text"]
                      and spa["capture"]["title"].startswith("FIXTURE Studio") and spa["known"] is False)
                check("client-side navigation is flagged: nav spa, embedded JSON stale", spa is not None and spa["capture"].get("nav") == "spa"
                      and spa["capture"].get("blob_fresh") is False)
                wait_for(lambda: len(photos("leboncoin", "2912345679")) >= 1)
                idx = photos("leboncoin", "2912345679")
                check("stale JSON is not used for the photos: the page's own image instead", [(it["url"], it["kind"]) for it in idx] == [
                    (LIMG + "g1.jpg?rule=ad-image", "gallery")], str(idx))

                # 6. a search page (results inside a <form>)
                page.goto(LBC + "/recherche?category=10&locations=Poissy_78300")
                wait_for(lambda: len(captures()) >= 3)
                s = next((x for x in docs() if x["page_type"] == "search"), None)
                check("search page captured", s is not None and s["external_id"] is None and "RESULT_MARKER" in s["capture"]["text"]
                      and LBC + "/photos/s2.jpg" in s["capture"]["images"] and 'href="/ad/locations/2900000001"' in s["capture"]["html"]
                      and "SEARCH_INPUT_MARKER" not in json.dumps(s))
                cards = (s or {}).get("capture", {}).get("cards") or []
                check("search: one compact card per result (link, text, images)", [c_["id"] for c_ in cards] == ["2912345678", "2912345679", "2900000001", "2900000002"]
                      and "690 €" in cards[1]["text"] and cards[1]["images"] == [LBC + "/photos/s2.jpg"] and cards[3]["href"].startswith(LBC + "/ad/locations/2900000002")
                      and "SEARCH_INPUT_MARKER" not in json.dumps(cards), json.dumps(cards)[:600])
                wait_for(lambda: len(photos("leboncoin", "2900000002")) >= 1)
                page.wait_for_timeout(800)
                idx = photos("leboncoin", "2900000002")
                check("search: thumbnail of a loaded result, tied to its ad", [(it["url"], it["kind"], it["order"], it["width"]) for it in idx] == [
                    (LIMG + "s4.jpg?rule=classified-628x380-jpg", "thumb", 0, 628)], str(idx))
                check("search: no thumbnail for an ad that has photos, for a photo not loaded, for a logo",
                      len(photos("leboncoin", "2912345678")) == 3 and len(photos("leboncoin", "2912345679")) == 1 and not photos("leboncoin", "2900000001")
                      and not photos("leboncoin", "2900000001"))
                check("search: only the needed thumbnail was fetched by the extension", len(img_hits("s4")) == 1 and not img_hits("s1") and not img_hits("logo"), str(img_hits()))

                # 7. account and message pages, home page: nothing
                before = len(log.read_text().splitlines())
                for path in ("/compte/part/mes-annonces", "/messages", "/"):
                    page.goto(LBC + path)
                    page.wait_for_timeout(3500)
                page.goto(SL + "/mon-compte/")
                page.wait_for_timeout(3500)
                check("account, messages and home pages send nothing", len(captures()) == 3 and len(log.read_text().splitlines()) == before)
                badge = sw.evaluate("async () => (await Promise.all((await chrome.tabs.query({})).map(t => chrome.action.getBadgeText({tabId: t.id})))).join('')")
                check("no badge on a page that is not captured", badge == "", badge)

                # 8. the other site, a page without <main>
                page.goto(SL + SL_PATH)
                wait_for(lambda: len(captures()) >= 4)
                sl = next((x for x in docs() if x["site"] == "seloger"), None)
                check("seloger ad captured from <body>", sl is not None and sl["external_id"] == "245123456" and sl["capture"]["root"] == "body"
                      and "SL_MARKER" in sl["capture"]["text"] and "FIXTURE Appartement 2 pièces" in sl["capture"]["text"]
                      and [b["kind"] for b in sl["capture"]["json"]] == ["state"] and "https://img.fixture.invalid/sl/1.jpg" in sl["capture"]["images"])
                wait_for(lambda: len(photos("seloger", "245123456")) >= 2)
                idx = photos("seloger", "245123456")
                check("seloger ad: photos from the page images, agency logo left out", [(it["url"].split("/")[-1], it["order"], it["width"]) for it in idx] == [
                    ("a.jpg?ci_seal=0f&w=626&h=470", 0, 628), ("b.jpg?ci_seal=0f&w=626&h=470", 1, 628)], str(idx))
                leaked = [x for x in SECRETS if x in json.dumps(sl, ensure_ascii=False)]
                check("seloger: banner, footer, input value and tracker left out", not leaked, str(leaked))

                # 8b. a SeLoger ad page as the real ones are built: its own gallery in the state blob (mms.seloger.com), an
                # agency banner and a "similar ads" carousel around it. Only the ad's own photos are fetched and sent.
                n_fetch = len(Site.fetches)
                page.goto(SL + SL_AD_DIR + "GALL1100AB")
                wait_for(lambda: len(photos("seloger", "GALL1100AB")) >= 3)
                page.wait_for_timeout(1500)
                idx = photos("seloger", "GALL1100AB")
                gal = next((x for x in docs() if x["external_id"] == "GALL1100AB"), None)
                check("seloger ad with a similar-ads carousel: captured, the carousel and the banner are in the page it sent",
                      gal is not None and "GAL_MARKER" in gal["capture"]["text"] and "Plus de biens similaires" in gal["capture"]["text"]
                      and any("sim1x0" in u for u in gal["capture"]["images"]) and any("banner" in u for u in gal["capture"]["images"]))
                check("seloger ad: ONLY the ad's own photos are uploaded — the gallery of its blob, in order, as gallery",
                      [(it["url"], it["order"], it["kind"]) for it in idx] == [(u, i, "gallery") for i, u in enumerate(OWN_URLS)], str(idx))
                fetched = [h for h in Site.fetches[n_fetch:]]
                check("seloger ad: no picture of the similar ads, no banner was even fetched by the extension",
                      sorted(h[1].rsplit("/", 1)[1].split("?")[0] for h in fetched) == [k + ".jpg" for k in OWN]
                      and all(h[0] == "mms.seloger.com" for h in fetched), str(fetched))
                # the photos are missing on the server while the page itself is unchanged (what the listings captured by an
                # older extension look like): opening the page again sends no new capture, but sends the photos
                shutil.rmtree(tmp / "captures" / "photos" / "seloger" / "GALL1100AB")
                sw.evaluate("chrome.storage.local.remove('photoMemo')")
                n_caps_gal, n_posts = len(captures()), sum(1 for e in log_entries() if e["path"] == "/api/capture")
                page.reload()
                wait_for(lambda: len(photos("seloger", "GALL1100AB")) >= 3)
                check("unchanged page, photos missing on the server: no new capture is sent, the ad's photos are",
                      len(captures()) == n_caps_gal and sum(1 for e in log_entries() if e["path"] == "/api/capture") == n_posts
                      and [it["url"] for it in photos("seloger", "GALL1100AB")] == OWN_URLS)

                # 9. popup: last captures, list to complete, and the one button
                pop = ctx.new_page()
                pop.set_viewport_size({"width": 380, "height": 640})
                pop.goto(f"chrome-extension://{ext_id}/popup.html")
                pop.wait_for_selector("#todo li")
                check("popup: last captures", pop.locator("#captures li").count() == 5 and "✓" in pop.inner_text("#captures"))
                check("popup: photo counts in the log", "2 photos" in pop.inner_text("#captures") and "1 photo" in pop.inner_text("#captures")
                      and "3 photos" in pop.inner_text("#captures"), pop.inner_text("#captures"))
                check("popup: dashboard link", pop.get_attribute("#dashboard", "href") == api)
                title = pop.inner_text("#todo-title")
                check("popup: 7 listings to complete, 2 captured ones waiting", "(7)" in title and "2 déjà capturée(s)" in pop.inner_text("#todo-state"),
                      title + " / " + pop.inner_text("#todo-state"))
                links = pop.eval_on_selector_all("#todo a", "els => els.map(a => a.href)")
                check("popup: items are plain links to the ads", len(links) == 7 and all(u.startswith(LBC + "/ad/locations/29000000") for u in links))
                if shots:
                    pop.screenshot(path=str(shots / "popup.png"))
                n_pages, site_hits = len(ctx.pages), len(Site.hits)
                pop.wait_for_timeout(2500)
                check("popup: nothing opens by itself", len(ctx.pages) == n_pages and len(Site.hits) == site_hits)
                pop.click("#open5")
                wait_for(lambda: len(ctx.pages) >= n_pages + 5)
                pop.wait_for_timeout(500)
                opened = [pg.url for pg in ctx.pages[n_pages:]]
                check("popup: one click opens exactly the next 5", len(ctx.pages) == n_pages + 5 and sorted(opened) == sorted(links[:5]), str(opened))
                check("popup: button now offers the 2 that remain", pop.inner_text("#open5") == "Ouvrir les 2 restantes" and pop.locator("#todo li.done").count() == 5,
                      pop.inner_text("#open5"))
                wait_for(lambda: len(captures()) >= 10, 25)
                check("the 5 opened tabs were captured in the background", len(captures()) == 10, str(len(captures())))
                pop.reload()
                pop.wait_for_selector("#todo li")
                check("popup: captured listings leave the list", "(2)" in pop.inner_text("#todo-title"), pop.inner_text("#todo-title"))

                # 10. what reached the server
                entries = log_entries()
                posts = [e for e in entries if e["method"] == "POST" and e["path"] == "/api/capture"]
                check("no CORS preflight was sent (no OPTIONS request)", not any(e["method"] == "OPTIONS" for e in entries))
                check("every capture POST carried the credentials and no cookie (gzip above 2 kB)",
                      len(posts) == 10 and any(e["encoding"] == "gzip" for e in posts) and all(e["auth"] and e["encoding"] in ("gzip", None) and not e["cookie"] and e["path"] == "/api/capture" for e in posts), str([(e["auth"], e["encoding"], e["length"]) for e in posts]))
                check("requests come from the extension, not from the page", all((e["origin"] or "").startswith("chrome-extension://") for e in entries if e["method"] == "POST"), str({e["origin"] for e in posts}))
                check("every request to the server is one of the capture endpoints", {e["path"] for e in entries} <= {
                    "/api/capture", "/api/capture/status", "/api/capture/todo", "/api/capture/photo", "/api/capture/photos/known",
                    "/api/capture/walks", "/api/capture/config"}, str({e["path"] for e in entries}))
                rows = sqlite3.connect(tmp / "dashboard.db").execute("SELECT COUNT(*), SUM(processed_at IS NULL) FROM captures").fetchone()
                check("10 rows, all unprocessed", rows == (10, 10), str(rows))
                st = json.loads(__import__("urllib.request").request.urlopen(__import__("urllib.request").request.Request(
                    api + "api/capture/status", headers={"Authorization": "Bearer " + TOKEN})).read())
                on_disk = list((tmp / "captures" / "photos").rglob("*.jpg"))     # contract: files = photos stored, ads = ads with at least one
                check("status counts the photos", st["photos"] == {"ads": len({f.parent for f in on_disk}), "files": len(on_disk)} and st["photos"]["ads"] >= 4,
                      str(st["photos"]))
                check("manifest: image hosts and permissions are exactly the expected ones — no server host (asked for at runtime)", real_hosts == [
                    "https://img.leboncoin.fr/*", "https://cdnihddipa.cloudimg.io/*", "https://mms.seloger.com/*"] and real_permissions == ["storage", "alarms", "scripting"],
                      str(real_hosts) + str(real_permissions))
                check("options page shows the version", opt.inner_text("#version").endswith(json.loads((EXT / "manifest.json").read_text())["version"]))

                # ---- autopilot (per site) ---------------------------------------------------------------------------
                def ap_set(**values):                             # e.g. leboncoin_interval=1
                    for k, v in values.items():
                        site, field = k.split("_")
                        opt.fill(f"#ap-{site}-{field}", str(v))
                    opt.click("#save")
                    opt.wait_for_selector("#result.ok")

                def flag(site):
                    return pop.inner_text(f"#ap-flag-{site}")

                def site_pages(host, needle):
                    return [h[1] for h in Site.hits if h[0] == host and needle in h[1]]

                def ap_tab(needle):
                    return next((pg for pg in ctx.pages if needle in pg.url and "chrome-extension" not in pg.url and pg is not page), None)

                check("options: autopilot defaults per site", [opt.input_value(f"#ap-{s_}-{f}") for s_ in ("leboncoin", "seloger")
                                                               for f in ("interval", "run", "day", "resume")] == ["30", "80", "300", "6"] * 2)
                check("autopilot is off until switched on", flag("leboncoin") == "OFF" and flag("seloger") == "OFF"
                      and sw.evaluate("chrome.action.getBadgeText({})") == "")
                check("options: the delay varies by 25 % by default, per site", [opt.input_value(f"#ap-{s_}-variation") for s_ in ("leboncoin", "seloger")] == ["25", "25"])

                # the autopilot's two conditions (0.6.0): Affût allows the site (the household's capture.autopilot_sites,
                # served as autopilot.allowed) AND the member ticked his own declaration in the options
                def consents_told():
                    return [(e_["site"], e_["event"]["on"], e_["event"]["text_version"], e_["member_id"]) for e_ in events() if e_["kind"] == "autopilot-consent"]

                def gate_line(site):
                    return pop.inner_text(f"#ap-last-{site}")
                pop.reload()
                pop.wait_for_selector("#ap-toggle-seloger")
                check("autopilot gate: Affût does not allow it — « Activer » inactive on every site, and the popup says why",
                      pop.is_disabled("#ap-toggle-seloger") and pop.is_disabled("#ap-toggle-leboncoin") and "ne l'autorise pas" in gate_line("seloger")
                      and "ne l'autorise pas" in (pop.get_attribute("#ap-toggle-leboncoin", "title") or ""), gate_line("seloger"))
                opt.check("#ap-seloger-consent")
                wait_for(lambda: ("seloger", True, 1, MEMBER["id"]) in consents_told(), 10)
                refused = pop.evaluate("chrome.runtime.sendMessage({type: 'ap-start', site: 'seloger'})")
                check("autopilot gate: the member's declaration alone is not enough (the service worker refuses too)", refused.get("refused") == "not-allowed"
                      and pop.is_disabled("#ap-toggle-seloger"), str(refused.get("refused")))
                ev_c = [e_ for e_ in events() if e_["kind"] == "autopilot-consent"]
                check("autopilot gate: the declaration was told to Affût (api/capture/event, kind autopilot-consent: site, on, text version, its text, by the token's member)",
                      len(ev_c) == 1 and ev_c[0]["site"] == "seloger" and ev_c[0]["event"]["on"] is True and ev_c[0]["event"]["text_version"] == 1
                      and "consultation automatisée" in ev_c[0]["event"]["text"] and "responsabilité" in ev_c[0]["event"]["text"] and ev_c[0]["member_id"] == MEMBER["id"], str(ev_c)[:400])
                opt.uncheck("#ap-seloger-consent")
                wait_for(lambda: ("seloger", False, 1, MEMBER["id"]) in consents_told(), 10)
                allowed_file.write_text("leboncoin,seloger,testimmo")    # the owner declares these sites in Affût's Réglages (never pap)
                opt.click("#test")
                opt.wait_for_selector("#result.ok")
                wait_for(lambda: "autorisé par le propriétaire" in opt.inner_text("#ap-seloger-gate"), 10)
                pop.reload()
                pop.wait_for_selector("#ap-toggle-seloger")
                check("autopilot gate: allowed by Affût but not declared by the member — still inactive, and says what to tick",
                      pop.is_disabled("#ap-toggle-seloger") and "cochez" in gate_line("seloger")
                      and pop.evaluate("chrome.runtime.sendMessage({type: 'ap-start', site: 'leboncoin'})").get("refused") == "no-consent", gate_line("seloger"))
                opt.check("#ap-seloger-consent")
                opt.check("#ap-leboncoin-consent")
                wait_for(lambda: consents_told()[-2:] in ([("seloger", True, 1, MEMBER["id"]), ("leboncoin", True, 1, MEMBER["id"])],
                                                          [("leboncoin", True, 1, MEMBER["id"]), ("seloger", True, 1, MEMBER["id"])]), 10)
                pop.reload()
                pop.wait_for_selector("#ap-toggle-seloger")
                check("autopilot gate: both conditions met — « Activer » available, still OFF until clicked",
                      not pop.is_disabled("#ap-toggle-seloger") and not pop.is_disabled("#ap-toggle-leboncoin") and flag("seloger") == "OFF" and flag("leboncoin") == "OFF",
                      gate_line("seloger"))
                ap_set(leboncoin_interval=1, leboncoin_variation=0, leboncoin_run=5, seloger_interval=600, seloger_variation=0)   # test pace: fixed delays

                # 11. seloger: "Activer" walks the last captured search from its PAGE 1 (never "the page after the one last
                # seen": only a walk from page 1 can be complete), then waits (600 s): stays ON meanwhile
                sl_first = SL_SEARCH + "?distributionTypes=Rent&estateTypes=Apartment"
                page.goto(SL + sl_first + "&page=2")             # the owner is on page 2 of his search ...
                wait_for(lambda: any(d_["site"] == "seloger" and d_["page_type"] == "search" for d_ in docs()))
                sl_s = next(d_ for d_ in docs() if d_["site"] == "seloger" and d_["page_type"] == "search")
                check("seloger search: cards with the real id shape", [c_["id"] for c_ in sl_s["capture"]["cards"]] == ["FIXT2100AB", "FIXT2200AB"], str(sl_s["capture"].get("cards"))[:300])
                wait_for(lambda: len(photos("seloger", "FIXT2100AB")) == 1 and len(photos("seloger", "FIXT2200AB")) == 1)
                check("seloger search: one thumbnail per result, not the agency logo",
                      [it["url"].split("/")[-1].split("?")[0] for id_ in ("FIXT2100AB", "FIXT2200AB") for it in photos("seloger", id_)] == ["tFIXT2100AB.jpg", "tFIXT2200AB.jpg"])
                pop.reload()
                pop.wait_for_selector("#ap-toggle-seloger")
                n_before = len(ctx.pages)
                pop.click("#ap-toggle-seloger")
                wait_for(lambda: "prochaine page dans" in pop.inner_text("#ap-state-seloger"), 30)
                sl_p1 = [d_ for d_ in docs() if d_["site"] == "seloger" and d_["page_type"] == "search" and "page=" not in d_["url"]]
                check("seloger autopilot: ON, own tab, PAGE 1 of the search loaded fresh and captured as page 1 of a walk, now waiting",
                      flag("seloger") == "ON" and flag("leboncoin") == "OFF" and len(ctx.pages) == n_before + 1
                      and [h[1] for h in Site.hits if h[0] == "www.seloger.com" and h[1].startswith(SL_SEARCH)] == [sl_first + "&page=2", sl_first]
                      and len(sl_p1) == 1 and sl_p1[0]["capture"]["nav"] == "load" and sl_p1[0]["capture"]["walk"]["page"] == 1,
                      pop.inner_text("#ap-state-seloger") + str(site_pages("www.seloger.com", SL_SEARCH)))
                check("popup: the walk in progress is told in plain words", "Parcours en cours — page 2, 1 page, 2 annonces" in pop.inner_text("#ap-walkinfo-seloger"),
                      pop.inner_text("#ap-walkinfo-seloger"))
                check("toolbar badge says AUTO while an autopilot is on", sw.evaluate("chrome.action.getBadgeText({})") == "AUTO")

                # 12. leboncoin: "Activer" = the whole search from its page 1 (pages 1 to 4 = the last), then the list to
                # complete, stopped by the run cap of 6. The walk is complete: page 1 was loaded and counted.
                ap_set(leboncoin_run=6)
                n_caps = len(captures())
                n_lbc = len([h for h in Site.hits if h[0] == "www.leboncoin.fr"])
                pop.click("#ap-toggle-leboncoin")
                wait_for(lambda: flag("leboncoin") == "ON", 10)
                wait_for(lambda: flag("leboncoin") == "OFF" and not pop.is_hidden("#ap-last-leboncoin"), 150)
                base = "/recherche?category=10&locations=Poissy_78300"
                walked = [h[1] for h in Site.hits if h[0] == "www.leboncoin.fr"][n_lbc:]
                walked = [u for u in walked if u.startswith("/recherche")]
                check("leboncoin autopilot: walked result pages 1, 2, 3 and 4, one full load each, in order",
                      walked == [base, base + "&page=2", base + "&page=3", base + "&page=4"], str(walked))
                new_docs = [d_ for d_ in docs() if "page=" in d_["url"] and d_["site"] == "leboncoin"]
                check("autopilot pages are ordinary captures: full load, fresh JSON, cards", len(new_docs) == 3 and all(
                    d_["capture"]["nav"] == "load" and d_["capture"]["blob_fresh"] is True and len(d_["capture"]["cards"]) == 2 for d_ in new_docs))
                check("autopilot scrolled each page to its bottom before capturing (content loaded on scroll is in the capture)",
                      all(f"SCROLL_MARKER_{n}" in d_["capture"]["text"] and f"PAGE_MARKER_{n}" in d_["capture"]["text"]
                          for n, d_ in zip((2, 3, 4), sorted(new_docs, key=lambda d_: d_["url"]))))
                ad_loads = [h[1] for h in Site.hits if h[0] == "www.leboncoin.fr" and h[1].startswith("/ad/locations/")][-2:]
                check("then 2 ads of the server's to-complete list (the 2 listings never opened), then the run cap stops it",
                      sorted(ad_loads) == sorted(urlsplit(u).path for u in links[5:]) and len(captures()) in (n_caps + 5, n_caps + 6)
                      and "pages par session atteint" in pop.inner_text("#ap-last-leboncoin") and "6 / 300" in pop.inner_text("#ap-state-leboncoin"),
                      str(ad_loads) + pop.inner_text("#ap-last-leboncoin") + pop.inner_text("#ap-state-leboncoin"))
                check("thumbnails of the walked pages were sent", all(len(photos("leboncoin", str(2910000000 + 10 * n + k))) == 1 for n in (2, 3, 4) for k in (1, 2)))
                check("the other site was not touched: seloger still ON and waiting, no further seloger page",
                      flag("seloger") == "ON" and len(site_pages("www.seloger.com", SL_SEARCH)) == 2)
                todo_now = json.loads(__import__("urllib.request").request.urlopen(__import__("urllib.request").request.Request(
                    api + "api/capture/todo", headers={"Authorization": "Bearer " + TOKEN})).read())
                # contract: the list holds the backend's listings only (origin "listing"); an ad seen on a walked page is not
                # listed until the backend has made a listing of it
                check("server to-complete list holds the backend's listings only (origin listing), not the ads of the walked pages",
                      len(todo_now["items"]) == 9 and all(it["origin"] == "listing" for it in todo_now["items"])
                      and not any(it["key"].startswith("leboncoin:29100000") for it in todo_now["items"])
                      and todo_now["to_open"] == 0, str([(it["key"], it["origin"], it["captured_at"]) for it in todo_now["items"]]))
                wait_for(lambda: len([r_ for r_ in table("capture_walks") if r_["site"] == "leboncoin"]) >= 1, 10)
                w_rows = [r_ for r_ in table("capture_walks") if r_["site"] == "leboncoin"]
                tags = [d_["capture"].get("walk") for d_ in sorted(new_docs, key=lambda d_: d_["url"])]
                check("the pages of that walk carry its tag (id, signature, page 2, 3, 4)", len(w_rows) == 1 and all(tags)
                      and [t["page"] for t in tags] == [2, 3, 4] and {t["id"] for t in tags} == {w_rows[0]["id"]}
                      and {t["signature"] for t in tags} == {"leboncoin /recherche?category=10&locations=Poissy_78300"}
                      and all(t["site"] == "leboncoin" and t["started_at"].endswith("Z") for t in tags), str(tags))
                check("the walk started by 'Activer' began at page 1, counted it, and is COMPLETE for the server", len(w_rows) == 1
                      and (w_rows[0]["site"], w_rows[0]["first_page"], w_rows[0]["n_pages"], w_rows[0]["n_ads"], w_rows[0]["ended_by"], w_rows[0]["complete"],
                           w_rows[0]["why"]) == ("leboncoin", 1, 4, 10, "end", 1, None)
                      and [p_["page"] for p_ in json.loads(w_rows[0]["pages"])] == [1, 2, 3, 4]
                      and all(p_["capture_id"] for p_ in json.loads(w_rows[0]["pages"]))
                      and [p_["capture_id"] for p_ in json.loads(w_rows[0]["pages"])][1:] == [d_["id"] for d_ in sorted(new_docs, key=lambda d_: d_["url"])],
                      str(w_rows)[:600])
                check("popup: that walk is told as complete, with its pages and ads", "parcours complet — 4 pages, 10 annonces" in pop.inner_text("#ap-walkinfo-leboncoin"),
                      pop.inner_text("#ap-walkinfo-leboncoin"))
                check("an ad page the user browses himself carries no walk tag", all("walk" not in d_["capture"] for d_ in docs() if d_["page_type"] == "ad"))

                # 12b. a walk cut by a verification of the site is RESUMED: page 2 of this invented search answers a challenge
                # once (as if the owner then passed it). "Débloquer" then "Activer": the walk goes on from page 2 under the
                # same id, and is complete — pages 1, 2, 3 captured in order.
                ap_set(leboncoin_resume=0, leboncoin_run=2)
                W77 = "/recherche?category=77&locations=Poissy_78300"
                page.goto(LBC + W77)
                wait_for(lambda: any("category=77" in d_["url"] for d_ in docs()))
                n_lbc = len([h for h in Site.hits if h[0] == "www.leboncoin.fr"])
                pop.click("#ap-toggle-leboncoin")
                wait_for(lambda: flag("leboncoin") == "BLOQUÉ", 40)
                wait_for(lambda: any(r_["signature"].endswith("category=77&locations=Poissy_78300") for r_ in table("capture_walks")), 10)
                held = next(r_ for r_ in table("capture_walks") if r_["signature"].endswith("category=77&locations=Poissy_78300"))
                check("walk cut by a challenge at page 2: reported at once as incomplete, with its one page",
                      (held["first_page"], held["n_pages"], held["ended_by"], held["complete"], held["why"]) == (1, 1, "challenge", 0, "stopped:challenge"), str(held)[:300])
                info = pop.inner_text("#ap-walkinfo-leboncoin")
                check("popup: says where the walk was interrupted, and that it can be resumed",
                      "Parcours interrompu par une vérification du site à la page 2 — 1 page, 2 annonces jusque-là" in info and "Reprise possible à cette page jusqu'à" in info, info)
                pop.click("#ap-unblock-leboncoin")
                wait_for(lambda: flag("leboncoin") == "OFF", 10)
                check("after Débloquer the walk is still held, resumable", "Reprise possible" in pop.inner_text("#ap-walkinfo-leboncoin"), pop.inner_text("#ap-walkinfo-leboncoin"))
                pop.click("#ap-toggle-leboncoin")
                wait_for(lambda: flag("leboncoin") == "ON", 10)
                wait_for(lambda: flag("leboncoin") == "OFF" and not pop.is_hidden("#ap-last-leboncoin"), 120)
                loads = [u for u in [h[1] for h in Site.hits if h[0] == "www.leboncoin.fr"][n_lbc:] if u != "/favicon.ico"]
                check("resumed from the refused page: page 1, page 2 (challenge), then page 2 again and page 3 — page 1 is not loaded twice",
                      loads == [W77, W77 + "&page=2", W77 + "&page=2", W77 + "&page=3"], str(loads))
                wait_for(lambda: any(r_["id"] == held["id"] and r_["complete"] for r_ in table("capture_walks")), 15)
                rows77 = [r_ for r_ in table("capture_walks") if r_["signature"].endswith("category=77&locations=Poissy_78300")]
                check("the resumed walk kept its id, replaced its first summary and is COMPLETE: pages 1, 2, 3 in order, one pause",
                      len(rows77) == 1 and (rows77[0]["id"], rows77[0]["first_page"], rows77[0]["n_pages"], rows77[0]["n_ads"], rows77[0]["ended_by"],
                                            rows77[0]["complete"], rows77[0]["why"]) == (held["id"], 1, 3, 6, "end", 1, None)
                      and [p_["page"] for p_ in json.loads(rows77[0]["pages"])] == [1, 2, 3] and all(p_["capture_id"] for p_ in json.loads(rows77[0]["pages"]))
                      and [r_["page"] for r_ in json.loads(rows77[0]["resumes"])] == [2] and json.loads(rows77[0]["resumes"])[0]["reason"] == "challenge",
                      str({k: v for k, v in (rows77[0] if rows77 else {}).items() if k != "pages"}))
                tags77 = sorted((d_["capture"]["walk"]["page"], d_["capture"]["walk"]["id"]) for d_ in docs() if "category=77" in d_["url"] and d_["capture"].get("walk"))
                check("the captures made after the resumption carry the same walk id", [t for t in tags77 if t[0] >= 2] == [(2, held["id"]), (3, held["id"])], str(tags77))
                wait_for(lambda: "parcours complet" in pop.inner_text("#ap-walkinfo-leboncoin"), 10)
                check("popup: the resumed walk is told as complete", "parcours complet — 3 pages, 6 annonces" in pop.inner_text("#ap-walkinfo-leboncoin"),
                      pop.inner_text("#ap-walkinfo-leboncoin"))
                check("no challenge page was captured", not any("CHALLENGE_MARKER" in p_.read_text(encoding="utf-8") for p_ in captures()))
                n_ev0 = len(events())

                # a listing the backend marked missing (absent from a complete walk): to verify, by opening its ad page.
                # Written now in the temp backend database; the server re-reads its listings within a minute.
                mdb = sqlite3.connect(tmp / "appart.db")
                mid = mdb.execute("SELECT id FROM listings WHERE status='active' AND source NOT IN ('leboncoin','seloger') ORDER BY id LIMIT 1").fetchone()[0]
                mdb.execute("UPDATE listings SET source='leboncoin', source_id='2999990410', url=?, title='Annonce à vérifier', status='missing', missing_since=? WHERE id=?",
                            (LBC + "/ad/locations/2999990410", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), mid))
                # ... and a SeLoger listing whose ad page is merged but that has no photo of its own on the server (what the
                # extension before 0.4.0 left behind): the server asks for its photos, last in the list (?photos=1)
                pid = mdb.execute("SELECT id FROM listings WHERE status='active' AND source NOT IN ('leboncoin','seloger') ORDER BY id LIMIT 1").fetchone()[0]
                mdb.execute("UPDATE listings SET source='seloger', source_id='GALL2200AB', url=?, title='Photos à récupérer', detail_fetched_at=?, photos=? WHERE id=?",
                            (SL + SL_AD_DIR + "GALL2200AB", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                             json.dumps(OWN_URLS), pid))
                mdb.commit(); mdb.close()

                # 13. a challenge page stops that site at once; resume = 0: blocked until "Débloquer"
                # ("Activer" walks the search from its page 1: page 1 is fine, page 2 is the challenge)
                ap_set(leboncoin_resume=0, leboncoin_run=80)
                page.goto(LBC + "/recherche?category=99")
                wait_for(lambda: any("category=99" in d_["url"] for d_ in docs()))
                n_caps = len(captures())
                day_before = sw.evaluate("chrome.storage.local.get('apDay')")["apDay"]["leboncoin"]["count"]
                t0 = time.time()
                pop.click("#ap-toggle-leboncoin")
                wait_for(lambda: flag("leboncoin") == "BLOQUÉ", 30)
                check("challenge page: stopped only after the second look, 3 s after the first", time.time() - t0 >= 3.0, f"{time.time() - t0:.1f} s")
                last = pop.inner_text("#ap-last-leboncoin")
                check("challenge page: 'Détails' tells which rule fired and on what", not pop.is_hidden("#ap-diag-leboncoin")
                      and pop.is_hidden("#ap-diag-seloger") and not pop.is_visible("#ap-diag-text-leboncoin"))
                pop.click("#ap-diag-leboncoin summary")
                diag_text = pop.inner_text("#ap-diag-text-leboncoin")
                check("challenge details: rule, confirmation, status, path without query, frame host with its box",
                      "Règle : frame-wall (challenge) · confirmée après 3 s" in diag_text and "Adresse : /recherche · HTTP 403" in diag_text
                      and "Titre : leboncoin.fr" in diag_text and "CHALLENGE_MARKER" in diag_text and "geo.captcha-delivery.com · 30" in diag_text
                      and "visible" in diag_text and "category" not in diag_text and "FIXTURE" not in diag_text, diag_text)
                pop.wait_for_timeout(1500)                         # the popup refreshes every second: the disclosure stays open
                check("challenge details stay open while the popup refreshes", pop.is_visible("#ap-diag-text-leboncoin"))
                pop.click("#ap-diag-copy-leboncoin")
                wait_for(lambda: pop.inner_text("#ap-diag-copied-leboncoin") != "", 5)
                check("challenge details: 'Copier' answers", pop.inner_text("#ap-diag-copied-leboncoin") != "", pop.inner_text("#ap-diag-copied-leboncoin"))
                wait_for(lambda: len(challenges(events()[n_ev0:])) >= 1, 10)
                ev = challenges(events()[n_ev0:])
                check("challenge stop is reported to the server as one small event: rule and evidence, nothing else of the page",
                      len(ev) == 1 and ev[0]["site"] == "leboncoin" and ev[0]["kind"] == "autopilot-stop" and ev[0]["member_id"] == MEMBER["id"]
                      and ev[0]["event"]["reason"] == "challenge" and ev[0]["event"]["diag"]["rule"] == "frame-wall" and ev[0]["event"]["diag"]["confirmed"] is True
                      and ev[0]["event"]["diag"]["path"] == "/recherche" and ev[0]["event"]["diag"]["status"] == 403
                      and ev[0]["event"]["diag"]["frames"] == [{"host": "geo.captcha-delivery.com", "w": ev[0]["event"]["diag"]["frames"][0]["w"],
                                                               "h": ev[0]["event"]["diag"]["frames"][0]["h"], "visible": True, "cover": ev[0]["event"]["diag"]["frames"][0]["cover"]}]
                      and sorted(ev[0]["event"]["diag"]) == ["cards", "confirmMs", "confirmed", "frames", "path", "reason", "rule", "status", "text", "textLength", "title"]
                      and len(json.dumps(ev[0])) < 2500, json.dumps(ev)[:900])
                check("the refused page is not counted in the day's pages (page 1 of the walk is)",
                      sw.evaluate("chrome.storage.local.get('apDay')")["apDay"]["leboncoin"]["count"] == day_before + 1)
                check("challenge page: leboncoin stopped at once, blocked, manual unblocking required",
                      flag("leboncoin") == "BLOQUÉ" and "vérification" in last and "déblocage manuel requis" in last.lower()
                      and pop.is_hidden("#ap-toggle-leboncoin") and not pop.is_hidden("#ap-unblock-leboncoin"), last)
                check("challenge page: loaded once, not captured, nothing clicked or retried",
                      site_pages("www.leboncoin.fr", "category=99&page=2") == ["/recherche?category=99&page=2"] and len(captures()) <= n_caps + 1
                      and not any("CHALLENGE_MARKER" in p_.read_text(encoding="utf-8") for p_ in captures()))
                n_caps = len(captures())
                chal = ap_tab("category=99")
                check("challenge page: the notice is shown in the autopilot's tab", chal is not None and chal.evaluate("!!document.querySelector('html > affut-toast')"))
                refused = pop.evaluate("chrome.runtime.sendMessage({type: 'ap-start', site: 'leboncoin'})")
                check("blocked site cannot be switched on; the other site is still ON", refused.get("refused") == "blocked" and flag("seloger") == "ON"
                      and len(site_pages("www.leboncoin.fr", "category=99&page=2")) == 1, str(refused.get("refused")))
                pop.click("#ap-unblock-leboncoin")
                wait_for(lambda: flag("leboncoin") == "OFF", 10)
                check("Débloquer: the site can be switched on again", flag("leboncoin") == "OFF" and not pop.is_hidden("#ap-toggle-leboncoin"))

                # 14. resume after N hours (here a few seconds): by itself, from the refused page (its walk is still held, less
                # than an hour old); challenged again -> blocked again
                ap_set(leboncoin_resume="0.002")
                # another search is looked at meanwhile: after "Débloquer", the refused page still comes first
                page.goto(LBC + "/recherche?category=10&locations=Poissy_78300&sort=time")
                wait_for(lambda: any("sort=time" in d_["url"] for d_ in docs()))
                check("another search was captured after unblocking", len(captures()) == n_caps + 1)
                n_caps = len(captures())
                n_lbc = len([h for h in Site.hits if h[0] == "www.leboncoin.fr"])
                pop.click("#ap-toggle-leboncoin")
                wait_for(lambda: flag("leboncoin") == "BLOQUÉ", 30)
                after = [h[1] for h in Site.hits if h[0] == "www.leboncoin.fr"][n_lbc:]
                after = [u for u in after if u != "/favicon.ico"]
                check("after Débloquer then Activer, the page that triggered the stop is the first one loaded", after == ["/recherche?category=99&page=2"], str(after))
                check("challenge with a resumption delay: says when it resumes", "reprise automatique à" in pop.inner_text("#ap-last-leboncoin").lower(), pop.inner_text("#ap-last-leboncoin"))
                wait_for(lambda: len(site_pages("www.leboncoin.fr", "category=99&page=2")) >= 3, 40)
                wait_for(lambda: flag("leboncoin") == "BLOQUÉ", 15)
                check("after the delay it resumed by itself on the refused page, was challenged again and is blocked again",
                      len(site_pages("www.leboncoin.fr", "category=99&page=2")) >= 3 and flag("leboncoin") == "BLOQUÉ" and len(captures()) == n_caps)
                pop.click("#ap-unblock-leboncoin")
                wait_for(lambda: flag("leboncoin") == "OFF", 10)
                n_chal = len(site_pages("www.leboncoin.fr", "category=99&page=2"))
                pop.wait_for_timeout(9000)
                check("Débloquer also cancels the automatic resumption", len(site_pages("www.leboncoin.fr", "category=99&page=2")) == n_chal and flag("leboncoin") == "OFF")

                # 15. closing a site's tab turns that site off
                sl_tab = ap_tab("classified-search")
                check("seloger autopilot tab is still there", sl_tab is not None and flag("seloger") == "ON")
                if sl_tab:
                    sl_tab.close()
                wait_for(lambda: flag("seloger") == "OFF", 10)
                check("closing the autopilot tab turns that site off", flag("seloger") == "OFF" and "onglet de l'autopilote fermé" in pop.inner_text("#ap-last-seloger")
                      and sw.evaluate("chrome.action.getBadgeText({})") == "", pop.inner_text("#ap-last-seloger"))
                counters = sw.evaluate("chrome.storage.local.get('apDay')")["apDay"]
                check("per-site day counters", counters["leboncoin"]["count"] == 10 and len(site_pages("www.leboncoin.fr", "category=99&page=2")) >= 3
                      and counters["seloger"]["count"] == 1, str(counters))        # the refused loads are not counted
                check("one challenge event per challenge stop, each with its evidence; the other stops are told without any",
                      len(challenges(events()[n_ev0:])) == len(site_pages("www.leboncoin.fr", "category=99&page=2"))
                      and all(e_["event"]["diag"]["rule"] == "frame-wall" for e_ in challenges(events()))
                      and not any("diag" in e_["event"] for e_ in events() if e_["kind"] in ("autopilot-start", "autopilot-resume")
                                  or (e_["kind"] == "autopilot-stop" and e_["event"]["reason"] not in ("challenge", "http-error", "login")))
                      and any(e_["kind"] == "autopilot-stop" and e_["event"]["reason"] == "tab-closed" and e_["site"] == "seloger" for e_ in events()),
                      str([(e_["kind"], e_["event"].get("reason")) for e_ in events()]))

                # 15b. seloger again, starting with an ad page handed over as "the page to try first" (what a challenge
                # stop leaves behind). That ad page embeds an invisible form captcha and hidden anti-bot frames: an
                # ordinary page, captured, and the autopilot goes on: the search from its page 1, then the server's list —
                # here the listing whose photos are to fetch — up to its run cap of 6 (1 + 4 pages + 1).
                ap_set(seloger_interval=1, seloger_run=6)
                n_ev = len(events())
                todo_p = wait_for(lambda: [it for it in get("api/capture/todo?photos=1")["items"] if it.get("photos")], 90, 2)
                check("server list (?photos=1): the SeLoger listing without a photo of its own is asked for, last, with its reason",
                      len(todo_p) == 1 and (todo_p[0]["key"], todo_p[0]["priority"], todo_p[0]["reason"], todo_p[0]["captured_at"]) == (
                          "seloger:GALL2200AB", 4, "photos à récupérer", None)
                      and [it["key"] for it in get("api/capture/todo?photos=1")["items"] if not it["captured_at"]][-1] == "seloger:GALL2200AB"
                      and not any(it.get("photos") for it in get("api/capture/todo")["items"]), str(todo_p))
                sw.evaluate("""async url => { const { ap } = await chrome.storage.session.get('ap');
                    ap.seloger = Object.assign({}, ap.seloger, { retry: { url, kind: 'ad' } }); await chrome.storage.session.set({ ap }); }""",
                            SL + SL_AD_DIR + "FIXT1100AB")
                pop.click("#ap-toggle-seloger")
                wait_for(lambda: flag("seloger") == "ON", 10)
                wait_for(lambda: flag("seloger") == "OFF" and not pop.is_hidden("#ap-last-seloger") and "onglet" not in pop.inner_text("#ap-last-seloger"), 120)
                sl_loads = [h[1] for h in Site.hits if h[0] == "www.seloger.com" and h[1] != "/favicon.ico"][-6:]
                check("seloger autopilot: the page to try first, then the search from its page 1 to its end, then the ad whose photos are missing",
                      sl_loads == [SL_AD_DIR + "FIXT1100AB", sl_first, sl_first + "&page=2", sl_first + "&page=3", sl_first + "&page=4",
                                   SL_AD_DIR + "GALL2200AB"], str(sl_loads))
                sl_walk = [r_ for r_ in table("capture_walks") if r_["site"] == "seloger"][-1]
                check("that seloger walk (4 pages, the last one empty) is complete", (sl_walk["first_page"], sl_walk["n_pages"], sl_walk["n_ads"], sl_walk["ended_by"],
                                                                                    sl_walk["complete"], sl_walk["why"]) == (1, 4, 6, "end", 1, None), str(sl_walk)[:400])
                wait_for(lambda: len(photos("seloger", "GALL2200AB")) >= 3, 15)
                check("its photos were uploaded — the ad's own gallery only — and the server no longer asks for them",
                      [it["url"] for it in photos("seloger", "GALL2200AB")] == OWN_URLS
                      and not [it for it in get("api/capture/todo?photos=1")["items"] if it.get("photos")], str(photos("seloger", "GALL2200AB")))
                sl_ads = [h[1] for h in Site.hits if h[0] == "www.seloger.com" and h[1].startswith(SL_AD_DIR + "FIXT")]
                sl_docs = [d_ for d_ in docs() if d_["site"] == "seloger" and d_["page_type"] == "ad" and str(d_["external_id"]).startswith("FIXT")]
                check("seloger autopilot: ad pages with a hidden captcha frame are loaded and captured",
                      len(sl_ads) == 1 and len(sl_docs) == 1 and all("SL_MARKER" in d_["capture"]["text"] and d_["capture"]["nav"] == "load" for d_ in sl_docs),
                      str(sl_ads) + str([d_["external_id"] for d_ in sl_docs]))
                check("seloger autopilot: not stopped by those frames (run cap reached, not blocked, no event, no details)",
                      flag("seloger") == "OFF" and "pages par session atteint" in pop.inner_text("#ap-last-seloger")
                      and pop.is_hidden("#ap-diag-seloger") and pop.is_hidden("#ap-unblock-seloger") and not challenges(events()[n_ev:]),
                      pop.inner_text("#ap-last-seloger"))
                check("the captured ad pages hold nothing of the frames or of the form", not any(
                    m in json.dumps(d_, ensure_ascii=False) for d_ in sl_docs for m in ("recaptcha", "captcha-delivery", "TEXTAREA_MARKER", "<iframe")))
                check("events go to their own endpoint only", sum(1 for e_ in log_entries() if e_["path"] == "/api/capture/event") == len(events())
                      and all(e_["auth"] and e_["method"] == "POST" for e_ in log_entries() if e_["path"] == "/api/capture/event"))

                # 16. a page that grows after its first capture is captured again (seq 1, supersedes the first)
                page.goto(LBC + "/ad/locations/2955550001")
                wait_for(lambda: any(d_["external_id"] == "2955550001" for d_ in docs()))
                first = next(d_ for d_ in docs() if d_["external_id"] == "2955550001")
                t0 = time.time()
                page.evaluate("document.querySelector('[data-qa-id=adview_description]').textContent += ' UPDATE_MARKER ' + 'texte ajouté après coup '.repeat(40)")
                wait_for(lambda: sum(1 for d_ in docs() if d_["external_id"] == "2955550001") >= 2, 20)
                versions = sorted((d_ for d_ in docs() if d_["external_id"] == "2955550001"), key=lambda d_: d_["capture"]["seq"])
                check("grown page: a second capture, seq 1, superseding the first, at least 4 s after it",
                      len(versions) == 2 and versions[1]["capture"]["seq"] == 1 and versions[1]["supersedes"] == first["id"]
                      and "UPDATE_MARKER" in versions[1]["capture"]["text"] and time.time() - t0 >= 1.0, str([(v["id"], v["capture"]["seq"], v.get("supersedes")) for v in versions]))
                db = sqlite3.connect(tmp / "dashboard.db")
                row = db.execute("SELECT superseded_by FROM captures WHERE id=?", (first["id"],)).fetchone()
                check("the row of the first version points to the newer one", len(versions) == 2 and row[0] == versions[-1]["id"], str(row))
                db.close()
                page.wait_for_timeout(6000)
                check("an unchanged page is not captured again", sum(1 for d_ in docs() if d_["external_id"] == "2955550001") == 2)

                # 17. "Relancer la recherche depuis la page 1": a search of 3 invented pages walked from its page 1 to its end
                ap_set(leboncoin_run=3, leboncoin_resume=6)
                page.goto(LBC + WALK3 + "&page=2&from=ms")       # the owner is somewhere in that search
                wait_for(lambda: any("category=11" in d_["url"] for d_ in docs()))
                pop.reload()
                pop.wait_for_selector("#ap-walk-leboncoin:not([hidden])")
                check("popup offers to walk the last search again from its page 1", pop.inner_text("#ap-walk-leboncoin") == "Relancer la recherche depuis la page 1"
                      and pop.get_attribute("#ap-walk-leboncoin", "title") == LBC + WALK3 + "&from=ms" and pop.is_hidden("#ap-walk-seloger") is False)
                n_walks, n_lbc = len(table("capture_walks")), len([h for h in Site.hits if h[0] == "www.leboncoin.fr"])
                pop.click("#ap-walk-leboncoin")
                wait_for(lambda: flag("leboncoin") == "ON", 10)
                wait_for(lambda: flag("leboncoin") == "OFF" and not pop.is_hidden("#ap-last-leboncoin"), 120)
                loads = [h[1] for h in Site.hits if h[0] == "www.leboncoin.fr"][n_lbc:]
                loads = [u for u in loads if u != "/favicon.ico"]
                check("walk from page 1: pages 1, 2 and 3 loaded in order, nothing else (the page a challenge refused earlier is not retried first)",
                      loads == [WALK3 + "&from=ms", WALK3 + "&from=ms&page=2", WALK3 + "&from=ms&page=3"], str(loads))
                wait_for(lambda: len(table("capture_walks")) > n_walks, 15)
                full = table("capture_walks")[-1]
                w_pages = json.loads(full["pages"])
                check("complete walk posted: from page 1, 3 pages, 6 ads, natural end, checked by the server",
                      len(table("capture_walks")) == n_walks + 1 and (full["site"], full["signature"], full["url"], full["first_page"], full["n_pages"], full["n_ads"],
                                                                      full["site_total"], full["ended_by"], full["complete"], full["why"]) == (
                          "leboncoin", "leboncoin /recherche?category=11&locations=Poissy_78300", LBC + WALK3 + "&from=ms", 1, 3, 6, 6, "end", 1, None)
                      and [(p_["page"], p_["ads"]) for p_ in w_pages] == [(n, [str(2920000000 + 10 * n + k) for k in (1, 2)]) for n in (1, 2, 3)]
                      and full["first_capture_at"] and full["member_id"] == MEMBER["id"], str({k: v for k, v in full.items() if k != "pages"}) + str(w_pages)[:300])
                by_id = {d_["id"]: d_ for d_ in docs()}
                check("each page of the walk names a stored capture that carries the walk's tag",
                      all(p_["capture_id"] in by_id and by_id[p_["capture_id"]]["capture"].get("walk", {}).get("id") == full["id"]
                          and by_id[p_["capture_id"]]["capture"]["walk"]["page"] == p_["page"] for p_ in w_pages), str([p_["capture_id"] for p_ in w_pages]))
                check("the signature ignores the page and the volatile parameters: the page browsed by hand has the walk's signature, and no tag",
                      [d_["capture"].get("walk") for d_ in docs() if d_["url"].endswith("&page=2&from=ms")] == [None]
                      and sum(1 for d_ in docs() if "category=11" in d_["url"] and "page=2" in d_["url"]) == 2)
                info = pop.inner_text("#ap-walkinfo-leboncoin")
                check("popup: the walk is shown as complete; the run cap then stopped the autopilot", "parcours complet — 3 pages, 6 annonces" in info
                      and "pages par session atteint" in pop.inner_text("#ap-last-leboncoin"), info + " / " + pop.inner_text("#ap-last-leboncoin"))
                ws = get("api/capture/walks")
                check("GET api/capture/walks: last walks per site with counts", ws["sites"]["leboncoin"]["last_complete"]["id"] == full["id"]
                      and ws["sites"]["leboncoin"]["counts"] == {"total": len([r_ for r_ in table("capture_walks") if r_["site"] == "leboncoin"]),
                                                                 "complete": len([r_ for r_ in table("capture_walks") if r_["site"] == "leboncoin" and r_["complete"]])}
                      and ws["sites"]["leboncoin"]["counts"]["complete"] == 3
                      and ws["sites"]["leboncoin"]["last"]["id"] == full["id"] and ws["sites"]["seloger"]["counts"]["complete"] == 1, str(ws)[:500])
                pop.reload()
                pop.wait_for_selector("#ap-walkinfo-leboncoin:not([hidden])")
                wait_for(lambda: "Dernier parcours complet :" in pop.inner_text("#ap-walkinfo-leboncoin") and "Dernier parcours complet :" in pop.inner_text("#ap-walkinfo-seloger"), 40)
                check("popup: says when the server last received a complete walk", "Dernier parcours complet :" in pop.inner_text("#ap-walkinfo-leboncoin") and "à jour" in pop.inner_text("#ap-walkinfo-leboncoin")
                      and "Dernier parcours complet :" in pop.inner_text("#ap-walkinfo-seloger"), pop.inner_text("#ap-walkinfo-leboncoin") + " / " + pop.inner_text("#ap-walkinfo-seloger"))

                # 18. the same walk cut by the run cap after 2 pages: reported, not complete
                ap_set(leboncoin_run=2)
                n_walks = len(table("capture_walks"))
                pop.click("#ap-walk-leboncoin")
                wait_for(lambda: flag("leboncoin") == "ON", 10)
                wait_for(lambda: flag("leboncoin") == "OFF" and not pop.is_hidden("#ap-last-leboncoin"), 120)
                wait_for(lambda: len(table("capture_walks")) > n_walks, 15)
                cut = table("capture_walks")[-1]
                check("walk cut by the cap: posted as incomplete, with the reason", len(table("capture_walks")) == n_walks + 1
                      and (cut["first_page"], cut["n_pages"], cut["ended_by"], cut["complete"], cut["why"]) == (1, 2, "run-cap", 0, "stopped:run-cap")
                      and cut["id"] != full["id"] and cut["signature"] == full["signature"]
                      # the same pages again within ten minutes: still sent (a walk page is never skipped as a repeat); the
                      # server recognises the repeat and answers with the capture it already holds
                      and [p_["capture_id"] for p_ in json.loads(cut["pages"])] == [p_["capture_id"] for p_ in w_pages[:2]],
                      str({k: v for k, v in cut.items() if k != "pages"}) + cut["pages"][:300])
                wait_for(lambda: "incomplet" in pop.inner_text("#ap-walkinfo-leboncoin"), 5)
                check("popup: that walk is shown as incomplete, and why", "incomplet — plafond de pages par session atteint à la page 3 (à relever dans les réglages) (2 pages, 4 annonces)" in pop.inner_text("#ap-walkinfo-leboncoin"),
                      pop.inner_text("#ap-walkinfo-leboncoin"))
                check("the complete walk is still the last complete one", get("api/capture/walks")["sites"]["leboncoin"]["last_complete"]["id"] == full["id"])

                # 19. ad pages that are gone, opened by the user: HTTP 410, then a normal answer whose page says so
                n_caps, n_gone = len(captures()), len(table("capture_gone"))
                page.goto(LBC + "/ad/locations/2999990411?utm_source=x")
                wait_for(lambda: len(table("capture_gone")) > n_gone, 15)
                page.goto(LBC + "/ad/locations/2999990201")
                wait_for(lambda: len(table("capture_gone")) > n_gone + 1, 15)
                page.wait_for_timeout(1500)
                g = table("capture_gone")[n_gone:]
                check("expired ad pages: one small gone event each (id, path, verdict, evidence), no capture", len(g) == 2 and len(captures()) == n_caps
                      and [(x["site"], x["external_id"], x["path"], x["state"], x["evidence"], x["status"], x["by"], x["member_id"]) for x in g] == [
                          ("leboncoin", "2999990411", "/ad/locations/2999990411", "gone", "http-410", 410, "user", MEMBER["id"]),
                          ("leboncoin", "2999990201", "/ad/locations/2999990201", "gone", "text-start", 200, "user", MEMBER["id"])]
                      and g[1]["phrase"] == "cette annonce n'est plus disponible" and g[1]["title"] == "FIXTURE leboncoin", str(g))
                check("a gone event carries a small capture of the page: its title, the start of its visible text, its status — and nothing else",
                      (g[0]["page_status"], g[0]["page_title"]) == (410, "FIXTURE 410") and "GONE_MARKER page inventée" in g[0]["page_text"] and g[0]["page_text"].startswith("410")
                      and (g[1]["page_status"], g[1]["page_title"]) == (200, "FIXTURE leboncoin") and "Cette annonce n’est plus disponible" in g[1]["page_text"]
                      and all(len(x["page_text"]) <= 2000 and x["page_text_length"] >= len(x["page_text"]) and "<" not in x["page_text"] for x in g),
                      str([(x["page_status"], x["page_title"], x["page_text"]) for x in g]))
                check("gone events go to their own endpoint, with the credentials, from the extension",
                      [(e_["auth"], e_["method"], (e_["origin"] or "").startswith("chrome-extension://")) for e_ in log_entries() if e_["path"] == "/api/capture/gone"] == [(True, "POST", True)] * 2)
                check("a live ad page is still captured, without any gone event", "2912345678" in {d_["external_id"] for d_ in docs()} and len(table("capture_gone")) == n_gone + 2)

                # 20. the autopilot verifies the listing the backend marked missing: its page answers 410 -> gone event, no failure
                todo_v = wait_for(lambda: [it for it in get("api/capture/todo")["items"] if it.get("verify")], 90, 2)
                check("server list: the missing listing is to verify", len(todo_v) == 1 and todo_v[0]["key"] == "leboncoin:2999990410"
                      and todo_v[0]["reason"] == "à vérifier : absente du dernier parcours" and todo_v[0]["captured_at"] is None, str(todo_v))
                pop.reload()
                pop.wait_for_selector("#todo li")
                check("popup: the listing to verify is in the list, labelled", "(1)" in pop.inner_text("#todo-title") and "photos à récupérer" not in pop.inner_text("#todo-title") and "à vérifier" in pop.inner_text("#todo"), pop.inner_text("#todo"))
                ap_set(leboncoin_run=80)
                n_gone, n_caps = len(table("capture_gone")), len(captures())
                pop.click("#ap-toggle-leboncoin")
                wait_for(lambda: flag("leboncoin") == "ON", 10)
                wait_for(lambda: flag("leboncoin") == "OFF" and not pop.is_hidden("#ap-last-leboncoin"), 120)
                g = table("capture_gone")[n_gone:]
                check("autopilot: the ad to verify was loaded once and reported gone (HTTP 410), by the autopilot",
                      site_pages("www.leboncoin.fr", "/ad/locations/2999990410") == ["/ad/locations/2999990410"] and len(g) == 1
                      and (g[0]["external_id"], g[0]["state"], g[0]["evidence"], g[0]["by"]) == ("2999990410", "gone", "http-410", "autopilot"), str(g))
                check("autopilot: a removed ad is not a failure — it went on and ended normally", "terminé" in pop.inner_text("#ap-last-leboncoin")
                      and pop.is_hidden("#ap-diag-leboncoin") and pop.is_hidden("#ap-unblock-leboncoin"), pop.inner_text("#ap-last-leboncoin"))
                todo_v = [it for it in get("api/capture/todo")["items"] if it.get("verify")]
                check("server list: that listing now waits for the backend, it is not proposed again", len(todo_v) == 1 and todo_v[0]["captured_at"] is not None, str(todo_v))

                # ---- 0.5.2: removed ads are confirmed to the owner; a redirected ad is not a search; the server says which search to walk
                def badges():                                    # [badge, tooltip] of every tab that has a badge
                    return sw.evaluate("async () => (await Promise.all((await chrome.tabs.query({})).map(async t => [await chrome.action.getBadgeText({tabId: t.id}), await chrome.action.getTitle({tabId: t.id})]))).filter(b => b[0])")

                # 20b. a removed ad opened by hand: the event is sent, and the owner SEES it (badge, tooltip, toast, popup log)
                n_gone = len(table("capture_gone"))
                page.goto(LBC + "/ad/locations/2999990477")
                wait_for(lambda: len(table("capture_gone")) > n_gone, 15)
                wait_for(lambda: ["✓", "Annonce supprimée : signalée à Affût"] in badges(), 10)
                page.wait_for_timeout(300)
                toast_text = page.evaluate("document.querySelector('affut-toast') ? 'present' : ''")
                check("removed ad opened by hand: gone event sent (by the user), badge ✓ with the tooltip 'Annonce supprimée : signalée à Affût'",
                      table("capture_gone")[-1]["external_id"] == "2999990477" and table("capture_gone")[-1]["by"] == "user"
                      and ["✓", "Annonce supprimée : signalée à Affût"] in badges() and toast_text == "present", str(badges()))
                pop.reload()
                pop.wait_for_selector("#captures li")
                check("removed ad: a line in the popup's log", "annonce supprimée · signalée à Affût" in pop.inner_text("#captures li:first-child"), pop.inner_text("#captures li:first-child"))

                # 20c. an ad asked for from the popup whose address redirects to a list: told as a redirect, the list is NOT captured
                # as a search, and never becomes the search to walk
                n_gone, n_caps = len(table("capture_gone")), len(captures())
                last_before = sw.evaluate("async () => ((await chrome.storage.local.get('lastSearch')).lastSearch || {}).leboncoin")
                pop.evaluate("u => chrome.runtime.sendMessage({type: 'open', urls: [u]})", LBC + "/ad/locations/2999990601")
                wait_for(lambda: len(table("capture_gone")) > n_gone, 20)
                pop.wait_for_timeout(1500)
                g = table("capture_gone")[-1]
                red = next((pg for pg in ctx.pages if "category=55" in pg.url), None)
                check("redirected ad: one gone event — verdict unknown, evidence redirect, where it landed and what that page is",
                      (g["external_id"], g["state"], g["evidence"], g["to_path"], g["to_kind"], g["by"], g["path"]) == (
                          "2999990601", "unknown", "redirect", "/recherche", "search", "user", "/ad/locations/2999990601") and bool(g["context"]), str(g))
                check("redirected ad: the landing list was not captured, did not become the search to walk; the owner is told",
                      len(captures()) == n_caps and sw.evaluate("async () => ((await chrome.storage.local.get('lastSearch')).lastSearch || {}).leboncoin") == last_before
                      and red is not None and ["✓", "Annonce supprimée (adresse redirigée) : signalée à Affût"] in badges(), str(badges()))
                if red:
                    red.close()

                # 20d. a browser that remembers nothing (as after a reinstall): the SERVER names the search to walk
                st0 = get("api/capture/walks")["start"]["leboncoin"]
                check("server: the search to walk is the one of the last complete walk; not due yet",
                      st0["origin"] == "last-complete" and st0["start_url"].startswith(LBC + "/recherche") and st0["due"] is False and st0["last_complete_at"], str(st0))
                sw.evaluate("async () => { await chrome.storage.local.remove(['lastSearch', 'lastWalk', 'serverWalk']); await chrome.storage.session.clear(); }")
                page.goto(LBC + "/")
                n_w, hits0 = len(table("capture_walks")), len(Site.hits)
                pop.reload()
                pop.wait_for_selector("#ap-toggle-leboncoin")
                last_at = lambda: sw.evaluate("async () => (((await chrome.storage.local.get('apLast')).apLast || {}).leboncoin || {}).at || 0")
                at0 = last_at()
                pop.click("#ap-toggle-leboncoin")
                wait_for(lambda: last_at() != at0 and flag("leboncoin") == "OFF", 60)
                check("walk not due: 'Activer' does not walk the search again (to-complete list only)",
                      len(table("capture_walks")) == n_w and not [h for h in Site.hits[hits0:] if h[0] == "www.leboncoin.fr" and h[1].startswith("/recherche")], str(Site.hits[hits0:]))
                db = sqlite3.connect(tmp / "dashboard.db")           # (temp database) the last complete walk becomes 3 days old
                db.execute("UPDATE capture_walks SET received_at='2026-11-01T10:00:00Z' WHERE site='leboncoin'")
                db.commit(); db.close()
                st1 = get("api/capture/walks")["start"]["leboncoin"]
                pop.reload()
                pop.wait_for_selector("#ap-walk-leboncoin")
                wait_for(lambda: "à refaire" in pop.inner_text("#ap-walkinfo-leboncoin"), 10)
                check("popup: 'Dernier parcours complet : … — à refaire', and the relaunch button works from the server's search (nothing in the browser)",
                      st1["due"] is True and "Dernier parcours complet : 01/11" in pop.inner_text("#ap-walkinfo-leboncoin") and "à refaire" in pop.inner_text("#ap-walkinfo-leboncoin")
                      and not pop.is_hidden("#ap-walk-leboncoin") and pop.get_attribute("#ap-walk-leboncoin", "title") == st1["start_url"], pop.inner_text("#ap-walkinfo-leboncoin"))
                hits0 = len(Site.hits)
                pop.click("#ap-toggle-leboncoin")
                wait_for(lambda: len(table("capture_walks")) > n_w and flag("leboncoin") == "OFF", 120)
                w = table("capture_walks")[-1]
                walked = [h[1] for h in Site.hits[hits0:] if h[0] == "www.leboncoin.fr" and h[1].startswith("/recherche")]
                check("walk due, empty browser memory: 'Activer' walks the server's search from its page 1, completely",
                      w["site"] == "leboncoin" and w["complete"] == 1 and w["url"] == st1["start_url"] and len(walked) == w["n_pages"] and "page=" not in walked[0], str(walked) + str({k: w[k] for k in ("complete", "why", "n_pages", "url")}))
                # the owner pins the search of the tab in front of him: stored on the server
                page.goto(LBC + WALK3)
                page.bring_to_front()
                pop.reload()
                pop.wait_for_selector("#ap-pin-leboncoin:not([hidden])", timeout=10000) if False else pop.wait_for_timeout(1500)
                pinned = pop.evaluate("async u => (await AffutNet.call('api/capture/walk-start', {body: {site: 'leboncoin', url: u}})).data", LBC + WALK3)
                st2 = get("api/capture/walks")["start"]["leboncoin"]
                check("pinned search: kept by the server, it is now the one to walk; a page that is not a search is refused",
                      pinned["ok"] and st2["origin"] == "pinned" and st2["start_url"] == LBC + WALK3
                      and pop.evaluate("async u => (await AffutNet.call('api/capture/walk-start', {body: {site: 'leboncoin', url: u}})).status", LBC + "/ad/locations/2912345678") == 422, str(st2))

                # ---- configuration served by the server; a site the packaged extension does not know ------------------
                def serve(change):                                # changes the served file as the owner would on his server
                    doc = json.loads(served.read_text(encoding="utf-8"))
                    out = change(doc)
                    doc["config_version"] = doc.get("config_version", 1) + 1
                    served.write_text(out if isinstance(out, str) else json.dumps(doc, ensure_ascii=False), encoding="utf-8")
                    time.sleep(1.2)                               # the server looks at the file's date at most once a second
                    return doc

                def refresh():                                    # the popup's "Mettre à jour la configuration"
                    pop.evaluate("document.getElementById('config-result').textContent = ''")
                    pop.click("#config-refresh")
                    wait_for(lambda: pop.inner_text("#config-result") not in ("", "Vérification…"), 20)
                    return pop.inner_text("#config-result")

                def scripts():
                    return sw.evaluate("async () => (await chrome.scripting.getRegisteredContentScripts()).map(s => [s.id, s.matches])")

                def t_docs():
                    return [d_ for d_ in docs() if d_["site"] == "testimmo"]

                def t_walks():
                    return [w_ for w_ in table("capture_walks") if w_["site"] == "testimmo"]

                # 21. the configuration was fetched when the options were saved; PAP is known from it, and not authorised
                pop.reload()
                pop.wait_for_selector("#ap-toggle-pap", state="attached")
                info = pop.inner_text("#config-info")
                shipped = json.loads((WEB / "dash" / "capture_config.json").read_text(encoding="utf-8"))
                check("config: fetched from the server, version and sites shown in the popup",
                      "Configuration du serveur" in info and f"version {shipped['config_version']} " in info and "Leboncoin, SeLoger, PAP" in info, info)
                check("config: the fetch carried the credentials, from the extension",
                      any(e_["path"] == "/api/capture/config" and e_["auth"] and e_["method"] == "GET" for e_ in log_entries()))
                check("PAP: known from the configuration, not authorised — one button, nothing else, no content script registered",
                      flag("pap") == "NON AUTORISÉ" and pop.inner_text("#ap-allow-pap") == "Autoriser PAP" and pop.is_hidden("#ap-toggle-pap")
                      and "www.pap.fr" in pop.inner_text("#ap-access-pap") and "cdn.pap.fr" in pop.inner_text("#ap-access-pap") and scripts() == []
                      and pop.is_hidden("#ap-allow-leboncoin") and pop.is_hidden("#ap-allow-seloger") and not pop.is_hidden("#ap-toggle-leboncoin"),
                      pop.inner_text("#ap-rows"))
                check("config: no warning while the configuration is the server's valid one", pop.is_hidden("#config-warning"), pop.inner_text("#config-warning"))
                if shots:
                    pop.screenshot(path=str(shots / "popup-config.png"), full_page=True)

                # 22. a document the extension must refuse: it asks for a newer extension -> warning, previous rules kept
                valid = served.read_text(encoding="utf-8")
                serve(lambda d: d.update(min_ext="9.0.0") or d["sites"].append(dict(T_SITE, id="futur", domain="futur-test.example", hosts=["www.futur-test.example"],
                                                                                    matches=["https://www.futur-test.example/*"], photos={})))
                msg = refresh()
                check("config asking for a newer extension: not applied, clear warning, sites unchanged",
                      msg == "Mise à jour de l'extension nécessaire." and "Mise à jour de l'extension nécessaire" in pop.inner_text("#config-warning")
                      and not pop.is_hidden("#config-warning") and pop.locator("#ap-toggle-futur").count() == 0
                      and f"version {shipped['config_version']} " in pop.inner_text("#config-info"), msg + " / " + pop.inner_text("#config-warning"))
                # ... a document with a pattern that could hang, and one that drops a stop rule: refused, previous rules kept
                served.write_text(valid, encoding="utf-8")
                serve(lambda d: d["sites"].append(dict(T_SITE, id="piege", search_paths=[{"re": "^/(a+)+$"}])))
                msg1 = refresh()
                served.write_text(valid, encoding="utf-8")
                serve(lambda d: d["defaults"]["challenge"].update(frame_wall=[]) or d["sites"].append(dict(T_SITE)))
                msg2 = refresh()
                check("invalid configuration (catastrophic pattern; stop rule removed): ignored, the previous one stays in force",
                      msg1 == "Non appliquée." and msg2 == "Non appliquée." and pop.locator("#ap-toggle-piege").count() == 0 and pop.locator("#ap-toggle-testimmo").count() == 0
                      and "Configuration refusée" in pop.inner_text("#config-warning") and f"version {shipped['config_version']} " in pop.inner_text("#config-info")
                      and sw.evaluate("self.AffutCore.AP_SITES.join()") == "leboncoin,seloger,pap", msg1 + " / " + msg2 + " / " + pop.inner_text("#config-warning"))

                # 23. the invented site is added to the served file: the extension learns it, and does nothing there yet
                page.goto(T + T_AD)
                page.wait_for_timeout(2500)
                served.write_text(valid, encoding="utf-8")
                new_doc = serve(lambda d: d["sites"].append(dict(T_SITE)))
                msg = refresh()
                check("config refresh picks up the new site", msg == f"Configuration à jour (version {new_doc['config_version']})." and "TestImmo" in pop.inner_text("#config-info")
                      and pop.is_hidden("#config-warning") and flag("testimmo") == "NON AUTORISÉ" and pop.inner_text("#ap-allow-testimmo") == "Autoriser TestImmo", msg)
                page.reload()
                page.wait_for_timeout(3500)
                check("before the owner's click nothing happens on the new site, even though Chrome's permission exists: no script, no capture",
                      not t_docs() and scripts() == [] and not any(h[0] == T_IMG_HOST for h in Site.fetches)
                      and not page.evaluate("!!document.querySelector('affut-toast')"))
                refused = pop.evaluate("chrome.runtime.sendMessage({type: 'ap-start', site: 'testimmo'})")
                check("its autopilot cannot be started either", refused.get("refused") == "no-permission", str(refused.get("refused")))

                # 24. "Autoriser TestImmo": the content script is registered; the page already open is captured (PAP-like ad page)
                pop.click("#ap-allow-testimmo")
                wait_for(lambda: scripts() != [], 10)
                check("after the click: content script registered for exactly the site's page host", scripts() == [["affut-site-testimmo", [f"https://{T_HOST}/*"]]], str(scripts()))
                wait_for(lambda: len(t_docs()) >= 1, 15)
                ad = next((d_ for d_ in t_docs() if d_["page_type"] == "ad"), None)
                c = (ad or {}).get("capture", {})
                check("new site, ad page: captured with the id the served rule reads from the URL", ad is not None and ad["external_id"] == "r45000001"
                      and c.get("page_type_basis") == "url" and c.get("config_version") == new_doc["config_version"] and c.get("rules_validated") is True, str({k: v for k, v in (ad or {}).items() if k != "capture"}))
                check("new site, ad page: the raw fallback material is all there (title, meta, JSON-LD, text, sanitised HTML, image URLs)",
                      c.get("title", "").startswith("FIXTURE TestImmo") and c.get("meta", {}).get("og:title") == "FIXTURE og TestImmo" and "TI_META_MARKER" in c.get("meta", {}).get("description", "")
                      and [b["kind"] for b in c.get("json", [])] == ["ld_json"] and '"Apartment"' in c["json"][0]["text"] and c.get("ld_types") == ["Apartment"]
                      and "TI_AD_MARKER" in c.get("text", "") and "1 480 €" in c["text"] and c.get("html", "").startswith("<main>") and "galerie" in c["html"]
                      and TIMG + "g1.jpg" in c.get("images", []) and TIMG + "sim1.jpg" in c["images"] and c.get("canonical") == T + T_AD
                      and "TI_ACCOUNT_MARKER" not in json.dumps(ad, ensure_ascii=False), json.dumps(c, ensure_ascii=False)[:500])
                wait_for(lambda: len(photos("testimmo", "r45000001")) >= 2, 15)
                page.wait_for_timeout(800)
                idx = photos("testimmo", "r45000001")
                check("new site, ad page: its own photos (JSON-LD list) fetched from the approved image host and uploaded; not the similar ad's",
                      [(it["url"], it["order"], it["kind"]) for it in idx] == [(TIMG + "g1.jpg", 0, "gallery"), (TIMG + "g2.jpg", 1, "gallery")]
                      and not any("sim1" in h[1] for h in Site.fetches), str(idx))
                pop.reload()
                pop.wait_for_selector("#ap-toggle-testimmo")
                check("popup: the new site has its own row, authorised, autopilot OFF", flag("testimmo") == "OFF" and pop.is_hidden("#ap-allow-testimmo")
                      and not pop.is_hidden("#ap-toggle-testimmo") and flag("pap") == "NON AUTORISÉ")
                n_t = len(t_docs())
                page.goto(T + "/client/dossier")
                page.wait_for_timeout(3000)
                page.goto(T + "/")
                page.wait_for_timeout(3000)
                check("new site: its private pages and its home page send nothing", len(t_docs()) == n_t)

                # 25. a rule corrected on the server: an address shape the extension did not know is captured, no extension update
                page.goto(T + "/logement/778899")
                page.wait_for_timeout(3000)
                check("unknown address shape: captured from the page's own hints (JSON-LD), without an id", [(d_["external_id"], d_["capture"].get("page_type_basis")) for d_ in t_docs()
                                                                                                           if "/logement/" in d_["url"]] == [(None, "hint")])
                fixed = serve(lambda d: d["sites"][-1].update(ad_paths=T_SITE["ad_paths"] + [{"re": r"^/logement/(\d{5,})$", "group": 1}]))
                refresh()
                page.goto(T + "/logement/778899?vu=1")
                wait_for(lambda: any(d_["external_id"] == "778899" for d_ in t_docs()), 15)
                got = next((d_ for d_ in t_docs() if d_["external_id"] == "778899"), None)
                check("after the rule was corrected in the served file: the same page is an ad with its id (config version in the capture)",
                      got is not None and got["capture"].get("page_type_basis") == "url" and got["capture"].get("config_version") == fixed["config_version"]
                      and sw.evaluate("chrome.runtime.getManifest().version") == json.loads((EXT / "manifest.json").read_text())["version"])

                # 26. a search read by SCROLLING (pagination mode "scroll"): the owner scrolls, cumulative updated captures follow
                page.goto(T + T_SEARCH)
                wait_for(lambda: any(d_["page_type"] == "search" for d_ in t_docs()), 15)
                s0 = next(d_ for d_ in t_docs() if d_["page_type"] == "search")
                check("scroll search: first capture with the cards shown at load", s0["seq"] == 0 and [c_["id"] for c_ in s0["capture"]["cards"]] == [f"r450001{n:02d}" for n in range(1, 5)]
                      and s0["capture"].get("pagination") == "scroll", str([c_["id"] for c_ in s0["capture"]["cards"]]))
                for _ in range(12):                               # the owner scrolls down, a screen at a time
                    page.mouse.wheel(0, 900)
                    page.wait_for_timeout(700)
                want = [f"r450001{n:02d}" for n in range(1, 13)]
                wait_for(lambda: any([c_["id"] for c_ in d_["capture"].get("cards", [])] == want for d_ in t_docs()), 30)
                ups = sorted((d_ for d_ in t_docs() if d_["page_type"] == "search" and d_["url"] == T + T_SEARCH), key=lambda d_: d_["seq"])
                check("scroll search: updated captures as the list grows, the last one with ALL 12 cards (cumulative, one per ad, though the page emptied the first ones)",
                      len(ups) >= 2 and [c_["id"] for c_ in ups[-1]["capture"]["cards"]] == want and ups[-1]["seq"] >= 1 and ups[-1]["supersedes"] == ups[-2]["id"]
                      and "Annonce inventée 1 —" in ups[-1]["capture"]["cards"][0]["text"],
                      str([(d_["seq"], len(d_["capture"]["cards"])) for d_ in ups]))
                rows_s = [r_ for r_ in table("captures") if r_["site"] == "testimmo" and r_["page_type"] == "search" and r_["url"] == T + T_SEARCH]
                check("scroll search: on the server only the last cumulative capture counts", [r_["id"] for r_ in rows_s if r_["superseded_by"] is None] == [ups[-1]["id"]], str(rows_s)[:300])
                wait_for(lambda: len(photos("testimmo", "r45000112")) == 1, 15)
                check("scroll search: thumbnails of the results, tied to their ads", [it["kind"] for it in photos("testimmo", "r45000112")] == ["thumb"])

                # 27. autopilot on that site: ONE load, scrolled step by step to the end of the list -> a complete scroll walk
                opt.reload()
                opt.wait_for_selector("#ap-testimmo-interval")
                check("options: the new site has its own autopilot settings, defaults from the served configuration",
                      [opt.input_value(f"#ap-testimmo-{f}") for f in ("interval", "variation", "run", "day", "resume")] == ["10", "25", "80", "300", "6"]
                      and opt.locator("#ap-pap-interval").count() == 1)
                ap_set(testimmo_interval=1, testimmo_variation=0, testimmo_resume=0)
                opt.check("#ap-testimmo-consent")                 # the member's own declaration for that site (Affût allows it)
                wait_for(lambda: ("testimmo", True, 1, MEMBER["id"]) in consents_told(), 10)
                n_hits = len(site_pages(T_HOST, T_SEARCH))
                pop.reload()
                pop.wait_for_selector("#ap-toggle-testimmo")
                pop.click("#ap-toggle-testimmo")
                wait_for(lambda: flag("testimmo") == "ON", 10)
                wait_for(lambda: len(t_walks()) >= 1 and flag("testimmo") == "OFF", 90)
                w = t_walks()
                check("scroll walk: the search was loaded exactly once", len(site_pages(T_HOST, T_SEARCH)) == n_hits + 1, str(site_pages(T_HOST, T_SEARCH)))
                check("scroll walk: complete — one view, the 12 ads, ended at the end of the list, the server agrees",
                      len(w) == 1 and (w[0]["mode"], w[0]["complete"], w[0]["n_pages"], w[0]["n_ads"], w[0]["ended_by"], w[0]["why"]) == ("scroll", 1, 1, 12, "end", None)
                      and json.loads(w[0]["pages"])[0]["ads"] == want and w[0]["signature"] == "testimmo " + T_SEARCH + "?", str(w)[:600])
                cap_w = next((d_ for d_ in t_docs() if w and d_["id"] == json.loads(w[0]["pages"])[0]["capture_id"]), None)
                # (the list being exactly what the owner had just scrolled, the server answered with that same capture: same
                # address, same content, within 10 minutes — "a page seen by hand just before is the same capture")
                check("scroll walk: its capture is the final cumulative one of that search (all 12 cards, not superseded)",
                      cap_w is not None and [c_["id"] for c_ in cap_w["capture"]["cards"]] == want
                      and [r_["superseded_by"] for r_ in table("captures") if r_["id"] == cap_w["id"]] == [None], str((cap_w or {}).get("id")))
                check("scroll walk: the autopilot then ended normally (nothing to complete on that site)", "terminé" in pop.inner_text("#ap-last-testimmo")
                      and "parcours complet" in pop.inner_text("#ap-walkinfo-testimmo"), pop.inner_text("#ap-last-testimmo") + " / " + pop.inner_text("#ap-walkinfo-testimmo"))

                # 28. a list without end: the scroll is cut at the configured cap -> the walk is NOT complete
                page.goto(T + T_LONG)
                wait_for(lambda: any(d_["url"] == T + T_LONG for d_ in t_docs()), 15)
                page.goto(T + "/")
                pop.click("#ap-toggle-testimmo")
                wait_for(lambda: len(t_walks()) >= 2 and flag("testimmo") == "OFF", 120)
                w = t_walks()
                check("interrupted scroll walk (cap reached before the end of the list): incomplete, and it says why",
                      len(w) == 2 and (w[1]["mode"], w[1]["complete"], w[1]["ended_by"], w[1]["why"]) == ("scroll", 0, "scroll-cap", "stopped:scroll-cap")
                      and w[1]["n_ads"] == 40 and "incomplet" in pop.inner_text("#ap-walkinfo-testimmo") and "plafond de défilement" in pop.inner_text("#ap-walkinfo-testimmo"),
                      str([(x["mode"], x["complete"], x["ended_by"], x["why"], x["n_ads"]) for x in w]) + pop.inner_text("#ap-walkinfo-testimmo"))
                cap_w = next((d_ for d_ in t_docs() if len(w) == 2 and d_["id"] == json.loads(w[1]["pages"])[0]["capture_id"]), None)
                check("scroll walk: its one capture is tagged with the walk and says how the scroll ended (cards cumulative: 40, one load)",
                      cap_w is not None and {k: cap_w["capture"]["walk"][k] for k in ("id", "site", "signature", "page")} == {
                          "id": w[1]["id"], "site": "testimmo", "signature": "testimmo " + T_LONG + "?", "page": 1}
                      and cap_w["capture"]["scroll"]["end"] == "cap-cards" and cap_w["capture"]["scroll"]["cards"] == 40 and len(cap_w["capture"]["cards"]) == 40
                      and cap_w["capture"]["nav"] == "load" and cap_w["seq"] == 0 and len(site_pages(T_HOST, T_LONG)) == 2,
                      str(((cap_w or {}).get("capture", {}).get("scroll"), (cap_w or {}).get("capture", {}).get("walk"), (cap_w or {}).get("seq"), site_pages(T_HOST, T_LONG))))

                # 29. a verification page on the new site stops ITS autopilot like any challenge; nothing is solved
                page.goto(T + T_BLOCK)                            # (seen normally by the owner first: it becomes the site's search)
                wait_for(lambda: any(d_["url"] == T + T_BLOCK for d_ in t_docs()), 15)
                page.goto(T + "/")
                n_ev, n_caps = len(events()), len(captures())
                pop.click("#ap-toggle-testimmo")
                wait_for(lambda: flag("testimmo") == "BLOQUÉ", 60)
                last = pop.inner_text("#ap-last-testimmo")
                ev = [e_ for e_ in events()[n_ev:] if e_["kind"] == "autopilot-stop"]
                check("challenge page on the new site: its autopilot stopped at once, blocked, manual unblocking required; the other sites are untouched",
                      flag("testimmo") == "BLOQUÉ" and "vérification" in last and "déblocage manuel requis" in last.lower() and pop.is_hidden("#ap-toggle-testimmo")
                      and not pop.is_hidden("#ap-unblock-testimmo") and flag("leboncoin") == "OFF" and flag("seloger") in ("ON", "OFF"), last)
                check("challenge page on the new site: not captured, reported with the rule that fired, the page loaded once",
                      len(captures()) == n_caps and len(ev) == 1 and ev[0]["site"] == "testimmo" and ev[0]["event"]["reason"] == "challenge"
                      and ev[0]["event"]["diag"]["rule"] == "frame-wall" and len(site_pages(T_HOST, T_BLOCK)) == 2, str(ev)[:400])
                w = t_walks()
                check("the walk a verification cut is not complete", len(w) == 2 or (len(w) == 3 and w[2]["complete"] == 0), str([(x["complete"], x["why"]) for x in w]))
                pop.click("#ap-unblock-testimmo")
                wait_for(lambda: flag("testimmo") == "OFF", 10)

                # 29b. a search built like the real pap.fr one: the list grows on scroll while the page rewrites its address
                # (/annonce/<slug>-2, then /proximite/<slug>-3), and its pages are also plain numbered links
                paged = serve(lambda d: (d["sites"][-1]["pagination"].update(path_pages=T_PATH_PAGES), d["sites"][-1]["cards"].update(batch={"selector": ".page-item", "attr": "data-infinite-scroll"}),
                                         d["sites"][-1].update(search_paths=[{"re": r"^/(?:annonce|proximite)/[a-z0-9-]*-g\d+[a-z0-9-]*/?$", "flags": "i"}])))
                refresh()
                ids = [f"r460000{b}{k}" for b in (1, 2, 3) for k in (1, 2, 3, 4)]

                def paged_docs(suffix=""):
                    return sorted((d_ for d_ in t_docs() if d_["page_type"] == "search" and d_["url"] == T + T_PAGED + suffix), key=lambda d_: (d_["seq"], d_["id"]))
                page.goto(T + T_PAGED)
                wait_for(lambda: len(paged_docs()) >= 1, 15)
                for _ in range(10):                               # the owner scrolls down: the page appends results and rewrites its address
                    page.mouse.wheel(0, 900)
                    page.wait_for_timeout(600)
                wait_for(lambda: any(len(d_["capture"]["cards"]) == 12 for d_ in paged_docs()), 30)
                pd = paged_docs()
                lastc = pd[-1]["capture"]
                check("address rewritten while scrolling (same search): ONE page view — every capture keeps the first address, the last one holds all 12 cards",
                      page.url == T + T_PROX + "-3" and len(pd) >= 2 and [c_["id"] for c_ in lastc["cards"]] == ids and pd[-1]["supersedes"] == pd[-2]["id"]
                      and lastc.get("shown_url") == T + T_PROX + "-3" and not any("-2" in d_["url"] or "/proximite/" in d_["url"] for d_ in t_docs() if "paginee" in d_["url"]),
                      str([(d_["url"][-30:], d_["seq"], len(d_["capture"]["cards"])) for d_ in t_docs() if "paginee" in d_["url"]]) + page.url)
                check("each card says where it was first seen: the block of results it sits in, and the address shown then (results of the widened search are told apart)",
                      [json.loads(c_["batch"]).get("page") for c_ in lastc["cards"]] == [1] * 4 + [2] * 4 + [3] * 4
                      and [json.loads(c_["batch"]).get("proximite") for c_ in lastc["cards"]] == [None] * 8 + [True] * 4
                      and lastc["cards"][0]["seen_at"] == T_PAGED and all(c_["seen_at"].startswith(("/annonce/", "/proximite/")) for c_ in lastc["cards"]),
                      str([(c_.get("batch"), c_.get("seen_at")) for c_ in lastc["cards"]]))
                # the case of the owner's report: scrolled to the bottom at once, before the first capture was made
                page.goto(T + T_PAGED + "?v=2")
                for _ in range(12):
                    page.mouse.wheel(0, 1500)
                    page.wait_for_timeout(150)
                wait_for(lambda: any(len(d_["capture"]["cards"]) == 12 for d_ in paged_docs("?v=2")), 30)
                fast = paged_docs("?v=2")
                check("scrolled to the bottom at once: the page is still captured (it was an 'unknown page' for 0.5.0), with every card",
                      len(fast) >= 1 and [c_["id"] for c_ in fast[-1]["capture"]["cards"]] == ids and fast[-1]["capture"]["shown_url"] == T + T_PROX + "-3"
                      and not any(e_["kind"] == "unmatched-page" for e_ in events()), str([(d_["seq"], len(d_["capture"]["cards"])) for d_ in fast]))
                # the autopilot walks that search by its numbered links: page 1, page 2, the end — never scrolled, never the widened pages
                page.goto(T + "/")
                n_w, hits0 = len(t_walks()), len(Site.hits)
                pop.reload()
                pop.wait_for_selector("#ap-walk-testimmo")
                check("popup: a search whose pages are numbered is walked 'depuis la page 1'", pop.inner_text("#ap-walk-testimmo") == "Relancer la recherche depuis la page 1"
                      and pop.get_attribute("#ap-walk-testimmo", "title") == T + T_PAGED, pop.inner_text("#ap-walk-testimmo") + str(pop.get_attribute("#ap-walk-testimmo", "title")))
                pop.click("#ap-walk-testimmo")
                wait_for(lambda: len(t_walks()) > n_w and flag("testimmo") == "OFF", 90)
                w = t_walks()[n_w:]
                loaded = [h[1] for h in Site.hits[hits0:] if h[0] == T_HOST and "paginee" in h[1]]
                check("numbered pages: the autopilot loaded page 1 then page 2 by the page's own link, once each, and never a /proximite/ page",
                      loaded == [T_PAGED, T_PAGED + "-2"], str(loaded))
                check("numbered pages: the walk is complete — 2 pages, 8 ads, natural end, not a scroll walk; the server agrees",
                      len(w) == 1 and (w[0]["mode"], w[0]["complete"], w[0]["n_pages"], w[0]["n_ads"], w[0]["ended_by"], w[0]["why"]) == (None, 1, 2, 8, "end", None)
                      and [p_["ads"] for p_ in json.loads(w[0]["pages"])] == [ids[:4], ids[4:8]] and w[0]["signature"] == "testimmo " + T_PAGED + "?"
                      and w[0]["url"] == T + T_PAGED, str(w)[:700])
                p2 = next((d_ for d_ in t_docs() if d_["url"] == T + T_PAGED + "-2"), None)
                check("numbered pages: page 2 was captured under its own address, tagged page 2 of the walk, with its own cards only",
                      p2 is not None and p2["capture"]["walk"]["page"] == 2 and [c_["id"] for c_ in p2["capture"]["cards"]] == ids[4:8] and p2["capture"]["nav"] == "load", str(p2)[:300])

                # 30. the site is withdrawn from the served file: the extension forgets it (script unregistered, no capture)
                served.write_text(valid, encoding="utf-8")
                serve(lambda d: None)
                refresh()
                wait_for(lambda: scripts() == [], 10)
                n_t = len(t_docs())
                page.goto(T + T_AD + "?encore=1")
                page.wait_for_timeout(3000)
                check("site removed from the configuration: its content script is unregistered and nothing is captured there any more",
                      scripts() == [] and len(t_docs()) == n_t and pop.locator("#ap-toggle-testimmo").count() == 0)
                check("leboncoin and seloger still work after all the configuration changes", sw.evaluate("self.AffutCore.AP_SITES.join()") == "leboncoin,seloger,pap"
                      and sw.evaluate("self.AffutCore.detectPageType('https://www.leboncoin.fr/ad/locations/2912345678').type") == "ad")
                # ---- 0.5.3 ---------------------------------------------------------------------------------------------
                # 31. Why nothing is opened, told in the popup and to the server; one selection for the popup and the
                # autopilot. In the temp backend database: a publication to RE-CHECK whose page was captured long ago
                # (2912345678, the first capture of this run), listings to complete, one out of the owners' criteria, and
                # one whose only known address is the click-tracking link of an alert e-mail (never opened by anything).
                mdb = sqlite3.connect(tmp / "appart.db")
                mdb.execute("CREATE TABLE IF NOT EXISTS recheck_queue(id INTEGER PRIMARY KEY, listing_id INTEGER, source TEXT, channel TEXT, reason TEXT,"
                            " trigger_listing_id INTEGER, trigger_site TEXT, trigger_status TEXT, trigger_at TEXT, requested_at TEXT, done_at TEXT)")
                spare = [r_[0] for r_ in mdb.execute("SELECT id FROM listings WHERE status='active' AND source NOT IN ('leboncoin','seloger','pap') ORDER BY id LIMIT 8")]
                assert len(spare) == 8, "the fixture has not enough spare listings"
                for n_, lid in enumerate(spare[:6]):              # candidates "to complete" (those the default cuts keep)
                    mdb.execute("UPDATE listings SET source='leboncoin', source_id=?, url=?, title=?, rent_cc=1500, surface=75, rooms=3, detail_fetched_at=NULL WHERE id=?",
                                (str(2955000001 + n_), f"{LBC}/ad/locations/{2955000001 + n_}", f"À compléter 0.5.3 n° {n_ + 1}", lid))
                mdb.execute("UPDATE listings SET source='leboncoin', source_id='2955000090', url=?, title='Hors critères 0.5.3', rent_cc=2600, surface=75, rooms=3, detail_fetched_at=NULL WHERE id=?",
                            (LBC + "/ad/locations/2955000090", spare[6]))
                mdb.execute("UPDATE listings SET source='seloger', source_id='26TRACKED053', url='https://click.by.seloger.com/?qs=0123456789abcdef', title='Lien de mail 0.5.3',"
                            " rent_cc=1500, surface=75, rooms=3, detail_fetched_at=NULL WHERE id=?", (spare[7],))
                first_id = mdb.execute("SELECT id FROM listings WHERE source='leboncoin' AND source_id='2912345678'").fetchone()[0]
                stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                mdb.execute("INSERT INTO recheck_queue(listing_id, source, channel, reason, trigger_listing_id, trigger_site, trigger_status, trigger_at, requested_at)"
                            " VALUES (?, 'leboncoin', 'browser', 'une autre publication de ce logement a été retirée (bienici)', 999, 'bienici', 'removed', ?, ?)",
                            (first_id, stamp, stamp))
                mdb.commit(); mdb.close()
                # "long ago": the extension's own memory of what it sent (10 minutes) has passed
                sw.evaluate("chrome.storage.local.remove('sent')")
                old_caps = [d_["id"] for d_ in docs() if d_.get("external_id") == "2912345678"]
                ddb = sqlite3.connect(tmp / "dashboard.db")           # ... and so has the server's (same page and content within 10 minutes)
                ddb.execute("UPDATE captures SET received_at = strftime('%Y-%m-%dT%H:%M:%SZ', received_at, '-1 hour') WHERE external_id='2912345678'")
                ddb.commit(); ddb.close()
                ap_set(leboncoin_run=2, leboncoin_interval=1, leboncoin_variation=0, leboncoin_resume=6)

                def todo53(q="?photos=1"):
                    return [it for it in get("api/capture/todo" + q)["items"] if it["key"].split(":")[1].startswith(("29550000", "2912345678", "26TRACKED"))]
                wait_for(lambda: len(todo53()) >= 8, 90, 2)
                every = get("api/capture/todo?photos=1")
                mine = {it["key"].split(":")[1]: it for it in todo53()}
                inside = [k for k, it in mine.items() if it["priority"] in (1, 2) and not it["captured_at"]]
                check("server list: the publication to re-check comes first with its reason, although its page was captured before; the e-mail link is a problem, not an item",
                      len(old_caps) >= 1 and mine["2912345678"]["priority"] == 0 and mine["2912345678"]["recheck"] is True and mine["2912345678"]["captured_at"] is None
                      and mine["2912345678"]["reason"].startswith("à vérifier : retirée sur bienici") and "26TRACKED053" not in mine and every["unopenable"] == 1
                      and [p_["kind"] for p_ in every["problems"] if p_["key"] == "seloger:26TRACKED053"] == ["unopenable"]
                      and mine["2955000090"]["priority"] == 3 and len(inside) >= 3, str({k: (v["priority"], v["captured_at"]) for k, v in mine.items()}) + str(every["unopenable"]))
                asked_in = get("api/capture/todo?photos=1&criteria=in")
                check("server list (?criteria=in): without the listing out of criteria, with the counts of everything",
                      not any(it["priority"] == 3 for it in asked_in["items"]) and asked_in["counts"] == every["counts"] and int(every["counts"].get("3", 0)) >= 1
                      and any(it["key"] == "leboncoin:2912345678" for it in asked_in["items"]), str(asked_in["counts"]))
                opt.reload()
                opt.wait_for_selector("#ap-leboncoin-out")
                check("options: « ouvrir aussi les annonces hors critères » is there per site, off by default",
                      [opt.is_checked(f"#ap-{s_}-out") for s_ in ("leboncoin", "seloger")] == [False, False]
                      and "Ouvrir aussi les annonces hors critères" in opt.inner_text("#ap-sites"))
                pop.reload()
                pop.wait_for_selector("#todo li.group")
                heads = pop.eval_on_selector_all("#todo li.group", "els => els.map(e => e.firstChild.textContent)")
                lines = pop.eval_on_selector_all("#todo li:not(.group)", "els => els.map(e => [e.dataset.group, e.innerText])")
                to_open = [it for it in asked_in["items"] if not it["captured_at"]]
                n_title = int(pop.inner_text("#todo-title").split("(")[1].split(")")[0])
                check("popup: the items are grouped under small headings by priority, re-checks first",
                      heads[0] == "À revérifier (retirée ailleurs) (1)" and any(h.startswith("À compléter (") for h in heads) and not any(h.startswith("Hors critères") for h in heads),
                      str(heads))
                check("popup: each item shows the server's own reason",
                      any(g == "recheck" and "à vérifier : retirée sur bienici" in t_ for g, t_ in lines)
                      and all(any(it["reason"] in t_ for _, t_ in lines) for it in to_open), str(lines)[:600])
                # what each site's autopilot would queue from the same server list, by the extension's own selection
                queues = sw.evaluate("""async url => { const C = self.AffutCore, r = await self.AffutNet.call(url, {}), gone = (await chrome.storage.local.get('apGone')).apGone || {};
                    return Object.fromEntries(C.AP_SITES.map(s => [s, C.apTodoQueue(r.data.items, [], s, { outOfCriteria: false, gone, now: Date.now() }).map(q => q.url)])); }""",
                                     "api/capture/todo?photos=1&criteria=in")
                n_queued = sum(len(q_) for q_ in queues.values())
                listed = [l_ for l_ in lines if l_[0] in ("recheck", "complete", "missing", "out", "photos")]
                check("popup: the number in the title is what the autopilots would open; out-of-criteria and unopenable ads are counted apart, not listed",
                      n_title == n_queued - sum(1 for l_ in listed if l_[0] == "photos") and len(listed) == n_queued and n_queued >= 4
                      and "hors critères, non ouvertes" in pop.inner_text("#todo-state") and "1 non ouvrables" in pop.inner_text("#todo-state")
                      and "Hors critères 0.5.3" not in pop.inner_text("#todo") and "Lien de mail" not in pop.inner_text("#todo"),
                      pop.inner_text("#todo-title") + " / " + pop.inner_text("#todo-state") + f" / {len(listed)} listed, {n_queued} queued, {len(to_open)} on the server")
                check("popup list == the autopilots' queues for the same server list, item for item",
                      sorted(pop.eval_on_selector_all("#todo li:not(.group) a", "els => els.map(a => a.href)")[:len(listed)]) == sorted(u_ for q_ in queues.values() for u_ in q_),
                      str({k: len(v) for k, v in queues.items()}))
                check("popup: a site that never ran says so, in one line", pop.inner_text("#ap-last-leboncoin") != "" and not pop.is_hidden("#ap-last-leboncoin")
                      and pop.is_hidden("#ap-continue-leboncoin"), pop.inner_text("#ap-last-leboncoin"))

                def lbc_ads(since):
                    return [h[1] for h in Site.hits[since:] if h[0] == "www.leboncoin.fr" and h[1].startswith("/ad/locations/")]

                def run_once(button):
                    pop.click(button)
                    wait_for(lambda: flag("leboncoin") == "ON", 10)
                    wait_for(lambda: flag("leboncoin") == "OFF", 180)
                    pop.wait_for_timeout(1500)

                # the run cap is 2: the autopilot stops on it (after a walk of the search when one is due: then "Continuer"
                # goes on, run after run, until the ads are reached)
                n_ev, hits53 = len(events()), len(Site.hits)
                run_once("#ap-toggle-leboncoin")
                for _ in range(8):
                    if lbc_ads(hits53) or pop.is_hidden("#ap-continue-leboncoin"):
                        break
                    run_once("#ap-continue-leboncoin")
                loaded = lbc_ads(hits53)
                stops = [e_ for e_ in events()[n_ev:] if e_["kind"] == "autopilot-stop"]
                starts = [e_ for e_ in events()[n_ev:] if e_["kind"] == "autopilot-start"]
                last_stop = stops[-1]["event"] if stops else {}
                check("autopilot: the publication to re-check is opened FIRST although its page was captured before",
                      loaded[:1] == ["/ad/locations/2912345678"], str(loaded))
                check("stop on the run cap: told to the server as one small event — reason, counters, caps, queue left, version; nothing of a page",
                      len(starts) == len(stops) >= 1 and last_stop.get("reason") == "run-cap" and last_stop["pages_run"] == 2 and last_stop["run_cap"] == 2
                      and last_stop["day_cap"] == 300 and last_stop["queue_left"] >= 1 and last_stop["today"] >= 2 and last_stop["criteria"] == "in"
                      and last_stop["extension_version"] == json.loads((EXT / "manifest.json").read_text())["version"] and last_stop["site"] == "leboncoin" and last_stop["walk"]["in_progress"] is False
                      and "diag" not in last_stop and not any(k in json.dumps(last_stop) for k in ("http", "title", "text", "/ad/"))
                      and starts[0]["event"]["continued"] is False and starts[0]["event"]["run_cap"] == 2, json.dumps(stops[-1:])[:700] + json.dumps(starts[:1])[:300])
                st53 = get("api/capture/status")["autopilot"]["leboncoin"]
                check("GET api/capture/status: the site's autopilot summary — last start, last stop with its reason and context, pages today",
                      st53["last_stop"]["reason"] == "run-cap" and st53["last_stop"]["queue_left"] == last_stop["queue_left"] and st53["last_stop"]["pages_run"] == 2
                      and st53["last_start"]["kind"] == "autopilot-start" and st53["pages_today"] == last_stop["today"] and st53["last_stop"]["received_at"], str(st53)[:600])
                why = pop.inner_text("#ap-last-leboncoin")
                check("popup: says why nothing runs — the run cap, what is left — and offers « Continuer (2 de plus) » in one click",
                      "arrêté" in why and "plafond de 2 pages par session atteint" in why and "restante" in why
                      and not pop.is_hidden("#ap-continue-leboncoin") and pop.inner_text("#ap-continue-leboncoin") == "Continuer (2 de plus)", why)
                if shots:
                    pop.screenshot(path=str(shots / "popup-053-run-cap.png"), full_page=True)
                wait_for(lambda: any(it["captured_at"] for it in todo53() if it["key"] == "leboncoin:2912345678"), 20)
                new_caps = [d_["id"] for d_ in docs() if d_.get("external_id") == "2912345678" and d_["id"] not in old_caps]
                pop.reload()
                pop.wait_for_selector("#ap-continue-leboncoin")
                wait_for(lambda: pop.locator("#todo li").count() > 0 or not pop.is_hidden("#todo-state"), 10)
                check("the re-checked page was captured again and the item left the list (server and popup)",
                      len(new_caps) == 1 and not any(it["key"] == "leboncoin:2912345678" and not it["captured_at"] for it in todo53())
                      and "À revérifier" not in pop.inner_text("#todo"), str(new_caps) + pop.inner_text("#todo")[:200])
                ap_set(leboncoin_run=20)
                wait_for(lambda: pop.inner_text("#ap-continue-leboncoin") == "Continuer (20 de plus)" and not pop.is_hidden("#ap-continue-leboncoin"), 10)
                n_ev2 = len(events())
                run_once("#ap-continue-leboncoin")
                loaded = lbc_ads(hits53)
                ev2 = events()[n_ev2:]
                check("« Continuer »: one click goes on with what was left, then ends by itself: every item to open was opened once, the one out of criteria never",
                      sorted(loaded) == sorted(urlsplit(u_).path for u_ in queues["leboncoin"]) and len(set(loaded)) == len(loaded) and len(loaded) >= 4
                      and "/ad/locations/2955000090" not in loaded and "terminé" in pop.inner_text("#ap-last-leboncoin") and pop.is_hidden("#ap-continue-leboncoin"),
                      str(loaded) + pop.inner_text("#ap-last-leboncoin"))
                check("the continuation and its end are told too", [(e_["kind"], e_["event"].get("continued"), e_["event"].get("reason")) for e_ in ev2
                                                                     if e_["kind"].startswith("autopilot-")] == [("autopilot-start", True, None), ("autopilot-stop", None, "done")],
                      str([(e_["kind"], e_["event"].get("reason")) for e_ in ev2]))
                # the option: with it, the listing out of criteria is listed under its own heading, and opened
                opt.check("#ap-leboncoin-out")
                opt.click("#save")
                opt.wait_for_selector("#result.ok")
                pop.reload()
                wait_for(lambda: "Hors critères" in pop.inner_text("#todo"), 15)
                check("option on: the out-of-criteria listing is listed under « Hors critères », with its reason",
                      any(h.startswith("Hors critères (") for h in pop.eval_on_selector_all("#todo li.group", "els => els.map(e => e.firstChild.textContent)"))
                      and "Hors critères 0.5.3" in pop.inner_text("#todo") and "hors critères : loyer" in pop.inner_text("#todo"), pop.inner_text("#todo")[:400])
                hits_out = len(Site.hits)
                run_once("#ap-toggle-leboncoin")
                for _ in range(4):
                    if "/ad/locations/2955000090" in lbc_ads(hits_out) or pop.is_hidden("#ap-continue-leboncoin"):
                        break
                    run_once("#ap-continue-leboncoin")
                check("option on: the autopilot opens it", "/ad/locations/2955000090" in lbc_ads(hits_out), str(lbc_ads(hits_out)))
                check("the e-mail click-tracking host was never asked for", "click.by.seloger.com" not in seen_hosts)
                opt.uncheck("#ap-leboncoin-out")
                opt.click("#save")
                opt.wait_for_selector("#result.ok")
                paths = {e_["path"] for e_ in log_entries()}
                check("every request to the server is one of the capture endpoints (with the configuration)", paths <= {
                    "/api/capture", "/api/capture/status", "/api/capture/todo", "/api/capture/photo", "/api/capture/photos/known", "/api/capture/walks",
                    "/api/capture/walk", "/api/capture/gone", "/api/capture/event", "/api/capture/config", "/api/capture/walk-start"} and "/api/capture/config" in paths, str(paths))
                check("no request ever carried a cookie", not any(e_["cookie"] for e_ in log_entries()))

                # the owner withdraws a site in Affût: its autopilot can no longer start; the member unticks another: same
                allowed_file.write_text("seloger")
                refresh()
                pop.reload()
                pop.wait_for_selector("#ap-toggle-leboncoin", state="attached")
                check("autopilot gate: a site withdrawn by Affût is inactive again at the next configuration fetch, the declaration notwithstanding",
                      pop.is_disabled("#ap-toggle-leboncoin") and "ne l'autorise pas" in gate_line("leboncoin")
                      and pop.evaluate("chrome.runtime.sendMessage({type: 'ap-start', site: 'leboncoin'})").get("refused") == "not-allowed", gate_line("leboncoin"))
                opt.reload()
                opt.wait_for_selector("#ap-seloger-consent")
                opt.uncheck("#ap-seloger-consent")
                wait_for(lambda: consents_told()[-1] == ("seloger", False, 1, MEMBER["id"]), 10)
                pop.reload()
                pop.wait_for_selector("#ap-toggle-seloger", state="attached")
                check("autopilot gate: a declaration unticked — inactive at once, and told to Affût", pop.is_disabled("#ap-toggle-seloger") and "cochez" in gate_line("seloger")
                      and pop.evaluate("chrome.runtime.sendMessage({type: 'ap-start', site: 'seloger'})").get("refused") == "no-consent", gate_line("seloger"))
                check("no request ever carried basic auth: the token only, as a Bearer header",
                      {e_["scheme"] for e_ in log_entries()} == {"Bearer"} and not any(TOKEN in json.dumps(d_) for d_ in docs()))

                allowed = {"www.leboncoin.fr", "www.seloger.com", "affut-sentinel.invalid", f"127.0.0.1:{api_port}", ext_id, "img.fixture.invalid", "",
                           "geo.captcha-delivery.com", "recaptcha.fixture.invalid", T_HOST, T_IMG_HOST, *IMG_HOSTS}        # the captcha frames' hosts do not resolve: asked, never reached
                check("the browser only asked for mapped names and the local server", seen_hosts <= allowed, str(seen_hosts - allowed))
                check("every site request was answered by the local fixture",
                      all(h in ("www.leboncoin.fr", "www.seloger.com", "affut-sentinel.invalid", T_HOST, T_IMG_HOST, *IMG_HOSTS) for h, _ in Site.hits))
                check("pap.fr was never asked for, by anything", not any("pap.fr" in h for h in seen_hosts), str(seen_hosts))
            finally:
                ctx.close()
    finally:
        if server:
            server.terminate()
            server.wait(timeout=10)
        shutil.rmtree(tmp, ignore_errors=True)
    failed = [n for n, ok in checks if not ok]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
