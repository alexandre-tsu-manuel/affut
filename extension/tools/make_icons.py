"""Renders the extension icons from the brand SVGs with Chromium (same method as brand/tools/render.py).
Usage: uv run python extension/tools/make_icons.py"""
import pathlib

from playwright.sync_api import sync_playwright

ext = pathlib.Path(__file__).resolve().parent.parent
brand = ext.parent / "brand" / "icons"
jobs = [("favicon.svg", 16), ("favicon.svg", 32), ("icon.svg", 48), ("icon.svg", 128)]   # favicon.svg: the small-size cut
with sync_playwright() as p:
    b = p.chromium.launch()
    for src, size in jobs:
        pg = b.new_page(viewport={"width": size, "height": size})
        svg = (brand / src).read_text()
        pg.set_content(f'<body style="margin:0;background:transparent">{svg}<style>svg{{display:block;width:{size}px;height:{size}px}}</style>')
        out = ext / "icons" / f"icon-{size}.png"
        pg.screenshot(path=str(out), omit_background=True)
        pg.close()
        print("rendered", out)
    b.close()
