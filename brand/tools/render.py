"""Renders the PNG icons from the SVG sources with Chromium (transparent background).
Usage: tools/.venv/bin/python tools/render.py"""
import pathlib
from playwright.sync_api import sync_playwright
root = pathlib.Path(__file__).resolve().parent.parent
jobs = [  # (source svg, output png, size)
    ("icons/favicon.svg", "icons/favicon-16.png", 16),
    ("icons/favicon.svg", "icons/favicon-32.png", 32),
    ("icons/icon-maskable.svg", "icons/apple-touch-icon-180.png", 180),  # iOS rounds the corners itself
    ("icons/icon.svg", "icons/icon-192.png", 192),
    ("icons/icon.svg", "icons/icon-512.png", 512),
    ("icons/icon-maskable.svg", "icons/icon-maskable-192.png", 192),
    ("icons/icon-maskable.svg", "icons/icon-maskable-512.png", 512),
]
with sync_playwright() as p:
    b = p.chromium.launch()
    for src, out, size in jobs:
        pg = b.new_page(viewport={"width": size, "height": size})
        svg = (root / src).read_text()
        pg.set_content(f'<body style="margin:0;background:transparent">{svg}<style>svg{{display:block;width:{size}px;height:{size}px}}</style>')
        pg.screenshot(path=str(root / out), omit_background=True)
        pg.close()
        print("rendered", out)
    b.close()
