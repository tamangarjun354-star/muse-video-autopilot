"""
Built-in overlay generator: floating bokeh dots / dust / petals / snow / light leak.
Writes a black-background MP4 (use with blend mode "screen").  Rendered once, reused forever.
Needs Pillow + numpy (both ship with Caption Maker's Python).
"""
from __future__ import annotations

import math
import os
import random
import subprocess
from dataclasses import dataclass, asdict
from typing import Callable, Optional

try:
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter
    HAVE_DEPS = True
except Exception:  # pragma: no cover
    HAVE_DEPS = False

PRESETS = {
    "Green bokeh":   dict(kind="bokeh", color="#9CF5C8", count=28, size_min=10, size_max=46, speed=14, blur=9, twinkle=0.6, drift=18),
    "Golden dust":   dict(kind="dust", color="#FFD86B", count=140, size_min=2, size_max=7, speed=22, blur=1.5, twinkle=0.8, drift=30),
    "Pink petals":   dict(kind="petal", color="#FF6FA0", count=22, size_min=14, size_max=34, speed=60, blur=1.2, twinkle=0.2, drift=55, fall=True),
    "Red petals":    dict(kind="petal", color="#E0273E", count=26, size_min=14, size_max=36, speed=65, blur=1.2, twinkle=0.2, drift=60, fall=True),
    "Yellow leaves": dict(kind="petal", color="#F2C94C", count=18, size_min=14, size_max=30, speed=55, blur=1.0, twinkle=0.3, drift=70, fall=True),
    "Soft snow":     dict(kind="dust", color="#FFFFFF", count=180, size_min=2, size_max=8, speed=45, blur=2.0, twinkle=0.3, drift=25, fall=True),
    "Warm bokeh":    dict(kind="bokeh", color="#FFC27A", count=24, size_min=14, size_max=60, blur=12, speed=10, twinkle=0.5, drift=14),
    "White sparkles": dict(kind="dust", color="#FFFFFF", count=90, size_min=2, size_max=6, speed=12, blur=1.0, twinkle=1.0, drift=20),
    "Light leak":    dict(kind="leak", color="#FFB070", count=3, size_min=500, size_max=900, speed=8, blur=120, twinkle=0.7, drift=40),
}


@dataclass
class ParticleSpec:
    kind: str = "bokeh"        # bokeh | dust | petal | leak
    color: str = "#9CF5C8"
    count: int = 30
    size_min: float = 8
    size_max: float = 40
    speed: float = 15          # px / s
    drift: float = 20          # sideways wobble px
    blur: float = 6
    twinkle: float = 0.5       # 0..1
    fall: bool = False         # True = falls down, False = rises / floats
    seconds: float = 60.0
    width: int = 1920
    height: int = 1080
    fps: int = 30
    seed: int = 1


def _rgb(c: str):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def generate(spec: ParticleSpec, out_path: str, ffmpeg: str,
             progress: Optional[Callable[[float], None]] = None, stop=None) -> str:
    if not HAVE_DEPS:
        raise RuntimeError("Pillow and numpy are needed for the built-in particle generator.")
    W, H, F = spec.width, spec.height, spec.fps
    rng = random.Random(spec.seed)
    n = int(spec.count)
    T = float(spec.seconds)
    rgb = _rgb(spec.color)
    # each particle: x, y, size, phase, speed factor, sway, alpha
    parts = []
    for _ in range(n):
        parts.append(dict(
            x=rng.uniform(0, W), y=rng.uniform(0, H),
            s=rng.uniform(spec.size_min, spec.size_max),
            ph=rng.uniform(0, 2 * math.pi), sp=rng.uniform(0.6, 1.4),
            sw=rng.uniform(0.4, 1.6), a=rng.uniform(0.45, 1.0),
            rot=rng.uniform(0, 360), rs=rng.uniform(-40, 40),
        ))
    # render at half size for speed, upscale in ffmpeg
    scale = 2 if spec.kind != "leak" else 4
    w, h = W // scale, H // scale
    cmd = [ffmpeg, "-hide_banner", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{w}x{h}", "-r", str(F), "-i", "-",
           "-vf", f"scale={W}:{H}:flags=bicubic", "-c:v", "libx264", "-preset", "fast", "-crf", "18",
           "-g", str(F), "-pix_fmt", "yuv420p", "-movflags", "+faststart", out_path]
    kw = {"stdin": subprocess.PIPE, "stderr": subprocess.PIPE}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000
    proc = subprocess.Popen(cmd, **kw)
    total = int(T * F)
    try:
        for fi in range(total):
            if stop is not None and stop():
                proc.kill()
                raise RuntimeError("cancelled")
            t = fi / F
            img = Image.new("RGB", (w, h), (0, 0, 0))
            dr = ImageDraw.Draw(img)
            for p in parts:
                dirv = 1 if spec.fall else -1
                # seamless loop: use wrapped time so the end matches the start
                vy = spec.speed * p["sp"] * dirv / scale
                y = (p["y"] / scale + vy * t) % (h + p["s"] / scale * 2) - p["s"] / scale
                x = (p["x"] / scale + math.sin(t * 0.5 * p["sw"] + p["ph"]) * spec.drift / scale) % w
                tw = 1.0 - spec.twinkle * 0.5 * (1 + math.sin(t * 2.0 * p["sw"] + p["ph"]))
                a = max(0.0, min(1.0, p["a"] * tw))
                col = tuple(int(c * a) for c in rgb)
                s = p["s"] / scale
                if spec.kind == "petal":
                    ang = math.radians(p["rot"] + p["rs"] * t)
                    pts = []
                    for k in range(8):
                        th = k / 8 * 2 * math.pi
                        r = s * (0.55 + 0.45 * abs(math.cos(th)))
                        pts.append((x + r * math.cos(th + ang), y + r * 0.6 * math.sin(th + ang)))
                    dr.polygon(pts, fill=col)
                elif spec.kind == "leak":
                    dr.ellipse((x - s, y - s * 0.6, x + s, y + s * 0.6), fill=col)
                else:
                    dr.ellipse((x - s / 2, y - s / 2, x + s / 2, y + s / 2), fill=col)
            if spec.blur > 0:
                img = img.filter(ImageFilter.GaussianBlur(spec.blur / scale))
            proc.stdin.write(img.tobytes())  # type: ignore
            if progress and fi % F == 0:
                progress(fi / total)
        proc.stdin.close()  # type: ignore
        rc = proc.wait()
        if rc != 0:
            err = proc.stderr.read().decode("utf-8", "replace")[-400:]  # type: ignore
            raise RuntimeError("particle render failed: " + err)
    finally:
        if proc.poll() is None:
            proc.kill()
    if progress:
        progress(1.0)
    return out_path
