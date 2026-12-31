"""Look bank: thousands of colour looks as tiny parameter sets (no 860 KB .cube file each).

A look = 16 numbers, made from real graded reels of Facebook photography / travel pages:
    p[0:9]   tone curve: output L* for input L* at 0, 4, 13, 27, 48, 68, 83, 94, 100
    p[9:11]  shadow tint (a*, b*)      p[11:13] midtone tint      p[13:15] highlight tint
    p[15]    saturation (chroma x)
The app builds the .cube for a look only when a video uses it (cached in cache\\luts), at the strength asked.
Files: filters\\facebook\\bank\\*.json  ->  {"looks": [{"id": "...", "page": "...", "p": [16 numbers]}, ...]}
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np

CX = np.array([0, 4, 13, 27, 48, 68, 83, 94, 100], dtype=np.float64)
IDENT = [0, 4, 13, 27, 48, 68, 83, 94, 100, 0, 0, 0, 0, 0, 0, 1.0]

_M = np.array([[0.4124564, 0.3575761, 0.1804375], [0.2126729, 0.7151522, 0.0721750], [0.0193339, 0.1191920, 0.9503041]])
_MI = np.linalg.inv(_M)
_WP = np.array([0.95047, 1.0, 1.08883])


def _srgb_to_lin(c):
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _lin_to_srgb(c):
    c = np.clip(c, 0, 1)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1 / 2.4) - 0.055)


def rgb_to_lab(rgb):
    xyz = _srgb_to_lin(rgb) @ _M.T / _WP
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def lab_to_rgb(lab):
    fy = (lab[..., 0] + 16) / 116
    fx = fy + lab[..., 1] / 500
    fz = fy - lab[..., 2] / 200
    f = np.stack([fx, fy, fz], -1)
    xyz = np.where(f > 0.206893, f ** 3, (f - 16 / 116) / 7.787) * _WP
    return _lin_to_srgb(xyz @ _MI.T)


def _pchip(x, y, xi):
    """monotone cubic (no overshoot -> no banding / no solarising)"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    h = np.diff(x)
    d = np.diff(y) / h
    m = np.zeros_like(y)
    for i in range(1, len(y) - 1):
        if d[i - 1] * d[i] > 0:
            w1, w2 = 2 * h[i] + h[i - 1], h[i] + 2 * h[i - 1]
            m[i] = (w1 + w2) / (w1 / d[i - 1] + w2 / d[i])
    m[0], m[-1] = d[0], d[-1]
    idx = np.clip(np.searchsorted(x, xi) - 1, 0, len(x) - 2)
    t = (xi - x[idx]) / h[idx]
    h00, h10, h01, h11 = 2 * t ** 3 - 3 * t ** 2 + 1, t ** 3 - 2 * t ** 2 + t, -2 * t ** 3 + 3 * t ** 2, t ** 3 - t ** 2
    return h00 * y[idx] + h10 * h[idx] * m[idx] + h01 * y[idx + 1] + h11 * h[idx] * m[idx + 1]


def apply_lab(p, lab, strength=1.0):
    p = np.asarray(p, float)
    q = np.asarray(IDENT, float) + (p - np.asarray(IDENT, float)) * strength
    L, a, b = lab[..., 0], lab[..., 1], lab[..., 2]
    L2 = _pchip(CX, q[:9], np.clip(L, 0, 100))
    ws = np.clip((50 - L2) / 50, 0, 1)
    wh = np.clip((L2 - 50) / 50, 0, 1)
    wm = 1 - ws - wh
    edge = np.clip(np.minimum(L2, 100 - L2) / 12, 0, 1)        # no colour cast in pure black / pure white
    a2 = a * q[15] + edge * (ws * q[9] + wm * q[11] + wh * q[13])
    b2 = b * q[15] + edge * (ws * q[10] + wm * q[12] + wh * q[14])
    return np.stack([L2, a2, b2], -1)


def cube_text(p, strength=1.0, size=33, title="look"):
    g = np.linspace(0, 1, size)
    b_, g_, r_ = np.meshgrid(g, g, g, indexing="ij")             # .cube order: red changes fastest
    rgb = np.stack([r_, g_, b_], -1).reshape(-1, 3)
    out = np.clip(lab_to_rgb(apply_lab(p, rgb_to_lab(rgb), strength)), 0, 1)
    lines = [f'TITLE "{title}"', f"LUT_3D_SIZE {size}", "DOMAIN_MIN 0.0 0.0 0.0", "DOMAIN_MAX 1.0 1.0 1.0"]
    lines += [f"{x:.6f} {y:.6f} {z:.6f}" for x, y, z in out]
    return "\n".join(lines) + "\n"


_RAMP = np.stack([np.linspace(8, 92, 43), np.zeros(43), np.zeros(43)], -1)


def lightness_change(p) -> float:
    """mean L* change the look gives a grey ramp: + lighter, - darker (bright mode skips the darkening ones)"""
    try:
        return round(float((apply_lab([float(v) for v in p], _RAMP, 1.0)[:, 0] - _RAMP[:, 0]).mean()), 2)
    except Exception:
        return 0.0


def bank_dir(app_dir) -> Path:
    return Path(app_dir) / "filters" / "facebook" / "bank"


_CACHE = {"t": 0.0, "sig": None, "looks": []}


def load(app_dir) -> list[dict]:
    """every look of the bank: [{"id", "page", "p"}] (re-read when a bank file changes)"""
    d = bank_dir(app_dir)
    try:
        files = sorted(d.glob("*.json"))
        sig = tuple((f.name, f.stat().st_mtime) for f in files)
    except Exception:
        return []
    if sig == _CACHE["sig"]:
        return _CACHE["looks"]
    looks, seen = [], set()
    for f in files:
        try:
            for lk in json.loads(f.read_text(encoding="utf-8")).get("looks", []):
                p = lk.get("p")
                if isinstance(p, list) and len(p) == 16 and lk.get("id") not in seen and not lk.get("off"):
                    seen.add(lk["id"])
                    looks.append({"id": str(lk["id"]), "page": lk.get("page", ""), "p": [float(v) for v in p],
                                  "dark": bool(lk.get("dark")), "dl": lightness_change(p)})
        except Exception:
            continue
    _CACHE.update(sig=sig, looks=looks)
    return looks


def get(app_dir, lid: str):
    return next((lk for lk in load(app_dir) if lk["id"] == lid), None)


def cube_for(app_dir, lid: str, strength: float = 1.0) -> str | None:
    """path of the .cube for this look at this strength (made once, then reused)"""
    lk = get(app_dir, lid)
    if not lk:
        return None
    out = Path(app_dir) / "cache" / "luts" / f"bank_{lid}_{int(round(strength * 100))}.cube"
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(cube_text(lk["p"], strength, title=f"bank {lid}"), encoding="ascii")
        os.replace(tmp, out)
    return str(out)
