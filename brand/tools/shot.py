"""Screenshot helper: shot.py <file-or-url> <out.png> [width] [height] [light|dark] [wait_ms] [full|clip] [scale]"""
import sys, pathlib
from playwright.sync_api import sync_playwright
src, out = sys.argv[1], sys.argv[2]
w = int(sys.argv[3]) if len(sys.argv) > 3 else 1400
h = int(sys.argv[4]) if len(sys.argv) > 4 else 900
theme = sys.argv[5] if len(sys.argv) > 5 else "light"
wait = int(sys.argv[6]) if len(sys.argv) > 6 else 300
full = (sys.argv[7] if len(sys.argv) > 7 else "full") == "full"
scale = float(sys.argv[8]) if len(sys.argv) > 8 else 1
url = src if "://" in src else pathlib.Path(src).resolve().as_uri()
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": w, "height": h}, color_scheme=theme, device_scale_factor=scale)
    errs = []
    pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(url); pg.wait_for_timeout(wait)
    pg.screenshot(path=out, full_page=full)
    print("console errors:", errs or "none")
    b.close()
