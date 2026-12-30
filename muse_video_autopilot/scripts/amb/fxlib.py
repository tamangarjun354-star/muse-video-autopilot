"""
fxlib  -  smooth overlay effects for Arjun Ambient Video Maker (v2: every effect is a different design).
Made by Arjun Tamang

An effect = a design: style (sakura, snow, bokeh, light leak ...) + colour + HOW it moves (falls straight, blows
left / right, swirls, rises, floats) + WHERE it is (whole picture, from the top, the sides, the corners, the middle)
+ depth (flat, or deep with soft blurred pieces close to the camera).  Two effects in the list always differ in what
you SEE (motion, place, depth or colour) - never only in a number.  Amount, speed and size are picked by the
design itself and always stay natural.

Drawn on BLACK and used with the "screen" blend (black changes nothing).  Every clip is a perfect loop.

    effects()                  -> [{"id", "name", "style"}]   (same list every time)
    render(effect_id, folder, ffmpeg, seconds=30, width, height, fps, seamless=True) -> .mp4 path (cached)
    goes_with(a, b)            -> True when two effects make a good pair
"""
from __future__ import annotations

import math
import os
import random
import subprocess

try:
    import numpy as np
except Exception:          # pragma: no cover
    np = None

PALETTES = {
    "White": [(255, 255, 255)],
    "Warm Gold": [(255, 214, 140), (255, 190, 100)],
    "Peach": [(255, 196, 160), (255, 170, 130)],
    "Soft Pink": [(255, 180, 210), (255, 150, 190)],
    "Rose": [(255, 120, 140), (240, 90, 120)],
    "Lavender": [(200, 170, 255), (180, 150, 250)],
    "Sky": [(170, 210, 255), (140, 190, 255)],
    "Mint": [(170, 255, 220), (140, 240, 200)],
    "Emerald": [(120, 240, 170), (90, 220, 150)],
    "Amber": [(255, 170, 70), (255, 140, 50)],
    "Pastel Mix": [(255, 190, 210), (190, 210, 255), (200, 255, 220), (255, 230, 170)],
}

FALL = ["falls straight", "blows left", "blows right", "swirls"]
RISE = ["rises", "floats", "swirls", "drifts right"]
FLOAT = ["floats", "swirls", "drifts left", "drifts right"]
PLACES = ["whole picture", "from the top", "on the sides", "in the corners", "in the middle"]
DEPTHS = ["flat", "deep"]

# style -> (kind, palettes, motions)      kind "p" = particles, "f" = light field
STYLES = {
    "Sakura":       ("p", ["Soft Pink", "White", "Rose"], FALL),
    "Blossoms":     ("p", ["Soft Pink", "White", "Lavender", "Peach", "Warm Gold"], FALL),
    "Daisies":      ("p", ["White", "Warm Gold", "Lavender"], FALL),
    "Rose Petals":  ("p", ["Rose", "Soft Pink", "Peach"], FALL),
    "Lotus Petals": ("p", ["Soft Pink", "White", "Lavender"], FALL),
    "Petals":       ("p", ["Soft Pink", "White", "Peach", "Lavender"], FALL),
    "Leaves":       ("p", ["Warm Gold", "Amber", "Emerald"], FALL),
    "Maple Leaves": ("p", ["Amber", "Rose", "Warm Gold"], FALL),
    "Feathers":     ("p", ["White", "Peach", "Lavender", "Sky"], FALL),
    "Snow":         ("p", ["White", "Sky"], FALL),
    "Butterflies":  ("p", ["Lavender", "Sky", "Warm Gold", "Soft Pink", "White"], FLOAT),
    "Dandelion":    ("p", ["White", "Warm Gold"], FLOAT),
    "Hearts":       ("p", ["Rose", "Soft Pink", "Warm Gold"], RISE),
    "Bokeh":        ("p", ["White", "Warm Gold", "Peach", "Soft Pink", "Lavender", "Sky", "Mint", "Pastel Mix"], RISE),
    "Dust":         ("p", ["White", "Warm Gold", "Peach", "Sky", "Lavender"], FLOAT),
    "Sparkles":     ("p", ["White", "Warm Gold", "Sky", "Lavender", "Pastel Mix"], FLOAT),
    "Fireflies":    ("p", ["Warm Gold", "Emerald", "Mint"], FLOAT),
    "Embers":       ("p", ["Amber", "Warm Gold"], RISE),
    "Bubbles":      ("p", ["White", "Sky", "Mint", "Lavender"], RISE),
    "Stars":        ("p", ["White", "Sky", "Warm Gold"], ["floats", "drifts left", "drifts right"]),
    "Light Leak":   ("f", ["Warm Gold", "Peach", "Soft Pink", "Rose", "Amber", "Lavender", "Sky", "Pastel Mix"],
                     ["from the left", "from the right", "top left", "top right", "from the top"]),
    "Light Rays":   ("f", ["White", "Warm Gold", "Peach", "Sky"], ["top left", "from the top", "top right"]),
    "Soft Haze":    ("f", ["White", "Warm Gold", "Sky", "Lavender"], ["low", "middle", "whole picture"]),
    "Aurora":       ("f", ["Emerald", "Mint", "Lavender", "Sky", "Soft Pink"], ["high", "middle"]),
    "Sun Flare":    ("f", ["Warm Gold", "Peach", "Amber", "White", "Rose"], ["top left", "top right", "from the top", "left", "right"]),
    "Sunset Glow":  ("f", ["Amber", "Peach", "Rose", "Warm Gold", "Lavender"], ["low", "left", "right", "high"]),
    "Low Fog":      ("f", ["White", "Sky", "Lavender", "Peach"], ["low", "middle"]),
    # ---- old movie (film projector look)
    "Film Scratches": ("f", ["White", "Warm Gold", "Peach"], ["few", "many"]),
    "Film Dust":    ("f", ["White", "Warm Gold", "Peach"], ["light", "heavy"]),
    "Film Burn":    ("f", ["Amber", "Rose", "Warm Gold", "Peach"], ["left", "right", "corners", "top"]),
    "Projector Flicker": ("f", ["White", "Warm Gold", "Peach"], ["soft", "strong"]),
    # ---- spiritual / light designs
    "Sacred Geometry": ("f", ["Warm Gold", "White", "Lavender", "Sky", "Peach"], ["big centre", "centre", "top right", "top left"]),
    "Spirit Orbs":   ("f", ["Warm Gold", "White", "Lavender", "Sky", "Mint", "Soft Pink"], ["few", "some", "many"]),
    "Shooting Stars": ("f", ["White", "Sky", "Warm Gold"], ["rare", "some", "shower"]),
    "Light Rain":    ("f", ["White", "Sky"], ["light", "medium"]),
    "Light Streaks": ("f", ["Sky", "Warm Gold", "White", "Lavender", "Peach"], ["single", "few"]),
    "Water Light":   ("f", ["Sky", "Mint", "White", "Warm Gold"], ["low", "whole picture", "top"]),
    "Aura Glow":     ("f", ["Lavender", "Warm Gold", "Soft Pink", "Mint", "Sky", "Pastel Mix"], ["centre", "low centre", "behind top"]),
    "Stardust Spiral": ("f", ["White", "Warm Gold", "Lavender", "Sky"], ["centre", "top right", "top left"]),
    "Prism Light":   ("f", ["White"], ["top left", "top right", "left"]),
    "Sky Lanterns":  ("f", ["Amber", "Warm Gold", "Peach"], ["few", "many"]),
}
FIELD_MOTION = {"Light Leak": ["breathes", "drifts"], "Light Rays": ["sways", "pulses"],
                "Soft Haze": ["drifts left", "drifts right"], "Aurora": ["waves", "flows"],
                "Sun Flare": ["breathes", "drifts", "shimmers"], "Sunset Glow": ["breathes", "drifts"],
                "Low Fog": ["drifts left", "drifts right", "rolls"],
                "Film Scratches": ["jitter", "steady", "come and go"], "Film Dust": ["specks", "specks and hairs"],
                "Film Burn": ["now and then", "slow pulse"], "Projector Flicker": ["fast", "uneven"],
                "Sacred Geometry": ["turns left", "turns right"], "Spirit Orbs": ["float", "rise slowly"],
                "Shooting Stars": ["down left", "down right", "across"], "Light Rain": ["straight", "wind left", "wind right"],
                "Light Streaks": ["sweeps", "sways"], "Water Light": ["shimmers", "ripples"], "Aura Glow": ["breathes", "turns"],
                "Stardust Spiral": ["turns left", "turns right"], "Prism Light": ["drifts", "breathes"],
                "Sky Lanterns": ["rise", "drift right"]}
