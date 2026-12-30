"""v6.8 (30 Dec 2026, Arjun): Arjun Ambient Video Maker's own effect + colour libraries inside Muse.

    amb/fxlib.py    3,452 code-drawn effects (sakura, petals, bokeh, light leak, sun flare, fireflies, aurora ...),
                    each one a design: style + colour + motion + place + depth.   Made by Arjun Tamang
    amb/looklib.py  5,967 colour looks (light x tint x contrast x saturation x fade x exposure x tone family),
                    each a .cube LUT checked against natural colours.               Made by Arjun Tamang

Channel split (100+ channels): every effect id and look id belongs to exactly ONE slot of SLOTS (hash of the id), and
each channel owns one slot, so two channels never get the same effect or the same colour look.

    effect_ids(slot, styles=None, palettes=None)   -> this slot's effect ids (optionally only some styles / colours)
    look_ids(slot, families=None)                  -> this slot's look ids
    fx_overlay(out_dir, eid, seed, alpha_max)      -> list.ffconcat of RGBA frames (peak opacity alpha_max), loops
    tint_layer(out_dir, spec, seed)                -> the Ambient colour layer: one colour or a gradient at 8-18%
    lut(look_id, folder, strong=True)              -> .cube path for ffmpeg lut3d
"""
import hashlib
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "amb"))
import fxlib  # noqa: E402
import looklib  # noqa: E402

SLOTS = 100            # room for 100 channels; slot k is owned by one channel only
ALPHA_MAX = 38         # 15% opacity at the brightest point (Arjun: effects 10% -> "aajai bada" -> 15%)
# styles that never fit a calm Louise Hay / sleep video
NOT_CALM = {"Film Scratches", "Film Dust", "Film Burn", "Projector Flicker", "Embers"}


def slot_of(item_id):
    return int(hashlib.md5(item_id.encode()).hexdigest()[:8], 16) % SLOTS


def effect_ids(slot, styles=None, palettes=None, calm=True):
    out = []
    for e in fxlib.effects():
        st, pal = e["id"].split("|")[:2]
        if calm and st in NOT_CALM:
            continue
        if styles and st not in styles:
            continue
        if palettes and pal not in palettes:
            continue
        if slot_of(e["id"]) == slot:
            out.append(e["id"])
    return out


def look_ids(slot, families=None):
    return [lk["id"] for lk in looklib.looks()
            if (not families or lk["family"] in families) and slot_of(lk["id"]) == slot]


def fx_overlay(out_dir, eid, seed=7, alpha_max=0.15, period=12.0, fps=20, cover_s=40.0, size=(960, 540)):
    """Draw the effect at 960x540 as RGBA frames (light on black -> colour + alpha), loop it, cap the opacity."""
    import numpy as np
    from PIL import Image
    out_dir = Path(out_dir)
    lst = out_dir / "list.ffconcat"
    if lst.exists():
        return lst
    out_dir.mkdir(parents=True, exist_ok=True)
    v = fxlib._params(eid)
    rng = random.Random(f"{eid}:{seed}")
    W, H = size
    n = int(round(period * fps))
    kind = fxlib.STYLES[v["style"]][0]
    gen = (fxlib._frames_particles(v, W, H, n, rng, period, True) if kind == "p"
           else fxlib._frames_field(v, W, H, n, rng, period, True))
    amax = max(0.03, min(0.6, float(alpha_max)))   # peak opacity (his Ambient presets: 0.10-0.55)
    names, head, peak = [], [], None
    def frames_():
        for fr_ in gen:
            yield 1 - np.exp(-np.asarray(fr_, np.float32) * 1.6)     # the same soft tone curve as the Ambient app
    it = frames_()
    for fr in it:                       # the brightest part of the first second sets the scale, so every effect
        head.append(fr)                 # reaches the same ALPHA_MAX (measured: raw peaks were 0.5-0.7 -> too faint)
        if len(head) >= fps:
            break
    peak = max(float(np.percentile(f_.max(-1), 99.8)) for f_ in head) or 1.0
    import itertools
    for i, fr in enumerate(itertools.chain(head, it)):
        a = np.clip(fr.max(-1) / peak, 0, 1)
        fr = fr / peak
        col = np.where(a[..., None] > 1e-4, fr / np.maximum(a[..., None], 1e-4), 0)
        rgba = np.dstack([np.clip(col, 0, 1) * 255, a * amax * 255]).astype(np.uint8)
        fn = f"a{i:03d}.png"
        Image.fromarray(rgba, "RGBA").save(out_dir / fn, compress_level=1)
        names.append(fn)
    lines = ["ffconcat version 1.0"]
    for _ in range(int(cover_s / period) + 1):
        for fn in names:
            lines += [f"file '{fn}'", f"duration {1 / fps:.6f}"]
    lines.append(f"file '{names[-1]}'")
    lst.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return lst


def lut(look_id, folder, strong=True):
    return looklib.cube(look_id, str(folder), strong=strong)


def tint_layer(out_dir, spec, seed):
    """spec {"colors": [...], "min": 8, "max": 18, "gradient": 0.5} (his Ambient presets' tint_colors / tint_min / max /
    tint_gradient_chance): one colour over the whole picture, or a soft gradient from one corner"""
    import numpy as np
    from PIL import Image
    out_dir = Path(out_dir)
    lst = out_dir / "list.ffconcat"
    if lst.exists():
        return lst
    out_dir.mkdir(parents=True, exist_ok=True)
    r = random.Random(seed * 31 + 17)
    cols = spec.get("colors") or ["#FFC24D"]
    c1 = r.choice(cols)
    a = r.uniform(float(spec.get("min", 8)), float(spec.get("max", 18))) / 100.0
    W, H = 960, 540
    rgb = np.array([int(c1[i:i + 2], 16) for i in (1, 3, 5)], np.float32)
    alpha = np.full((H, W), a, np.float32)
    if r.random() < float(spec.get("gradient", 0.5)):
        ang = r.uniform(0, 6.283)
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        d = (xx / W - 0.5) * np.cos(ang) + (yy / H - 0.5) * np.sin(ang)
        alpha = a * np.clip(0.5 + d * 1.4, 0, 1) * 1.4
    img = np.dstack([np.broadcast_to(rgb, (H, W, 3)), np.clip(alpha, 0, 0.3)[..., None] * 255]).astype(np.uint8)
    Image.fromarray(img, "RGBA").save(out_dir / "tint.png")
    lst.write_text("ffconcat version 1.0\nfile 'tint.png'\nduration 86400\nfile 'tint.png'\n", encoding="utf-8")
    return lst
