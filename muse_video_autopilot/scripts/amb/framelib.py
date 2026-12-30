"""
framelib  -  frames around the video for Arjun Ambient Video Maker.            Made by Arjun Tamang

Every frame is one transparent PNG (drawn once, cached) laid over the video, plus where the video sits inside it.

    STYLES                       -> {style id: (name, hint)}
    build(style, W, H, folder, color, accent, size)  -> (png path or "", inner box (x, y, w, h), radius)
"""
from __future__ import annotations

import os

STYLES = {
    "rounded":    ("Rounded frame", "black border, round corners"),
    "rounded_line": ("Rounded + thin line", "border with a thin gold / white line around the video"),
    "soft_shadow": ("Soft shadow", "video floats with a soft dark glow around it"),
    "double_line": ("Double line", "two thin lines like a photo mount"),
    "gallery":    ("Gallery mat", "wide mat, thin gold line, inner shadow"),
    "polaroid":   ("Polaroid", "white instant-photo frame, thicker at the bottom"),
    "film_strip": ("Film strip", "black bars with film sprocket holes"),
    "cinema":     ("Cinema bars", "wide 2.39:1 movie bars top and bottom"),
    "letterbox":  ("Letterbox", "simple bars top and bottom"),
    "vignette":   ("Soft vignette", "edges fade softly to dark - no hard border"),
    "glow":       ("Glow border", "soft coloured light around the video"),
    "tv":         ("Old TV", "very round corners like an old screen, dark edge"),
    "blur_bg":    ("Blurred background", "video smaller with round corners over a blurred copy of itself"),
    "line_only":  ("Thin line", "only a thin line inside the edge - nothing covered"),
    "corners":    ("Corner marks", "small L marks in the four corners"),
    "double_corners": ("Double corners", "two nested corner marks - elegant"),
    "arch":       ("Arch window", "the video sits in an arch, like a temple window"),
    "oval":       ("Oval portrait", "soft oval window, like an old portrait"),
    "dotted":     ("Dotted border", "border with a dotted line around the video"),
    "bars_line":  ("Bars + line", "bars top and bottom with a thin line on the edge"),
    "pillar":     ("Side bars", "bars left and right"),
    "glow_line":  ("Glowing line", "a soft glowing line inside the edge"),
    "deco":       ("Ornament", "border, thin line and small diamonds in the middle of each side"),
    "fade_bars":  ("Soft fade bars", "top and bottom fade softly to dark"),
    "triple":     ("Triple line", "thick border with a thin line inside and outside"),
    "notched":    ("Cut corners", "border with cut (angled) corners"),
}
SHRINK = {"rounded", "rounded_line", "soft_shadow", "double_line", "gallery", "polaroid", "glow", "tv", "blur_bg",
          "arch", "dotted", "deco", "triple", "notched"}
FULL = {"film_strip", "cinema", "letterbox", "vignette", "line_only", "corners", "double_corners", "oval", "bars_line",
        "pillar", "glow_line", "fade_bars"}           # the video stays full size, the frame lies on top

