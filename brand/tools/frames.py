"""Captures deterministic frames of every logo animation state from index.html (animations are paused and
seeked with the Web Animations API), builds one strip per state in shots/, and checks that each one-shot
state ends on exactly the static mark. Usage: tools/.venv/bin/python tools/frames.py"""
import io, pathlib, sys
from PIL import Image, ImageChops, ImageDraw
from playwright.sync_api import sync_playwright
root = pathlib.Path(__file__).resolve().parent.parent
PLAN = {  # name: (variant, state, timestamps ms)
    "intro": ("symbol", "intro", [0, 150, 300, 450, 600, 750, 900, 1050, 1250, 1650]),
    "intro-lockup": ("lockup", "intro", [0, 300, 600, 800, 950, 1100, 1300, 1650]),
    "loading": ("symbol", "loading", [0, 300, 700, 1100, 1500, 2000, 2500, 3200]),
    "alert": ("symbol", "alert", [0, 100, 220, 340, 460, 600, 760, 950]),
}
ok = True
def close(a, b):
    """True when two frames match (tolerates sub-pixel antialiasing noise: no channel differs by more than 24/255)."""
    d = ImageChops.difference(a.convert('RGB'), b.convert('RGB'))
    return max(hi for lo, hi in d.getextrema()) <= 24, max(hi for lo, hi in d.getextrema())

with sync_playwright() as p:
    b = p.chromium.launch()
    for theme in ("light", "dark"):
        pg = b.new_page(viewport={"width": 900, "height": 400}, color_scheme=theme, device_scale_factor=2)
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto((root / "index.html").as_uri()); pg.wait_for_timeout(600)
        pg.evaluate("""() => { const d = document.createElement('div'); d.id = 'rig';
          d.style.cssText = 'position:fixed;inset:0;z-index:99;background:var(--bg);display:grid;place-items:center';
          d.innerHTML = '<span id="rigLogo"></span>'; document.body.append(d); }""")
        for name, (variant, state, stamps) in PLAN.items():
            w = 520 if variant == "lockup" else 240
            clip = {"x": 450 - w / 2, "y": 80, "width": w, "height": 240}
            pg.evaluate(f"window.rig = mountLogo(document.querySelector('#rigLogo'), {{variant:'{variant}', size:120, interactive:false}})")
            static = Image.open(io.BytesIO(pg.screenshot(clip=clip)))
            frames = []
            for t in stamps:
                pg.evaluate(f"""() => {{ const e = rig.el; e.dataset.state = ''; void e.getBoundingClientRect(); e.dataset.state = '{state}';
                  for (const a of e.getAnimations({{subtree:true}})) {{ a.pause(); a.currentTime = {t}; }} }}""")
                frames.append(Image.open(io.BytesIO(pg.screenshot(clip=clip))))
            strip = Image.new("RGB", (static.width * len(frames), static.height + 44), "white")
            d = ImageDraw.Draw(strip)
            for i, (f, t) in enumerate(zip(frames, stamps)):
                strip.paste(f, (i * static.width, 0)); d.text((i * static.width + 12, static.height + 12), f"{name} {t} ms", fill="black")
            out = root / "shots" / f"frames-{name}-{theme}.png"; strip.save(out)
            if state != "loading":
                # 1. last keyframe, still inside the animation: may differ by antialiasing only (layer rasterisation)
                d = ImageChops.difference(frames[-1].convert("RGB"), static.convert("RGB")).convert("L").point(lambda v: 255 if v > 24 else 0)
                n = sum(d.histogram()[255:]); box = d.getbbox()
                # 2. real time: once logo.js has put the logo back to rest, the picture must be the static mark, pixel for pixel
                pg.evaluate(f"rig.setState('{state}')"); pg.wait_for_timeout(2000)
                same, worst = close(Image.open(io.BytesIO(pg.screenshot(clip=clip))), static)
                ok &= same and worst == 0 and n < 0.008 * static.width * static.height
                print(f"{theme} {name}: last keyframe differs on {n} px of {static.width * static.height} (edge antialiasing, bbox {box}); after the end, identical to static: {same and worst == 0}")
        # reduced motion: every state must equal the static mark
        pg.emulate_media(reduced_motion="reduce", color_scheme=theme)
        pg.evaluate("window.rig = mountLogo(document.querySelector('#rigLogo'), {size:120, interactive:false})")
        clip = {"x": 330, "y": 80, "width": 240, "height": 240}
        static = Image.open(io.BytesIO(pg.screenshot(clip=clip))).convert("RGB")
        for state in ("intro", "loading", "alert"):
            pg.evaluate(f"rig.el.dataset.state = '{state}'"); pg.wait_for_timeout(350)
            same, worst = close(Image.open(io.BytesIO(pg.screenshot(clip=clip))), static)
            n = pg.evaluate("rig.el.getAnimations({subtree:true}).length")
            ok &= same and n == 0
            print(f"{theme} reduced-motion {state}: static={same} (diff {worst}), running animations={n}")
        print(theme, "page errors:", errs or "none"); ok &= not errs
        pg.close()
    b.close()
sys.exit(0 if ok else 1)
