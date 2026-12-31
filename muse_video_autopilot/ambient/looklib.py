"""
looklib  -  subtle colour looks, every one a different recipe for Arjun Ambient Video Maker.                Made by Arjun Tamang

Every look is a recipe (family + intensity + variant number) turned into a 33-point .cube LUT on demand.
All looks are checked against natural colours: a look that moves colours too far is softened automatically,
so the footage always still looks like the footage - only the mood changes a little.

    looks()                 -> list of {"id", "name", "family"}     (every look different, same list every time)
    cube(look_id, folder)   -> path of the .cube file (made once, cached)
"""
from __future__ import annotations

import os
import random

try:
    import numpy as np
except Exception:          # pragma: no cover
    np = None

# A look = a real recipe built from separate choices, so two looks always differ in something you can SEE:
#   light (white balance) x tint x contrast x saturation x fade x tone (split toning).
# Looks that would come out (almost) the same as another one are dropped (checked with Lab Delta E).
LIGHT = [("Neutral", 0.0), ("Soft warm", 0.25), ("Warm", 0.5), ("Golden", 0.8), ("Soft cool", -0.25), ("Cool", -0.5), ("Blue", -0.8)]
TINT = [("", 0.0), ("pink", -0.2), ("rose", -0.45), ("leafy", 0.2), ("green", 0.45)]
CONTRAST = [("soft", -0.12), ("", 0.0), ("crisp", 0.15)]
SAT = [("muted", -0.18), ("", 0.0), ("rich", 0.18)]
FADE = [("", 0.0), ("faded", 0.07)]
EXPOSURE = [("", 0.0), ("bright", 0.15), ("deep", -0.15)]
TONES = {
    "Clean":         {},
    "Teal & Amber":  dict(sh=(0.2, 0.55, 0.6), sw=0.07, hi=(1.0, 0.75, 0.45), hw=0.06),
    "Golden Light":  dict(hi=(1.0, 0.82, 0.55), hw=0.07),
    "Rose Light":    dict(hi=(1.0, 0.75, 0.8), hw=0.07),
    "Blue Shadows":  dict(sh=(0.3, 0.4, 0.6), sw=0.07),
    "Green Shadows": dict(sh=(0.3, 0.52, 0.36), sw=0.06),
    "Lavender":      dict(sh=(0.5, 0.42, 0.65), sw=0.06, hi=(0.95, 0.88, 1.0), hw=0.04),
    "Film":          dict(sh=(0.35, 0.45, 0.55), sw=0.05, hi=(1.0, 0.9, 0.75), hw=0.04),
    # ---- moody / dark looks (darker, deeper shadows - still the same footage, never black)
    "Moody":          dict(dark=1, sh=(0.3, 0.36, 0.45), sw=0.08, exp_add=-0.45, con_add=0.08, sat_add=-0.12),
    "Dark Cinematic": dict(dark=1, sh=(0.15, 0.45, 0.5), sw=0.09, hi=(1.0, 0.75, 0.45), hw=0.06, exp_add=-0.5, con_add=0.12),
    "Night Blue":     dict(dark=1, sh=(0.25, 0.35, 0.65), sw=0.1, hi=(0.8, 0.88, 1.0), hw=0.05, exp_add=-0.55, temp_add=-0.4),
    "Deep Forest":    dict(dark=1, sh=(0.25, 0.45, 0.3), sw=0.08, exp_add=-0.45, sat_add=-0.05),
    "Warm Dark":      dict(dark=1, sh=(0.5, 0.38, 0.28), sw=0.08, hi=(1.0, 0.85, 0.6), hw=0.05, exp_add=-0.45, temp_add=0.3),
    "Dark Matte":     dict(dark=1, lift_add=0.06, exp_add=-0.45, sat_add=-0.18, con_add=-0.03),
    # ---- old movie / vintage film looks
    "Vintage Film":   dict(vintage=1, mono=0.3, sh=(0.45, 0.4, 0.32), sw=0.07, hi=(1.0, 0.9, 0.72), hw=0.06, sat_add=-0.25,
                           lift_add=0.05, temp_add=0.25),
    "Sepia":          dict(vintage=1, mono=0.85, sat_add=-0.85, temp_add=0.6, lift_add=0.04, sh=(0.45, 0.36, 0.25), sw=0.08,
                           hi=(1.0, 0.88, 0.68), hw=0.06),
    "Faded 70s":      dict(vintage=1, mono=0.15, sat_add=-0.12, lift_add=0.08, tint_add=0.15, temp_add=0.35, hi=(1.0, 0.85, 0.6),
                           hw=0.06, con_add=-0.05),
    "Noir Soft":      dict(dark=1, sat_add=-0.5, exp_add=-0.4, con_add=0.1),
}
FAMILIES = {k: v for k, v in TONES.items()}
LIGHT_FAMILIES = [k for k, v in TONES.items() if not v.get("dark") and not v.get("vintage")]
VINTAGE_FAMILIES = [k for k, v in TONES.items() if v.get("vintage")]   # used when nothing is ticked
DARK_FAMILIES = [k for k, v in TONES.items() if v.get("dark")]        # families = the tone groups (Colours page groups)
MIN_GAP_DE = 2.0                                   # two looks must differ at least this much (mean Delta E)
MIN_VISIBLE_DE = 6.0       # every look must change the footage at least this much (never looks like the original)
DARK_MAX_MEAN_DE = 20.0    # dark / moody looks may move further (they are darker on purpose)
DARK_MAX_P99_DE = 34.0
MAX_MEAN_DE = 11.0          # average colour shift allowed (Lab Delta E) - "same footage, different mood"
MAX_P99_DE = 24.0

