"""Placeholder "photos" of the demo listings: stylised interior illustrations drawn in code (Pillow), offline.

Nothing here is a photograph or a downloaded picture. Each picture is a small 3D scene in one-point perspective (a
room: floor, walls, ceiling, a window with a view, furniture as shaded boxes, soft shadows and sunlight), a balcony,
the building's facade, or a floor plan. A listing keeps one style (palette, floor, window shape, time of day) across
its pictures. Same arguments, same bytes: the drawing only depends on the random generator it is given, Pillow's
JPEG encoder is deterministic for a given image and quality, and the only text (on the plans) uses the font that
Pillow ships (a bitmap fallback when it was built without FreeType).

Drawn at twice the stored size and reduced (antialiasing); soft shadows and light are drawn on small masks, blurred
and laid over the picture. The pictures of a listing are drawn in parallel when the platform can fork.

Used by scripts/make_demo_data.py, which stores the files where the dashboard serves uploaded pictures from
(app/appart/photosrc.py: <captures dir>/photos/<site>/<external_id>/<file>, served at
api/capture/photo/<site>/<external_id>/<file>).
"""
from __future__ import annotations

import io
import math
import random
import sys

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

W, H = 900, 600          # stored size
S = 2                    # supersampling factor of the drawing
M = 4                    # the soft masks are drawn at 1/M of the drawing
QUALITY = 74


# ---------------------------------------------------------------------------------------------------------- colours
def C(h: str) -> tuple:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def mix(a, b, t: float) -> tuple:
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def dk(c, f: float) -> tuple:
    return tuple(max(0, min(255, int(v * f))) for v in c)


def lt(c, t: float) -> tuple:
    return mix(c, (255, 255, 255), t)


def jit(rng, c, a: float) -> tuple:
    return dk(c, 1 + rng.uniform(-a, a))


WHITE = (250, 249, 246)

STYLES = {
    "warm": {"walls": ["#efe3d3", "#f1e7dc", "#ead9c5", "#f2e0cc", "#ebe1d3"], "accent": ["#c98d6e", "#cfae86", "#9aa37f"],
             "woods": ["#b98455", "#a8744b", "#c79566"], "fabrics": ["#c4673f", "#d4a03c", "#7f8c4f", "#b5543c", "#e3c194", "#8c5a3c"],
             "floors": ["planks", "planks", "herringbone"], "wet": "terracotta", "windows": ["wide", "french", "double"],
             "frame": "#f7f3ec", "metal": "#3b3733", "height": (2.55, 2.75)},
    "nordic": {"walls": ["#eef0ed", "#f3f2ee", "#e8ecec", "#eeebe4"], "accent": ["#b9c6cc", "#cdd5c5", "#e2d3c6"],
               "woods": ["#dcbf96", "#d3b083", "#e3c9a3"], "fabrics": ["#9fb2c2", "#c7c0b3", "#90a898", "#d5a69c", "#e6e1d6", "#6f8797"],
               "floors": ["planks_light", "planks_light", "planks"], "wet": "tiles_light", "windows": ["wide", "french", "double"],
               "frame": "#fbfbf9", "metal": "#2f3133", "height": (2.5, 2.7)},
    "modern": {"walls": ["#e4e4e1", "#dfe0e0", "#ebe9e4"], "accent": ["#34444d", "#3d5a52", "#5b4a5f", "#8a5a44"],
               "woods": ["#7a5238", "#8b6142", "#6b4a35"], "fabrics": ["#3f5d78", "#2e6b60", "#c75b3f", "#55555b", "#d9a43a", "#a7b3b8"],
               "floors": ["concrete", "tiles_large", "planks_dark"], "wet": "tiles_large", "windows": ["wide", "french", "bay"],
               "frame": "#2c2e30", "metal": "#222426", "height": (2.5, 2.8)},
    "classic": {"walls": ["#f4efe5", "#e8eee8", "#f0e6e5", "#edebe2", "#e6e9ef"], "accent": ["#d9cdb8", "#c9d3c8"],
                "woods": ["#a9764c", "#9b6a43", "#b48254"], "fabrics": ["#7a2f3e", "#2f4f72", "#b8955a", "#4b6e57", "#d8c7a6", "#5c6f8a"],
                "floors": ["herringbone", "herringbone", "planks"], "wet": "checker", "windows": ["arched", "french_tall", "french_tall"],
                "frame": "#fbfaf6", "metal": "#2d2b2a", "height": (2.85, 3.15)},
}
# time of day: sky top, sky at the horizon, sunlight colour, sun elevation (degrees; None: lamps instead)
TIMES = {
    "day": ("#6ea6da", "#d3e7f4", "#fff4d8", 48),
    "morning": ("#8cb9e0", "#f2e3cf", "#fff0d2", 32),
    "golden": ("#7192c6", "#f5bf8c", "#ffd49a", 22),
    "evening": ("#1f2d52", "#d58d6e", "#ffd08a", None),
}


def listing_style(rng: random.Random) -> dict:
    name = rng.choice(list(STYLES))
    st = STYLES[name]
    fab = rng.sample(st["fabrics"], 4)
    return {"name": name, "wall": C(rng.choice(st["walls"])), "accent_wall": C(rng.choice(st["accent"])),
            "use_accent": rng.random() < 0.35, "wood": C(rng.choice(st["woods"])), "fabrics": [C(f) for f in fab],
            "floor": rng.choice(st["floors"]), "wet": st["wet"], "window": rng.choice(st["windows"]),
            "frame": C(st["frame"]), "metal": C(st["metal"]), "height": rng.uniform(*st["height"]),
            "time": rng.choices(list(TIMES), weights=(45, 20, 20, 15))[0], "view": rng.choice(["city", "roofs", "trees", "city"]),
            "classic": name == "classic", "facade": rng.choice(["haussmann", "brick", "modern", "render"]) if name != "classic" else "haussmann"}


# ---------------------------------------------------------------------------------------------------------- geometry
def clip(poly, axis: int, value: float, keep_below: bool):
    """Sutherland-Hodgman: the part of a convex 2D polygon on one side of the line coordinate[axis] = value."""
    out = []
    n = len(poly)
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        ina = (a[axis] <= value) if keep_below else (a[axis] >= value)
        inb = (b[axis] <= value) if keep_below else (b[axis] >= value)
        if ina:
            out.append(a)
        if ina != inb:
            t = (value - a[axis]) / (b[axis] - a[axis])
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    return out


def ellipse_pts(cx, cz, rx, rz, n=28):
    return [(cx + rx * math.cos(2 * math.pi * k / n), cz + rz * math.sin(2 * math.pi * k / n)) for k in range(n)]


def gradient(size, top, bottom) -> Image.Image:
    g = Image.linear_gradient("L").resize((1, 256))
    col = Image.merge("RGB", [g.point(lambda v, a=top[i], b=bottom[i]: int(a + (b - a) * v / 255)) for i in range(3)])
    return col.resize((1, size[1]), Image.BILINEAR).resize(size, Image.NEAREST)