# ready-made frames: base style + its own colours / thickness  (id = "style@palette@size")
PALETTES = {
    "gold":     ("Gold on black", "#000000", "#D9B26A"),
    "white":    ("White on black", "#000000", "#EDEDED"),
    "silver":   ("Silver on midnight", "#0B1220", "#C9D3E0"),
    "bronze":   ("Gold on dark brown", "#1E140C", "#C99A50"),
    "cream":    ("Gold on cream", "#F3EBDD", "#B8893E"),
    "forest":   ("Gold on forest", "#0E1D14", "#C9A85A"),
    "wine":     ("Gold on burgundy", "#2A0B12", "#D4AF6A"),
    "rose":     ("Rose on charcoal", "#1A1A1D", "#E3A6A1"),
    "ivory":    ("Bronze on ivory", "#FBF7EF", "#8C6A3F"),
    "teal":     ("Teal on navy", "#08162B", "#5FC8C2"),
    "lavender": ("Lavender on plum", "#1C0F24", "#C6A9E8"),
    "grey":     ("Grey on white", "#FFFFFF", "#9A9A9A"),
    "amber":    ("Amber on black", "#000000", "#FFB347"),
    "sky":      ("Sky on slate", "#1B2430", "#9CC9F5"),
}
_SIZES = {"t": ("thin", 22), "m": ("", 38), "w": ("wide", 60)}
_PRESET_PLAN = {      # style: [(palette, size), ...]
    "rounded": [("gold", "m"), ("silver", "m"), ("bronze", "w"), ("cream", "m"), ("forest", "m"), ("wine", "m"), ("teal", "t")],
    "rounded_line": [("gold", "m"), ("white", "m"), ("silver", "m"), ("bronze", "m"), ("cream", "m"), ("forest", "w"), ("wine", "m"), ("lavender", "m"), ("teal", "m"), ("rose", "m")],
    "soft_shadow": [("gold", "m"), ("silver", "w"), ("bronze", "m"), ("forest", "m")],
    "double_line": [("gold", "m"), ("white", "m"), ("silver", "w"), ("bronze", "m"), ("ivory", "w"), ("wine", "m"), ("lavender", "m")],
    "gallery": [("gold", "m"), ("bronze", "m"), ("cream", "m"), ("ivory", "m"), ("forest", "m"), ("wine", "m")],
    "polaroid": [("cream", "m"), ("ivory", "m"), ("grey", "m")],
    "film_strip": [("white", "w"), ("amber", "w")],
    "cinema": [("gold", "m")],
    "letterbox": [("gold", "t"), ("silver", "m")],
    "vignette": [("gold", "m"), ("silver", "m"), ("bronze", "m"), ("wine", "m"), ("teal", "m")],
    "glow": [("gold", "m"), ("amber", "m"), ("teal", "m"), ("lavender", "m"), ("rose", "m"), ("sky", "m"), ("white", "m")],
    "tv": [("gold", "m"), ("bronze", "w")],
    "blur_bg": [("gold", "m")],
    "line_only": [("gold", "t"), ("white", "t"), ("silver", "m"), ("amber", "t"), ("rose", "m"), ("teal", "t"), ("lavender", "t"), ("cream", "m")],
    "corners": [("gold", "m"), ("white", "m"), ("silver", "t"), ("amber", "m"), ("lavender", "m"), ("rose", "t"), ("sky", "m")],
    "double_corners": [("gold", "m"), ("white", "m"), ("silver", "m"), ("bronze", "w"), ("teal", "m"), ("lavender", "m")],
    "arch": [("gold", "m"), ("bronze", "m"), ("cream", "m"), ("ivory", "m"), ("forest", "m"), ("wine", "m"), ("lavender", "m"), ("silver", "m")],
    "oval": [("gold", "m"), ("bronze", "m"), ("wine", "m"), ("forest", "m"), ("silver", "m")],
    "dotted": [("gold", "m"), ("white", "m"), ("cream", "m"), ("lavender", "m"), ("teal", "m")],
    "bars_line": [("gold", "m"), ("white", "m"), ("silver", "m"), ("amber", "w"), ("rose", "m")],
    "pillar": [("gold", "w"), ("silver", "w"), ("bronze", "w")],
    "glow_line": [("gold", "m"), ("amber", "m"), ("teal", "m"), ("lavender", "m"), ("rose", "m"), ("sky", "m"), ("white", "m")],
    "deco": [("gold", "m"), ("bronze", "m"), ("cream", "m"), ("wine", "m"), ("forest", "m"), ("silver", "m")],
    "fade_bars": [("gold", "m"), ("silver", "w"), ("wine", "w")],
    "triple": [("gold", "m"), ("bronze", "w"), ("cream", "m"), ("ivory", "m"), ("silver", "m")],
    "notched": [("gold", "m"), ("silver", "m"), ("teal", "m"), ("bronze", "m"), ("lavender", "m")],
}
PRESETS = {}
for _st, _lst in _PRESET_PLAN.items():
    for _pal, _sz in _lst:
        _pn, _c, _a = PALETTES[_pal]
        _sn, _px = _SIZES[_sz]
        PRESETS[f"{_st}@{_pal}@{_sz}"] = (f"{STYLES[_st][0]} · {_pn}" + (f" · {_sn}" if _sn else ""), _st, _c, _a, _px)