_LOOKS = None


def _recipe(look_id: str) -> dict:
    tone, li, ti, co, sa, fa, ex = (look_id.split("|") + [""])[:7]
    p = dict(temp=dict(LIGHT)[li], tint=dict(TINT)[ti], con=dict(CONTRAST)[co], sat=dict(SAT)[sa],
             lift=dict(FADE)[fa], exp=dict(EXPOSURE)[ex] + (0.02 if dict(FADE)[fa] else 0.0))
    for k, v in TONES[tone].items():
        if k.endswith("_add"):
            p[k[:-4]] = p.get(k[:-4], 0.0) + v
        else:
            if k not in ("dark", "vintage"):
                p[k] = v
            else:
                p[k] = v
    p["lift"] = max(0.0, p["lift"])
    return p


def _name(look_id: str) -> str:
    tone, li, ti, co, sa, fa, ex = (look_id.split("|") + [""])[:7]
    bits = [li] + [x for x in (ti, co, sa, fa, ex) if x]
    return f"{tone} · " + " ".join(bits)


def _build() -> list[dict]:
    """Make the list: every combination, keep only those that look different from all kept ones."""
    import itertools
    s = _sample()[::4]
    cands = [f"{t}|{a}|{b}|{c}|{d}|{e}|{f}" for t, a, b, c, d, e, f in itertools.product(
        TONES, [x for x, _ in LIGHT], [x for x, _ in TINT], [x for x, _ in CONTRAST], [x for x, _ in SAT],
        [x for x, _ in FADE], [x for x, _ in EXPOSURE])]
    random.Random(7).shuffle(cands)
    base0 = _lab(s).astype(np.float32)                     # fair to every tone group
    out, labs = [], None
    for lid in cands:
        p = _recipe(lid)
        lab = _lab(_apply(s, p, safe_amount(p))).astype(np.float32)[None]
        if np.linalg.norm(lab[0] - base0, axis=-1).mean() < MIN_VISIBLE_DE:
            continue                                       # too close to the original footage - not a real look
        if labs is not None and np.linalg.norm(labs - lab, axis=-1).mean(-1).min() < MIN_GAP_DE:
            continue
        labs = lab if labs is None else np.concatenate([labs, lab])
        out.append({"id": lid, "family": lid.split("|")[0], "name": _name(lid)})
    out.sort(key=lambda x: (list(TONES).index(x["family"]), x["name"]))
    return out


def looks() -> list[dict]:
    """Every distinct look (same list every time; built once, then read from looklib_list.json)."""
    global _LOOKS
    if _LOOKS is None:
        import json
        f = os.path.join(os.path.dirname(os.path.abspath(__file__)), "looklib_list.json")
        try:
            with open(f, encoding="utf-8") as fh:
                _LOOKS = json.load(fh)
        except Exception:
            _LOOKS = _build()
            try:
                with open(f, "w", encoding="utf-8") as fh:
                    json.dump(_LOOKS, fh)
            except OSError:
                pass
    return _LOOKS