SOLID = {"Sakura", "Blossoms", "Daisies", "Rose Petals", "Lotus Petals", "Petals", "Leaves", "Maple Leaves", "Feathers",
         "Butterflies", "Dandelion", "Hearts", "Snow", "Bubbles", "Sacred Geometry", "Sky Lanterns", "Light Rain",
         "Shooting Stars"}     # drawn with their own colour (not as light)
SHARP = {"Sacred Geometry", "Shooting Stars", "Light Rain", "Stardust Spiral", "Sky Lanterns", "Film Scratches", "Film Dust"}
OLD_FILM = {"Film Scratches", "Film Dust", "Film Burn", "Projector Flicker"}
FALLING = {"Sakura", "Blossoms", "Daisies", "Rose Petals", "Lotus Petals", "Petals", "Leaves", "Maple Leaves", "Feathers", "Snow"}


def effects() -> list[dict]:
    out = []
    for st, (kind, pals, motions) in STYLES.items():
        for pal in pals:
            if kind == "p":
                places = PLACES if st != "Stars" else ["whole picture", "from the top", "in the corners"]
                for mo in motions:
                    for pl in places:
                        for dp in DEPTHS:
                            out.append({"id": f"{st}|{pal}|{mo}|{pl}|{dp}", "style": st,
                                        "name": f"{st} · {pal} · {mo} · {pl}{' · deep' if dp == 'deep' else ''}"})
            else:
                for pl in motions:
                    for mo in FIELD_MOTION[st]:
                        out.append({"id": f"{st}|{pal}|{pl}|{mo}", "style": st, "name": f"{st} · {pal} · {pl} · {mo}"})
    return out


def count() -> int:
    return len(effects())


def kind_of(eid: str) -> str:
    return STYLES.get(eid.split("|")[0], ("p",))[0]


def goes_with(a: str, b: str) -> bool:
    """Good pair = different styles, at most one falling thing, at most one light field, matching colours."""
    sa, pa = a.split("|")[:2]
    sb, pb = b.split("|")[:2]
    if sa == sb or sa not in STYLES or sb not in STYLES:
        return False
    if (sa in OLD_FILM) != (sb in OLD_FILM):
        pass                                     # an old-film layer goes with anything
    elif kind_of(a) == "f" and kind_of(b) == "f":
        return False
    if {sa, sb} & {"Sun Flare", "Sunset Glow"} and {sa, sb} & {"Snow", "Stars", "Aurora"}:
        return False
    if sa in FALLING and sb in FALLING:
        return False
    if {sa, sb} & {"Snow"} and {sa, sb} & {"Embers", "Fireflies", "Butterflies", "Hearts"}:
        return False
    if {sa, sb} == {"Embers", "Bubbles"}:
        return False
    def warm(p): return p in ("Warm Gold", "Peach", "Amber", "Rose", "Soft Pink")
    def cool(p): return p in ("Sky", "Mint", "Emerald", "Lavender")
    if (warm(pa) and cool(pb)) or (cool(pa) and warm(pb)):
        return False
    return True


# Calm motion: every design moves at 70% of its old speed (slow, smooth, natural - like real dust / bokeh / light).
# Slower by design (fewer pixels per frame), never by stretching frames, so it stays perfectly smooth.
CALM = 0.7


def _feel(eid: str):
    """Amount / speed / size chosen by the design itself - always in the natural range."""
    r = random.Random("feel:" + eid)
    return r.uniform(0.75, 1.1), r.uniform(0.8, 1.2) * CALM, r.uniform(0.85, 1.2)


def _params(eid: str) -> dict:
    p = eid.split("|")
    st = p[0]
    d = {"style": st, "cols": PALETTES[p[1]]}
    if STYLES[st][0] == "p":
        d.update(motion=p[2], place=p[3], depth=p[4])
    else:
        d.update(place=p[2], motion=p[3])
    d["amt"], d["spd"], d["siz"] = _feel(eid)
    return d


def _sprite(shape: str, r: int, color, rng) -> "np.ndarray":
    """float32 (h, w, 3) light sprite on black."""
    s = max(3, int(r * 2 + 4))
    yy, xx = np.mgrid[0:s, 0:s].astype(np.float32)
    cx = cy = (s - 1) / 2
    dx, dy = xx - cx, yy - cy
    d = np.sqrt(dx * dx + dy * dy) / max(1.0, r)
    if shape == "orb":            # soft bokeh disc, slightly brighter rim
        a = np.clip(1.2 - d, 0, 1) ** 1.2 * 0.55 + np.exp(-((d - 0.85) ** 2) / 0.01) * 0.12
        a *= d < 1.05
    elif shape == "dot":          # gaussian
        a = np.exp(-(d * d) * 3.0)
    elif shape == "glow":         # bright core + wide glow
        a = np.exp(-(d * d) * 9.0) + 0.35 * np.exp(-(d * d) * 1.6)
    elif shape == "star":         # 4 point twinkle
        core = np.exp(-(d * d) * 10.0)
        arms = (np.exp(-(dx / max(1, r) * 6) ** 2) * np.exp(-np.abs(dy) / max(1, r) * 2.2) +
                np.exp(-(dy / max(1, r) * 6) ** 2) * np.exp(-np.abs(dx) / max(1, r) * 2.2))
        a = core + 0.6 * arms
    elif shape == "ring":         # bubble
        a = np.exp(-((d - 0.8) ** 2) / 0.012) * 0.7 + np.exp(-((dx / max(1, r) + 0.35) ** 2 + (dy / max(1, r) + 0.35) ** 2) / 0.02) * 0.6
    elif shape in ("petal", "leaf"):
        ang = rng.uniform(0, math.pi)
        ca, sa = math.cos(ang), math.sin(ang)
        u, v = (dx * ca + dy * sa) / max(1, r), (-dx * sa + dy * ca) / max(1, r)
        if shape == "petal":
            q = (u / 1.0) ** 2 + (v / 0.55) ** 2
        else:
            q = (u / 1.0) ** 2 + (v / (0.42 * (1 - 0.6 * np.abs(u)) + 1e-3)) ** 2
        a = np.clip(1.15 - q, 0, 1) ** 0.7 * (0.75 + 0.25 * np.clip(1 - np.abs(u), 0, 1))
    else:
        a = np.exp(-(d * d) * 3.0)
    a = a.astype(np.float32)
    return a[..., None] * (np.array(color, np.float32) / 255.0)


ROTATING = {"petal", "leaf", "blossom", "sakura", "daisy", "rosepetal", "lotus", "maple", "dandelion", "feather", "heart"}