# ---------------------------------------------------------------------------------------------------------- the scene
class Scene:
    """A room seen in one-point perspective. Room coordinates in metres: x to the right (0 in the middle of the room),
    y up from the floor, z away from the camera; the back wall at z = depth."""

    def __init__(self, rng, sty, width, depth, height=None, eye=None, ex=None, f=None, cy=None):
        self.rng, self.sty = rng, sty
        self.hw, self.D = width / 2, depth
        self.Hc = height or sty["height"]
        self.eye = eye or rng.uniform(1.32, 1.48)
        self.ex = rng.uniform(-0.3, 0.3) if ex is None else ex
        self.f = f or W * rng.uniform(0.68, 0.76)
        self.cy = cy or H * rng.uniform(0.41, 0.45)
        self.cx = W / 2
        self.im = Image.new("RGB", (W * S, H * S), sty["wall"])
        self.d = ImageDraw.Draw(self.im)
        ms = (W * S // M, H * S // M)
        self.shadow, self.light, self.glow = (Image.new("L", ms, 0) for _ in range(3))
        self.sd, self.ld, self.gd = (ImageDraw.Draw(m) for m in (self.shadow, self.light, self.glow))
        self.q = []
        t = TIMES[sty["time"]]
        self.sky = (C(t[0]), C(t[1]))
        self.sun = C(t[2])
        self.elev = t[3]
        self.evening = t[3] is None
        self.lx = rng.uniform(-0.45, 0.45)
        self.wall = self.back = sty["wall"]
        zb = self.f * self.eye / (H - self.cy)
        zt = self.f * (self.Hc - self.eye) / self.cy
        zs = self.f * (self.hw - abs(self.ex)) / (W / 2)
        self.zn = max(0.05, 0.85 * min(zb, zt, zs))

    # projection
    def p(self, x, y, z):
        z = max(z, 0.02)
        return (S * (self.cx + self.f * (x - self.ex) / z), S * (self.cy + self.f * (self.eye - y) / z))

    def px(self, metres, z):
        return S * self.f * metres / z

    def poly(self, pts, fill, outline=None, width=1):
        self.d.polygon([self.p(*q) for q in pts], fill=fill, outline=outline, width=width)

    def fpoly(self, pts2, fill, y=0.0, outline=None):
        """A polygon on a horizontal plane (default the floor), given as (x, z) points."""
        self.d.polygon([self.p(x, y, z) for x, z in pts2], fill=fill, outline=outline)

    def rect(self, x0, y0, x1, y1, z, fill, outline=None, width=1, r=0):
        a, b = self.p(x0, y1, z), self.p(x1, y0, z)
        if r:
            self.d.rounded_rectangle([a, b], radius=r, fill=fill, outline=outline, width=width)
        else:
            self.d.rectangle([a, b], fill=fill, outline=outline, width=width)

    def line(self, a3, b3, fill, w=1.0):
        self.d.line([self.p(*a3), self.p(*b3)], fill=fill, width=max(1, int(round(w * S))))

    def mask_poly(self, draw, pts3, v):
        draw.polygon([(x / M, y / M) for x, y in (self.p(*q) for q in pts3)], fill=v)

    def tint(self, pts2, color, alpha):
        """Lay a translucent colour over a screen polygon (canvas coordinates)."""
        xs, ys = [p[0] for p in pts2], [p[1] for p in pts2]
        x0, y0 = max(0, int(min(xs))), max(0, int(min(ys)))
        x1, y1 = min(W * S, int(max(xs)) + 1), min(H * S, int(max(ys)) + 1)
        if x1 <= x0 or y1 <= y0:
            return
        m = Image.new("L", (x1 - x0, y1 - y0), 0)
        ImageDraw.Draw(m).polygon([(x - x0, y - y0) for x, y in pts2], fill=alpha)
        self.im.paste(color, (x0, y0, x1, y1), m)

    # the queue of furniture, drawn far to near after the soft shadows
    def put(self, z, fn, foot=None, strength=110):
        self.q.append((z, len(self.q), fn))
        if foot:
            x0, x1, z0, z1 = foot
            e = 0.07
            self.mask_poly(self.sd, [(x0 - e, 0, z0 - e), (x1 + e, 0, z0 - e), (x1 + e, 0, z1 + e), (x0 - e, 0, z1 + e)], strength)

    # ------------------------------------------------------------------------------------------------ architecture
    def shell(self, floor_kind=None, wall=None, back=None):
        sty = self.sty
        hw, D, Hc, zn = self.hw, self.D, self.Hc, self.zn
        wall = wall or sty["wall"]
        back = back or wall
        self.wall, self.back = wall, back
        self.draw_floor(floor_kind or sty["floor"])
        ceil = lt(mix(wall, (255, 255, 255), 0.5), 0.2)
        self.poly([(-hw, Hc, zn), (hw, Hc, zn), (hw, Hc, D), (-hw, Hc, D)], ceil)
        self.poly([(-hw, 0, zn), (-hw, 0, D), (-hw, Hc, D), (-hw, Hc, zn)], dk(wall, 0.93))
        self.poly([(hw, 0, zn), (hw, 0, D), (hw, Hc, D), (hw, Hc, zn)], dk(wall, 0.9))
        self.poly([(-hw, 0, D), (hw, 0, D), (hw, Hc, D), (-hw, Hc, D)], back)
        # soft shading: corners, the walls and the ceiling darker towards the camera
        sd = self.sd
        for k in range(6):
            z = D - (D - zn) * (k + 1) / 6
            v = 10 + 9 * k
            for sx in (-hw, hw):
                self.mask_poly(sd, [(sx, 0, zn), (sx, 0, z), (sx, Hc, z), (sx, Hc, zn)], v)
            self.mask_poly(sd, [(-hw, Hc, zn), (hw, Hc, zn), (hw, Hc, z), (-hw, Hc, z)], v + 6)
        for a, b in (((-hw, 0, D), (-hw, Hc, D)), ((hw, 0, D), (hw, Hc, D)), ((-hw, Hc, D), (hw, Hc, D)),
                     ((-hw, Hc, D), (-hw, Hc, zn)), ((hw, Hc, D), (hw, Hc, zn))):
            sd.line([tuple(c / M for c in self.p(*a)), tuple(c / M for c in self.p(*b))], fill=70, width=3)
        # skirting boards, cornice
        sk = sty["frame"] if sty["classic"] else dk(wall, 0.9) if sty["name"] != "nordic" else WHITE
        hs = 0.12 if sty["classic"] else 0.08
        self.poly([(-hw, 0, D - 0.015), (hw, 0, D - 0.015), (hw, hs, D - 0.015), (-hw, hs, D - 0.015)], sk)
        for sx, f in ((-hw + 0.015, 0.93), (hw - 0.015, 0.9)):
            self.poly([(sx, 0, zn), (sx, 0, D), (sx, hs, D), (sx, hs, zn)], dk(sk, f))
        if sty["classic"]:
            c = lt(ceil, 0.3)
            self.poly([(-hw, Hc - 0.14, D - 0.01), (hw, Hc - 0.14, D - 0.01), (hw, Hc, D - 0.01), (-hw, Hc, D - 0.01)], c)
            for sx in (-hw + 0.01, hw - 0.01):
                self.poly([(sx, Hc - 0.14, zn), (sx, Hc - 0.14, D), (sx, Hc, D), (sx, Hc, zn)], dk(c, 0.95))
            self.line((-hw, Hc - 0.14, D - 0.01), (hw, Hc - 0.14, D - 0.01), dk(c, 0.82), 1.2)

    def draw_floor(self, kind):
        rng, hw, D, zn = self.rng, self.hw, self.D, self.zn
        wood = self.sty["wood"]
        d = self.d
        if kind.startswith("planks") or kind == "herringbone":
            base = {"planks_light": lt(wood, 0.25), "planks_dark": dk(wood, 0.72)}.get(kind, wood)
            gap = dk(base, 0.78)
            self.fpoly([(-hw - 1, zn), (hw + 1, zn), (hw + 1, D + 0.5), (-hw - 1, D + 0.5)], base)
            if kind == "herringbone":
                c, h = 0.3, 0.1
                i = 0
                x = -hw - (rng.random() * c)
                while x < hw:
                    s = 1 if i % 2 else -1
                    z = zn - 1.0 - (i % 2) * h * 0.5
                    while z < D + 0.4:
                        q = [(x, z), (x + c, z + s * c * 0.9), (x + c, z + s * c * 0.9 + h), (x, z + h)]
                        self.fpoly(q, jit(rng, base, 0.07))
                        z += h
                    d.line([self.p(x, 0, zn), self.p(x, 0, D)], fill=gap, width=S)
                    x += c
                    i += 1
                return
            pw = rng.uniform(0.15, 0.21)
            L = rng.uniform(1.1, 1.8)
            x = -hw - rng.random() * pw
            while x < hw:
                z = zn - rng.uniform(0, L)
                while z < D:
                    z2 = z + L
                    a, b = max(z, zn), min(z2, D + 0.3)
                    if b > a:
                        self.fpoly([(x, a), (x + pw, a), (x + pw, b), (x, b)], jit(rng, base, 0.06))
                        if z > zn:
                            d.line([self.p(x, 0, z), self.p(x + pw, 0, z)], fill=gap, width=1)
                    z = z2
                d.line([self.p(x, 0, zn), self.p(x, 0, D)], fill=gap, width=S)
                x += pw
        else:
            base = {"terracotta": C("#c47a56"), "tiles_light": C("#e4e1db"), "tiles_large": C("#b9b6b0"),
                    "checker": C("#ece9e2"), "concrete": C("#b4b1ab")}[kind]
            t = {"terracotta": 0.28, "tiles_light": 0.3, "tiles_large": 0.6, "checker": 0.32, "concrete": 1.2}[kind]
            grout = dk(base, 0.86) if kind != "terracotta" else C("#e2cbb5")
            self.fpoly([(-hw - 1, zn), (hw + 1, zn), (hw + 1, D + 0.5), (-hw - 1, D + 0.5)], grout)
            j = 0.06 if kind == "terracotta" else 0.025
            g = 0.012 if kind != "concrete" else 0.004
            nx0 = int(math.floor(-hw / t)) - 1
            nz = int(math.ceil((D - zn) / t)) + 1
            for iz in range(nz):
                z1 = D - iz * t
                z0 = max(z1 - t, zn - 0.01)
                if z1 <= zn:
                    break
                for ix in range(nx0, -nx0 + 1):
                    x0 = ix * t
                    col = base
                    if kind == "checker":
                        col = C("#2f3236") if (ix + iz) % 2 else base
                    self.fpoly([(x0 + g, z0 + g), (x0 + t - g, z0 + g), (x0 + t - g, z1 - g), (x0 + g, z1 - g)], jit(rng, col, j))

    def door_side(self, side, z0, width=0.9, height=2.08, col=None):
        """A door in a side wall (side -1 left, +1 right)."""
        x = side * self.hw * 0.997
        col = col or WHITE
        fr = 0.07
        self.poly([(x, 0, z0 - fr), (x, 0, z0 + width + fr), (x, height + fr, z0 + width + fr), (x, height + fr, z0 - fr)], dk(WHITE, 0.95))
        self.poly([(x, 0, z0), (x, 0, z0 + width), (x, height, z0 + width), (x, height, z0)], dk(col, 0.9))
        for a, b in ((0.25, 1.0), (1.15, 1.9)):
            self.poly([(x, a, z0 + 0.15), (x, a, z0 + width - 0.15), (x, b, z0 + width - 0.15), (x, b, z0 + 0.15)], None,
                      outline=dk(col, 0.78), width=S)
        self.line((x, 1.0, z0 + 0.1), (x, 1.0, z0 + 0.22), self.sty["metal"], 2.5)

    def frame_side(self, side, z0, z1, y0, y1, art):
        x = side * self.hw * 0.995
        self.poly([(x, y0, z0), (x, y0, z1), (x, y1, z1), (x, y1, z0)], self.sty["metal"] if self.sty["name"] == "modern" else WHITE)
        m = 0.06
        self.poly([(x, y0 + m, z0 + m), (x, y0 + m, z1 - m), (x, y1 - m, z1 - m), (x, y1 - m, z0 + m)], art[0])
        self.poly([(x, y0 + m, z0 + m), (x, y0 + m, z1 - m), (x, (y0 + y1) / 2, z1 - m)], art[1])

    # ------------------------------------------------------------------------------------------------ the window
    def view(self):
        """What is seen through the windows, drawn once over the whole canvas: sky, town or trees, the horizon at eye
        level."""
        if getattr(self, "_view", None) is None:
            self._view = self._draw_view(W * S, H * S)
        return self._view

    def _draw_view(self, w, h):
        rng, sty = self.rng, self.sty
        hz = self.cy * S
        sky0, sky1 = self.sky
        im = Image.new("RGB", (w, h), sky1)
        if hz > 2:
            im.paste(gradient((w, int(hz)), sky0, sky1), (0, 0))
        d = ImageDraw.Draw(im)
        haze = mix(sky1, (120, 130, 150), 0.35) if not self.evening else mix(sky1, (40, 40, 70), 0.6)
        if not self.evening and rng.random() < 0.8:                                       # clouds
            for _ in range(rng.randint(2, 4)):
                cxl, cyl = rng.uniform(0, w), rng.uniform(0.1, 0.6) * hz
                for k in range(4):
                    r = rng.uniform(0.04, 0.09) * W * S * 0.3
                    ox = (k - 1.5) * r * 0.9
                    d.ellipse([cxl + ox - r, cyl - r * 0.6, cxl + ox + r, cyl + r * 0.5], fill=mix(sky1, (255, 255, 255), 0.75))
        unit = S * self.f / 60.0                                                               # pixels per metre, far away
        kind = sty["view"]
        ground = mix(haze, (90, 110, 80), 0.3)
        if hz < h:
            d.rectangle([0, max(hz, 0), w, h], fill=ground)
        x = -rng.uniform(0, 40)
        far = mix(haze, sky1, 0.35)
        while x < w:                                                                           # far skyline
            bw = rng.uniform(1.0, 3.0) * unit * 6
            bh = rng.uniform(0.3, 1.6) * unit * 6
            d.rectangle([x, hz - bh, x + bw, hz + 2], fill=far)
            x += bw + rng.uniform(0, 1) * unit * 2
        if kind == "trees":
            for layer, (col, sz) in enumerate(((C("#7f9d6e"), 0.8), (C("#5f8456"), 1.2), (C("#4c7046"), 1.8))):
                col = mix(col, haze, 0.25 - layer * 0.1) if not self.evening else dk(col, 0.45)
                x = -rng.uniform(0, 30)
                while x < w + 40:
                    r = rng.uniform(0.6, 1.0) * sz * unit * 5
                    yb = hz + layer * unit * 3
                    d.ellipse([x - r, yb - 1.6 * r, x + r, yb + 0.3 * r], fill=col)
                    d.ellipse([x - r * 0.6, yb - 2.1 * r, x + r * 0.7, yb - 0.6 * r], fill=lt(col, 0.08))
                    x += r * rng.uniform(1.1, 1.6)
            if hz + unit * 8 < h:
                d.rectangle([0, hz + unit * 8, w, h], fill=dk(C("#6f8f5a"), 0.5 if self.evening else 1))
        else:
            roofs = kind == "roofs"
            stone = [C("#e6dccb"), C("#efe6d6"), C("#d9cfbf"), C("#cdbfae"), C("#d6c6b5"), C("#b9b2a8")]
            x = -rng.uniform(0, 80)
            while x < w:                                                                       # nearer buildings
                bw = rng.uniform(5, 10) * unit * 2.5
                bh = rng.uniform(0.5, 2.6) * unit * 9
                col = mix(rng.choice(stone), haze, 0.25)
                if self.evening:
                    col = dk(col, 0.42)
                yt = hz - bh
                d.rectangle([x, yt, x + bw, h], fill=col)
                d.rectangle([x + bw * 0.82, yt, x + bw, h], fill=dk(col, 0.88))
                if roofs:
                    rc = mix(C("#8e9aa6"), haze, 0.2) if not self.evening else C("#2c3346")
                    rh = unit * 4
                    d.polygon([(x - unit, yt), (x + bw + unit, yt), (x + bw - unit * 1.5, yt - rh), (x + unit * 1.5, yt - rh)], fill=rc)
                    for k in range(rng.randint(1, 3)):
                        cx = x + rng.uniform(0.15, 0.85) * bw
                        d.rectangle([cx - unit * 0.9, yt - rh - unit * 2.2, cx + unit * 0.9, yt - rh + 1], fill=mix(C("#b96f52"), haze, 0.3))
                ww = unit * 1.2
                rows = int(bh / (unit * 3.2))
                cols = max(1, int(bw / (unit * 3)))
                for r in range(rows):
                    for c in range(cols):
                        wx = x + (c + 0.35) * bw / cols
                        wy = yt + unit * 1.2 + r * unit * 3.2
                        lit = self.evening and rng.random() < 0.45
                        d.rectangle([wx, wy, wx + ww, wy + unit * 1.8], fill=C("#ffd58a") if lit else dk(col, 0.7))
                x += bw + rng.uniform(0, 0.4) * unit * 3
            if rng.random() < 0.6:                                                             # trees in the street
                tc = C("#5f8456") if not self.evening else C("#2a3a2c")
                x = -rng.uniform(0, 60)
                ytop = h * 0.92 if h - hz > unit * 18 else hz + unit * 10
                while x < w + 30:
                    r = rng.uniform(5, 8) * unit
                    d.ellipse([x - r, ytop - 2.6 * r, x + r, ytop - 0.6 * r], fill=tc)
                    d.ellipse([x - r * 0.5, ytop - 3.1 * r, x + r * 0.8, ytop - 1.4 * r], fill=lt(tc, 0.1))
                    x += r * rng.uniform(1.8, 3.2)
        return im

    def window(self, x0, x1, y0, y1, shape=None, curtains=True, light=True, sill=True, radiator=False, frame=None):
        """A window in the back wall, from x0 to x1 and y0 to y1 (metres), with its reveal, the view, the sunlight it
        lets onto the floor and curtains."""
        sty, rng, D = self.sty, self.rng, self.D
        shape = shape or "wide"
        t = 0.22
        frame = frame or sty["frame"]
        arch = shape == "arched"

        def outline(z):
            pts = [(x1, y0), (x0, y0)]
            if arch:
                r = (x1 - x0) / 2
                yc = y1 - r
                pts += [(x0, yc)] + [((x0 + x1) / 2 - r * math.cos(math.pi * k / 16), yc + r * math.sin(math.pi * k / 16)) for k in range(1, 16)] + [(x1, yc)]
            else:
                pts += [(x0, y1), (x1, y1)]
            return [self.p(x, y, z) for x, y in pts]
        outer, inner = outline(D), outline(D + t)
        # the reveal: the outer opening in the wall shade, the inner faces lit a little differently
        self.d.polygon(outer, fill=dk(self.back, 0.86))
        if not arch:
            self.d.polygon([self.p(x0, y1, D), self.p(x1, y1, D), self.p(x1, y1, D + t), self.p(x0, y1, D + t)], fill=dk(self.back, 0.78))
        side = x0 if self.p(x0, 0, D)[0] > self.p(x0, 0, D + t)[0] else x1
        self.d.polygon([self.p(side, y0, D), self.p(side, y1, D), self.p(side, y1, D + t), self.p(side, y0, D + t)], fill=dk(self.back, 0.93))
        self.d.polygon([self.p(x0, y0, D), self.p(x1, y0, D), self.p(x1, y0, D + t), self.p(x0, y0, D + t)], fill=lt(self.back, 0.3))
        xs, ys = [p[0] for p in inner], [p[1] for p in inner]
        bx0, by0, bx1, by1 = int(min(xs)), int(min(ys)), int(max(xs)) + 1, int(max(ys)) + 1
        v = self.view().crop((bx0, by0, bx1, by1))
        m = Image.new("L", v.size, 0)
        ImageDraw.Draw(m).polygon([(x - bx0, y - by0) for x, y in inner], fill=255)
        self.im.paste(v, (bx0, by0), m)
        # frame and glazing bars
        z = D + t
        col = frame
        lw = max(2, int(self.px(0.055, z)))
        self.d.line(inner + [inner[0]], fill=col, width=lw, joint="curve")
        leaves = 1 if x1 - x0 < 0.8 else 2 if x1 - x0 < 1.7 else 3
        for k in range(1, leaves):
            xm = x0 + (x1 - x0) * k / leaves
            self.d.line([self.p(xm, y0, z), self.p(xm, y1 if not arch else y1 - (x1 - x0) / 2 * 0.2, z)], fill=col, width=int(lw * 1.4))
        if shape in ("french_tall", "arched") or (shape == "french" and sty["classic"]):
            for yy in [y0 + (y1 - y0) * k / 4 for k in (1, 2, 3)]:
                if arch and yy > y1 - (x1 - x0) / 2:
                    continue
                self.d.line([self.p(x0, yy, z), self.p(x1, yy, z)], fill=col, width=max(1, lw // 2))
        elif shape == "wide" and y1 - y0 > 1.2:
            yy = y1 - 0.45
            self.d.line([self.p(x0, yy, z), self.p(x1, yy, z)], fill=col, width=lw)
        if y0 < 0.3:                                                                      # a railing outside
            ry = 0.95
            rc = sty["metal"]
            self.d.line([self.p(x0, ry, z + 0.05), self.p(x1, ry, z + 0.05)], fill=rc, width=max(2, lw // 2))
            n = int((x1 - x0) / 0.11)
            for k in range(n + 1):
                xx = x0 + (x1 - x0) * k / max(1, n)
                self.d.line([self.p(xx, y0, z + 0.05), self.p(xx, ry, z + 0.05)], fill=rc, width=max(1, lw // 4))
        for k in range(2):                                                                # reflections on the glass
            a = x0 + (x1 - x0) * rng.uniform(0.1, 0.6)
            wdt = (x1 - x0) * rng.uniform(0.05, 0.14)
            self.tint([self.p(a, y1, z), self.p(a + wdt, y1, z), self.p(a + wdt - 0.5, y0, z), self.p(a - 0.5, y0, z)],
                      (255, 255, 255), 28)
        if sill and y0 > 0.3:
            self.poly([(x0 - 0.06, y0, D - 0.06), (x1 + 0.06, y0, D - 0.06), (x1 + 0.06, y0, D), (x0 - 0.06, y0, D)], lt(self.back, 0.55))
            self.rect(x0 - 0.06, y0 - 0.04, x1 + 0.06, y0, D - 0.06, dk(lt(self.back, 0.5), 0.9))
        # sunlight on the floor: the opening projected along the sun's rays, the glazing bars as darker strips
        if light and self.elev:
            k = 1 / math.tan(math.radians(self.elev))
            lx = self.lx

            def onfloor(x, y):
                return (x + lx * y * k, D - y * k)
            ytop = y1 if not arch else y1 - (x1 - x0) * 0.2
            quad = [onfloor(x0, y0), onfloor(x1, y0), onfloor(x1, ytop), onfloor(x0, ytop)]
            for ax, val, below in ((0, -self.hw, False), (0, self.hw, True), (1, self.D, True), (1, self.zn, False)):
                quad = clip(quad, ax, val, below) if quad else quad
            if len(quad) >= 3:
                strength = {"day": 120, "morning": 135, "golden": 150}[sty["time"]]
                self.mask_poly(self.ld, [(x, 0, z) for x, z in quad], strength)
                for kk in range(1, leaves):
                    xm = x0 + (x1 - x0) * kk / leaves
                    a, b = onfloor(xm, y0), onfloor(xm, ytop)
                    pa, pb = self.p(a[0], 0, a[1]), self.p(b[0], 0, b[1])
                    self.ld.line([(pa[0] / M, pa[1] / M), (pb[0] / M, pb[1] / M)], fill=0, width=3)
            gx = [self.p(x0 - 0.8, y1 + 0.3, D), self.p(x1 + 0.8, 0, D)]                # glow around the window
            self.ld.ellipse([gx[0][0] / M, gx[0][1] / M, gx[1][0] / M, gx[1][1] / M], fill=22)
        if radiator:
            rw = min(x1 - x0 - 0.1, 1.1)
            rx = (x0 + x1) / 2 - rw / 2
            self.radiator(rx, rx + rw, min(y0 - 0.12, 0.72))
        if curtains:
            self.curtains(x0, x1, y0, y1)

    def curtains(self, x0, x1, y0, y1):
        sty, rng, D = self.sty, self.rng, self.D
        col = sty["fabrics"][3] if sty["name"] != "nordic" else lt(sty["fabrics"][1], 0.35)
        top = min(self.Hc - 0.08, y1 + 0.3)
        bottom = 0.02 if rng.random() < 0.7 or y0 < 0.4 else y0 - 0.15
        z = D - 0.07
        self.line((x0 - 0.55, top + 0.03, z), (x1 + 0.55, top + 0.03, z), sty["metal"], 2)
        for a in (x0 - 0.5, x1 + 0.12):
            wdt = 0.4
            n = 5
            for k in range(n):
                xa, xb = a + wdt * k / n, a + wdt * (k + 1) / n
                self.poly([(xa, bottom, z), (xb, bottom, z), (xb, top, z), (xa, top, z)], dk(col, 0.86 if k % 2 else 1.0))
            self.mask_poly(self.sd, [(a + wdt + 0.02, bottom, D), (a + wdt + 0.07, bottom, D), (a + wdt + 0.07, top, D), (a + wdt + 0.02, top, D)], 60)

    def radiator(self, x0, x1, y1):
        col = WHITE if self.sty["name"] != "modern" else C("#d4d6d6")
        z0, z1 = self.D - 0.12, self.D - 0.03

        def draw():
            self.box(x0, x1, 0.14, y1, z0, z1, col)
            n = int((x1 - x0) / 0.06)
            for k in range(1, n):
                x = x0 + (x1 - x0) * k / n
                self.line((x, 0.18, z0), (x, y1 - 0.04, z0), dk(col, 0.86), 1.2)
        self.put(z0, draw)

    # ------------------------------------------------------------------------------------------------ furniture
    def box(self, x0, x1, y0, y1, z0, z1, col, top=None, r=0, edge=True):
        """A box seen from the camera: its front, the top or the bottom, the side facing the camera."""
        P = self.p
        if y1 < self.eye:
            self.d.polygon([P(x0, y1, z0), P(x1, y1, z0), P(x1, y1, z1), P(x0, y1, z1)], fill=top or lt(col, 0.16))
        elif y0 > self.eye:
            self.d.polygon([P(x0, y0, z0), P(x1, y0, z0), P(x1, y0, z1), P(x0, y0, z1)], fill=dk(col, 0.68))
        if x0 > self.ex:
            self.d.polygon([P(x0, y0, z0), P(x0, y0, z1), P(x0, y1, z1), P(x0, y1, z0)], fill=dk(col, 0.8))
        if x1 < self.ex:
            self.d.polygon([P(x1, y0, z0), P(x1, y0, z1), P(x1, y1, z1), P(x1, y1, z0)], fill=dk(col, 0.74))
        a, b = P(x0, y1, z0), P(x1, y0, z0)
        if r:
            self.d.rounded_rectangle([a, b], radius=max(1, min(r * S, (b[1] - a[1]) / 2.1, (b[0] - a[0]) / 2.1)), fill=col)
        else:
            self.d.rectangle([a, b], fill=col)
        if edge and y1 < self.eye and not r:
            self.d.line([a, (b[0], a[1])], fill=lt(col, 0.3), width=S)

    def legs(self, x0, x1, z0, z1, h, col, t=0.04):
        for x, z in ((x0, z1), (x1 - t, z1), (x0, z0), (x1 - t, z0)):
            self.box(x, x + t, 0, h, z, z + t, col, edge=False)

    def sofa(self, xc, length, zb, col, depth=0.92):
        x0, x1 = xc - length / 2, xc + length / 2
        z1, z0 = zb, zb - depth
        wood = dk(self.sty["wood"], 0.7)

        def draw():
            self.legs(x0 + 0.08, x1 - 0.08, z0 + 0.06, z1 - 0.1, 0.12, wood)
            self.box(x0 + 0.05, x1 - 0.05, 0.42, 0.86, z1 - 0.28, z1 - 0.05, dk(col, 0.92), r=6)          # back
            self.box(x0 + 0.15, x1 - 0.15, 0.12, 0.42, z0 + 0.02, z1 - 0.1, dk(col, 0.95))                 # base
            n = 2 if length < 2.1 else 3
            cw = (length - 0.32) / n
            for k in range(n):                                                                           # back cushions
                a = x0 + 0.16 + k * cw
                self.box(a + 0.02, a + cw - 0.02, 0.5, 0.8, z1 - 0.33, z1 - 0.2, lt(col, 0.06), r=8)
            for k in range(n):                                                                           # seat cushions
                a = x0 + 0.16 + k * cw
                self.box(a + 0.01, a + cw - 0.01, 0.36, 0.5, z0 + 0.04, z1 - 0.3, col, top=lt(col, 0.2), r=4)
            for k, pc in enumerate((self.sty["fabrics"][1], self.sty["fabrics"][2])):                    # pillows
                a = x0 + 0.22 if k == 0 else x1 - 0.65
                self.box(a + 0.05, a + 0.43, 0.48, 0.8, z1 - 0.44, z1 - 0.38, pc, r=7)
            for a in (x0, x1 - 0.17):                                                                    # arms
                self.box(a, a + 0.17, 0.12, 0.62, z0, z1 - 0.05, dk(col, 0.97), top=lt(col, 0.12), r=5)
        self.put(z0, draw, (x0, x1, z0, z1), 120)

    def sofa_side(self, xb, dirn, zc, length, col, arm_col=None):
        """A sofa (or an armchair, when short) with its back at x = xb, the seat towards dirn (+1: to the right)."""
        def X(a, b):
            return (min(xb + dirn * a, xb + dirn * b), max(xb + dirn * a, xb + dirn * b))
        z0, z1 = zc - length / 2, zc + length / 2
        wood = dk(self.sty["wood"], 0.7)
        n = 1 if length < 1.3 else 2 if length < 2.1 else 3
        cw = (length - 0.34) / n

        def draw():
            for zz in (z1 - 0.12, z0 + 0.08):
                for xx in X(0.1, 0.8):
                    self.box(xx - 0.02, xx + 0.02, 0, 0.12, zz - 0.02, zz + 0.02, wood, edge=False)
            self.box(*X(0.05, 0.28), 0.42, 0.86, z0 + 0.05, z1 - 0.05, dk(col, 0.92), r=6)
            self.box(*X(0.1, 0.85), 0.12, 0.42, z0 + 0.1, z1 - 0.1, dk(col, 0.95))
            self.box(*X(0.12, 0.85), 0.17, 0.62, z1 - 0.17, z1, arm_col or dk(col, 0.97), top=lt(col, 0.12), r=5)
            for k in reversed(range(n)):
                a = z0 + 0.17 + k * cw
                self.box(*X(0.24, 0.36), 0.5, 0.8, a + 0.02, a + cw - 0.02, lt(col, 0.06), r=8)
                self.box(*X(0.3, 0.88), 0.36, 0.5, a + 0.01, a + cw - 0.01, col, top=lt(col, 0.2), r=4)
            if n > 1:
                self.box(*X(0.3, 0.38), 0.48, 0.8, z1 - 0.65, z1 - 0.25, self.sty["fabrics"][1], r=7)
                self.box(*X(0.3, 0.38), 0.48, 0.8, z0 + 0.25, z0 + 0.65, self.sty["fabrics"][2], r=7)
            self.box(*X(0.12, 0.85), 0.17, 0.62, z0, z0 + 0.17, arm_col or dk(col, 0.97), top=lt(col, 0.12), r=5)
        xa, xbb = X(0, 0.9)
        self.put(z0, draw, (xa, xbb, z0, z1), 120)

    def coffee_table(self, xc, zc, w=1.0, dep=0.55, round_=False):
        wood, rng = self.sty["wood"], self.rng
        x0, x1, z0, z1 = xc - w / 2, xc + w / 2, zc - dep / 2, zc + dep / 2
        h = 0.4
        bx = xc + rng.uniform(-0.25, 0.05)

        def draw():
            if round_:
                c = dk(wood, 0.85)
                self.box(xc - 0.05, xc + 0.05, 0, h, zc - 0.05, zc + 0.05, dk(c, 0.7), edge=False)
                pts = ellipse_pts(xc, zc, w / 2, dep / 2)
                self.d.polygon([self.p(x, h - 0.04, z) for x, z in pts], fill=dk(c, 0.75))
                self.d.polygon([self.p(x, h, z) for x, z in pts], fill=lt(c, 0.1))
            else:
                self.legs(x0 + 0.03, x1 - 0.03, z0 + 0.03, z1 - 0.07, h - 0.04, dk(wood, 0.6))
                self.box(x0, x1, h - 0.04, h, z0, z1, wood)
            self.box(bx, bx + 0.26, h, h + 0.05, zc - 0.08, zc + 0.1, self.sty["fabrics"][0], edge=False)    # books
            self.box(bx + 0.02, bx + 0.22, h + 0.05, h + 0.08, zc - 0.06, zc + 0.08, lt(self.sty["fabrics"][3], 0.3), edge=False)
            vx = xc + 0.25
            self.box(vx, vx + 0.1, h, h + 0.16, zc - 0.03, zc + 0.03, lt(self.sty["fabrics"][2], 0.2), r=3)
        self.put(z0, draw, (x0, x1, z0, z1), 80)

    def rug(self, x0, x1, z0, z1, col, pattern):
        c2 = lt(col, 0.45)
        self.fpoly([(x0, z0), (x1, z0), (x1, z1), (x0, z1)], col, y=0.005)
        m = 0.1
        if pattern == "border":
            self.fpoly([(x0 + m, z0 + m), (x1 - m, z0 + m), (x1 - m, z1 - m), (x0 + m, z1 - m)], c2, y=0.005)
            m2 = 0.17
            self.fpoly([(x0 + m2, z0 + m2), (x1 - m2, z0 + m2), (x1 - m2, z1 - m2), (x0 + m2, z1 - m2)], lt(col, 0.2), y=0.005)
        elif pattern == "stripes":
            n = 7
            for k in range(0, n, 2):
                a, b = x0 + (x1 - x0) * k / n, x0 + (x1 - x0) * (k + 1) / n
                self.fpoly([(a, z0), (b, z0), (b, z1), (a, z1)], c2, y=0.005)
        elif pattern == "diamonds":
            self.fpoly([(x0 + m, z0 + m), (x1 - m, z0 + m), (x1 - m, z1 - m), (x0 + m, z1 - m)], c2, y=0.005)
            n = 4
            for k in range(n):
                a, b = x0 + m + (x1 - x0 - 2 * m) * k / n, x0 + m + (x1 - x0 - 2 * m) * (k + 1) / n
                zm = (z0 + z1) / 2
                hz = (z1 - z0) / 2 - m - 0.05
                self.fpoly([((a + b) / 2, zm - hz), (b - 0.02, zm), ((a + b) / 2, zm + hz), (a + 0.02, zm)], col, y=0.005)

    def round_rug(self, xc, zc, r, col):
        self.fpoly(ellipse_pts(xc, zc, r, r * 0.95, 40), col, y=0.005)
        self.fpoly(ellipse_pts(xc, zc, r * 0.78, r * 0.74, 40), lt(col, 0.3), y=0.005)

    def frame(self, x0, x1, y0, y1, z=None, art=None):
        """A picture on the back wall."""
        z = z or self.D - 0.02
        rng, sty = self.rng, self.sty
        fc = sty["metal"] if sty["name"] in ("modern", "nordic") and rng.random() < 0.6 else (C("#b08d57") if sty["classic"] else WHITE)
        self.mask_poly(self.sd, [(x0 + 0.03, y0 - 0.04, z), (x1 + 0.04, y0 - 0.04, z), (x1 + 0.04, y1 - 0.03, z), (x0 + 0.03, y1 - 0.03, z)], 70)
        self.rect(x0, y0, x1, y1, z, fc)
        m = 0.035
        mat = 0.06 if rng.random() < 0.6 else 0
        self.rect(x0 + m, y0 + m, x1 - m, y1 - m, z, WHITE)
        a0, a1, b0, b1 = x0 + m + mat, x1 - m - mat, y0 + m + mat, y1 - m - mat
        fab = sty["fabrics"]
        art = art if art is not None else rng.randrange(5)
        bg = lt(rng.choice(fab), 0.7)
        self.rect(a0, b0, a1, b1, z, bg)

        def P(u, v):
            return self.p(a0 + (a1 - a0) * u, b0 + (b1 - b0) * v, z)
        if art == 0:                                                                       # hills and a sun
            sx, sy = P(0.68, 0.7)
            r = self.px((a1 - a0) * 0.13, z)
            self.d.ellipse([sx - r, sy - r, sx + r, sy + r], fill=lt(fab[1], 0.15))
            self.d.polygon([P(0, 0), P(0, 0.45), P(0.35, 0.62), P(0.7, 0.35), P(1, 0.5), P(1, 0)], fill=fab[0])
            self.d.polygon([P(0, 0), P(0, 0.25), P(0.5, 0.38), P(1, 0.2), P(1, 0)], fill=dk(fab[0], 0.75))
        elif art == 1:                                                                     # blocks
            self.d.rectangle([P(0.12, 0.85), P(0.55, 0.35)], fill=fab[0])
            self.d.rectangle([P(0.45, 0.6), P(0.88, 0.12)], fill=fab[2])
        elif art == 2:                                                                     # circles
            for (u, v, rr, c) in ((0.38, 0.55, 0.28, fab[0]), (0.62, 0.42, 0.22, fab[2])):
                cx, cy = P(u, v)
                r = self.px((a1 - a0) * rr, z)
                self.d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=c)
        elif art == 3:                                                                     # a leaf
            self.d.polygon([P(0.5, 0.08), P(0.78, 0.45), P(0.5, 0.92), P(0.22, 0.45)], fill=C("#6f8f5e"))
            self.d.line([P(0.5, 0.08), P(0.5, 0.92)], fill=lt(C("#6f8f5e"), 0.4), width=S)
        else:                                                                              # stripes
            for k in range(4):
                self.d.rectangle([P(0.1 + k * 0.21, 0.88), P(0.22 + k * 0.21, 0.12)], fill=fab[k % 3])

    def shelf(self, x0, x1, y, z=None, books=True):
        z = z or self.D
        wood = self.sty["wood"]
        if books:
            x = x0 + 0.05
            while x < x1 - 0.2:
                if self.rng.random() < 0.18:
                    x += self.rng.uniform(0.08, 0.2)
                    continue
                bw = self.rng.uniform(0.025, 0.05)
                bh = self.rng.uniform(0.17, 0.27)
                c = self.rng.choice(self.sty["fabrics"] + [WHITE, C("#3a3a3a")])
                self.box(x, x + bw, y + 0.03, y + 0.03 + bh, z - 0.2, z - 0.03, jit(self.rng, c, 0.1), edge=False)
                x += bw + 0.004
            if self.rng.random() < 0.7:
                self.plant_small(x1 - 0.14, y + 0.03, z - 0.12)
        self.box(x0, x1, y, y + 0.03, z - 0.24, z, wood)

    def plant_small(self, x, y, z):
        pot = lt(self.sty["fabrics"][1], 0.3)
        self.box(x - 0.06, x + 0.06, y, y + 0.1, z - 0.06, z + 0.06, pot, edge=False)
        cx, cy = self.p(x, y + 0.16, z)
        r = self.px(0.1, z)
        g = C("#6c9a5c")
        self.d.ellipse([cx - r, cy - r * 0.8, cx + r, cy + r * 0.6], fill=g)
        self.d.ellipse([cx - r * 0.5, cy - r * 1.1, cx + r * 0.6, cy], fill=lt(g, 0.15))

    def plant(self, x, z, h=None):
        rng = self.rng
        h = h or rng.uniform(0.9, 1.5)
        pot = rng.choice([C("#e8e2d6"), C("#c8774f"), C("#3c3d40"), lt(self.sty["fabrics"][1], 0.2)])
        greens = [C("#4f7d48"), C("#6a9a58"), C("#3f6a3d"), C("#7aa865")]
        seed = rng.getrandbits(32)

        def draw():
            r2 = random.Random(seed)
            self.box(x - 0.15, x + 0.15, 0, 0.32, z - 0.15, z + 0.15, pot, r=3)
            self.box(x - 0.165, x + 0.165, 0.3, 0.35, z - 0.165, z + 0.165, dk(pot, 0.92))
            stem = self.p(x, 0.35, z)
            for k in range(14):
                a = r2.uniform(-1.0, 1.0)
                yy = 0.45 + (h - 0.4) * r2.uniform(0.2, 1.0)
                xx = x + a * 0.35 * (yy / h)
                cx, cy = self.p(xx, yy, z)
                rr = self.px(r2.uniform(0.09, 0.15), z)
                g = r2.choice(greens)
                self.d.line([stem, (cx, cy)], fill=dk(g, 0.7), width=S)
                ang = r2.uniform(0, math.pi)
                dx, dy = math.cos(ang) * rr, math.sin(ang) * rr * 0.55
                self.d.polygon([(cx - dx, cy - dy), (cx + dy * 0.6, cy - rr * 0.35), (cx + dx, cy + dy), (cx - dy * 0.6, cy + rr * 0.35)], fill=g)
        self.put(z - 0.15, draw, (x - 0.17, x + 0.17, z - 0.17, z + 0.17), 120)

    def floor_lamp(self, x, z):
        metal, shade = self.sty["metal"], lt(self.sty["fabrics"][1], 0.55)

        def draw():
            self.box(x - 0.14, x + 0.14, 0, 0.03, z - 0.14, z + 0.14, metal, edge=False)
            self.line((x, 0.03, z), (x, 1.45, z), metal, 1.6)
            a, b = self.p(x - 0.17, 1.65, z), self.p(x + 0.17, 1.65, z)
            c, e = self.p(x + 0.24, 1.38, z), self.p(x - 0.24, 1.38, z)
            self.d.polygon([a, b, c, e], fill=shade if not self.evening else C("#fff2cf"))
        self.put(z - 0.14, draw, (x - 0.15, x + 0.15, z - 0.15, z + 0.15), 70)
        self.lamp_glow(x, 1.5, z, 1.0)

    def table_lamp(self, x, y, z):
        shade = lt(self.sty["fabrics"][2], 0.5)
        self.box(x - 0.05, x + 0.05, y, y + 0.22, z - 0.05, z + 0.05, dk(self.sty["fabrics"][0], 0.9), r=3)
        a, b = self.p(x - 0.1, y + 0.4, z), self.p(x + 0.1, y + 0.4, z)
        c, e = self.p(x + 0.15, y + 0.2, z), self.p(x - 0.15, y + 0.2, z)
        self.d.polygon([a, b, c, e], fill=shade if not self.evening else C("#fff2cf"))

    def pendant(self, x, z, y=None, kind=None):
        y = y or self.Hc - 0.75
        kind = kind if kind is not None else self.rng.randrange(3)
        col = {0: self.sty["metal"], 1: lt(self.sty["fabrics"][1], 0.4), 2: C("#e9e4d8")}[kind]

        def draw():
            self.line((x, self.Hc, z), (x, y + 0.2, z), self.sty["metal"], 1.0)
            cx, cy = self.p(x, y + 0.2, z)
            r = self.px(0.22, z)
            if kind == 2:
                r *= 0.9
                self.d.ellipse([cx - r, cy, cx + r, cy + 2 * r], fill=col if not self.evening else C("#fff4d6"))
            else:
                self.d.chord([cx - r, cy, cx + r, cy + 1.3 * r], 180, 360, fill=col)
                self.d.rectangle([cx - r, cy + 0.62 * r, cx + r, cy + 0.68 * r], fill=dk(col, 0.8))
        self.put(0.01, draw)
        self.lamp_glow(x, y + 0.1, z, 1.2)

    def lamp_glow(self, x, y, z, size):
        if not self.evening:
            return
        cx, cy = self.p(x, y, z)
        r = self.px(size, z)
        for k, v in ((1.0, 50), (0.6, 90), (0.3, 140)):
            rr = r * k
            self.gd.ellipse([(cx - rr) / M, (cy - rr) / M, (cx + rr) / M, (cy + rr) / M], fill=v)
        fx, fy = self.p(x, 0, z + 0.2)
        rr = r * 1.4
        self.gd.ellipse([(fx - rr) / M, (fy - rr * 0.25) / M, (fx + rr) / M, (fy + rr * 0.25) / M], fill=45)

    def cabinet(self, x0, x1, y0, y1, z0, z1, col, doors=2, handles=True, drawers=0):
        def draw():
            self.box(x0, x1, y0, y1, z0, z1, col)
            for k in range(1, doors):
                x = x0 + (x1 - x0) * k / doors
                self.line((x, y0 + 0.01, z0), (x, y1 - 0.01, z0), dk(col, 0.8), 1.0)
            for k in range(1, drawers + 1):
                y = y1 - (y1 - y0) * k / (drawers + 1)
                self.line((x0 + 0.01, y, z0), (x1 - 0.01, y, z0), dk(col, 0.8), 1.0)
            if handles:
                for k in range(doors):
                    x = x0 + (x1 - x0) * (k + 0.5) / doors
                    hy = y1 - 0.08 if y1 < 1.2 else y0 + 0.12
                    self.line((x - 0.05, hy, z0 - 0.01), (x + 0.05, hy, z0 - 0.01), self.sty["metal"], 1.6)
        self.put(z0, draw, (x0, x1, z0, z1) if y0 < 0.3 else None, 110)

    def chair(self, x, z, back_far=True, col=None):
        col = col or self.sty["wood"]
        seat = self.sty["fabrics"][1] if self.rng.random() < 0.5 else col
        w = 0.44

        def draw():
            if back_far:
                self.box(x - w / 2, x + w / 2, 0.47, 0.9, z + w / 2 - 0.04, z + w / 2, dk(col, 0.9), r=3)
                self.legs(x - w / 2, x + w / 2, z - w / 2, z + w / 2 - 0.04, 0.45, dk(col, 0.75), 0.035)
                self.box(x - w / 2, x + w / 2, 0.42, 0.47, z - w / 2, z + w / 2 - 0.04, seat)
            else:
                self.legs(x - w / 2, x + w / 2, z - w / 2, z + w / 2 - 0.04, 0.45, dk(col, 0.75), 0.035)
                self.box(x - w / 2, x + w / 2, 0.42, 0.47, z - w / 2 + 0.04, z + w / 2, seat)
                self.box(x - w / 2, x + w / 2, 0.47, 0.9, z - w / 2, z - w / 2 + 0.04, dk(col, 0.95), r=3)
        self.put(z - 0.22, draw, (x - 0.24, x + 0.24, z - 0.24, z + 0.24), 90)

    def dining_table(self, xc, zc, w, dep):
        wood = self.sty["wood"]
        x0, x1, z0, z1 = xc - w / 2, xc + w / 2, zc - dep / 2, zc + dep / 2

        def draw():
            self.legs(x0 + 0.06, x1 - 0.06, z0 + 0.06, z1 - 0.1, 0.72, dk(wood, 0.75), 0.06)
            self.box(x0, x1, 0.72, 0.76, z0, z1, wood)
            for dx, dz in ((-w / 3, -dep / 4), (w / 3, dep / 6)):
                pts = ellipse_pts(xc + dx, zc + dz, 0.13, 0.13, 20)
                self.d.polygon([self.p(x, 0.765, z) for x, z in pts], fill=WHITE)
            self.box(xc - 0.08, xc + 0.08, 0.76, 0.98, zc - 0.08, zc + 0.08, lt(self.sty["fabrics"][2], 0.25), r=6)
            cx, cy = self.p(xc, 1.02, zc)
            r = self.px(0.12, zc)
            self.d.ellipse([cx - r, cy - r, cx + r, cy + r * 0.7], fill=C("#7aa865"))
        self.put(z0 - 0.05, draw, (x0, x1, z0, z1), 70)

    def bed(self, xc, w, zb, length=2.05):
        sty = self.sty
        x0, x1, z1, z0 = xc - w / 2, xc + w / 2, zb, zb - length
        sheet = WHITE if sty["name"] != "warm" else C("#f6efe4")
        duvet = sty["fabrics"][0] if sty["name"] in ("warm", "modern", "classic") else lt(sty["fabrics"][0], 0.15)
        head = dk(sty["fabrics"][3], 0.85) if self.rng.random() < 0.6 else sty["wood"]

        def draw():
            self.box(x0 - 0.05, x1 + 0.05, 0.1, 1.15, z1 - 0.1, z1, head, r=10)                        # headboard
            self.box(x0, x1, 0.08, 0.34, z0, z1 - 0.1, dk(sty["wood"], 0.8))                           # frame
            self.box(x0 + 0.02, x1 - 0.02, 0.34, 0.56, z0 + 0.02, z1 - 0.1, sheet, r=4)                 # mattress
            for k in range(2):                                                                         # pillows
                a = x0 + 0.1 + k * (w - 0.2) / 2
                self.box(a + 0.03, a + (w - 0.2) / 2 - 0.03, 0.56, 0.76, z1 - 0.36, z1 - 0.26, WHITE, r=8)
            self.box(x0 + 0.25, x0 + 0.65, 0.56, 0.72, z1 - 0.5, z1 - 0.44, sty["fabrics"][2], r=6)
            self.box(x0 - 0.03, x1 + 0.03, 0.3, 0.62, z0 - 0.02, z1 - 0.55, duvet, top=lt(duvet, 0.18), r=5)    # duvet
            self.box(x0 - 0.04, x1 + 0.04, 0.3, 0.64, z0 - 0.03, z0 + 0.45, sty["fabrics"][1], top=lt(sty["fabrics"][1], 0.15), r=4)
        self.put(z0, draw, (x0, x1, z0, z1), 120)

    def wardrobe(self, side, z0, z1, col=None):
        hw = self.hw
        col = col or (WHITE if self.sty["name"] in ("nordic", "classic") else lt(self.sty["wood"], 0.1))
        xa, xb = (-hw, -hw + 0.6) if side < 0 else (hw - 0.6, hw)
        h = min(2.3, self.Hc - 0.15)

        def draw():
            self.box(xa, xb, 0, h, z0, z1, col)
            face = xb if side < 0 else xa
            n = max(2, int((z1 - z0) / 0.5))
            for k in range(1, n):
                z = z0 + (z1 - z0) * k / n
                self.line((face, 0.05, z), (face, h - 0.05, z), dk(col, 0.72), 1.0)
            for k in range(n):
                z = z0 + (z1 - z0) * (k + 0.5) / n + (0.18 if k % 2 == 0 else -0.18) * (z1 - z0) / n
                self.line((face, 1.0, z), (face, 1.25, z), self.sty["metal"], 1.8)
        self.put(z0, draw, (xa, xb, z0, z1), 110)

    def tv_unit(self, side, z0, z1):
        hw = self.hw
        xa, xb = (-hw, -hw + 0.42) if side < 0 else (hw - 0.42, hw)
        col = dk(self.sty["wood"], 0.9) if self.sty["name"] != "nordic" else WHITE
        self.cabinet(xa, xb, 0.12, 0.52, z0, z1, col, doors=1, handles=False)
        x = (-hw + 0.03) if side < 0 else (hw - 0.03)
        zc = (z0 + z1) / 2
        q = [(x, 0.95, zc - 0.62), (x, 0.95, zc + 0.62), (x, 1.66, zc + 0.62), (x, 1.66, zc - 0.62)]
        self.poly(q, C("#1e2124"))
        self.poly([(x, 0.98, zc - 0.58), (x, 0.98, zc + 0.58), (x, 1.63, zc + 0.58)], C("#2a2f35"))

    def bookcase_back(self, x0, x1, y1=None):
        """A tall open bookcase against the back wall."""
        y1 = y1 or min(2.2, self.Hc - 0.2)
        wood = self.sty["wood"] if self.sty["name"] != "nordic" else WHITE
        z1, z0 = self.D, self.D - 0.32

        def draw():
            self.box(x0, x1, 0, y1, z0, z1, wood)
            self.rect(x0 + 0.03, 0.1, x1 - 0.03, y1 - 0.03, z0, dk(wood, 0.82))
            n = int(y1 / 0.38)
            for k in range(n):
                self.shelf(x0 + 0.03, x1 - 0.03, 0.1 + k * (y1 - 0.13) / n, z=z1 - 0.05)
        self.put(z0, draw, (x0, x1, z0, z1), 110)

    def finish(self) -> Image.Image:
        """The furniture far to near, the reduction, then the soft shadows and the sunlight on what lies behind the
        furniture (a coverage mask keeps them off it: cheaper than laying them at the drawing's size before it), and
        the light of the hour."""
        cover = Image.new("L", self.im.size, 0)
        self.d = _Both(self.d, ImageDraw.Draw(cover))
        for _, _, fn in sorted(self.q, key=lambda t: (-t[0], t[1])):
            fn()
        im = self.im.reduce(S)
        free = cover.reduce(S).point(lambda v: 255 - v)
        sh = self.shadow.filter(ImageFilter.GaussianBlur(4)).resize(im.size, Image.BILINEAR)
        _paste(im, mix(self.wall, (40, 34, 30), 0.85), ImageChops.multiply(sh, free))
        if self.elev:
            li = self.light.filter(ImageFilter.GaussianBlur(2)).resize(im.size, Image.BILINEAR)
            _paste(im, self.sun, ImageChops.multiply(li, free))
        return post(im, self.sty, self.glow if self.evening else None)


def _paste(im, colour, mask):
    """Paste a colour through a mask, only over the mask's footprint (most of a shadow mask is empty)."""
    box = mask.getbbox()
    if box:
        im.paste(colour, box, mask.crop(box))


class _Both:
    """Draws on the picture and, in white, on the coverage mask."""

    def __init__(self, a, b):
        self.a, self.b = a, b

    def __getattr__(self, name):
        fa, fb = getattr(self.a, name), getattr(self.b, name)

        def both(*args, **kw):
            fa(*args, **kw)
            kb = dict(kw)
            for key in ("fill", "outline"):
                if kb.get(key) is not None:
                    kb[key] = 255
            fb(*args, **kb)
        return both


def post(im: Image.Image, sty, glow=None) -> Image.Image:
    """The light of the hour, the lamps' glow and a light vignette, at the stored size."""
    t = sty["time"]
    if t != "day":
        tint = {"morning": (1.0, 0.99, 0.96), "golden": (1.03, 0.96, 0.86), "evening": (0.8, 0.73, 0.68)}[t]
        im = im.point([min(255, int(v * f)) for f in tint for v in range(256)])
    if glow is not None:
        g = glow.filter(ImageFilter.GaussianBlur(8)).resize(im.size, Image.BILINEAR)
        _paste(im, (255, 206, 140), g.point(lambda v: int(v * 0.85)))
    im.paste((24, 20, 18), (0, 0), _vignette(im.size))
    return im


_VIGNETTE: dict = {}


def _vignette(size) -> Image.Image:
    if size not in _VIGNETTE:
        v = Image.radial_gradient("L").resize((W // 4, H // 4)).point(lambda x: max(0, min(255, int((x - 150) * 0.55))))
        _VIGNETTE[size] = v.resize(size, Image.BILINEAR)
    return _VIGNETTE[size]


# ---------------------------------------------------------------------------------------------------------- rooms
def _window_shape(sty, scene, x0, x1):
    """(x0, x1, y0, y1, shape) of the window of the style, centred on x0..x1."""
    shape = sty["window"]
    Hc = scene.Hc
    xc = (x0 + x1) / 2
    if shape in ("french", "french_tall", "arched"):
        w = 1.25 if shape == "french" else 1.15
        return xc - w / 2, xc + w / 2, 0.06, min(Hc - 0.3, 2.25 if shape == "french" else 2.55), shape
    if shape == "bay":
        return xc - 1.2, xc + 1.2, 0.06, min(Hc - 0.25, 2.3), "wide"
    w = min(1.7, x1 - x0) if shape != "double" else 1.5
    return xc - w / 2, xc + w / 2, 0.92, min(Hc - 0.35, 2.15), "wide"


def living(rng, sty):
    sc = Scene(rng, sty, rng.uniform(4.2, 5.0), rng.uniform(5.0, 6.0))
    hw, D = sc.hw, sc.D
    sc.shell(back=sty["accent_wall"] if sty["use_accent"] else None)
    side = rng.choice((-1, 1))                                       # where the window is on the back wall
    layout = rng.random()
    if layout < 0.3:                                                 # the sofa along a side wall, facing an armchair
        wx0, wx1, wy0, wy1, shape = _window_shape(sty, sc, -0.75, 0.75)
        sc.window(wx0, wx1, wy0, wy1, shape, radiator=wy0 > 0.5)
        for sg in (-1, 1):
            if rng.random() < 0.7:
                sc.frame(sg * 1.45 - 0.3, sg * 1.45 + 0.3, 1.3, 1.9) if rng.random() < 0.5 else sc.plant(sg * (hw - 0.35), D - 0.35)
        col = sty["fabrics"][0] if rng.random() < 0.5 else sty["fabrics"][3]
        zc = D - rng.uniform(1.9, 2.2)
        sc.rug(-1.3, 1.3, zc - 1.1, zc + 1.0, lt(sty["fabrics"][2], 0.25), rng.choice(("border", "stripes", "diamonds")))
        sc.sofa_side(side * min(hw - 0.05, 1.45), -side, zc, rng.uniform(2.0, 2.3), col)
        sc.sofa_side(-side * 1.35, side, zc + 0.2, 0.95, sty["fabrics"][1] if col != sty["fabrics"][1] else sty["fabrics"][2])
        sc.coffee_table(side * 0.05, zc, w=0.6, dep=1.0, round_=rng.random() < 0.4)
        if rng.random() < 0.7:
            sc.floor_lamp(side * (hw - 0.35), zc + 1.45)
        if rng.random() < 0.6:
            sc.pendant(0, zc)
        return sc.finish()
    if layout < 0.65:                                                 # window on one side, the sofa under pictures
        wx0, wx1, wy0, wy1, shape = _window_shape(sty, sc, side * hw * 0.55 - 0.6, side * hw * 0.55 + 0.6)
        sc.window(wx0, wx1, wy0, wy1, shape, radiator=wy0 > 0.5)
        sx = -side * 0.55
        if rng.random() < 0.5:
            sc.frame(sx - 0.65, sx - 0.05, 1.25, 1.85, art=rng.randrange(5))
            sc.frame(sx + 0.05, sx + 0.5, 1.3, 1.75)
        else:
            sc.frame(sx - 0.5, sx + 0.5, 1.2, 1.8)
    else:                                                            # the sofa under a wide window, shelves aside
        wx0, wx1, wy0, wy1, shape = _window_shape(sty, sc, -0.85, 0.85)
        if wy0 < 0.3:
            wy0 = 0.95
            shape = "arched" if shape == "arched" else "wide"
        sc.window(wx0, wx1, wy0, wy1, shape, curtains=rng.random() < 0.6)
        sx = 0.0
        for sgn in (-1, 1):
            if rng.random() < 0.6:
                xa = sgn * (hw - 0.15)
                sc.shelf(min(xa, xa - sgn * 0.75), max(xa, xa - sgn * 0.75), 1.5)
    col = sty["fabrics"][0] if rng.random() < 0.5 else (C("#d9d4ca") if sty["name"] == "nordic" else sty["fabrics"][3])
    length = rng.uniform(2.0, 2.4)
    sc.rug(sx - 1.2, sx + 1.2, D - 2.6, D - 0.6, lt(sty["fabrics"][2], 0.25), rng.choice(("border", "stripes", "diamonds")))
    sc.sofa(sx, length, D - 0.08, col)
    sc.coffee_table(sx, D - 1.75, w=rng.uniform(0.9, 1.2), dep=0.55, round_=rng.random() < 0.4)
    other = -side if layout < 0.5 else rng.choice((-1, 1))
    if rng.random() < 0.6:
        sc.floor_lamp(sx + other * (length / 2 + 0.3), D - 0.35)
    else:
        sc.plant(sx + other * (length / 2 + 0.35), D - 0.35)
    if abs(side * (hw - 0.3) - sx) > length / 2 + 0.4:
        sc.plant(side * (hw - 0.3), D - 0.4)
    wall_side = rng.choice((-1, 1))
    if rng.random() < 0.6:
        sc.tv_unit(wall_side, D - 3.2, D - 1.6)
    else:
        sc.frame_side(wall_side, D - 3.0, D - 2.1, 1.2, 1.8, (lt(sty["fabrics"][0], 0.3), sty["fabrics"][2]))
    if rng.random() < 0.4:
        sc.door_side(-wall_side, D - 3.6)
    if rng.random() < 0.5:
        sc.pendant(sx, D - 1.8)
    return sc.finish()


def bedroom(rng, sty):
    sc = Scene(rng, sty, rng.uniform(3.4, 4.2), rng.uniform(4.2, 5.0))
    hw, D = sc.hw, sc.D
    sc.shell(back=sty["accent_wall"] if sty["use_accent"] and rng.random() < 0.6 else None)
    bx = rng.uniform(-0.25, 0.25)
    w = rng.choice((1.4, 1.6, 1.6))
    side = rng.choice((-1, 1))
    if rng.random() < 0.5:                                           # window beside the bed
        wx = side * (hw - 0.75)
        wx0, wx1, wy0, wy1, shape = _window_shape(sty, sc, wx - 0.5, wx + 0.5)
        wx0, wx1 = wx - 0.5, wx + 0.5
        sc.window(wx0, wx1, wy0, wy1, shape, radiator=wy0 > 0.5, curtains=False)
        bx = -side * 0.45
        sc.frame(bx - 0.4, bx + 0.4, 1.4, 1.95)
    else:                                                            # window above the bed
        sc.window(bx - 0.6, bx + 0.6, 1.3, min(sc.Hc - 0.35, 2.2), "wide", curtains=True)
    sc.rug(bx - w / 2 - 0.5, bx + w / 2 + 0.5, D - 2.6, D - 0.9, lt(sty["fabrics"][3], 0.4), rng.choice(("border", "stripes")))
    sc.bed(bx, w, D - 0.02)
    for sg in (-1, 1):
        x = bx + sg * (w / 2 + 0.33)
        if abs(x) + 0.25 < hw:
            sc.cabinet(x - 0.23, x + 0.23, 0.0, 0.5, D - 0.42, D - 0.02, lt(sty["wood"], 0.05), doors=1, drawers=1, handles=False)
            sc.put(D - 0.42, (lambda xx: lambda: sc.table_lamp(xx, 0.5, D - 0.22))(x))
            sc.lamp_glow(x, 0.8, D - 0.22, 0.7)
    sc.wardrobe(-side, D - 2.9, D - 1.3)
    if rng.random() < 0.6:
        sc.plant(side * (hw - 0.3), D - 1.6, h=rng.uniform(0.8, 1.2))
    if rng.random() < 0.5:
        sc.pendant(bx, D - 1.5, kind=2)
    return sc.finish()


def kitchen(rng, sty):
    sc = Scene(rng, sty, rng.uniform(3.2, 4.2), rng.uniform(3.8, 4.6))
    hw, D, Hc = sc.hw, sc.D, sc.Hc
    sc.shell(floor_kind=sty["wet"] if rng.random() < 0.75 else sty["floor"])
    fronts = {"warm": [C("#7f8c5a"), C("#e9dfcf"), C("#b98455")], "nordic": [WHITE, C("#cfd8d6"), C("#e8e3d8")],
              "modern": [C("#2f3a40"), C("#d9d6d0"), C("#3d5a52")], "classic": [C("#d9d2c0"), C("#2f4f72"), C("#e9e4d8")]}[sty["name"]]
    front = rng.choice(fronts)
    top = {"warm": C("#efe9df"), "nordic": C("#c9a77d"), "modern": C("#e8e6e1"), "classic": C("#f2efe9")}[sty["name"]]
    tile = {"warm": C("#f3ede2"), "nordic": C("#eef1f0"), "modern": C("#cfd3d2"), "classic": C("#f7f5ef")}[sty["name"]]
    y0s, y1s = 0.92, 1.5                                             # splashback: offset tiles
    sc.rect(-hw, y0s, hw, y1s, D - 0.005, tile)
    tw, th = 0.15, 0.075
    gc = dk(tile, 0.85)
    r = 0
    y = y0s
    while y < y1s:
        sc.line((-hw, y, D - 0.006), (hw, y, D - 0.006), gc, 0.6)
        x = -hw + (tw / 2 if r % 2 else 0)
        while x < hw:
            sc.line((x, y, D - 0.006), (x, min(y + th, y1s), D - 0.006), gc, 0.6)
            x += tw
        y += th
        r += 1
    wx = rng.uniform(-0.4, 0.4)
    win = rng.random() < 0.6
    if win:
        sc.window(wx - 0.55, wx + 0.55, 1.15, min(Hc - 0.35, 2.15), "wide", curtains=False, sill=False)
    fr_side = rng.choice((-1, 1))
    xa, xb = (-hw + 0.7, hw) if fr_side < 0 else (-hw, hw - 0.7)
    zc0, zc1 = D - 0.62, D
    n = max(2, int((xb - xa) / 0.6))
    hx = xa + (xb - xa) * 0.25
    kx = wx if win else xa + (xb - xa) * 0.68

    def base():
        sc.box(xa, xb, 0, 0.1, zc0 + 0.06, zc1, dk(front, 0.5))
        sc.box(xa, xb, 0.1, 0.88, zc0 + 0.03, zc1, front)
        for k in range(1, n):
            x = xa + (xb - xa) * k / n
            sc.line((x, 0.12, zc0 + 0.03), (x, 0.86, zc0 + 0.03), dk(front, 0.75), 1.0)
        for k in range(n):
            x = xa + (xb - xa) * (k + 0.5) / n
            sc.line((x - 0.08, 0.8, zc0 + 0.02), (x + 0.08, 0.8, zc0 + 0.02), sty["metal"], 1.6)
        sc.box(xa - 0.01, xb + 0.01, 0.88, 0.92, zc0, zc1, top)
        sc.fpoly([(hx - 0.3, zc1 - 0.55), (hx + 0.3, zc1 - 0.55), (hx + 0.3, zc1 - 0.05), (hx - 0.3, zc1 - 0.05)], C("#1d1f22"), y=0.921)
        for dx, dz, rr in ((-0.15, 0.15, 0.09), (0.15, 0.15, 0.07), (-0.15, 0.38, 0.07), (0.15, 0.38, 0.09)):
            sc.d.polygon([sc.p(x, 0.922, z) for x, z in ellipse_pts(hx + dx, zc1 - dz - 0.02, rr, rr, 20)], outline=C("#5a5f66"), width=S)
        sc.fpoly([(kx - 0.3, zc1 - 0.5), (kx + 0.3, zc1 - 0.5), (kx + 0.3, zc1 - 0.1), (kx - 0.3, zc1 - 0.1)], C("#b9bcbf"), y=0.921)
        sc.fpoly([(kx - 0.26, zc1 - 0.46), (kx + 0.26, zc1 - 0.46), (kx + 0.26, zc1 - 0.14), (kx - 0.26, zc1 - 0.14)], C("#8e9296"), y=0.922)
        sc.line((kx, 0.92, zc1 - 0.06), (kx, 1.22, zc1 - 0.06), C("#9a9ea3"), 3)
        sc.line((kx, 1.22, zc1 - 0.06), (kx, 1.2, zc1 - 0.25), C("#9a9ea3"), 3)
        bx = xa + (xb - xa) * 0.48
        sc.box(bx, bx + 0.35, 0.92, 0.95, zc1 - 0.45, zc1 - 0.15, sty["wood"])
        sc.box(bx + 0.45, bx + 0.6, 0.92, 1.15, zc1 - 0.25, zc1 - 0.1, lt(sty["fabrics"][0], 0.2), r=4)
        sc.plant_small(xb - 0.25, 0.92, zc1 - 0.2)
    sc.put(zc0, base, (xa, xb, zc0, zc1), 120)
    ya, yb = 1.5, min(Hc - 0.1, 2.25)                                # wall cupboards (not over the window), the hood

    def upper():
        segs = [(xa, wx - 0.75), (wx + 0.75, xb)] if win else [(xa, xb)]
        for a, b in segs:
            if b - a < 0.35:
                continue
            m = max(1, int((b - a) / 0.55))
            sc.box(a, b, ya, yb, D - 0.36, D, lt(front, 0.05))
            for k in range(1, m):
                x = a + (b - a) * k / m
                sc.line((x, ya + 0.01, D - 0.36), (x, yb - 0.01, D - 0.36), dk(front, 0.75), 1.0)
            for k in range(m):
                x = a + (b - a) * (k + 0.5) / m
                sc.line((x - 0.06, ya + 0.08, D - 0.37), (x + 0.06, ya + 0.08, D - 0.37), sty["metal"], 1.6)
        sc.box(hx - 0.32, hx + 0.32, 1.55, 1.68, D - 0.5, D, C("#b9bcbf"))
    sc.put(D - 0.36, upper)
    fx0, fx1 = (-hw, -hw + 0.68) if fr_side < 0 else (hw - 0.68, hw)                 # the fridge at one end
    fcol = C("#e6e7e8") if sty["name"] != "modern" else C("#9ea3a8")

    def fridge():
        sc.box(fx0, fx1, 0, 1.95, D - 0.68, D, fcol)
        sc.line((fx0 + 0.01, 1.2, D - 0.68), (fx1 - 0.01, 1.2, D - 0.68), dk(fcol, 0.8), 1.0)
        hxx = fx1 - 0.08 if fr_side < 0 else fx0 + 0.08
        sc.line((hxx, 0.9, D - 0.69), (hxx, 1.12, D - 0.69), sty["metal"], 2.0)
        sc.line((hxx, 1.3, D - 0.69), (hxx, 1.6, D - 0.69), sty["metal"], 2.0)
    sc.put(D - 0.68, fridge, (fx0, fx1, D - 0.68, D), 120)
    for k in range(rng.choice((0, 2, 3))):
        sc.pendant(-0.6 + k * 0.6, D - 1.6, kind=0)
    if rng.random() < 0.5:                                           # a small table and a chair
        tx = -fr_side * (hw - 0.7)
        sc.dining_table(tx, D - 1.75, 0.7, 0.7)
        sc.chair(tx, D - 2.3, back_far=False)
    return sc.finish()


def dining(rng, sty):
    sc = Scene(rng, sty, rng.uniform(3.8, 4.8), rng.uniform(4.6, 5.6))
    hw, D = sc.hw, sc.D
    sc.shell(back=sty["accent_wall"] if sty["use_accent"] else None)
    side = rng.choice((-1, 1))
    wx0, wx1, wy0, wy1, shape = _window_shape(sty, sc, side * (hw - 1.1) - 0.6, side * (hw - 1.1) + 0.6)
    sc.window(wx0, wx1, wy0, wy1, shape, radiator=wy0 > 0.5)
    bx = -side * 0.75
    sc.cabinet(bx - 0.85, bx + 0.85, 0.0, 0.8, D - 0.45, D - 0.02, dk(sty["wood"], 0.95), doors=3)
    sc.put(D - 0.46, lambda: (sc.box(bx + 0.35, bx + 0.5, 0.8, 1.1, D - 0.3, D - 0.18, lt(sty["fabrics"][0], 0.15), r=4),
                              sc.plant_small(bx - 0.5, 0.8, D - 0.25)))
    sc.frame(bx - 0.55, bx + 0.45, 1.3, 1.95)
    tz = D - 2.0
    tw = rng.uniform(1.6, 2.0)
    sc.rug(-tw / 2 - 0.7, tw / 2 + 0.7, tz - 1.2, tz + 1.2, lt(sty["fabrics"][2], 0.3), "border")
    for k in (-1, 1):
        sc.chair(k * tw / 4, tz + 0.65, back_far=True)
    sc.dining_table(0, tz, tw, 0.95)
    for k in (-1, 1):
        sc.chair(k * tw / 4, tz - 0.62, back_far=False)
    sc.pendant(0, tz, kind=rng.randrange(3))
    if rng.random() < 0.6:
        sc.plant(-side * (hw - 0.3), D - 1.0)
    if rng.random() < 0.5:
        sc.door_side(-side, D - 4.0)
    return sc.finish()


def bathroom(rng, sty):
    if sty["time"] == "evening":
        sty = dict(sty, time="golden")
    sc = Scene(rng, sty, rng.uniform(2.6, 3.2), rng.uniform(3.6, 4.2), f=W * rng.uniform(0.6, 0.66))
    hw, D, Hc = sc.hw, sc.D, sc.Hc
    tilec = rng.choice({"warm": [C("#e9dcc8"), C("#cfe0da")], "nordic": [C("#e4ece9"), C("#f1eee8")],
                        "modern": [C("#c9cdcf"), C("#7d8d8a")], "classic": [C("#e1ebe7"), C("#f3efe6")]}[sty["name"]])
    sc.shell(floor_kind="checker" if sty["classic"] else "tiles_light" if sty["name"] == "nordic" else "tiles_large",
             wall=lt(tilec, 0.35))
    th = rng.choice((1.2, Hc))                                       # tiles up to mid-height or the ceiling
    t = 0.2
    gc = dk(tilec, 0.88)
    sc.poly([(-hw, 0, D - 0.004), (hw, 0, D - 0.004), (hw, th, D - 0.004), (-hw, th, D - 0.004)], tilec)
    for sx, f in ((-hw + 0.004, 0.93), (hw - 0.004, 0.9)):
        sc.poly([(sx, 0, sc.zn), (sx, 0, D), (sx, th, D), (sx, th, sc.zn)], dk(tilec, f))
    y = 0.0
    while y < th:
        for sx in (-hw + 0.005, hw - 0.005):
            sc.line((sx, y, sc.zn), (sx, y, D), gc, 0.7)
        sc.line((-hw, y, D - 0.005), (hw, y, D - 0.005), gc, 0.7)
        y += t
    x = -hw
    while x < hw:
        sc.line((x, 0, D - 0.005), (x, th, D - 0.005), gc, 0.7)
        x += t
    z = D
    while z > sc.zn:
        for sx in (-hw + 0.005, hw - 0.005):
            sc.line((sx, 0, z), (sx, th, z), gc, 0.7)
        z -= t
    side = rng.choice((-1, 1))
    if rng.random() < 0.5:                                           # a small high window
        wxc = -side * 0.55
        sc.window(wxc - 0.35, wxc + 0.35, 1.6, min(Hc - 0.3, 2.15), "wide", curtains=False)
    col = sty["wood"] if sty["name"] != "modern" else C("#3a3f44")
    if rng.random() < 0.55:                                          # a bath along the back wall
        bx0, bx1 = -hw, hw
        bz0 = D - 0.75
        gx = bx1 - 0.85 if side < 0 else bx0 + 0.85

        def bath():
            sc.box(bx0, bx1, 0, 0.56, bz0, D, WHITE)
            sc.fpoly([(bx0 + 0.08, bz0 + 0.08), (bx1 - 0.08, bz0 + 0.08), (bx1 - 0.08, D - 0.08), (bx0 + 0.08, D - 0.08)], C("#dfe6ea"), y=0.561)
            tx = gx + 0.3 * (1 if side < 0 else -1)
            sc.line((tx, 0.56, D - 0.03), (tx, 0.75, D - 0.03), C("#a7abb0"), 3)
            sc.line((tx, 0.75, D - 0.03), (tx, 0.74, D - 0.18), C("#a7abb0"), 3)
            sc.tint([sc.p(gx, 0.56, bz0 + 0.05), sc.p(gx, 2.0, bz0 + 0.05), sc.p(gx, 2.0, D), sc.p(gx, 0.56, D)], (225, 240, 248), 70)
            sc.line((gx, 0.56, bz0 + 0.05), (gx, 2.0, bz0 + 0.05), C("#b5b9bd"), 1.5)
            sc.line((gx, 2.0, bz0 + 0.05), (gx, 2.0, D), C("#b5b9bd"), 1.5)
        sc.put(bz0, bath, (bx0, bx1, bz0, D), 100)
        vside = -side
        vz0 = D - 1.75
        xa, xb = (-hw, -hw + 0.5) if vside < 0 else (hw - 0.5, hw)
        mx = -hw + 0.01 if vside < 0 else hw - 0.01
        sc.poly([(mx, 1.05, vz0 - 0.05), (mx, 1.05, vz0 + 0.65), (mx, 1.85, vz0 + 0.65), (mx, 1.85, vz0 - 0.05)], C("#cfdbe2"))
        sc.poly([(mx, 1.2, vz0 + 0.1), (mx, 1.2, vz0 + 0.2), (mx, 1.85, vz0 + 0.45), (mx, 1.85, vz0 + 0.35)], C("#e7eef2"))
        sc.cabinet(xa, xb, 0.25, 0.82, vz0 - 0.05, vz0 + 0.65, col, doors=2, handles=True)
        sc.put(vz0 - 0.06, lambda: (sc.box(xa + 0.02, xb - 0.02, 0.82, 0.88, vz0, vz0 + 0.6, WHITE),
                                    sc.fpoly(ellipse_pts((xa + xb) / 2, vz0 + 0.3, 0.16, 0.2, 20), C("#d5dde2"), y=0.881)))
    else:                                                            # a basin and a walk-in shower
        vx = side * 0.5
        sc.rect(vx - 0.4, 1.05, vx + 0.4, 1.9, D - 0.01, C("#cfdbe2"), outline=WHITE if sty["name"] != "modern" else sty["metal"],
                width=2 * S, r=40 if rng.random() < 0.5 else 0)
        sc.tint([sc.p(vx - 0.25, 1.85, D - 0.012), sc.p(vx - 0.1, 1.85, D - 0.012), sc.p(vx - 0.3, 1.1, D - 0.012), sc.p(vx - 0.45, 1.1, D - 0.012)], (255, 255, 255), 90)
        sc.cabinet(vx - 0.45, vx + 0.45, 0.25, 0.82, D - 0.5, D, col, doors=2)
        sc.put(D - 0.51, lambda: (sc.box(vx - 0.42, vx + 0.42, 0.82, 0.88, D - 0.48, D, WHITE),
                                  sc.fpoly(ellipse_pts(vx, D - 0.25, 0.2, 0.15, 20), C("#d5dde2"), y=0.881),
                                  sc.line((vx, 0.88, D - 0.04), (vx, 1.02, D - 0.04), C("#a7abb0"), 3)))
        gx = -side * 0.1
        xa, xb = (-hw, gx) if side > 0 else (gx, hw)
        sx = (xa + xb) / 2
        sc.line((sx, 2.05, D - 0.01), (sx, 2.05, D - 0.25), C("#a7abb0"), 3)
        sc.fpoly([(sx - 0.15, D - 0.37), (sx + 0.15, D - 0.37), (sx + 0.15, D - 0.15), (sx - 0.15, D - 0.15)], C("#a7abb0"), y=2.02)
        sc.put(D - 1.0, lambda: (sc.tint([sc.p(gx, 0.02, D - 1.0), sc.p(gx, 2.0, D - 1.0), sc.p(gx, 2.0, D), sc.p(gx, 0.02, D)], (225, 240, 248), 80),
                                 sc.line((gx, 0.02, D - 1.0), (gx, 2.0, D - 1.0), C("#b5b9bd"), 2)))
    tx = side * (hw - 0.01)                                          # a towel, a plant
    tcol = rng.choice(sty["fabrics"])
    sc.poly([(tx, 0.9, D - 2.0), (tx, 0.9, D - 1.6), (tx, 1.45, D - 1.6), (tx, 1.45, D - 2.0)], lt(tcol, 0.4))
    sc.line((tx, 1.45, D - 2.05), (tx, 1.45, D - 1.55), C("#a7abb0"), 3)
    if rng.random() < 0.5:
        sc.plant(side * (hw - 0.3), D - 1.2, h=0.9)
    return sc.finish()


def office(rng, sty):
    sc = Scene(rng, sty, rng.uniform(3.0, 3.8), rng.uniform(3.6, 4.4))
    hw, D, Hc = sc.hw, sc.D, sc.Hc
    sc.shell()
    side = rng.choice((-1, 1))
    dx = side * 0.45
    sc.window(dx - 0.6, dx + 0.6, 0.95, min(Hc - 0.35, 2.2), "wide", curtains=rng.random() < 0.5)
    bx = -side * hw
    sc.bookcase_back(min(bx, bx - side * 1.1), max(bx, bx - side * 1.1))
    wood = sty["wood"]
    x0, x1, z0, z1 = dx - 0.75, dx + 0.75, D - 0.7, D - 0.02

    def desk():
        sc.box(x0, x0 + 0.05, 0, 0.73, z0, z1, dk(wood, 0.8))
        sc.box(x1 - 0.05, x1, 0, 0.73, z0, z1, dk(wood, 0.8))
        sc.box(x0, x1, 0.73, 0.76, z0, z1, wood)
        sc.box(dx - 0.03, dx + 0.03, 0.76, 0.9, D - 0.27, D - 0.24, C("#26292d"), edge=False)
        sc.box(dx - 0.28, dx + 0.28, 0.9, 1.22, D - 0.3, D - 0.27, C("#26292d"))              # the screen
        sc.rect(dx - 0.26, 0.92, dx + 0.26, 1.2, D - 0.301, C("#55708a") if not sc.evening else C("#8fb3d6"))
        sc.box(dx - 0.22, dx + 0.22, 0.76, 0.775, D - 0.58, D - 0.45, C("#e2e3e4"))
        sc.box(dx + 0.38, dx + 0.62, 0.76, 0.8, D - 0.5, D - 0.2, lt(sty["fabrics"][0], 0.2))
        sc.table_lamp(dx - 0.6, 0.76, D - 0.25)
    sc.lamp_glow(dx - 0.6, 1.06, D - 0.25, 0.7)
    sc.put(z0, desk, (x0, x1, z0, z1), 90)
    cz = D - 1.15

    def chair():
        c = sty["fabrics"][0] if sty["name"] != "modern" else C("#2c2e30")
        sc.box(dx - 0.05, dx + 0.05, 0.08, 0.45, cz - 0.05, cz + 0.05, C("#3a3c40"), edge=False)
        for a in (-0.3, 0.26):
            sc.box(dx + a, dx + a + 0.04, 0.0, 0.08, cz - 0.3, cz + 0.3, C("#3a3c40"), edge=False)
        sc.box(dx - 0.25, dx + 0.25, 0.45, 0.53, cz - 0.25, cz + 0.25, c, r=4)
        sc.box(dx - 0.23, dx + 0.23, 0.55, 1.0, cz - 0.27, cz - 0.21, dk(c, 0.92), r=10)
    sc.round_rug(dx, cz + 0.1, 0.9, lt(sty["fabrics"][1], 0.3))
    sc.put(cz - 0.3, chair, (dx - 0.3, dx + 0.3, cz - 0.3, cz + 0.3), 80)
    if rng.random() < 0.6:
        sc.plant(side * (hw - 0.3), D - 1.0, h=1.2)
    sc.frame_side(side, D - 2.5, D - 1.8, 1.3, 1.9, (lt(sty["fabrics"][2], 0.4), sty["fabrics"][0]))
    return sc.finish()


def entrance(rng, sty):
    sc = Scene(rng, sty, rng.uniform(1.8, 2.2), rng.uniform(4.5, 5.5), ex=0.0, f=W * rng.uniform(0.6, 0.66))
    hw, D = sc.hw, sc.D
    sc.shell()
    dc = rng.choice([C("#2f4f72"), C("#3d5a52"), C("#7a2f3e"), C("#f2eee6"), sty["wood"], C("#2c2e30")])
    sc.rect(-0.55, 0, 0.55, 2.2, D - 0.01, WHITE)
    sc.rect(-0.47, 0, 0.47, 2.12, D - 0.012, dc)
    for a, b in ((0.25, 1.0), (1.15, 1.95)):
        sc.rect(-0.37, a, 0.37, b, D - 0.013, None, outline=dk(dc, 0.8), width=S * 2)
    sc.line((0.32, 1.05, D - 0.05), (0.42, 1.05, D - 0.05), C("#c9a95c"), 3)
    sc.rug(-0.45, 0.45, D - 3.2, D - 0.4, lt(sty["fabrics"][0], 0.15), "stripes")
    side = rng.choice((-1, 1))
    x = side * hw                                                    # a console and a round mirror on one side
    xa, xb = min(x, x - side * 0.35), max(x, x - side * 0.35)
    mz = D - 1.6
    mxw = x - side * 0.01
    pts = [(mxw, 1.5 + 0.32 * math.sin(2 * math.pi * k / 24), mz + 0.32 * math.cos(2 * math.pi * k / 24)) for k in range(24)]
    sc.poly(pts, C("#c9d8e0"), outline=C("#b08d57") if sty["name"] != "modern" else sty["metal"], width=2 * S)
    sc.cabinet(xa, xb, 0.55, 0.85, mz - 0.5, mz + 0.5, sty["wood"], doors=1, handles=False)
    sc.put(mz - 0.5, lambda: (sc.legs(xa, xb, mz - 0.48, mz + 0.45, 0.55, dk(sty["wood"], 0.7), 0.035),
                               sc.table_lamp((xa + xb) / 2, 0.85, mz + 0.3)))
    sc.lamp_glow((xa + xb) / 2, 1.15, mz + 0.3, 0.6)
    xo = -side * (hw - 0.01)                                         # coat hooks on the other side
    sc.line((xo, 1.75, D - 2.2), (xo, 1.75, D - 1.2), sty["wood"], 4)
    for k in range(3):
        zz = D - 2.1 + k * 0.4
        sc.poly([(xo, 1.72, zz - 0.08), (xo, 1.72, zz + 0.08), (xo, 0.95, zz + 0.16), (xo, 0.95, zz - 0.16)], sty["fabrics"][k % 4])
    sc.door_side(-side, D - 3.8)
    sc.pendant(0, D - 1.8, kind=2)
    return sc.finish()


def balcony(rng, sty):
    """Outdoors: a terrace or a balcony seen from the French window, the view beyond the railing."""
    sty = dict(sty)
    if sty["time"] == "evening":
        sty["time"] = "golden"
    sc = Scene(rng, sty, rng.uniform(2.8, 3.6), rng.uniform(3.4, 4.0), height=3.0, f=W * 0.6, cy=H * 0.46, eye=1.5)
    hw, D = sc.hw, sc.D
    sc.im.paste(sc.view(), (0, 0))
    if rng.random() < 0.5:
        x = -hw - 0.3
        while x < hw + 0.3:
            sc.fpoly([(x, sc.zn), (x + 0.12, sc.zn), (x + 0.12, D), (x, D)], jit(rng, C("#a8825e"), 0.05))
            x += 0.135
        sc.fpoly([(-hw - 1, D), (hw + 1, D), (hw + 1, D + 0.03), (-hw - 1, D + 0.03)], C("#6d5642"))
    else:
        sc.draw_floor("tiles_light" if sty["name"] != "warm" else "terracotta")
    side = rng.choice((-1, 1))                                       # the building's wall on one side, a French window
    wc = {"haussmann": C("#e7dccb"), "brick": C("#b8735a"), "modern": C("#e9e8e4"), "render": C("#efe4d0")}[sty["facade"]]
    x = side * hw
    sc.poly([(x, 0, sc.zn), (x, 0, D + 1), (x, 3.0, D + 1), (x, 3.0, sc.zn)], dk(wc, 0.9))
    sc.poly([(x, 0.0, D - 1.2), (x, 0.0, D - 0.3), (x, 2.2, D - 0.3), (x, 2.2, D - 1.2)], C("#7f98aa"))
    sc.poly([(x, 0.0, D - 1.2), (x, 0.0, D - 0.3), (x, 2.2, D - 0.3), (x, 2.2, D - 1.2)], None, outline=sty["frame"], width=3 * S)
    rc = sty["metal"]
    glass = sty["name"] == "modern" and rng.random() < 0.7

    def railing():
        y = 1.0
        if glass:
            sc.tint([sc.p(-hw - 1, 0, D), sc.p(hw + 1, 0, D), sc.p(hw + 1, y, D), sc.p(-hw - 1, y, D)], (220, 235, 240), 70)
            sc.line((-hw - 1, y, D), (hw + 1, y, D), rc, 3)
        else:
            sc.line((-hw - 1, y, D), (hw + 1, y, D), rc, 4)
            sc.line((-hw - 1, 0.12, D), (hw + 1, 0.12, D), rc, 2)
            xx = -hw - 1
            while xx < hw + 1:
                sc.line((xx, 0.12, D), (xx, y, D), rc, 1.2)
                if sty["classic"]:
                    cx, cy = sc.p(xx + 0.06, 0.55, D)
                    r = sc.px(0.05, D)
                    sc.d.ellipse([cx - r, cy - r * 1.6, cx + r, cy + r * 1.6], outline=rc, width=S)
                xx += 0.12
    sc.put(D, railing)
    for k in range(rng.randint(1, 2)):
        sc.plant(-side * (hw - 0.35), D - 0.3 - k * 0.7, h=rng.uniform(0.7, 1.1))
    tx, tz = rng.uniform(-0.3, 0.3), D - 1.0                         # a bistro table and two chairs
    tcol = rng.choice([sty["metal"], C("#3d5a52"), C("#2f4f72"), C("#c4673f")])

    def table():
        sc.box(tx - 0.02, tx + 0.02, 0, 0.72, tz - 0.02, tz + 0.02, tcol, edge=False)
        pts = ellipse_pts(tx, tz, 0.32, 0.32)
        sc.d.polygon([sc.p(x, 0.72, z) for x, z in pts], fill=dk(tcol, 0.8))
        sc.d.polygon([sc.p(x, 0.74, z) for x, z in pts], fill=lt(tcol, 0.15))
        sc.box(tx - 0.04, tx + 0.04, 0.74, 0.82, tz - 0.04, tz + 0.04, WHITE, r=3)
    sc.chair(tx - 0.55, tz + 0.1, back_far=True, col=tcol)
    sc.chair(tx + 0.55, tz + 0.1, back_far=True, col=tcol)
    sc.put(tz - 0.33, table, (tx - 0.32, tx + 0.32, tz - 0.32, tz + 0.32), 90)
    return sc.finish()


def facade(rng, sty):
    """The building from the street: a frontal elevation with a little shading."""
    kind = sty["facade"]
    t = TIMES["day" if sty["time"] == "evening" else sty["time"]]
    sky0, sky1 = C(t[0]), C(t[1])
    im = gradient((W * S, H * S), sky0, sky1)
    d = ImageDraw.Draw(im)
    u = S * rng.uniform(34, 42)                    # pixels per metre
    ground = H * S - u * 1.4
    wall = {"haussmann": C("#e8dcc6"), "brick": C("#b8735a"), "modern": C("#eeedea"),
            "render": rng.choice([C("#efe2cc"), C("#e9d3c4"), C("#dfe3e1")])}[kind]
    floors = rng.randint(5, 6) if kind != "modern" else rng.randint(4, 6)
    fh = 3.1 if kind == "haussmann" else 2.8
    bw = rng.choice((5, 6, 7)) * 1.9
    x0 = W * S / 2 - bw * u / 2 + rng.uniform(-1, 1) * u
    x1 = x0 + bw * u
    top = ground - (floors * fh + 0.6) * u
    for nx0, nx1 in ((-200, x0), (x1, W * S + 200)):                                     # the neighbours
        nh = ground - rng.uniform(floors - 1.5, floors + 0.5) * fh * u
        nc = mix(rng.choice([C("#e3d6c0"), C("#d9c9b5"), C("#c9b9a8"), C("#e0e0da")]), sky1, 0.15)
        d.rectangle([nx0, nh, nx1, ground], fill=dk(nc, 0.92))
        for r in range(int((ground - nh) / (fh * u))):
            y = ground - (r + 1) * fh * u + u * 0.7
            xx = nx0 + u * 0.8
            while xx < nx1 - u:
                d.rectangle([xx, y, xx + u * 1.1, y + u * 1.7], fill=dk(nc, 0.6))
                xx += u * 1.9
    d.rectangle([x0, top, x1, ground], fill=wall)
    if kind == "haussmann":                                                              # the roof
        rc = C("#8693a0")
        d.polygon([(x0 - u * 0.3, top), (x1 + u * 0.3, top), (x1 - u * 0.6, top - u * 2.6), (x0 + u * 0.6, top - u * 2.6)], fill=rc)
        d.rectangle([x0 - u * 0.4, top - u * 0.1, x1 + u * 0.4, top + u * 0.25], fill=lt(wall, 0.3))
        n = int(bw / 1.9)
        for k in range(n):
            cx = x0 + (k + 0.5) * bw * u / n
            d.rectangle([cx - u * 0.45, top - u * 1.9, cx + u * 0.45, top - u * 0.3], fill=lt(wall, 0.2))
            d.rectangle([cx - u * 0.3, top - u * 1.7, cx + u * 0.3, top - u * 0.4], fill=C("#5d6f80"))
            d.polygon([(cx - u * 0.55, top - u * 1.9), (cx + u * 0.55, top - u * 1.9), (cx, top - u * 2.4)], fill=dk(rc, 0.85))
        for cx in (x0 + u * 1.2, x1 - u * 1.5):
            d.rectangle([cx, top - u * 3.4, cx + u * 0.8, top - u * 2.4], fill=C("#c07a5c"))
    elif kind == "brick":
        d.rectangle([x0 - u * 0.2, top - u * 0.3, x1 + u * 0.2, top + u * 0.1], fill=C("#efe6d8"))
        for y in range(int(top), int(ground), int(u * 0.25)):
            d.line([x0, y, x1, y], fill=dk(wall, 0.9), width=max(1, S // 2))
    else:
        d.rectangle([x0 - u * 0.2, top - u * 0.4, x1 + u * 0.2, top], fill=dk(wall, 0.85))
    n = int(bw / 1.9)                                                                   # windows, balconies
    glass = C("#7f98aa")
    bar = WHITE if kind != "modern" else C("#3a3c40")
    for r in range(1, floors):
        yb = ground - (r + 1) * fh * u - (0.6 * u if kind != "modern" else 0)
        for k in range(n):
            cx = x0 + (k + 0.5) * bw * u / n
            ww, wh = u * (1.05 if kind != "modern" else 1.4), u * (2.1 if kind == "haussmann" else 1.7)
            wy = yb + fh * u - wh - u * 0.35
            if kind == "haussmann":
                d.rectangle([cx - ww / 2 - u * 0.12, wy - u * 0.25, cx + ww / 2 + u * 0.12, wy + wh], fill=lt(wall, 0.25))
            d.rectangle([cx - ww / 2, wy, cx + ww / 2, wy + wh], fill=dk(glass, rng.uniform(0.85, 1.1)))
            d.line([cx, wy, cx, wy + wh], fill=bar, width=max(2, int(u * 0.08)))
            d.rectangle([cx - ww / 2, wy, cx + ww / 2, wy + wh], outline=bar, width=max(2, int(u * 0.08)))
            d.line([cx - ww / 2, wy + wh * 0.3, cx + ww / 2, wy + wh * 0.3], fill=bar, width=max(1, int(u * 0.05)))
            if rng.random() < 0.3 and kind != "modern":                                   # blinds half down
                d.rectangle([cx - ww / 2, wy, cx + ww / 2, wy + wh * rng.uniform(0.2, 0.6)], fill=lt(wall, 0.4))
            if kind in ("render", "brick") and rng.random() < 0.25:                       # a small balcony
                d.rectangle([cx - ww / 2 - u * 0.25, wy + wh - u * 0.15, cx + ww / 2 + u * 0.25, wy + wh], fill=dk(wall, 0.8))
                for j in range(9):
                    xx = cx - ww / 2 - u * 0.2 + j * (ww + u * 0.4) / 8
                    d.line([xx, wy + wh * 0.55, xx, wy + wh], fill=C("#2d2b2a"), width=max(1, S))
                d.line([cx - ww / 2 - u * 0.25, wy + wh * 0.55, cx + ww / 2 + u * 0.25, wy + wh * 0.55], fill=C("#2d2b2a"), width=S * 2)
        if kind == "haussmann" and r in (2, floors - 1):                                   # the continuous balconies
            yy = yb + fh * u - u * 0.35
            d.rectangle([x0, yy - u * 0.05, x1, yy + u * 0.15], fill=dk(wall, 0.78))
            d.line([x0, yy - u * 0.95, x1, yy - u * 0.95], fill=C("#2d2b2a"), width=S * 2)
            xx = x0
            while xx < x1:
                d.line([xx, yy - u * 0.95, xx, yy - u * 0.05], fill=C("#2d2b2a"), width=max(1, S))
                xx += u * 0.18
        if kind == "modern":
            yy = yb + fh * u - u * 0.2
            d.rectangle([x0 + u * 0.3, yy - u * 0.15, x1 - u * 0.3, yy], fill=dk(wall, 0.85))
            d.rectangle([x0 + u * 0.3, yy - u * 1.1, x1 - u * 0.3, yy - u * 0.15], fill=mix(wall, C("#9fbfc9"), 0.55))
        if kind == "haussmann":
            d.line([x0, yb + fh * u, x1, yb + fh * u], fill=dk(wall, 0.88), width=S * 2)
    gf = ground - fh * u * 1.2                                                            # the ground floor: a door, a shop
    d.rectangle([x0, gf, x1, ground], fill=dk(wall, 0.92) if kind != "brick" else C("#efe6d8"))
    dx = x0 + bw * u * rng.uniform(0.1, 0.2)
    door = rng.choice([C("#2f4f72"), C("#3d5a52"), C("#2c2e30"), C("#7a2f3e")])
    d.rectangle([dx, gf + u * 0.5, dx + u * 1.5, ground], fill=door)
    d.rectangle([dx + u * 0.15, gf + u * 0.7, dx + u * 1.35, gf + u * 1.5], fill=glass)
    sx = dx + u * 2.4
    d.rectangle([sx, gf + u * 1.2, x1 - u * 0.6, ground - u * 0.1], fill=C("#5b6e7c"))
    aw = rng.choice([C("#7a2f3e"), C("#2f4f72"), C("#3d5a52"), C("#c4673f")])
    d.polygon([(sx - u * 0.2, gf + u * 0.5), (x1 - u * 0.4, gf + u * 0.5), (x1 - u * 0.2, gf + u * 1.3), (sx - u * 0.4, gf + u * 1.3)], fill=aw)
    j, xx = 0, sx - u * 0.3
    while xx < x1 - u * 0.5:
        if j % 2:
            d.polygon([(xx, gf + u * 0.5), (xx + u * 0.4, gf + u * 0.5), (xx + u * 0.42, gf + u * 1.3), (xx + u * 0.02, gf + u * 1.3)], fill=lt(aw, 0.75))
        j, xx = j + 1, xx + u * 0.4
    d.rectangle([0, ground, W * S, H * S], fill=C("#bdb7ad"))                              # the street
    d.rectangle([0, ground + u * 0.9, W * S, H * S], fill=C("#6d6f72"))
    d.line([0, ground + u * 0.9, W * S, ground + u * 0.9], fill=C("#e6e1d8"), width=S * 3)
    tx = rng.choice((W * S * 0.1, W * S * 0.9))                                           # a tree and a street lamp
    d.rectangle([tx - u * 0.15, ground - u * 3.5, tx + u * 0.15, ground + u * 0.4], fill=C("#5e4a3a"))
    leaf = C("#5f8456")
    for k in range(9):
        a = 2 * math.pi * k / 9
        rr = u * rng.uniform(1.2, 1.7)
        cx, cy = tx + math.cos(a) * u * 1.4, ground - u * 5.2 + math.sin(a) * u * 1.3
        d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=jit(rng, leaf, 0.12))
    lx = W * S - tx
    d.rectangle([lx - u * 0.06, ground - u * 4.2, lx + u * 0.06, ground + u * 0.3], fill=C("#2d2f31"))
    d.polygon([(lx - u * 0.3, ground - u * 4.2), (lx + u * 0.3, ground - u * 4.2), (lx + u * 0.2, ground - u * 4.7), (lx - u * 0.2, ground - u * 4.7)], fill=C("#2d2f31"))
    sh = Image.new("L", (W * S // M, H * S // M), 0)                                     # soft shade under the awning
    sd = ImageDraw.Draw(sh)
    sd.rectangle([0, (gf + u * 1.3) / M, W * S / M, (gf + u * 1.9) / M], fill=50)
    sd.rectangle([x1 / M, top / M, (x1 + u * 0.5) / M, ground / M], fill=50)
    im.paste((30, 26, 24), (0, 0), sh.filter(ImageFilter.GaussianBlur(3)).resize(im.size, Image.BILINEAR))
    s2 = dict(sty)
    s2["time"] = "day" if sty["time"] == "evening" else sty["time"]
    return post(im.reduce(S), s2)


# ---------------------------------------------------------------------------------------------------------- plan
def _font(size):
    try:
        return ImageFont.load_default(size)
    except Exception:  # noqa: BLE001  (a Pillow without FreeType: the small bitmap font)
        return ImageFont.load_default()


def floor_plan(rng: random.Random, sty, rooms: int) -> Image.Image:
    """A clean architectural plan: thick walls, door swings, windows, room names with surfaces, overall dimensions.
    ASCII labels only: the font Pillow ships has no accented letters."""
    k = S
    paper = (252, 251, 248)
    im = Image.new("RGB", (W * k, H * k), paper)
    d = ImageDraw.Draw(im)
    ink = (43, 43, 46)
    X0, Y0, X1, Y1 = 90 * k, 70 * k, (W - 60) * k, (H - 60) * k
    m_w = rng.uniform(8.5, 12.5)                 # metres across
    scale = (X1 - X0) / m_w
    m_h = (Y1 - Y0) / scale
    fills = {"Salon": (241, 233, 218), "Cuisine": (230, 238, 241), "Chambre": (234, 241, 228), "SdB": (226, 236, 243),
             "Couloir": (246, 244, 239), "WC": (226, 236, 243), "Chambre 2": (234, 241, 228), "Chambre 3": (238, 235, 243)}
    split = Y0 + (Y1 - Y0) * rng.uniform(0.38, 0.44)
    cor = 1.0 * scale
    nb = max(1, min(3, rooms - 1))
    back_rooms = ["Chambre"] + (["Chambre 2"] if nb >= 2 else []) + (["Chambre 3"] if nb >= 3 else []) + ["SdB"]
    if nb <= 2:
        back_rooms.append("WC")
    if rng.random() < 0.5:
        back_rooms = back_rooms[::-1]
    kx = X0 + (X1 - X0) * rng.uniform(0.58, 0.68)
    cells = [("Salon", (X0, Y0, kx, split)), ("Cuisine", (kx, Y0, X1, split)), ("Couloir", (X0, split, X1, split + cor))]
    widths = [3.0 if n.startswith("Chambre") else 1.9 if n == "SdB" else 1.2 for n in back_rooms]
    x = X0
    for n, w in zip(back_rooms, widths):
        x2 = x + (X1 - X0) * w / sum(widths)
        cells.append((n, (x, split + cor, x2, Y1)))
        x = x2
    for n, (a, b, c, e) in cells:
        d.rectangle([a, b, c, e], fill=fills.get(n, (245, 245, 245)))
    wt = 0.12 * scale
    for n, (a, b, c, e) in cells:
        d.rectangle([a, b, c, e], outline=ink, width=max(2, int(wt * 0.55)))
    d.rectangle([X0, Y0, X1, Y1], outline=ink, width=int(wt * 1.6))
    dw = 0.85 * scale                                                                     # doors and their swings
    for n, (a, b, c, e) in cells[3:]:
        cx = a + (c - a) * 0.3
        d.rectangle([cx, b - wt, cx + dw, b + wt], fill=fills[n])
        d.line([cx, b, cx, b + dw], fill=ink, width=k * 2)
        d.arc([cx - dw, b - dw, cx + dw, b + dw], 0, 90, fill=(120, 120, 124), width=k)
    a, b, c, e = cells[0][1]
    d.rectangle([a + (c - a) * 0.5, e - wt, a + (c - a) * 0.5 + 1.6 * scale, e + wt], fill=fills["Couloir"])
    a, b, c, e = cells[1][1]
    d.rectangle([a - wt, b + (e - b) * 0.5, a + wt, b + (e - b) * 0.5 + 1.1 * scale], fill=fills["Salon"])
    ey = split + cor * 0.12                                                               # the entrance door
    d.rectangle([X1 - wt * 1.2, ey, X1 + wt * 1.2, ey + dw], fill=paper)
    d.line([X1, ey, X1 - dw, ey], fill=ink, width=k * 2)
    d.arc([X1 - dw, ey - dw, X1 + dw, ey + dw], 90, 180, fill=(120, 120, 124), width=k)

    def win(xa, xb, y):                                                                  # windows: three thin lines
        d.rectangle([xa, y - wt * 0.8, xb, y + wt * 0.8], fill=paper)
        for off in (-wt * 0.8, 0, wt * 0.8):
            d.line([xa, y + off, xb, y + off], fill=(90, 130, 170) if off == 0 else ink, width=k)
    for n, (a, b, c, e) in cells:
        if n in ("Couloir", "WC"):
            continue
        wwid = min((c - a) * 0.5, 1.6 * scale)
        win((a + c) / 2 - wwid / 2, (a + c) / 2 + wwid / 2, Y0 if b == Y0 else Y1)
    fl = (150, 150, 154)                                                                  # furniture in thin lines
    a, b, c, e = cells[0][1]
    sx0, sy0 = a + 0.35 * scale, b + (e - b) * 0.2
    d.rounded_rectangle([sx0, sy0, sx0 + 0.9 * scale, sy0 + 2.2 * scale], radius=8 * k, outline=fl, width=k)
    d.rectangle([sx0 + 1.3 * scale, sy0 + 0.6 * scale, sx0 + 1.9 * scale, sy0 + 1.6 * scale], outline=fl, width=k)
    tx, ty = c - 1.2 * scale, b + 1.2 * scale
    d.ellipse([tx - 0.55 * scale, ty - 0.55 * scale, tx + 0.55 * scale, ty + 0.55 * scale], outline=fl, width=k)
    a, b, c, e = cells[1][1]
    d.rectangle([a + 0.15 * scale, b + 0.15 * scale, c - 0.15 * scale, b + 0.75 * scale], outline=fl, width=k)
    for j in range(2):
        hx = a + (c - a) * (0.3 + 0.35 * j)
        d.ellipse([hx - 0.12 * scale, b + 0.33 * scale, hx + 0.12 * scale, b + 0.57 * scale], outline=fl, width=k)
    for n, (a, b, c, e) in cells:
        if n.startswith("Chambre"):
            bw2 = min(1.6, (c - a) / scale - 0.8) * scale
            bx = (a + c) / 2 - bw2 / 2
            bl = min(2.0, (e - b) / scale - 0.9) * scale
            d.rectangle([bx, e - bl - 0.1 * scale, bx + bw2, e - 0.1 * scale], outline=fl, width=k)
            d.rectangle([bx + 0.1 * scale, e - 0.6 * scale, bx + bw2 - 0.1 * scale, e - 0.15 * scale], outline=fl, width=k)
        if n == "SdB":
            d.rounded_rectangle([a + 0.15 * scale, e - 0.85 * scale, c - 0.15 * scale, e - 0.15 * scale], radius=10 * k, outline=fl, width=k)
    f1, f2, f3 = _font(18 * k), _font(14 * k), _font(9 * k)                               # names and surfaces
    total = 0.0
    for n, (a, b, c, e) in cells:
        area = (c - a) * (e - b) / scale / scale
        total += area
        if n == "Couloir":
            continue
        cx, cy = (a + c) / 2, (b + e) / 2
        if n.startswith("Chambre") or n in ("SdB", "WC"):
            cy = b + (e - b) * 0.28 + 6 * k
        d.text((cx, cy - 9 * k), n, font=f1, fill=ink, anchor="mm")
        s = f"{area:.1f}".replace(".", ",") + " m"
        d.text((cx, cy + 10 * k), s, font=f2, fill=(95, 95, 100), anchor="mm")
        tw = d.textlength(s, font=f2)
        d.text((cx + tw / 2 + 1 * k, cy + 6 * k), "2", font=f3, fill=(95, 95, 100), anchor="lm")
    dc = (110, 110, 116)                                                                  # overall dimensions
    yd = Y0 - 30 * k
    d.line([X0, yd, X1, yd], fill=dc, width=k)
    for x in (X0, X1):
        d.line([x, yd - 8 * k, x, yd + 8 * k], fill=dc, width=k)
        d.line([x - 5 * k, yd + 5 * k, x + 5 * k, yd - 5 * k], fill=dc, width=k)
    d.text(((X0 + X1) / 2, yd - 10 * k), f"{m_w:.2f}".replace(".", ",") + " m", font=f2, fill=dc, anchor="mm")
    xd = X0 - 35 * k
    d.line([xd, Y0, xd, Y1], fill=dc, width=k)
    for y in (Y0, Y1):
        d.line([xd - 8 * k, y, xd + 8 * k, y], fill=dc, width=k)
        d.line([xd - 5 * k, y + 5 * k, xd + 5 * k, y - 5 * k], fill=dc, width=k)
    lab = Image.new("L", (120 * k, 24 * k), 0)
    ImageDraw.Draw(lab).text((60 * k, 12 * k), f"{m_h:.2f}".replace(".", ",") + " m", font=f2, fill=255, anchor="mm")
    lab = lab.rotate(90, expand=True)
    im.paste(dc, (int(xd - 24 * k), int((Y0 + Y1) / 2 - 60 * k)), lab)
    nx, ny = (W - 30) * k, 30 * k                                                         # north arrow, scale bar
    d.polygon([(nx, ny - 14 * k), (nx + 7 * k, ny + 8 * k), (nx, ny + 3 * k), (nx - 7 * k, ny + 8 * k)], fill=sty["fabrics"][0])
    d.text((nx, ny + 18 * k), "N", font=f2, fill=ink, anchor="mm")
    by = Y1 + 25 * k
    for j in range(4):
        d.rectangle([X0 + j * scale, by, X0 + (j + 1) * scale, by + 5 * k], fill=ink if j % 2 == 0 else paper, outline=ink, width=1)
    d.text((X0 + 4 * scale + 8 * k, by + 3 * k), "4 m", font=f2, fill=dc, anchor="lm")
    s = f"Surface habitable {total:.1f}".replace(".", ",") + " m"
    d.text((X1 - 6 * k, by + 3 * k), s, font=f2, fill=ink, anchor="rm")
    d.text((X1 - 5 * k, by - 1 * k), "2", font=f3, fill=ink, anchor="lm")
    return im.reduce(k)


# ---------------------------------------------------------------------------------------------------------- entry
ROOMS = {"living": living, "bedroom": bedroom, "kitchen": kitchen, "bathroom": bathroom, "dining": dining,
         "office": office, "entrance": entrance, "balcony": balcony, "facade": facade}


def encode(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=QUALITY, optimize=True)
    return buf.getvalue()


def render(job) -> tuple[str, bytes]:
    """One picture: (kind, JPEG bytes), from (what, seed, style, rooms)."""
    what, seed, sty, rooms = job
    rng = random.Random(seed)
    if what == "plan":
        return "plan", encode(floor_plan(rng, sty, rooms))
    return "photo", encode(ROOMS[what](rng, sty))


def plan_jobs(rng: random.Random, n: int, rooms: int, plan: bool) -> list:
    """What the n pictures of a listing show: the living room first, then other rooms, the plan last when asked."""
    sty = listing_style(rng)
    extra = ["kitchen", "bedroom", "bathroom", "dining", "office", "entrance", "balcony", "facade"]
    weights = [5, 5 if rooms > 1 else 0.5, 4, 2, 2, 1.5, 2, 2]
    kinds = ["living"]
    while len(kinds) < n:
        k = rng.choices(extra, weights=weights)[0]
        if k not in kinds:
            kinds.append(k)
    if plan:
        kinds[n - 1] = "plan"
    return [(k, rng.getrandbits(64), sty, rooms) for k in kinds[:n]]


_POOL = None


def _pool():
    """Forked workers shared by the calls of one build; None where fork is unavailable (the pictures are then drawn
    one after the other, with the same bytes)."""
    global _POOL
    if _POOL is None:
        import multiprocessing as mp
        import os
        _POOL = False
        n = min(8, os.cpu_count() or 1)
        if n > 1 and "fork" in mp.get_all_start_methods() and sys.modules.get(__name__) is not None:
            import atexit
            _POOL = mp.get_context("fork").Pool(n)
            atexit.register(_POOL.terminate)
    return _POOL or None


def listing_pictures(rng: random.Random, n: int, rooms: int, plan: bool) -> list[tuple[str, bytes]]:
    """n pictures of one listing: [(kind, JPEG bytes)], kind "photo" or "plan" (the plan, when asked, comes last;
    the living room first)."""
    jobs = plan_jobs(rng, n, rooms, plan)
    pool = _pool()
    return pool.map(render, jobs) if pool else [render(j) for j in jobs]


# make_demo_data.py loads this file by path, outside sys.modules: register it, so that the workers find render() by name
if __name__ not in sys.modules:
    import types as _types
    _mod = _types.ModuleType(__name__)
    _mod.__dict__.update(globals())
    sys.modules[__name__] = _mod