GROUPS = {   # for the app's tabs
    "Lines": ["line_only", "glow_line", "double_line", "rounded_line", "triple", "dotted"],
    "Corners": ["corners", "double_corners", "notched", "deco"],
    "Borders": ["rounded", "soft_shadow", "gallery", "polaroid", "tv", "glow"],
    "Windows": ["arch", "oval", "vignette", "blur_bg"],
    "Bars": ["letterbox", "cinema", "bars_line", "fade_bars", "pillar", "film_strip"],
}


def all_ids() -> list[str]:
    return list(STYLES) + list(PRESETS)


def exists(fid: str) -> bool:
    return fid in STYLES or fid in PRESETS


def name_of(fid: str) -> str:
    if fid in PRESETS:
        return PRESETS[fid][0]
    return STYLES.get(fid, (fid,))[0]


def resolve(fid: str, color: str, accent: str, size: int) -> tuple[str, str, str, int]:
    """(base style, colour, accent, thickness) - a ready-made frame brings its own colours, a plain style uses the channel's."""
    if fid in PRESETS:
        _n, st, c, a, px = PRESETS[fid]
        return st, c, a, px
    return (fid if fid in STYLES else "rounded"), color, accent, size


def thumb(fid: str, folder: str, color: str = "#000000", accent: str = "#D9B26A", size: int = 36) -> str:
    """Small picture of a frame over a soft sample image (for the app)."""
    from PIL import Image
    st, c, a, px = resolve(fid, color, accent, size)
    os.makedirs(folder, exist_ok=True)
    out = os.path.join(folder, f"fthumb3_{fid.replace('@', '_')}_{c.lstrip('#')}_{a.lstrip('#')}_{px}.png")
    if os.path.exists(out):
        return out
    W, H = 640, 360
    png, (x, y, w, h), r = build(st, W, H, folder, c, a, max(4, px // 3), -1)
    bg = _sample(W, H)
    if st in SHRINK:
        canvas = Image.new("RGBA", (W, H), _rgb(c))
        if st == "blur_bg":
            from PIL import ImageFilter
            canvas = bg.filter(ImageFilter.GaussianBlur(14))
        canvas.paste(bg.resize((w, h)), (x, y))
    else:
        canvas = bg.copy()
    canvas.alpha_composite(Image.open(png).convert("RGBA"))
    canvas.convert("RGB").resize((256, 144), Image.LANCZOS).save(out)
    return out


def _sample(W: int, H: int):
    """A calm landscape-like picture: sky gradient, sun glow, two hills."""
    import numpy as np
    from PIL import Image
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    t = yy / H
    sky = np.stack([70 + 120 * t, 110 + 90 * t, 150 + 40 * t], -1)
    sun = np.exp(-(((xx - W * 0.68) / (W * 0.16)) ** 2 + ((yy - H * 0.42) / (H * 0.22)) ** 2))[..., None]
    img = sky + sun * np.array([120, 90, 30])
    h1 = H * (0.66 + 0.06 * np.sin(xx / W * 5.0))
    h2 = H * (0.78 + 0.05 * np.sin(xx / W * 3.0 + 1.5))
    img = np.where((yy > h1)[..., None], np.array([46, 92, 74]) + 0 * img, img)
    img = np.where((yy > h2)[..., None], np.array([30, 64, 52]) + 0 * img, img)
    return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8), "RGB").convert("RGBA")