def _shape(shape: str, r: int, color, angle: float = 0.0, sx: float = 1.0, center=None) -> "np.ndarray":
    """Shaped sprites (flowers, leaves, butterflies ...) at a given rotation; soft edges (no jaggies)."""
    s = max(5, int(r * 2 + 6))
    yy, xx = np.mgrid[0:s, 0:s].astype(np.float32)
    c = (s - 1) / 2
    dx, dy = (xx - c) / max(1, r), (yy - c) / max(1, r)
    ca, sa = math.cos(angle), math.sin(angle)
    u, v = dx * ca + dy * sa, -dx * sa + dy * ca
    u = u / max(0.05, sx)
    d = np.sqrt(u * u + v * v)
    th = np.arctan2(v, u)
    edge = 1.6 / max(2.0, r)                      # soft edge width
    def fill(inside):                              # inside > 0 inside the shape
        return np.clip(inside / edge, 0, 1)
    cen = None
    if shape == "blossom":
        rr = 0.5 + 0.5 * np.abs(np.cos(2.5 * th)) ** 0.8
        a = fill(rr - d) * (0.7 + 0.3 * np.clip(d / rr, 0, 1))
        cen = np.exp(-(d / 0.18) ** 2)
    elif shape == "sakura":
        lob = np.abs(np.cos(2.5 * th))
        notch = 1 - 0.28 * np.exp(-((np.mod(th * 5 / (2 * np.pi) + 0.5, 1) - 0.5) ** 2) / 0.004)
        rr = (0.45 + 0.55 * lob ** 0.7) * notch
        a = fill(rr - d) * (0.65 + 0.35 * np.clip(d / np.maximum(rr, 1e-3), 0, 1))
        cen = np.exp(-(d / 0.14) ** 2)
    elif shape == "daisy":
        rr = 0.3 + 0.7 * np.abs(np.cos(7 * th)) ** 2.2
        a = fill(rr - d) * 0.9
        cen = np.exp(-(d / 0.22) ** 2)
    elif shape == "rosepetal":                     # rounded cupped petal, darker toward the edge
        q = (u / 1.0) ** 2 + ((v + 0.15 * u * u) / 0.8) ** 2
        a = fill(1 - np.sqrt(q)) * (1.0 - 0.35 * np.clip(np.sqrt(q), 0, 1))
    elif shape == "lotus":
        q = (u / 1.0) ** 2 + (v / (0.38 * (1 - 0.75 * np.abs(u)) + 1e-3)) ** 2
        a = fill(1 - np.sqrt(q)) * (0.6 + 0.4 * (1 - np.abs(u)))
    elif shape == "maple":
        rr = 0.3 + 0.7 * np.abs(np.cos(2.5 * th)) ** 2.2 * (0.85 + 0.15 * np.abs(np.cos(7.5 * th)))
        a = fill(rr - d) * 0.9 + fill(0.06 - np.abs(u)) * (v > 0) * (v < 1.25) * 0.8
    elif shape == "butterfly":
        rr = (0.25 + 0.75 * np.abs(np.sin(th)) ** 0.8) * (0.8 + 0.2 * np.cos(4 * th))
        a = fill(rr - d) * 0.85 + fill(0.05 - np.abs(u)) * (np.abs(v) < 0.5) * 0.6
    elif shape == "dandelion":
        ray = np.exp(-((np.sin(6 * th) * d * r) / 0.9) ** 2) * (d < 1) * 0.45
        tips = np.exp(-((d - 1) / 0.08) ** 2) * np.exp(-((np.sin(6 * th) * r) / 1.2) ** 2) * 0.7
        a = ray + tips + np.exp(-(d / 0.12) ** 2)
    elif shape == "feather":
        q = (u / 1.0) ** 2 + (v / (0.3 * (1 - 0.5 * np.abs(u - 0.2)) + 1e-3)) ** 2
        a = fill(1 - np.sqrt(q)) * 0.55 * (0.7 + 0.3 * np.abs(np.sin(u * 18))) + fill(0.04 - np.abs(v)) * (np.abs(u) < 1) * 0.5
    elif shape == "heart":
        X, Y = u * 1.15, -v * 1.15 + 0.15
        f = (X * X + Y * Y - 1) ** 3 - X * X * Y ** 3
        a = np.clip(-f / 0.05, 0, 1) * 0.9
    else:
        a = np.exp(-(d * d) * 3.0)
    a = np.clip(a, 0, 1.4).astype(np.float32)
    out = a[..., None] * (np.array(color, np.float32) / 255.0)
    if cen is not None:
        cc = np.array(center or (255, 214, 120), np.float32) / 255.0
        out = out * (1 - cen[..., None] * 0.8) + cen[..., None].astype(np.float32) * cc * 0.9
    return out.astype(np.float32)


def _blit(frame, spr, x, y, k):
    """Add a sprite at a SUB-PIXEL position (bilinear): slow movement glides instead of jumping 1 px at a time."""
    h, w = spr.shape[:2]
    fx0, fy0 = x - w / 2, y - h / 2
    ix, iy = math.floor(fx0), math.floor(fy0)
    ax, ay = fx0 - ix, fy0 - iy
    if ax > 0.01 or ay > 0.01:
        sp = np.zeros((h + 1, w + 1, spr.shape[2]), np.float32)
        sp[:h, :w] += spr * ((1 - ax) * (1 - ay))
        sp[:h, 1:] += spr * (ax * (1 - ay))
        sp[1:, :w] += spr * ((1 - ax) * ay)
        sp[1:, 1:] += spr * (ax * ay)
        spr = sp
        h, w = spr.shape[:2]
    H, W = frame.shape[:2]
    x0, y0 = ix, iy
    x1, y1 = x0 + w, y0 + h
    if x1 <= 0 or y1 <= 0 or x0 >= W or y0 >= H:
        return
    sx0, sy0 = max(0, -x0), max(0, -y0)
    sx1, sy1 = w - max(0, x1 - W), h - max(0, y1 - H)
    frame[max(0, y0):min(H, y1), max(0, x0):min(W, x1)] += spr[sy0:sy1, sx0:sx1] * k


def _cycles(per_second: float, seconds: float, seamless: bool, minimum: int = 1) -> float:
    """How many times a motion repeats in the clip.  Real speed in the world (per second) stays the same for any
    clip length; for a seamless loop it is rounded to whole repeats (so the end meets the start)."""
    c = per_second * seconds
    return float(max(minimum, int(round(c)))) if seamless else c


def _place_mask(place: str, x: float, y: float) -> float:
    """0..1 visibility of a particle at (x, y) in 0..1 picture coordinates - gives the effect its place."""
    if place == "from the top":
        return max(0.0, min(1.0, 1.25 - y * 1.6))
    if place == "on the sides":
        e = min(x, 1 - x)
        return max(0.0, min(1.0, (0.3 - e) / 0.18))
    if place == "in the corners":
        dx, dy = min(x, 1 - x), min(y, 1 - y)
        d = math.hypot(dx * 1.6, dy)
        return max(0.0, min(1.0, (0.42 - d) / 0.2))
    if place == "in the middle":
        d = math.hypot((x - 0.5) * 1.5, (y - 0.5))
        return max(0.0, min(1.0, (0.42 - d) / 0.18))
    return 1.0


CFG = {
    #               shape        count  radius  speed  sway  twinkle  bright
    "Bokeh":        ("orb",        26,   26,     0.5,   18,   0.35,    0.55),
    "Dust":         ("dot",       130,    3.2,   0.35,  22,   0.6,     0.9),
    "Sparkles":     ("star",       55,    7,     0.2,    8,   1.0,     0.95),
    "Petals":       ("petal",      20,   13,     1.0,   45,   0.15,    0.85),
    "Leaves":       ("leaf",       16,   14,     0.9,   55,   0.1,     0.8),
    "Snow":         ("dot",       160,    4,     1.0,   20,   0.2,     0.9),
    "Fireflies":    ("glow",       28,    8,     0.25,  40,   0.9,     0.9),
    "Embers":       ("glow",       45,    5,     0.9,   26,   0.7,     0.9),
    "Bubbles":      ("ring",       20,   16,     0.6,   20,   0.15,    0.6),
    "Stars":        ("star",       70,    5,     0.1,    2,   1.0,     0.8),
    "Blossoms":     ("blossom",    14,   15,     0.8,   45,   0.1,     0.85),
    "Sakura":       ("sakura",     18,   12,     0.9,   55,   0.1,     0.85),
    "Daisies":      ("daisy",      12,   16,     0.7,   40,   0.1,     0.85),
    "Rose Petals":  ("rosepetal",  18,   13,     0.9,   50,   0.1,     0.85),
    "Lotus Petals": ("lotus",      14,   16,     0.7,   45,   0.1,     0.8),
    "Maple Leaves": ("maple",      12,   16,     0.8,   60,   0.1,     0.8),
    "Butterflies":  ("butterfly",   9,   15,     0.35,  70,   0.0,     0.8),
    "Dandelion":    ("dandelion",  16,   12,     0.4,   60,   0.1,     0.7),
    "Feathers":     ("feather",    10,   18,     0.5,   70,   0.05,    0.65),
    "Hearts":       ("heart",      14,   11,     0.5,   30,   0.2,     0.75),
}


def _blur_sprite(spr, sigma):
    if sigma < 0.6:
        return spr
    pad = int(sigma * 3) + 1
    big = np.zeros((spr.shape[0] + 2 * pad, spr.shape[1] + 2 * pad, 3), np.float32)
    big[pad:-pad, pad:-pad] = spr
    return np.stack([_blur(big[..., c], sigma) for c in range(3)], -1).astype(np.float32)