def count() -> int:
    return len(looks())


def _params(look_id: str) -> dict:
    return _recipe(look_id)


def _apply(rgb, p, amount=1.0):
    """rgb: float array (..., 3) 0..1 (sRGB).  Returns graded rgb."""
    x = rgb.astype(np.float64)
    lum0 = x @ np.array([0.2126, 0.7152, 0.0722])
    # exposure
    x = x * (2.0 ** (p["exp"] * amount))
    # white balance
    t, g = p["temp"] * amount, p["tint"] * amount
    x = x * np.array([1 + 0.13 * t, 1 + 0.09 * g, 1 - 0.13 * t])
    # contrast: gentle S-curve around mid grey
    c = p["con"] * amount
    x = np.clip(x, 0, 1)
    x = x + c * 0.5 * np.sin(2 * np.pi * (x - 0.5))
    # saturation (luma kept)
    lum = x @ np.array([0.2126, 0.7152, 0.0722])
    s = 1 + p["sat"] * amount
    x = lum[..., None] + (x - lum[..., None]) * s
    # split toning
    if "sh" in p:
        w = 1.8 * p["sw"] * amount * (1 - lum0)[..., None] ** 2
        x = x + w * (np.array(p["sh"]) - 0.5)
    if "hi" in p:
        w = 1.8 * p["hw"] * amount * (lum0[..., None] ** 2)
        x = x + w * (np.array(p["hi"]) - 0.5)
    # old film toning: blend toward a warm monochrome (sepia)
    if p.get("mono"):
        m = p["mono"] * amount
        l2 = x @ np.array([0.2126, 0.7152, 0.0722])
        x = x * (1 - m) + l2[..., None] * np.array([1.08, 0.95, 0.76]) * m
    # lifted (faded) blacks
    l = p["lift"] * amount
    x = l + x * (1 - l)
    return np.clip(x, 0, 1)


def _lab(rgb):
    a = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    m = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
    xyz = a @ m.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


_SAMPLE = None


def _sample():
    """Natural-ish colours: skin, sky, foliage, earth, greys, plus a coarse cube."""
    global _SAMPLE
    if _SAMPLE is None:
        r = np.random.default_rng(7)
        named = np.array([[0.87, 0.67, 0.55], [0.72, 0.5, 0.39], [0.48, 0.33, 0.24], [0.45, 0.62, 0.85],
                          [0.6, 0.75, 0.92], [0.25, 0.45, 0.2], [0.4, 0.55, 0.25], [0.55, 0.45, 0.3],
                          [0.9, 0.85, 0.6], [0.95, 0.6, 0.2], [0.85, 0.3, 0.35], [0.5, 0.5, 0.5],
                          [0.2, 0.2, 0.2], [0.8, 0.8, 0.8]])
        near = np.clip(named[r.integers(0, len(named), 1500)] + r.normal(0, 0.06, (1500, 3)), 0, 1)
        g = np.linspace(0.05, 0.95, 8)
        cube = np.stack(np.meshgrid(g, g, g, indexing="ij"), -1).reshape(-1, 3)
        _SAMPLE = np.concatenate([near, cube])
    return _SAMPLE


_BASE = None


STRONG_K = 1.35          # "Strong" colour: like a Filmora filter at full - mood clearly changed


def _strongify(p: dict) -> dict:
    """Strong mode: deep blacks and more contrast / colour (like a Filmora filter), not a washed-out fade."""
    q = dict(p)
    q["lift"] = p.get("lift", 0.0) * 0.2
    q["con"] = p.get("con", 0.0) + 0.10
    q["sat"] = p.get("sat", 0.0) + 0.06
    return q


