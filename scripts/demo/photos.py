"""Placeholder "photos" of the demo listings: flat-colour interior illustrations drawn in code (Pillow), offline.

Nothing here is a photograph or a downloaded picture. Each picture is a simple room (wall, floor, window, one piece of
furniture, a few details) in a palette chosen per listing, or a schematic floor plan. Same arguments, same bytes:
the drawing only depends on the random generator it is given, and Pillow's JPEG encoder is deterministic for a given
image and quality.

Used by scripts/make_demo_data.py, which stores the files where the dashboard serves uploaded pictures from
(app/appart/photosrc.py: <captures dir>/photos/<site>/<external_id>/<file>, served at
api/capture/photo/<site>/<external_id>/<file>).
"""
from __future__ import annotations

import io
import random

from PIL import Image, ImageDraw

W, H = 480, 320
QUALITY = 66

# (wall, floor, floor lines, accent, furniture, furniture shade): soft palettes, one drawn per listing
PALETTES = [
    ("#efe6d8", "#b98b5e", "#a47a50", "#4f7a6a", "#5d7f9c", "#4a6680"),
    ("#e4ecef", "#c9b08f", "#b39a79", "#d08a5a", "#8a6f9e", "#6f5784"),
    ("#f3e9e1", "#8f6b4e", "#7c5b41", "#3f6f8f", "#c96f5b", "#a95a48"),
    ("#e9efe4", "#d8c3a0", "#c3ad89", "#7a5c43", "#6b8f5e", "#56764b"),
    ("#f1ece4", "#a8a39b", "#96918a", "#b5446e", "#d9a441", "#b8892f"),
    ("#e6e3ee", "#bf9b74", "#a9875f", "#2a8f8c", "#9b5fa8", "#7f4a8b"),
    ("#f4efe2", "#c7a27a", "#b08c65", "#8f9a2c", "#4b6b8a", "#3b5670"),
    ("#ece4e4", "#9b7a5f", "#86684f", "#5b7c99", "#c9a227", "#a8871f"),
]
SKIES = ["#bcd9ec", "#cfe3ee", "#a9cbe3", "#f2d9b8", "#d7e6f0"]
ROOMS = ("living", "bedroom", "kitchen", "dining", "bathroom")


def _shade(color: str, f: float) -> str:
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    c = lambda v: max(0, min(255, int(v * f)))
    return f"#{c(r):02x}{c(g):02x}{c(b):02x}"


def palette(rng: random.Random) -> tuple:
    return rng.choice(PALETTES)