def _frames_particles(v, W, H, n_frames, rng, seconds=30.0, seamless=True):
    """Yield float frames.  Every motion is periodic over the clip -> seamless loop."""
    T = n_frames
    st, cols, motion, place, depth = v["style"], v["cols"], v["motion"], v["place"], v["depth"]
    amt, spd, siz = v["amt"], v["spd"], v["siz"]
    shape, n, rad, speed, sway, tw, br = CFG[st]
    area = {"whole picture": 1.0, "from the top": 0.6, "on the sides": 0.45, "in the corners": 0.35, "in the middle": 0.4}[place]
    n = max(5, int(n * amt * (0.6 + 0.4 / area)))
    pad = max(8, int(round(H * 0.08)))
    spanx, spany = W + 2 * pad, H + 2 * pad
    deep = depth == "deep"
    parts = []
    for i in range(n):
        layer = rng.uniform(0.35, 1.75) if deep else rng.uniform(0.6, 1.0)     # deep: close pieces big + soft
        r = max(1.2, rad * siz * rng.uniform(0.6, 1.3))
        col = cols[i % len(cols)]
        rad_px = max(1, int(round(r * layer)))
        if shape in ROTATING:
            a0 = rng.uniform(0, math.pi)
            sh = {"petal": "rosepetal", "leaf": "lotus"}.get(shape, shape)
            spr = [_shape(sh, rad_px, col, a0 + j * math.pi / 6) for j in range(12)]
            spin = rng.choice([-1, 1]) * _cycles(rng.uniform(1 / 40, 1 / 15) * spd, seconds, seamless) \
                if shape not in ("heart", "dandelion") else rng.choice([-1, 0, 1]) * _cycles(1 / 60, seconds, seamless)
        elif shape == "butterfly":
            a0 = rng.uniform(-0.6, 0.6) - math.pi / 2
            spr = [_shape(shape, rad_px, col, a0, sx=0.25 + 0.75 * abs(math.cos(j * math.pi / 8))) for j in range(8)]
            spin = 0
        else:
            spr = [_sprite(shape, rad_px, col, rng)]
            spin = 0
        if deep and layer > 1.15:                       # out-of-focus pieces near the camera
            sg = (layer - 1.1) * rad_px * (0.12 if (shape in ROTATING or shape == "butterfly") else 0.35) + 0.6
            spr = [_blur_sprite(s_, sg) for s_ in spr]
        bright = br * (min(1.0, layer) if not deep else (0.55 if layer > 1.15 else min(1.0, layer)))
        vpx = speed * 32.0 * spd * min(1.3, layer) * rng.uniform(0.8, 1.2) * (H / 540.0)
        vy = vx = 0.0
        orbit = 0.0
        if motion in ("falls straight", "blows left", "blows right", "swirls"):
            vy = -_cycles(vpx / spany, seconds, seamless)
            if motion == "blows left":
                vx = -_cycles(vpx * 0.7 / spanx, seconds, seamless)
            elif motion == "blows right":
                vx = _cycles(vpx * 0.7 / spanx, seconds, seamless)
            elif motion == "swirls":
                orbit = rng.uniform(0.05, 0.12) * H
        elif motion == "rises":
            vy = _cycles(vpx / spany, seconds, seamless)
        elif motion == "drifts right":
            vx = _cycles(vpx * 0.8 / spanx, seconds, seamless)
            vy = _cycles(vpx * 0.15 / spany, seconds, seamless, 0)
        elif motion == "drifts left":
            vx = -_cycles(vpx * 0.8 / spanx, seconds, seamless)
            vy = _cycles(vpx * 0.15 / spany, seconds, seamless, 0)
        elif motion == "floats":
            orbit = rng.uniform(0.02, 0.06) * H
        parts.append(dict(spr=spr, x=rng.uniform(0, spanx), y=rng.uniform(0, spany), vx=vx, vy=vy,
                          orbit=orbit, of=_cycles(rng.uniform(0.02, 0.05) * spd, seconds, seamless) if orbit else 0,
                          oph=rng.uniform(0, 6.283),
                          sw=sway * rng.uniform(0.4, 1.3) * siz * (0.4 if orbit else 1.0), swf=_cycles(rng.uniform(0.02, 0.06) * CALM, seconds, seamless),
                          ph=rng.uniform(0, 6.283),
                          twf=_cycles(rng.uniform(0.08, 0.3) * CALM, seconds, seamless), tph=rng.uniform(0, 6.283),
                          k=bright * rng.uniform(0.6, 1.0), spin=spin,
                          flap=_cycles(rng.uniform(0.6, 1.1), seconds, seamless) if shape == "butterfly" else 0))
    for f in range(T):
        u = f / T
        fr = np.zeros((H, W, 3), np.float32)
        for p in parts:
            yy = (p["y"] - p["vy"] * u * spany) % spany - pad
            xx = (p["x"] + p["vx"] * u * spanx + p["sw"] * math.sin(2 * math.pi * p["swf"] * u + p["ph"])) % spanx - pad
            if p["orbit"]:
                a = 2 * math.pi * p["of"] * u + p["oph"]
                xx += p["orbit"] * math.cos(a) * 1.3
                yy += p["orbit"] * math.sin(a)
            m = _place_mask(place, xx / W, yy / H)
            if m <= 0.01:
                continue
            k = p["k"] * m * (1 - tw * 0.5 + tw * 0.5 * math.sin(2 * math.pi * p["twf"] * u + p["tph"]))
            sp = p["spr"]
            if p["flap"]:
                j = int(u * p["flap"] * 2 * len(sp)) % (2 * len(sp))
                j = j if j < len(sp) else 2 * len(sp) - 1 - j
            elif len(sp) > 1:
                j = int(round(u * p["spin"] * len(sp))) % len(sp)
            else:
                j = 0
            _blit(fr, sp[j], xx, yy, k)
        yield fr


def _blur(a, sigma):
    """Separable gaussian blur (numpy only)."""
    if sigma <= 0.5:
        return a
    r = int(sigma * 3)
    x = np.arange(-r, r + 1, dtype=np.float32)
    k = np.exp(-(x * x) / (2 * sigma * sigma))
    k /= k.sum()
    out = np.apply_along_axis(lambda m: np.convolve(m, k, mode="same"), 0, a)
    return np.apply_along_axis(lambda m: np.convolve(m, k, mode="same"), 1, out)