def safe_amount(p, strong: bool = False) -> float:
    """1.0, or less if the look moves natural colours too far (dark looks may go further)."""
    global _BASE
    s = _sample()[::2]
    if _BASE is None:
        _BASE = _lab(s)
    mx, p99 = ((35.0, 60.0) if p.get("vintage") else (DARK_MAX_MEAN_DE, DARK_MAX_P99_DE) if p.get("dark")
               else (MAX_MEAN_DE, MAX_P99_DE))           # old-film looks change colour on purpose (sepia)
    amt = 1.0
    if strong:
        mx, p99, amt = mx * STRONG_K, p99 * 1.6, STRONG_K
    for _ in range(8):
        de = np.linalg.norm(_lab(_apply(s, p, amt)) - _BASE, axis=-1)
        if de.mean() <= mx and np.percentile(de, 99) <= p99:
            return amt
        amt *= 0.8
    return amt


def cube(look_id: str, folder: str, size: int = 33, strong: bool = False) -> str:
    """Write the look as a .cube LUT (cached) and return its path."""
    if np is None:
        raise RuntimeError("numpy is needed for the colour looks")
    os.makedirs(folder, exist_ok=True)
    safe = "".join(ch if ch.isalnum() else "_" for ch in look_id)
    path = os.path.join(folder, f"look3{'u' if strong else ''}_{safe}.cube")
    if os.path.exists(path):
        return path
    p = _params(look_id)
    if strong:
        p = _strongify(p)
    amt = safe_amount(p, strong)
    g = np.linspace(0, 1, size)
    # .cube order: red changes fastest
    b, gg, r = np.meshgrid(g, g, g, indexing="ij")
    rgb = np.stack([r, gg, b], -1).reshape(-1, 3)
    out = _apply(rgb, p, amt)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="ascii") as f:
        f.write(f'TITLE "{look_id}"\nLUT_3D_SIZE {size}\n')
        f.write("\n".join(f"{a:.5f} {c:.5f} {d:.5f}" for a, c, d in out))
        f.write("\n")
    os.replace(tmp, path)
    return path


def cube_pair(id1: str, id2: str, folder: str, size: int = 33, strong: bool = False) -> str:
    """Two looks stacked like two filter tracks: the first at its safe strength, the second softer on top.
    The pair still stays inside the 'same footage, different mood' limit."""
    if np is None:
        raise RuntimeError("numpy is needed for the colour looks")
    os.makedirs(folder, exist_ok=True)
    sf = lambda x: "".join(ch if ch.isalnum() else "_" for ch in x)
    path = os.path.join(folder, f"look3p{'u' if strong else ''}_{sf(id1)}__{sf(id2)}.cube")
    if os.path.exists(path):
        return path
    global _BASE
    p1, p2 = _params(id1), _params(id2)
    if strong:
        p1, p2 = _strongify(p1), _strongify(p2)
    a1, a2 = safe_amount(p1, strong), safe_amount(p2, strong) * 0.55
    s = _sample()[::2]
    if _BASE is None:
        _BASE = _lab(s)
    vint = p1.get("vintage") or p2.get("vintage")
    dark = p1.get("dark") or p2.get("dark")
    mx, p99 = ((35.0, 60.0) if vint else (DARK_MAX_MEAN_DE, DARK_MAX_P99_DE) if dark else (MAX_MEAN_DE + 2, MAX_P99_DE + 4))
    if strong:
        mx, p99 = mx * STRONG_K, p99 * 1.6
    for _ in range(10):
        de = np.linalg.norm(_lab(_apply(_apply(s, p1, a1), p2, a2)) - _BASE, axis=-1)
        if de.mean() <= mx and np.percentile(de, 99) <= p99:
            break
        if a2 > 0.15:
            a2 *= 0.75
        else:
            a1 *= 0.85
    g = np.linspace(0, 1, size)
    b, gg, r = np.meshgrid(g, g, g, indexing="ij")
    rgb = np.stack([r, gg, b], -1).reshape(-1, 3)
    out = _apply(_apply(rgb, p1, a1), p2, a2)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="ascii") as f:
        f.write(f'TITLE "{id1} + {id2}"\nLUT_3D_SIZE {size}\n')
        f.write("\n".join(f"{x:.5f} {y:.5f} {z:.5f}" for x, y, z in out))
        f.write("\n")
    os.replace(tmp, path)
    return path


def name_of(look_id: str) -> str:
    try:
        return _name(look_id)
    except Exception:
        return look_id