def _rgb(c: str, a: int = 255):
    c = (c or "#000000").lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    try:
        return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), a)
    except ValueError:
        return (0, 0, 0, a)


def inner_box(style: str, W: int, H: int, size: int) -> tuple[int, int, int, int, int]:
    """Where the video goes (x, y, w, h) and its corner radius."""
    b = max(4, int(size))
    if style == "polaroid":
        x, y = b, b
        w, h = W - 2 * b, H - b - int(b * 2.6)
        r = 0
    elif style == "gallery":
        bb = int(b * 1.8)
        x, y, w, h, r = bb, bb, W - 2 * bb, H - 2 * bb, 0
    elif style == "tv":
        x, y, w, h, r = b, b, W - 2 * b, H - 2 * b, int(min(W, H) * 0.09)
    elif style == "blur_bg":
        x, y, w, h, r = int(W * 0.07), int(H * 0.07), W - 2 * int(W * 0.07), H - 2 * int(H * 0.07), int(H * 0.035)
    elif style in ("soft_shadow", "glow"):
        x, y, w, h, r = b, b, W - 2 * b, H - 2 * b, int(b * 0.6)
    elif style in FULL:
        x, y, w, h, r = 0, 0, W, H, 0
    elif style == "arch":
        x, y, w, h, r = b, b, W - 2 * b, H - 2 * b, int((H - 2 * b) * 0.42)
    elif style == "notched":
        x, y, w, h, r = b, b, W - 2 * b, H - 2 * b, int(b * 1.2)
    else:
        x, y, w, h, r = b, b, W - 2 * b, H - 2 * b, int(b * 0.8)
    w, h = w // 2 * 2, h // 2 * 2
    return x, y, w, h, r