def _frames_field(v, W, H, n_frames, rng, seconds=30.0, seamless=True):
    T = n_frames
    st, cols, place, motion, amt, spd = v["style"], v["cols"], v["place"], v["motion"], v["amt"], v["spd"]
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    xn, yn = xx / W, yy / H
    if st == "Light Leak":
        anchor = {"from the left": (-0.1, 0.45), "from the right": (1.1, 0.45), "top left": (-0.05, -0.05),
                  "top right": (1.05, -0.05), "from the top": (0.5, -0.15)}[place]
        blobs = []
        for i in range(3):
            blobs.append(dict(c=np.array(cols[i % len(cols)], np.float32) / 255,
                              cx=anchor[0] + rng.uniform(-0.12, 0.12), cy=anchor[1] + rng.uniform(-0.12, 0.12),
                              ax=rng.uniform(0.05, 0.2) * (2.0 if motion == "drifts" else 0.6),
                              ay=rng.uniform(0.04, 0.12) * (2.0 if motion == "drifts" else 0.6),
                              f=_cycles(spd * rng.uniform(0.012, 0.025), seconds, seamless),
                              ph=rng.uniform(0, 6.283), r=rng.uniform(0.35, 0.6)))
        for f in range(T):
            u = f / T
            fr = np.zeros((H, W, 3), np.float32)
            for b in blobs:
                cx = b["cx"] + b["ax"] * math.sin(2 * math.pi * b["f"] * u + b["ph"])
                cy = b["cy"] + b["ay"] * math.cos(2 * math.pi * b["f"] * u + b["ph"])
                d2 = ((xn - cx) * W / H) ** 2 + (yn - cy) ** 2
                pul = (0.65 + 0.35 * math.sin(2 * math.pi * b["f"] * u + b["ph"] * 1.7)) if motion == "breathes" else 0.85
                fr += np.exp(-d2 / (b["r"] ** 2))[..., None] * b["c"] * 0.26 * amt * pul
            yield fr
    elif st == "Light Rays":
        ox = {"top left": rng.uniform(0.0, 0.2), "from the top": rng.uniform(0.4, 0.6), "top right": rng.uniform(0.8, 1.0)}[place]
        oy = -0.15
        rays = [dict(a=rng.uniform(-0.9, 0.9) + (0.45 if place == "top left" else -0.45 if place == "top right" else 0),
                     w=rng.uniform(0.03, 0.08), f=_cycles(spd * rng.uniform(0.015, 0.035), seconds, seamless),
                     ph=rng.uniform(0, 6.283)) for _ in range(7)]
        ang = np.arctan2(xn - ox, (yn - oy)).astype(np.float32)
        dist = np.sqrt((xn - ox) ** 2 + (yn - oy) ** 2)
        fade = np.clip(1.25 - dist, 0, 1) ** 1.5
        c = np.array(cols[0], np.float32) / 255
        for f in range(T):
            u = f / T
            m = np.zeros((H, W), np.float32)
            for r in rays:
                sw = 0.08 if motion == "sways" else 0.02
                a = r["a"] + sw * math.sin(2 * math.pi * r["f"] * u + r["ph"])
                pul = (0.6 + 0.4 * math.sin(2 * math.pi * r["f"] * u + r["ph"])) if motion == "pulses" else 0.8
                m += np.exp(-((ang - a) / r["w"]) ** 2) * pul
            yield (m * fade * 0.32 * amt)[..., None] * c
    elif st == "Soft Haze":
        g = np.random.default_rng(rng.randrange(1 << 30)).random((H // 8 + 1, W // 8 + 1)).astype(np.float32)
        g = _blur(np.tile(g, (3, 3)), 6)[g.shape[0]:2 * g.shape[0], g.shape[1]:2 * g.shape[1]]
        g = (g - g.min()) / max(1e-6, g.max() - g.min())
        from PIL import Image
        tile = np.asarray(Image.fromarray((g * 255).astype(np.uint8)).resize((W, H), Image.BICUBIC), np.float32) / 255
        band = {"low": np.clip((yn - 0.45) / 0.35, 0, 1), "middle": np.exp(-((yn - 0.55) / 0.22) ** 2),
                "whole picture": np.ones_like(yn)}[place]
        c = np.array(cols[0], np.float32) / 255
        laps = _cycles(spd * 0.012, seconds, seamless)
        sgn = -1 if motion == "drifts left" else 1
        for f in range(T):
            u = f / T
            sx = int(round(u * laps * W)) % W
            sx2 = int(round(u * (laps * 1.6 + (1 if seamless else 0)) * W)) % W
            m = np.roll(tile, sgn * sx, axis=1)
            m2 = np.roll(tile[::-1], sgn * sx2, axis=1)
            yield ((0.6 * m + 0.4 * m2) ** 2 * band * 0.24 * amt)[..., None] * c
    elif st == "Sun Flare":
        ax, ay = {"top left": (0.12, 0.08), "top right": (0.88, 0.08), "from the top": (0.5, -0.02),
                  "left": (0.04, 0.35), "right": (0.96, 0.35)}[place]
        c = np.array(cols[0], np.float32) / 255
        c2 = np.array(cols[-1], np.float32) / 255
        f1 = _cycles(spd * rng.uniform(0.012, 0.022), seconds, seamless)
        f2 = _cycles(spd * rng.uniform(0.03, 0.06), seconds, seamless)
        ph = rng.uniform(0, 6.283)
        ghosts = [(rng.uniform(0.35, 1.6), rng.uniform(0.012, 0.05), rng.uniform(0.25, 0.6)) for _ in range(5)]
        asp = W / H
        for f in range(T):
            u = f / T
            dx = (0.025 if motion == "drifts" else 0.008) * math.sin(2 * math.pi * f1 * u + ph)
            dy = (0.015 if motion == "drifts" else 0.005) * math.cos(2 * math.pi * f1 * u + ph)
            cx, cy = ax + dx, ay + dy
            br = 0.85 + 0.15 * math.sin(2 * math.pi * f1 * u + ph * 1.3)
            if motion == "shimmers":
                br *= 0.92 + 0.08 * math.sin(2 * math.pi * f2 * u)
            d2 = ((xn - cx) * asp) ** 2 + (yn - cy) ** 2
            core = np.exp(-d2 / 0.003) * 0.6 + np.exp(-d2 / 0.05) * 0.55 + np.exp(-d2 / 0.4) * 0.32
            streak = np.exp(-((yn - cy) / 0.006) ** 2) * np.exp(-(((xn - cx) * asp) / 0.55) ** 2) * 0.22
            fr = (core * br)[..., None] * c + (streak * br)[..., None] * (0.5 * c + 0.5)
            vx, vy = 0.5 - cx, 0.5 - cy                       # ghosts on the line through the middle
            for (t_, r_, k_) in ghosts:
                gx, gy = cx + vx * t_, cy + vy * t_
                g2 = ((xn - gx) * asp) ** 2 + (yn - gy) ** 2
                ring = np.exp(-g2 / (r_ * r_)) * 0.08 * k_
                fr += ring[..., None] * c2
            yield fr * 0.9 * amt
    elif st == "Sunset Glow":
        c = np.array(cols[0], np.float32) / 255
        c2 = np.array(cols[-1], np.float32) / 255
        f1 = _cycles(spd * rng.uniform(0.01, 0.02), seconds, seamless)
        ph = rng.uniform(0, 6.283)
        for f in range(T):
            u = f / T
            w = math.sin(2 * math.pi * f1 * u + ph)
            off = (0.05 if motion == "drifts" else 0.0) * w
            if place == "low":
                m = np.clip((yn - (0.45 + off)) / 0.55, 0, 1) ** 1.6
            elif place == "high":
                m = np.clip(((0.55 + off) - yn) / 0.55, 0, 1) ** 1.6
            elif place == "left":
                m = np.clip(((0.55 + off) - xn) / 0.55, 0, 1) ** 1.6
            else:
                m = np.clip((xn - (0.45 + off)) / 0.55, 0, 1) ** 1.6
            br = 0.8 + 0.2 * w if motion == "breathes" else 0.9
            mix = (yn if place in ("low", "high") else xn)[..., None]
            yield (m * br * 0.42 * amt)[..., None] * (c * (1 - mix) + c2 * mix)
    elif st == "Low Fog":
        g = np.random.default_rng(rng.randrange(1 << 30)).random((H // 10 + 1, W // 10 + 1)).astype(np.float32)
        g = _blur(np.tile(g, (3, 3)), 5)[g.shape[0]:2 * g.shape[0], g.shape[1]:2 * g.shape[1]]
        g = (g - g.min()) / max(1e-6, g.max() - g.min())
        from PIL import Image
        tile = np.asarray(Image.fromarray((g * 255).astype(np.uint8)).resize((W, H), Image.BICUBIC), np.float32) / 255
        band = np.clip((yn - 0.5) / 0.35, 0, 1) if place == "low" else np.exp(-((yn - 0.6) / 0.18) ** 2)
        c = np.array(cols[0], np.float32) / 255
        laps = _cycles(spd * 0.01, seconds, seamless)
        sgn = -1 if motion == "drifts left" else 1
        for f in range(T):
            u = f / T
            sx = int(round(u * laps * W)) % W
            m = np.roll(tile, sgn * sx, axis=1)
            if motion == "rolls":
                m2 = np.roll(tile[::-1, ::-1], -sx * 2 % W, axis=1)
                m = 0.55 * m + 0.45 * m2
            yield ((m ** 1.3) * band * 0.5 * amt)[..., None] * c
    elif st == "Film Scratches":
        c = np.array(cols[0], np.float32) / 255
        n = 4 if place == "few" else 10
        ev = []
        for _ in range(n * 3):                       # scratch events spread over the loop
            start = rng.randrange(T)
            ev.append(dict(t0=start, life=rng.randint(int(0.3 * T / seconds * 1) + 1, int(2.2 * T / seconds) + 2),
                           x=rng.uniform(0.05, 0.95), w=rng.uniform(0.35, 0.9), k=rng.uniform(0.12, 0.3),
                           y0=rng.choice([0.0, 0.0, rng.uniform(0, 0.5)]), y1=rng.choice([1.0, 1.0, rng.uniform(0.5, 1)]),
                           drift=rng.uniform(-0.002, 0.002)))
        if motion == "come and go":
            ev = ev[: n * 2]
        cols_x = np.arange(W, dtype=np.float32)
        for f in range(T):
            m = np.zeros((H, W), np.float32)
            for e in ev:
                a = (f - e["t0"]) % T
                if a >= e["life"]:
                    continue
                jit = rng.uniform(-1.5, 1.5) if motion == "jitter" else 0.0
                xc = (e["x"] + e["drift"] * a) * W + jit
                prof = np.exp(-((cols_x - xc) / e["w"]) ** 2) * e["k"] * (0.75 + 0.25 * rng.random())
                ya, yb = int(e["y0"] * H), int(e["y1"] * H)
                m[ya:yb] += prof[None, :]
            yield m[..., None] * c * amt
    elif st == "Film Dust":
        from PIL import Image, ImageDraw
        c = np.array(cols[0], np.float32) / 255
        nmax = 6 if place == "light" else 16
        hairs = motion == "specks and hairs"
        for f in range(T):
            im = Image.new("L", (W, H), 0)
            d = ImageDraw.Draw(im)
            for _ in range(rng.randint(0, nmax)):
                x, y = rng.uniform(0, W), rng.uniform(0, H)
                r = rng.uniform(0.4, 1.4) * (H / 540)
                d.ellipse((x - r, y - r * rng.uniform(0.6, 1.4), x + r, y + r), fill=rng.randint(110, 220))
            if hairs and rng.random() < 0.18:
                x, y = rng.uniform(0, W), rng.uniform(0, H)
                pts = [(x, y)]
                a = rng.uniform(0, 6.28)
                for _ in range(6):
                    a += rng.uniform(-0.8, 0.8)
                    x += math.cos(a) * 9 * H / 540
                    y += math.sin(a) * 9 * H / 540
                    pts.append((x, y))
                d.line(pts, fill=rng.randint(120, 200), width=max(1, int(H / 540)))
            yield (np.asarray(im, np.float32) / 255 * 0.75 * amt)[..., None] * c
    elif st == "Film Burn":
        c = np.array(cols[0], np.float32) / 255
        c2 = np.array(cols[-1], np.float32) / 255
        anchors = {"left": [(-0.05, 0.5)], "right": [(1.05, 0.5)], "corners": [(-0.02, -0.02), (1.02, 1.02)],
                   "top": [(0.5, -0.1)]}[place]
        asp = W / H
        f1 = _cycles(spd * rng.uniform(0.05, 0.09), seconds, seamless)
        ph = rng.uniform(0, 6.283)
        for f in range(T):
            u = f / T
            w = math.sin(2 * math.pi * f1 * u + ph)
            if motion == "now and then":
                k = max(0.0, w) ** 3
            else:
                k = 0.45 + 0.35 * w
            fr = np.zeros((H, W, 3), np.float32)
            for (ax, ay) in anchors:
                d2 = ((xn - ax) * asp) ** 2 + (yn - ay) ** 2
                fr += np.exp(-d2 / 0.12)[..., None] * c * 0.55 + np.exp(-d2 / 0.03)[..., None] * c2 * 0.35
            yield fr * k * amt
    elif st == "Projector Flicker":
        c = np.array(cols[0], np.float32) / 255
        base = 0.025 if place == "soft" else 0.05
        vig = np.clip(1.15 - np.sqrt(((xn - 0.5) * 1.2) ** 2 + (yn - 0.5) ** 2) * 1.3, 0, 1)
        lvl = base
        for f in range(T):
            if motion == "fast":
                lvl = base * rng.uniform(0.2, 1.0)
            else:
                lvl += (base * rng.uniform(0.1, 1.0) - lvl) * 0.35
            yield (vig * lvl * amt)[..., None] * c * np.ones((1, 1, 3), np.float32)
    elif st == "Sacred Geometry":
        from PIL import Image, ImageDraw, ImageFilter
        c = np.array(cols[0], np.float32) / 255
        S = int(min(W, H) * (0.9 if place == "big centre" else 0.55))
        base = Image.new("L", (S, S), 0)
        d = ImageDraw.Draw(base)
        cx = cy = S / 2
        r = S * 0.16
        lw = max(1, S // 260)
        pattern = motion.split(" · ")[0] if " · " in motion else "flower"
        kind_ = rng.choice(["flower", "mandala", "seed"]) if pattern == "flower" else pattern
        if kind_ in ("flower", "seed"):
            rings = 2 if kind_ == "flower" else 1
            pts = [(0.0, 0.0)]
            for k_ in range(1, rings + 1):
                for j in range(6 * k_):
                    a = 2 * math.pi * j / (6 * k_)
                    pts.append((math.cos(a) * r * k_, math.sin(a) * r * k_))
            for (px, py) in pts:
                d.ellipse((cx + px - r, cy + py - r, cx + px + r, cy + py + r), outline=255, width=lw)
            d.ellipse((cx - r * (rings + 1), cy - r * (rings + 1), cx + r * (rings + 1), cy + r * (rings + 1)), outline=255, width=lw)
        else:
            for k_ in range(1, 6):
                rr = S * 0.08 * k_
                d.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), outline=200, width=lw)
                n_ = 6 + 2 * k_
                for j in range(n_):
                    a = 2 * math.pi * j / n_
                    d.ellipse((cx + math.cos(a) * rr - S * 0.03, cy + math.sin(a) * rr - S * 0.03,
                               cx + math.cos(a) * rr + S * 0.03, cy + math.sin(a) * rr + S * 0.03), outline=255, width=lw)
        glow = base.filter(ImageFilter.GaussianBlur(S / 90))
        art = Image.fromarray(np.clip(np.asarray(base, np.float32) * 0.8 + np.asarray(glow, np.float32) * 1.6, 0, 255).astype(np.uint8))
        pos = {"big centre": (W / 2, H / 2), "centre": (W / 2, H / 2), "top right": (W * 0.8, H * 0.28),
               "top left": (W * 0.2, H * 0.28)}[place]
        spin = _cycles(spd * 0.01, seconds, seamless) * (1 if "right" not in motion else -1)
        f1 = _cycles(spd * 0.03, seconds, seamless)
        for f in range(T):
            u = f / T
            im = art.rotate(360 * spin * u, resample=Image.BICUBIC)
            fr = np.zeros((H, W), np.float32)
            x0, y0 = int(pos[0] - S / 2), int(pos[1] - S / 2)
            xa, ya, xb, yb = max(0, x0), max(0, y0), min(W, x0 + S), min(H, y0 + S)
            fr[ya:yb, xa:xb] = np.asarray(im, np.float32)[ya - y0:yb - y0, xa - x0:xb - x0] / 255
            pul = 0.7 + 0.3 * math.sin(2 * math.pi * f1 * u)
            yield (fr * 0.5 * amt * pul)[..., None] * c
    elif st == "Spirit Orbs":
        c = np.array(cols[0], np.float32) / 255
        n_ = {"few": 3, "some": 6, "many": 10}[place]
        orbs = [dict(x=rng.uniform(0.1, 0.9), y=rng.uniform(0.15, 0.85), r=rng.uniform(0.025, 0.06),
                     ax=rng.uniform(0.05, 0.18), ay=rng.uniform(0.03, 0.1),
                     f=_cycles(spd * rng.uniform(0.012, 0.03), seconds, seamless), ph=rng.uniform(0, 6.283),
                     pf=_cycles(rng.uniform(0.05, 0.15) * CALM, seconds, seamless)) for _ in range(n_)]
        asp = W / H
        for f in range(T):
            u = f / T
            fr = np.zeros((H, W), np.float32)
            for o in orbs:
                ox = o["x"] + o["ax"] * math.sin(2 * math.pi * o["f"] * u + o["ph"])
                oy = o["y"] + o["ay"] * math.sin(2 * math.pi * o["f"] * u * 2 + o["ph"] * 1.3)
                if motion == "rise slowly":
                    oy = (o["y"] - o["f"] * u * 1.0) % 1.2 - 0.1
                d2 = ((xn - ox) * asp) ** 2 + (yn - oy) ** 2
                pul = 0.75 + 0.25 * math.sin(2 * math.pi * o["pf"] * u + o["ph"])
                core = np.exp(-d2 / (o["r"] ** 2 * 0.25)) * 0.8 + np.exp(-d2 / (o["r"] ** 2 * 2.5)) * 0.35
                ring = np.exp(-((np.sqrt(d2) - o["r"] * 1.6) / (o["r"] * 0.12)) ** 2) * 0.18
                fr += (core + ring) * pul
            yield (fr * amt)[..., None] * c
    elif st == "Shooting Stars":
        c = np.array(cols[0], np.float32) / 255
        n_ev = {"rare": 3, "some": 6, "shower": 14}[place]
        ang = {"down left": (-1, 0.45), "down right": (1, 0.45), "across": (1, 0.12)}[motion]
        evs = [dict(t0=rng.randrange(T), life=int(T / seconds * rng.uniform(0.6, 1.2)) + 1,
                    x=rng.uniform(0.1, 0.9), y=rng.uniform(0.05, 0.45), L=rng.uniform(0.12, 0.25),
                    sp=rng.uniform(0.35, 0.7)) for _ in range(n_ev)]
        nx_, ny_ = ang[0] / math.hypot(*ang), ang[1] / math.hypot(*ang)
        for f in range(T):
            fr = np.zeros((H, W), np.float32)
            for e in evs:
                a = (f - e["t0"]) % T
                if a >= e["life"]:
                    continue
                p = a / e["life"]
                hx, hy = e["x"] + nx_ * e["sp"] * p, e["y"] + ny_ * e["sp"] * p
                # distance of each pixel to the tail segment
                tx, ty = hx - nx_ * e["L"], hy - ny_ * e["L"]
                vx, vy = (xn - tx), (yn - ty)
                t_ = np.clip((vx * nx_ + vy * ny_) / e["L"], 0, 1)
                dx, dy = vx - t_ * nx_ * e["L"], vy - t_ * ny_ * e["L"]
                dd = np.sqrt((dx * W / H) ** 2 + dy ** 2)
                fade = math.sin(math.pi * p)
                fr += np.exp(-(dd / 0.0025) ** 2) * (t_ ** 2) * fade
            yield (np.clip(fr, 0, 1.2) * amt)[..., None] * c
    elif st == "Light Rain":
        c = np.array(cols[0], np.float32) / 255
        n_ = {"light": 220, "medium": 420}[place]
        slant = {"straight": 0.0, "wind left": -0.25, "wind right": 0.25}[motion]
        drops = [dict(x=rng.uniform(0, 1.3) - 0.15, y=rng.uniform(0, 1), L=rng.uniform(0.02, 0.05),
                      v=_cycles(spd * rng.uniform(0.8, 1.4) * 0.9 / 1.0, seconds, seamless) * 1.0,
                      k=rng.uniform(0.15, 0.4)) for _ in range(n_)]
        for f in range(T):
            u = f / T
            im = np.zeros((H, W), np.float32)
            for dr in drops:
                y = (dr["y"] + dr["v"] * u * 1.0) % 1.1 - 0.05
                x = dr["x"] + slant * y
                x0, y0 = int(x * W), int(y * H)
                y1 = int((y + dr["L"]) * H)
                x1 = int((x + slant * dr["L"]) * W)
                steps = max(1, y1 - y0)
                for s_ in range(0, steps, 1):
                    yy = y0 + s_
                    xx = x0 + (x1 - x0) * s_ // steps
                    if 0 <= yy < H and 0 <= xx < W:
                        im[yy, xx] += dr["k"]
            yield (im * amt)[..., None] * c
    elif st == "Light Streaks":
        c = np.array(cols[0], np.float32) / 255
        streaks = [dict(y=rng.uniform(0.15, 0.85), w=rng.uniform(0.004, 0.012), L=rng.uniform(0.3, 0.7),
                        f=_cycles(spd * rng.uniform(0.02, 0.05), seconds, seamless), ph=rng.uniform(0, 1),
                        k=rng.uniform(0.2, 0.45)) for _ in range({"single": 1, "few": 3}[place])]
        for f in range(T):
            u = f / T
            fr = np.zeros((H, W), np.float32)
            for s_ in streaks:
                cxp = ((s_["ph"] + s_["f"] * u) % 1.6) - 0.3 if motion == "sweeps" else 0.5 + 0.25 * math.sin(2 * math.pi * (s_["f"] * u + s_["ph"]))
                fr += np.exp(-((yn - s_["y"]) / s_["w"]) ** 2) * np.exp(-((xn - cxp) / s_["L"]) ** 2) * s_["k"]
                fr += np.exp(-((yn - s_["y"]) / (s_["w"] * 6)) ** 2) * np.exp(-((xn - cxp) / (s_["L"] * 0.6)) ** 2) * s_["k"] * 0.25
            yield (fr * amt)[..., None] * c
    elif st == "Water Light":
        c = np.array(cols[0], np.float32) / 255
        band = {"low": np.clip((yn - 0.45) / 0.4, 0, 1), "whole picture": np.ones_like(yn) * 0.7,
                "top": np.clip((0.55 - yn) / 0.45, 0, 1)}[place]
        waves = [(rng.uniform(5, 11), rng.uniform(5, 11), _cycles(spd * rng.uniform(0.03, 0.06), seconds, seamless),
                  rng.uniform(0, 6.283), rng.uniform(-1, 1)) for _ in range(4)]
        for f in range(T):
            u = f / T
            v = np.zeros((H, W), np.float32)
            for (kx, ky, fq, ph, dirx) in waves:
                v += np.sin(2 * math.pi * (kx * xn + dirx * 0.3 * yn) + 2 * math.pi * fq * u + ph) * \
                     np.sin(2 * math.pi * ky * yn + 2 * math.pi * fq * u * (1.3 if motion == "ripples" else 0.7) + ph)
            caust = np.clip(v / 4, 0, 1) ** 3
            yield (caust * band * 1.1 * amt)[..., None] * c
    elif st == "Aura Glow":
        c = np.array(cols[0], np.float32) / 255
        c2 = np.array(cols[-1], np.float32) / 255
        cx_, cy_ = {"centre": (0.5, 0.5), "low centre": (0.5, 0.68), "behind top": (0.5, 0.3)}[place]
        f1 = _cycles(spd * rng.uniform(0.02, 0.04), seconds, seamless)
        asp = W / H
        d = np.sqrt(((xn - cx_) * asp) ** 2 + (yn - cy_) ** 2)
        ang = np.arctan2(yn - cy_, (xn - cx_) * asp)
        for f in range(T):
            u = f / T
            p = math.sin(2 * math.pi * f1 * u)
            rr = 0.28 + 0.04 * p
            m = np.exp(-((d - rr) / 0.09) ** 2) * (0.75 + 0.25 * np.sin(ang * 3 + 2 * math.pi * f1 * u * (2 if motion == "turns" else 0)))
            m += np.exp(-(d / 0.35) ** 2) * 0.25
            mix = (0.5 + 0.5 * np.sin(ang + 2 * math.pi * f1 * u))[..., None]
            yield (m * (0.6 + 0.2 * p) * 1.0 * amt)[..., None] * (c * mix + c2 * (1 - mix))
    elif st == "Stardust Spiral":
        c = np.array(cols[0], np.float32) / 255
        n_ = 420
        cx_, cy_ = {"centre": (0.5, 0.5), "top right": (0.78, 0.25), "top left": (0.22, 0.25)}[place]
        parts_ = [dict(r=rng.uniform(0.03, 0.45) ** 0.8, a=rng.uniform(0, 6.283), k=rng.uniform(0.6, 1.3),
                       tw=rng.uniform(0, 6.283)) for _ in range(n_)]
        spin = _cycles(spd * 0.012, seconds, seamless) * (1 if motion == "turns right" else -1)
        asp = W / H
        for f in range(T):
            u = f / T
            fr = np.zeros((H, W), np.float32)
            for p in parts_:
                a = p["a"] + 2 * math.pi * spin * u * (0.35 / max(0.08, p["r"])) ** 0.5 + p["r"] * 4
                x = int((cx_ + math.cos(a) * p["r"] / asp * 1.0) * W)
                y = int((cy_ + math.sin(a) * p["r"] * 0.55) * H)
                if 1 <= x < W - 1 and 1 <= y < H - 1:
                    k = p["k"] * (0.6 + 0.4 * math.sin(p["tw"] + 2 * math.pi * 3 * u))
                    fr[y, x] += k
                    fr[y - 1:y + 2, x - 1:x + 2] += k * 0.25
            fr += np.exp(-(((xn - cx_) * asp) ** 2 + (yn - cy_) ** 2) / 0.004) * 0.35
            yield (np.clip(fr, 0, 1.5) * amt)[..., None] * c
    elif st == "Prism Light":
        cols_r = [np.array(x, np.float32) / 255 for x in [(255, 90, 90), (255, 200, 80), (120, 255, 140), (90, 170, 255), (190, 110, 255)]]
        side = {"top left": (-0.1, -0.1, 1), "top right": (1.1, -0.1, -1), "left": (-0.15, 0.5, 1)}[place]
        f1 = _cycles(spd * rng.uniform(0.015, 0.03), seconds, seamless)
        for f in range(T):
            u = f / T
            sh = 0.06 * math.sin(2 * math.pi * f1 * u) if motion == "drifts" else 0.0
            t_ = (xn - side[0]) * side[2] * 0.7 + (yn - side[1]) * 0.7 + sh
            fr = np.zeros((H, W, 3), np.float32)
            for i, cc in enumerate(cols_r):
                fr += np.exp(-((t_ - 0.45 - i * 0.05) / 0.035) ** 2)[..., None] * cc
            fade = np.exp(-(((xn - side[0]) ** 2 + (yn - side[1]) ** 2) / 0.5))[..., None]
            br = 0.85 + 0.15 * math.sin(2 * math.pi * f1 * u * 2) if motion == "breathes" else 1.0
            yield fr * fade * 0.32 * amt * br
    elif st == "Sky Lanterns":
        from PIL import Image, ImageDraw, ImageFilter
        c = np.array(cols[0], np.float32) / 255
        n_ = {"few": 6, "many": 16}[place]
        lan = []
        for _ in range(n_):
            sz = rng.uniform(0.03, 0.07)
            w_, h_ = max(3, int(sz * H * 0.8)), max(4, int(sz * H))
            im = Image.new("L", (w_ * 4, h_ * 4), 0)
            ImageDraw.Draw(im).rounded_rectangle((w_ * 1.5, h_ * 1.5, w_ * 2.5, h_ * 2.5), radius=max(1, w_ // 4), fill=255)
            im = im.filter(ImageFilter.GaussianBlur(max(1, w_ * 0.35)))
            spr = np.asarray(im, np.float32) / 255
            lan.append(dict(spr=spr, x=rng.uniform(0.05, 0.95), y=rng.uniform(0, 1),
                            v=_cycles(spd * rng.uniform(0.02, 0.05), seconds, seamless),
                            sw=rng.uniform(0.005, 0.02), sf=_cycles(rng.uniform(0.03, 0.08) * CALM, seconds, seamless),
                            ph=rng.uniform(0, 6.283), k=rng.uniform(0.7, 1.0),
                            fl=rng.uniform(0, 6.283)))
        for f in range(T):
            u = f / T
            fr = np.zeros((H, W), np.float32)
            for L_ in lan:
                y = 1.1 - ((L_["y"] + L_["v"] * u * 1.2) % 1.25)
                x = L_["x"] + L_["sw"] * math.sin(2 * math.pi * L_["sf"] * u + L_["ph"]) + (0.04 * u if motion == "drift right" else 0)
                sp = L_["spr"]
                k = L_["k"] * (0.85 + 0.15 * math.sin(L_["fl"] + 2 * math.pi * 7 * u))
                hh, ww = sp.shape
                x0, y0 = int(x * W - ww / 2), int(y * H - hh / 2)
                xa, ya, xb, yb = max(0, x0), max(0, y0), min(W, x0 + ww), min(H, y0 + hh)
                if xa < xb and ya < yb:
                    fr[ya:yb, xa:xb] += sp[ya - y0:yb - y0, xa - x0:xb - x0] * k
            yield (fr * amt)[..., None] * c
    else:  # Aurora

        y0 = 0.18 if place == "high" else 0.38
        bands = [dict(y=y0 + rng.uniform(-0.06, 0.08), a=rng.uniform(0.03, 0.08), k=rng.randint(1, 3),
                      f=_cycles(spd * rng.uniform(0.015, 0.03), seconds, seamless), ph=rng.uniform(0, 6.283),
                      w=rng.uniform(0.05, 0.1), c=np.array(cols[i % len(cols)], np.float32) / 255) for i in range(3)]
        for f in range(T):
            u = f / T
            fr = np.zeros((H, W, 3), np.float32)
            for b in bands:
                phase = b["f"] * u if motion == "waves" else 0
                flow = b["f"] * u if motion == "flows" else 0
                yc = b["y"] + b["a"] * np.sin(2 * np.pi * (b["k"] * xn + phase) + b["ph"])
                m = np.exp(-((yn - yc) / b["w"]) ** 2) * (0.6 + 0.4 * np.sin(2 * np.pi * (2 * xn - flow - phase) + b["ph"]))
                fr += m[..., None] * b["c"] * 0.22 * amt
            yield fr


def cache_path(eid: str, folder: str, width: int, height: int, fps: int, seconds: float = 30.0, seamless: bool = True) -> str:
    safe = "".join(ch if ch.isalnum() else "_" for ch in eid)
    return os.path.join(folder, f"fx6_{safe}_{width}x{height}_{fps}_{int(seconds)}{'' if seamless else 'p'}.mp4")


def is_ready(eid: str, folder: str, width: int, height: int, fps: int, seconds: float = 30.0) -> bool:
    p = cache_path(eid, folder, width, height, fps, seconds)
    return os.path.exists(p) and os.path.getsize(p) > 1000


def render(eid: str, folder: str, ffmpeg: str, seconds: float = 30.0, width: int = 1920, height: int = 1080,
           fps: int = 30, stop=None, seamless: bool = True, progress=None) -> str:
    """Draw the effect at half size (smooth, fast), upscale in ffmpeg, cache it."""
    if np is None:
        raise RuntimeError("numpy is needed for the effect library")
    os.makedirs(folder, exist_ok=True)
    out = cache_path(eid, folder, width, height, fps, seconds, seamless)
    if os.path.exists(out) and os.path.getsize(out) > 1000:
        return out
    v = _params(eid)
    rng = random.Random(eid)
    kind = STYLES[v["style"]][0]
    div = 2 if (kind == "p" or v["style"] in SHARP) else 4
    W, H = width // div, height // div
    n = int(round(seconds * fps))
    gen = (_frames_particles(v, W, H, n, rng, seconds, seamless) if kind == "p"
           else _frames_field(v, W, H, n, rng, seconds, seamless))
    tmp = out + ".part.mp4"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
           "-vf", f"scale={width}:{height}:flags=bicubic,format=yuv420p",
           "-c:v", "libx264", "-preset", "medium", "-crf", "16", "-tune", "grain", "-g", str(fps), "-movflags", "+faststart", tmp]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, creationflags=flags)
    try:
        for k_, fr in enumerate(gen):
            if stop is not None and stop():
                raise RuntimeError("stopped")
            if progress is not None and k_ % 15 == 0:
                try:
                    progress(k_ / max(1, n))
                except Exception:
                    pass
            # soft tone curve: bright cores roll off instead of clipping hard
            fr = 1 - np.exp(-fr * 1.6)
            p.stdin.write((np.clip(fr, 0, 1) * 255 + 0.5).astype(np.uint8).tobytes())
        p.stdin.close()
        if p.wait() != 0:
            raise RuntimeError("ffmpeg could not write the effect clip")
    except Exception:
        try:
            p.kill()
        except Exception:
            pass
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise
    os.replace(tmp, out)
    return out




def name_of(eid: str) -> str:
    if eid.startswith("own:"):
        return "Own: " + os.path.splitext(os.path.basename(eid[4:]))[0]
    p = eid.split("|")
    if len(p) >= 5:
        return f"{p[0]} · {p[1]} · {p[2]} · {p[3]}{' · deep' if p[4] == 'deep' else ''}"
    return " · ".join(p)


# which styles fit which footage (what successful spiritual channels pair): dark / night / space footage -> stars, glow,
# fireflies; bright / golden-hour nature -> petals, sun flare, light leaks, butterflies.
FIT_DARK = {"Stars", "Fireflies", "Sparkles", "Dust", "Bokeh", "Soft Haze", "Aurora", "Embers", "Light Rays", "Low Fog",
            "Snow", "Bubbles", "Sacred Geometry", "Spirit Orbs", "Shooting Stars", "Light Streaks", "Aura Glow",
            "Stardust Spiral", "Sky Lanterns", "Light Rain"}
FIT_BRIGHT = {"Sakura", "Blossoms", "Daisies", "Rose Petals", "Lotus Petals", "Petals", "Leaves", "Maple Leaves",
              "Feathers", "Butterflies", "Dandelion", "Hearts", "Bokeh", "Dust", "Sparkles", "Light Leak", "Light Rays",
              "Soft Haze", "Sun Flare", "Sunset Glow", "Low Fog", "Sacred Geometry", "Spirit Orbs", "Water Light",
              "Aura Glow", "Prism Light", "Light Rain", "Light Streaks"}


def fits(eid: str, brightness: float | None) -> bool:
    if brightness is None:
        return True
    st = eid.split("|")[0]
    if st in OLD_FILM:
        return True
    return st in (FIT_DARK if brightness < 0.28 else FIT_BRIGHT)