def room(rng: random.Random, pal: tuple, kind: str) -> Image.Image:
    wall, floor, lines, accent, furn, furn_dark = pal
    im = Image.new("RGB", (W, H), wall)
    d = ImageDraw.Draw(im)
    horizon = int(H * rng.uniform(0.64, 0.72))
    # floor: tiles in a kitchen or a bathroom, planks elsewhere
    d.rectangle([0, horizon, W, H], fill=floor)
    if kind in ("kitchen", "bathroom"):
        for x in range(0, W, 40):
            d.line([x, horizon, x, H], fill=lines, width=2)
        for y in range(horizon, H, 22):
            d.line([0, y, W, y], fill=lines, width=2)
    else:
        for y in range(horizon + 14, H, 16):
            d.line([0, y, W, y], fill=lines, width=1)
        for k in range(0, W, 90):
            off = (k // 90) % 2 * 45
            for y in range(horizon, H, 32):
                d.line([k + off, y, k + off, y + 16], fill=lines, width=1)
    d.rectangle([0, horizon - 6, W, horizon], fill=_shade(wall, 0.85))          # skirting board
    # window, on the left or the right
    ww, wh = rng.randint(110, 150), rng.randint(110, 140)
    wx = rng.choice([rng.randint(30, 70), rng.randint(W - ww - 70, W - ww - 30)])
    wy = rng.randint(30, 50)
    sky = rng.choice(SKIES)
    d.rectangle([wx - 6, wy - 6, wx + ww + 6, wy + wh + 6], fill="#ffffff")
    d.rectangle([wx, wy, wx + ww, wy + wh], fill=sky)
    d.chord([wx + ww // 3, wy + wh - 26, wx + ww, wy + wh + 26], 180, 360, fill=_shade(sky, 0.85))   # a hill, far away
    d.line([wx + ww // 2, wy, wx + ww // 2, wy + wh], fill="#ffffff", width=5)
    d.line([wx, wy + wh // 2, wx + ww, wy + wh // 2], fill="#ffffff", width=5)
    d.rectangle([wx - 12, wy + wh + 6, wx + ww + 12, wy + wh + 12], fill=_shade(wall, 0.8))   # sill
    if rng.random() < 0.6:                                                     # curtains
        d.rectangle([wx - 24, wy - 14, wx - 6, wy + wh + 18], fill=accent)
        d.rectangle([wx + ww + 6, wy - 14, wx + ww + 24, wy + wh + 18], fill=accent)
    # the other side of the wall: a picture or shelves
    other = (wx + ww + 40, W - 30) if wx < W / 2 else (30, wx - 40)
    if other[1] - other[0] > 120 and kind in ("living", "bedroom", "dining"):
        px = rng.randint(other[0], other[1] - 90)
        d.rectangle([px, 50, px + 80, 110], fill="#ffffff", outline=_shade(wall, 0.6), width=4)
        d.polygon([(px + 8, 102), (px + 35, 70), (px + 55, 92), (px + 72, 78), (px + 72, 102)], fill=accent)
    cx = W // 2 + rng.randint(-60, 60)
    base = horizon + rng.randint(28, 40)
    if kind == "living":
        d.ellipse([cx - 150, base - 6, cx + 150, base + 34], fill=_shade(accent, 1.25))          # rug
        d.rounded_rectangle([cx - 120, base - 80, cx + 120, base - 10], radius=18, fill=furn_dark)   # sofa back
        d.rounded_rectangle([cx - 132, base - 48, cx + 132, base + 4], radius=14, fill=furn)
        d.rounded_rectangle([cx - 140, base - 62, cx - 112, base + 4], radius=10, fill=furn_dark)
        d.rounded_rectangle([cx + 112, base - 62, cx + 140, base + 4], radius=10, fill=furn_dark)
        for k in (-1, 1):
            d.rounded_rectangle([cx + k * 55 - 40, base - 66, cx + k * 55 + 40, base - 40], radius=10, fill=_shade(furn, 1.15))
    elif kind == "bedroom":
        d.rounded_rectangle([cx - 110, base - 110, cx + 110, base - 30], radius=10, fill=furn_dark)  # headboard
        d.rectangle([cx - 120, base - 50, cx + 120, base + 10], fill="#fbfaf7")
        d.rectangle([cx - 120, base - 22, cx + 120, base + 10], fill=furn)
        d.rounded_rectangle([cx - 95, base - 70, cx - 15, base - 44], radius=8, fill="#ffffff", outline="#dddddd")
        d.rounded_rectangle([cx + 15, base - 70, cx + 95, base - 44], radius=8, fill="#ffffff", outline="#dddddd")
        d.rectangle([cx + 135, base - 40, cx + 175, base + 4], fill=_shade(floor, 0.8))           # bedside table
        d.polygon([(cx + 142, base - 40), (cx + 168, base - 40), (cx + 160, base - 64), (cx + 150, base - 64)], fill=accent)
    elif kind == "kitchen":
        top = base - 70
        d.rectangle([20, top, W - 20, base], fill=furn)
        d.rectangle([14, top - 8, W - 14, top], fill="#d8d4cc")
        for x in range(20, W - 20 - 66, 70):
            d.rectangle([x + 4, top + 8, x + 66, base - 6], outline=furn_dark, width=3)
            d.line([x + 30, top + 20, x + 40, top + 20], fill=furn_dark, width=4)
        d.rectangle([cx - 40, top - 22, cx + 40, top - 8], fill="#9aa0a6")                       # hob
        for x in range(other[0], other[1] - 70, 80):                                            # wall units
            d.rectangle([x, 40, x + 70, 90], fill=_shade(furn, 1.1), outline=furn_dark, width=2)
    elif kind == "dining":
        d.rectangle([cx - 110, base - 64, cx + 110, base - 52], fill=_shade(floor, 0.7))         # table top
        for x in (cx - 100, cx + 92):
            d.rectangle([x, base - 52, x + 8, base + 8], fill=_shade(floor, 0.6))
        for x in (cx - 150, cx + 120):
            d.rectangle([x, base - 100, x + 30, base - 40], fill=furn)                           # chairs
            d.rectangle([x - 4, base - 44, x + 34, base - 34], fill=furn_dark)
            d.rectangle([x + 2, base - 34, x + 8, base + 10], fill=furn_dark)
            d.rectangle([x + 22, base - 34, x + 28, base + 10], fill=furn_dark)
        d.ellipse([cx - 18, base - 92, cx + 18, base - 64], fill=accent)                          # a vase
        d.line([cx, 0, cx, 40], fill="#555555", width=2)                                          # pendant lamp
        d.polygon([(cx - 30, 70), (cx + 30, 70), (cx + 14, 40), (cx - 14, 40)], fill=_shade(accent, 0.9))
    else:  # bathroom
        d.rounded_rectangle([cx - 150, base - 70, cx + 60, base], radius=26, fill="#fbfbfb", outline="#cfcfcf", width=3)
        d.rectangle([cx - 150, base - 70, cx + 60, base - 54], fill="#ffffff")
        d.rectangle([cx + 90, base - 80, cx + 150, base], fill=furn)                              # washbasin cabinet
        d.rectangle([cx + 86, base - 88, cx + 154, base - 80], fill="#f4f4f4")
        if wx < W / 2:                                                                            # mirror
            d.rectangle([cx + 98, base - 170, cx + 142, base - 100], fill="#e3eef4", outline="#bbbbbb", width=3)
    # a plant in a corner, sometimes
    if kind in ("living", "dining") and rng.random() < 0.7:
        px = rng.choice([24, W - 64])
        d.rectangle([px, horizon - 10, px + 40, horizon + 26], fill=_shade(accent, 0.8))
        for k in range(5):
            ox = px + 20 + (k - 2) * 10
            d.ellipse([ox - 14, horizon - 64 + abs(k - 2) * 10, ox + 14, horizon - 14], fill="#5f8f55")
    return im


def floor_plan(rng: random.Random, pal: tuple, rooms: int) -> Image.Image:
    """A schematic plan: outer walls, a few rooms in light fills, door swings. No text, no dimensions."""
    accent = pal[3]
    im = Image.new("RGB", (W, H), "#fbfbf8")
    d = ImageDraw.Draw(im)
    x0, y0, x1, y1 = 40, 30, W - 40, H - 30
    fills = ["#f1e9da", "#e4eef2", "#eaf1e3", "#f3e4e0", "#ebe6f1"]
    # split: a living strip, then the other rooms side by side
    split = int(y0 + (y1 - y0) * rng.uniform(0.48, 0.58))
    d.rectangle([x0, y0, x1, split], fill=fills[0])
    n = max(2, min(5, rooms))
    xs = sorted(rng.sample(range(x0 + 70, x1 - 70, 10), n - 1))
    edges = [x0] + xs + [x1]
    for k, (a, b) in enumerate(zip(edges, edges[1:])):
        d.rectangle([a, split, b, y1], fill=fills[(k + 1) % len(fills)])
        d.line([a, split, a, y1], fill="#3a3a3a", width=4)
        door = a + (b - a) // 2
        d.line([door - 16, split, door + 16, split], fill=fills[(k + 1) % len(fills)], width=6)   # door gap
        d.arc([door - 16, split - 32, door + 48, split + 32], 90, 180, fill="#777777", width=2)
    d.line([x0, split, x1, split], fill="#3a3a3a", width=4)
    for a, b in zip(edges, edges[1:]):
        door = a + (b - a) // 2
        d.line([door - 15, split, door + 15, split], fill="#fbfbf8", width=6)
    d.rectangle([x0, y0, x1, y1], outline="#2b2b2b", width=7)
    for k in range(rng.randint(2, 3)):                                             # windows on the outer wall
        wx = rng.randint(x0 + 30, x1 - 90)
        d.line([wx, y0, wx + 60, y0], fill="#9cc3dd", width=7)
    d.line([x1, y0 + 40, x1, y0 + 100], fill="#9cc3dd", width=7)
    d.rectangle([x0 + 20, y0 + 20, x0 + 110, y0 + 60], outline=accent, width=3)      # a sofa, seen from above
    d.ellipse([x1 - 110, y0 + 30, x1 - 40, y0 + 90], outline=accent, width=3)        # a round table
    return im


def encode(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=QUALITY, optimize=True)
    return buf.getvalue()


def listing_pictures(rng: random.Random, n: int, rooms: int, plan: bool) -> list[tuple[str, bytes]]:
    """n pictures of one listing: [(kind, JPEG bytes)], kind "photo" or "plan" (the plan, when asked, comes last)."""
    pal = palette(rng)
    kinds = ["living"] + rng.sample([r for r in ROOMS if r != "living"], k=len(ROOMS) - 1)
    out = []
    for k in range(n - (1 if plan else 0)):
        out.append(("photo", encode(room(rng, pal, kinds[k % len(kinds)]))))
    if plan:
        out.append(("plan", encode(floor_plan(rng, pal, rooms))))
    return out