def build(style: str, W: int, H: int, folder: str, color: str = "#000000", accent: str = "#D9B26A",
          size: int = 36, radius: int = -1) -> tuple[str, tuple[int, int, int, int], int]:
    """Draw the frame PNG (cached).  Returns (png, (x, y, w, h) of the video, corner radius of the video)."""
    from PIL import Image, ImageDraw, ImageFilter
    os.makedirs(folder, exist_ok=True)
    x, y, w, h, r = inner_box(style, W, H, size)
    if radius >= 0 and style in ("rounded", "rounded_line", "double_line", "glow", "soft_shadow"):
        r = int(radius)
    key = f"{style}_{W}x{H}_{size}_{r}_{color.lstrip('#')}_{accent.lstrip('#')}"
    out = os.path.join(folder, f"frame3_{key}.png")
    if os.path.exists(out):
        return out, (x, y, w, h), r
    SS = 2                                                   # drawn at 2x then reduced -> smooth edges
    im = Image.new("RGBA", (W * SS, H * SS), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    X, Y, X2, Y2, R = x * SS, y * SS, (x + w) * SS - 1, (y + h) * SS - 1, r * SS
    col, acc = _rgb(color), _rgb(accent)

    def hole():                                              # cut the video window out
        m = Image.new("L", im.size, 255)
        ImageDraw.Draw(m).rounded_rectangle((X, Y, X2, Y2), radius=R, fill=0)
        return m

    if style in ("rounded", "rounded_line", "double_line", "gallery", "polaroid", "tv"):
        base = Image.new("RGBA", im.size, col)
        im.paste(base, (0, 0), hole())
        if style == "rounded_line":
            g = max(2, size // 6) * SS
            d.rounded_rectangle((X - g, Y - g, X2 + g, Y2 + g), radius=R + g, outline=acc, width=max(2, SS * 2))
        if style == "double_line":
            for g, wd in ((max(3, size // 5), 2), (max(6, size // 2), 1)):
                gg = g * SS
                d.rounded_rectangle((X - gg, Y - gg, X2 + gg, Y2 + gg), radius=R + gg, outline=acc, width=max(2, SS * wd))
        if style == "gallery":
            g = max(3, size // 3) * SS
            d.rectangle((X - g, Y - g, X2 + g, Y2 + g), outline=acc, width=max(2, SS * 2))
            sh = Image.new("RGBA", im.size, (0, 0, 0, 0))     # inner shadow on the video edge
            ImageDraw.Draw(sh).rectangle((X, Y, X2, Y2), outline=(0, 0, 0, 150), width=size * SS // 2)
            sh = sh.filter(ImageFilter.GaussianBlur(size * SS / 4))
            m = Image.new("L", im.size, 0)
            ImageDraw.Draw(m).rectangle((X, Y, X2, Y2), fill=255)
            im.paste(sh, (0, 0), Image.composite(sh.getchannel("A"), Image.new("L", im.size, 0), m))
        if style == "tv":
            sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
            ImageDraw.Draw(sh).rounded_rectangle((X, Y, X2, Y2), radius=R, outline=(0, 0, 0, 200), width=size * SS)
            sh = sh.filter(ImageFilter.GaussianBlur(size * SS / 2))
            inside = Image.new("L", im.size, 0)
            ImageDraw.Draw(inside).rounded_rectangle((X, Y, X2, Y2), radius=R, fill=255)
            im.paste(sh, (0, 0), Image.composite(sh.getchannel("A"), Image.new("L", im.size, 0), inside))
    elif style in ("soft_shadow", "glow"):
        base = Image.new("RGBA", im.size, col)
        im.paste(base, (0, 0), hole())
        gm = Image.new("L", im.size, 0)
        gc = (0, 0, 0) if style == "soft_shadow" else acc[:3]
        ImageDraw.Draw(gm).rounded_rectangle((X - size * SS // 6, Y - size * SS // 6, X2 + size * SS // 6, Y2 + size * SS // 6),
                                             radius=R, outline=255, width=max(4, size * SS // 2))
        glow = Image.new("RGBA", im.size, gc + (0,))
        glow.putalpha(gm.filter(ImageFilter.GaussianBlur(size * SS / 3.5)))
        outside = hole()
        im.alpha_composite(Image.composite(glow, Image.new("RGBA", im.size, (0, 0, 0, 0)), outside))
    elif style in ("film_strip", "cinema", "letterbox"):
        if style == "cinema":
            bar = max(4, (H - int(W / 2.39)) // 2) * SS
        else:
            bar = max(4, size) * SS
        d.rectangle((0, 0, W * SS, bar), fill=col)
        d.rectangle((0, H * SS - bar, W * SS, H * SS), fill=col)
        if style == "film_strip":
            hw, hh = int(bar * 0.42), int(bar * 0.42)
            step = int(hw * 2.2)
            for yy in (int(bar * 0.29), H * SS - bar + int(bar * 0.29)):
                for xx in range(step // 3, W * SS, step):
                    d.rounded_rectangle((xx, yy, xx + hw, yy + hh), radius=hw // 5, fill=(230, 225, 215, 235))
        x, y, w, h, r = 0, 0, W, H, 0
    elif style == "vignette":
        import numpy as np
        yy, xx = np.mgrid[0:H * SS, 0:W * SS].astype(np.float32)
        nx, ny = (xx / (W * SS) - 0.5) * 2, (yy / (H * SS) - 0.5) * 2
        d = np.sqrt(nx ** 2 * 0.9 + ny ** 2 * 1.1)
        a = (np.clip((d - 0.55) / 0.75, 0, 1) ** 1.6 * 235).astype(np.uint8)
        im = Image.new("RGBA", im.size, col[:3] + (0,))
        im.putalpha(Image.fromarray(a, "L"))
        x, y, w, h, r = 0, 0, W, H, 0
    elif style == "blur_bg":
        sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
        ImageDraw.Draw(sh).rounded_rectangle((X, Y + size * SS // 3, X2, Y2 + size * SS // 3), radius=R, fill=(0, 0, 0, 170))
        sh = sh.filter(ImageFilter.GaussianBlur(size * SS / 2))
        im.alpha_composite(Image.composite(sh, Image.new("RGBA", im.size, (0, 0, 0, 0)), hole()))
    elif style in ("arch", "notched"):
        def shape(grow):                                     # white = window (video), grown by `grow` px
            m = Image.new("L", im.size, 0)
            md = ImageDraw.Draw(m)
            x0, y0, x1, y1 = X - grow, Y - grow, X2 + grow, Y2 + grow
            if style == "arch":
                rr = R + grow
                md.rounded_rectangle((x0, y0, x1, y1), radius=rr, fill=255)
                md.rectangle((x0, y0 + rr, x1, y1), fill=255)
            else:
                c_ = R + grow // 2
                md.polygon([(x0 + c_, y0), (x1 - c_, y0), (x1, y0 + c_), (x1, y1 - c_), (x1 - c_, y1), (x0 + c_, y1),
                            (x0, y1 - c_), (x0, y0 + c_)], fill=255)
            return m
        from PIL import ImageChops
        im.paste(Image.new("RGBA", im.size, col), (0, 0), ImageChops.invert(shape(0)))
        g = max(3, size // 4) * SS
        lw = max(2, SS * 2)
        line = ImageChops.subtract(shape(g + lw // 2), shape(g - lw // 2))
        im.paste(Image.new("RGBA", im.size, acc), (0, 0), line)
        r = 0 if style == "notched" else r
    elif style in ("dotted", "deco", "triple"):
        im.paste(Image.new("RGBA", im.size, col), (0, 0), hole())
        g = max(3, size // 3) * SS
        if style == "dotted":
            step, rad = max(10, size // 2) * SS, max(2, size // 12) * SS
            x0, y0, x1, y1 = X - g, Y - g, X2 + g, Y2 + g
            for xx in range(x0, x1 + 1, step):
                for yy in (y0, y1):
                    d.ellipse((xx - rad, yy - rad, xx + rad, yy + rad), fill=acc)
            for yy in range(y0 + step, y1, step):
                for xx in (x0, x1):
                    d.ellipse((xx - rad, yy - rad, xx + rad, yy + rad), fill=acc)
        elif style == "deco":
            d.rounded_rectangle((X - g, Y - g, X2 + g, Y2 + g), radius=R + g, outline=acc, width=max(2, SS * 2))
            dm = max(6, size // 3) * SS
            for cx, cy in (((X + X2) // 2, Y - g), ((X + X2) // 2, Y2 + g), (X - g, (Y + Y2) // 2), (X2 + g, (Y + Y2) // 2)):
                d.polygon([(cx, cy - dm), (cx + dm, cy), (cx, cy + dm), (cx - dm, cy)], fill=acc)
        else:   # triple
            for gg, wd in ((max(2, size // 6), 2), (size - max(3, size // 6), 1)):
                gg *= SS
                d.rounded_rectangle((X - gg, Y - gg, X2 + gg, Y2 + gg), radius=R + gg, outline=acc, width=max(2, SS * wd))
            d.rounded_rectangle((SS * 3, SS * 3, W * SS - SS * 4, H * SS - SS * 4), radius=R + size * SS, outline=acc, width=max(2, SS))
    elif style in ("line_only", "glow_line"):
        g = max(10, size) * SS
        lw = max(2, SS * (2 if style == "line_only" else 3))
        rr = max(0, size // 2) * SS
        if style == "glow_line":                         # coloured light: blur only the alpha, keep the colour pure
            gm = Image.new("L", im.size, 0)
            ImageDraw.Draw(gm).rounded_rectangle((g, g, W * SS - g, H * SS - g), radius=rr, outline=200, width=lw * 4)
            gm = gm.filter(ImageFilter.GaussianBlur(size * SS / 4))
            gl = Image.new("RGBA", im.size, acc[:3] + (0,))
            gl.putalpha(gm)
            im.alpha_composite(gl)
        d.rounded_rectangle((g, g, W * SS - g, H * SS - g), radius=rr, outline=acc, width=lw)
    elif style in ("corners", "double_corners"):
        lw = max(2, SS * 2)
        for k_, (g0, ln0) in enumerate(((size, 0.09), (size + max(8, size // 2), 0.06))):
            if k_ == 1 and style == "corners":
                break
            g = g0 * SS
            ln = int(min(W, H) * SS * ln0)
            for cx, cy, sx, sy in ((g, g, 1, 1), (W * SS - g, g, -1, 1), (g, H * SS - g, 1, -1), (W * SS - g, H * SS - g, -1, -1)):
                d.line((cx, cy, cx + sx * ln, cy), fill=acc, width=lw)
                d.line((cx, cy, cx, cy + sy * ln), fill=acc, width=lw)
    elif style == "oval":
        import numpy as np
        yy, xx = np.mgrid[0:H * SS, 0:W * SS].astype(np.float32)
        nx, ny = (xx / (W * SS) - 0.5) / 0.47, (yy / (H * SS) - 0.5) / 0.46
        dd = np.sqrt(nx ** 2 + ny ** 2)
        a = (np.clip((dd - 0.93) / 0.12, 0, 1) * 255).astype(np.uint8)
        fill = Image.new("RGBA", im.size, col)
        fill.putalpha(Image.fromarray(a, "L"))
        im = fill
        ring = Image.new("RGBA", im.size, (0, 0, 0, 0))
        e = (W * SS * 0.03 + W * SS * 0.0, H * SS * 0.04, W * SS * 0.97, H * SS * 0.96)
        ImageDraw.Draw(ring).ellipse(e, outline=acc, width=max(2, SS * 2))
        im.alpha_composite(ring)
    elif style in ("bars_line", "pillar"):
        bar = max(4, size + 20) * SS
        lw = max(2, SS * 2)
        if style == "bars_line":
            d.rectangle((0, 0, W * SS, bar), fill=col)
            d.rectangle((0, H * SS - bar, W * SS, H * SS), fill=col)
            d.line((0, bar, W * SS, bar), fill=acc, width=lw)
            d.line((0, H * SS - bar, W * SS, H * SS - bar), fill=acc, width=lw)
        else:
            bw = int(W * SS * 0.09)
            d.rectangle((0, 0, bw, H * SS), fill=col)
            d.rectangle((W * SS - bw, 0, W * SS, H * SS), fill=col)
            d.line((bw, 0, bw, H * SS), fill=acc, width=lw)
            d.line((W * SS - bw, 0, W * SS - bw, H * SS), fill=acc, width=lw)
    elif style == "fade_bars":
        import numpy as np
        yy = np.mgrid[0:H * SS, 0:W * SS][0].astype(np.float32) / (H * SS)
        dd = np.minimum(yy, 1 - yy)
        a = (np.clip(1 - dd / 0.2, 0, 1) ** 1.8 * 245).astype(np.uint8)
        im = Image.new("RGBA", im.size, col[:3] + (0,))
        im.putalpha(Image.fromarray(a, "L"))
    im = im.resize((W, H), Image.LANCZOS)
    tmp = out + ".tmp.png"
    im.save(tmp)
    os.replace(tmp, out)
    return out, (x, y, w, h), r


def mask(W: int, H: int, w: int, h: int, r: int, folder: str) -> str:
    """Round-corner alpha mask for the video itself (white inside) - used when the video is shrunk."""
    from PIL import Image, ImageDraw
    os.makedirs(folder, exist_ok=True)
    out = os.path.join(folder, f"vmask_{w}x{h}_{r}.png")
    if not os.path.exists(out):
        m = Image.new("L", (w * 2, h * 2), 0)
        ImageDraw.Draw(m).rounded_rectangle((0, 0, w * 2 - 1, h * 2 - 1), radius=r * 2, fill=255)
        m.resize((w, h), Image.LANCZOS).save(out)
    return out
