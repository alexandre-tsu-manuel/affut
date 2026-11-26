#!/usr/bin/env python3
"""(Re)build the Valhalla routing graph from an OpenStreetMap extract (.osm.pbf).

    .venv/bin/python build_graph.py --region regions/<id>/region.toml            # build from the extract on disk
    .venv/bin/python build_graph.py --region REGION --download                    # fetch a fresh extract first
    .venv/bin/python build_graph.py --url https://.../area-latest.osm.pbf --download --no-build

The extract URL comes from the region's [osm] extract_url (or --url). It may be http(s), file:// or a local path.
The file on disk is <routing-dir>/osm/<basename of the URL>.
Only network access: the bulk download (no coordinates sent). When the server publishes <url>.md5 the download is
checked against it. The new graph is built next to the old one and swapped in at the end.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tomllib
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent


def default_routing_dir() -> Path:
    return Path(os.environ.get("AFFUT_ROUTING_DIR") or (HERE / "data"))


def region_url(path) -> str:
    p = Path(path)
    doc = json.loads(p.read_text()) if p.suffix == ".json" else tomllib.loads(p.read_text())
    url = (doc.get("osm") or {}).get("extract_url")
    if not url:
        raise SystemExit(f"{p}: no [osm] extract_url")
    return url


def pbf_path(url: str, routing_dir: Path) -> Path:
    name = Path(urllib.parse.urlparse(url).path).name or "extract.osm.pbf"
    return routing_dir / "osm" / name


def _local(url: str):
    """Local file behind a file:// URL or a plain path, else None."""
    u = urllib.parse.urlparse(url)
    if u.scheme == "file":
        return Path(urllib.request.url2pathname(u.path))
    if u.scheme in ("", ) or (len(u.scheme) == 1 and os.name == "nt"):
        return Path(url)
    return None


def download(url: str, pbf: Path) -> None:
    pbf.parent.mkdir(parents=True, exist_ok=True)
    tmp = pbf.with_suffix(".part")
    src = _local(url)
    if src is not None:
        shutil.copyfile(src, tmp)
        tmp.replace(pbf)
        print("extract copied:", pbf)
        return
    print("downloading", url)
    with urllib.request.urlopen(url) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)
    try:
        want = urllib.request.urlopen(url + ".md5", timeout=60).read().split()[0].decode()
    except Exception:
        want = None
        print("no .md5 published next to the extract: checksum not verified")
    if want:
        h = hashlib.md5()
        with open(tmp, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
        if h.hexdigest() != want:
            raise SystemExit("md5 mismatch, extract not replaced")
    tmp.replace(pbf)
    print("extract ok:", pbf, f"{pbf.stat().st_size / 1e6:.0f} MB")


def build(pbf: Path, routing_dir: Path) -> None:
    import valhalla

    if not pbf.exists():
        raise SystemExit(f"{pbf} missing: run with --download")
    val = routing_dir / "valhalla"
    val.mkdir(parents=True, exist_ok=True)
    new, cur, old = val / "tiles.new", val / "tiles", val / "tiles.old"
    for d in (new, old):
        shutil.rmtree(d, ignore_errors=True)
    new.mkdir(parents=True)
    cfg = valhalla.get_config(tile_extract="", tile_dir=str(new), verbose=True)
    cfg["mjolnir"]["concurrency"] = min(24, os.cpu_count() or 4)
    # no admin / timezone databases: not needed for plain car / bicycle routing
    cfg["mjolnir"]["admin"] = ""
    cfg["mjolnir"]["timezone"] = ""
    conf = val / "build_config.json"
    conf.write_text(json.dumps(cfg, indent=1))
    exe = Path(valhalla.__file__).parent / "bin" / "valhalla_build_tiles"
    with open(val / "build.log", "w") as log:
        subprocess.run([str(exe), "-c", str(conf), str(pbf)], stdout=log, stderr=subprocess.STDOUT, check=True)
    if not any(new.rglob("*.gph")):
        raise SystemExit(f"build produced no tiles, see {val / 'build.log'}")
    if cur.exists():
        cur.rename(old)
    new.rename(cur)
    shutil.rmtree(old, ignore_errors=True)
    print("graph ready:", cur)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--region", help="region.toml (or .json) holding [osm] extract_url")
    ap.add_argument("--url", help="extract URL (overrides the region's)")
    ap.add_argument("--routing-dir", help="default: $AFFUT_ROUTING_DIR or data/ next to this script")
    ap.add_argument("--download", action="store_true", help="fetch the extract (even when one is on disk)")
    ap.add_argument("--no-build", action="store_true", help="download only")
    a = ap.parse_args(argv)
    if not (a.url or a.region):
        ap.error("give --region or --url")
    url = a.url or region_url(a.region)
    routing_dir = Path(a.routing_dir) if a.routing_dir else default_routing_dir()
    pbf = pbf_path(url, routing_dir)
    if a.download:
        download(url, pbf)
    if not a.no_build:
        build(pbf, routing_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
