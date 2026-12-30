"""v6.8 (30 Dec 2026, Arjun): the Louise Hay channels' text cards, drawn after the 4 looks Arjun showed:

  bullets:lh_list    a list: accent title in a condensed face, small accent marks, white points that come in as
                     they are said, over a dark fade from the left            ("ONE YEAR CHANGED  ▪ Light  ▪ Atoms")
  stat:lh_number     a count title: a big light serif ("5 ideas"), a thin bar grows under it, a spaced subtitle
  quote:lh_hook      a hook line: big serif lines, left, over a dimmed warm frame, a short bar under it
  + 3 more of each (v6.8b): list centered / numbered 01 02 03 / on a panel; count centered between rules / a huge
    outlined figure / a quiet mark low on the left; hook centered with a quote mark / built word by word / on a band
  (the typewriter caption on a torn black bar is a caption set: lh_looks.typewriter_sets)

Every video draws its own card set (fonts, accent, mark shape, dim, align) from the channel's pool, so a list card
never looks the same in two channels. Params come from g["card_set"]["lh"].
"""
from PIL import Image, ImageDraw

import gfx as G

W, H, FPS = G.W, G.H, G.FPS
E, EI = G.ease_out_cubic, G.ease_in_cubic

DEF = {"title_font": ["Oswald.ttf", "Bold"], "title_upper": True, "title_track": 2,
       "body_font": ["Montserrat.ttf", "SemiBold"], "serif_font": ["InstrumentSerif-Regular.ttf", None],
       "accent": "#C9A55C", "text": "#FFFFFF", "soft": "#D9D2C5", "mark": "square", "dim": 0.5,
       "dim_color": "#0B0906", "x": 0.075, "bar": "#E6DCCB"}


def _p(g):
    p = dict(DEF)
    p.update((g.get("card_set") or {}).get("lh") or {})
    return p


def _tr(txt, tracking):
    """letter spacing draws letter by letter, which breaks joined scripts (Devanagari): none for those"""
    return 0 if any(ord(ch) > 0x8FF for ch in str(txt)) else tracking


def _f(spec, size, text=""):
    return G.font_for(spec[0], size, spec[1] if len(spec) > 1 else None, text)


def _r(x):
    return round(max(0.0, min(1.0, x)), 2)


def _loop(item, fr, state, make, ins=0.6, outs=0.4):
    n = max(1, round(item["dur"] * FPS))
    for i in range(n):
        t = i / FPS
        pin, pout = G.envelope(t, item["dur"], ins, outs, item.get("anim_in", True), item.get("anim_out", True))
        st = state(t, pin, _r(EI(pout)))
        fr.add(st, lambda st=st: make(*st))


def _mark(d, kind, x, y, s, col):
    if kind == "dot":
        d.ellipse([x, y, x + s, y + s], fill=col)
    elif kind == "dash":
        d.rectangle([x - s * 0.3, y + s * 0.38, x + s * 1.3, y + s * 0.62], fill=col)
    elif kind == "diamond":
        c = (x + s / 2, y + s / 2)
        d.polygon([(c[0], y - 2), (x + s + 2, c[1]), (c[0], y + s + 2), (x - 2, c[1])], fill=col)
    elif kind == "ring":
        d.ellipse([x, y, x + s, y + s], outline=col, width=max(2, int(s / 5)))
    else:
        d.rectangle([x, y, x + s, y + s], fill=col)


def lh_list(item, g, fr):
    p = _p(g)
    ft = _f(p["title_font"], 92, item.get("text", ""))
    fb = _f(p["body_font"], 64, " ".join(map(str, item.get("points", []))))
    head = item.get("text", "")
    head = head.upper() if p["title_upper"] else head
    pts = [str(x) for x in item.get("points", [])][:4]
    times = item.get("times") or [0.6 + k * max(0.8, (item["dur"] - 1.5) / max(1, len(pts))) for k in range(len(pts))]
    x0 = int(W * p["x"])
    wrapped = [G.wrap(x, fb, W * 0.5) for x in pts]
    lh = G.text_size(fb, "Hg")[1]
    th = G.text_size(ft, "Hg")[1] if head else 0
    total = th + (40 if head else 0) + sum(len(w) * lh + 34 for w in wrapped)
    grad = G._gradient(int(W * 0.7), H, p["dim_color"], 0.82, 0.0)
    ms = int(lh * 0.32)

    def state(t, pin, out):
        return (_r(E(pin)), _r(E((t - 0.15) / 0.45)), tuple(_r(E((t - tt) / 0.4)) for tt in times), out)

    def make(ga, ha, pa, out):
        c = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        c.alpha_composite(G._fade_layer(grad, ga * (1 - out)))
        d = ImageDraw.Draw(c)
        y = (H - total) // 2
        if head and ha > 0:
            G.draw_text(d, (x0 + int(30 * (1 - ha)), y), head, ft, G.rgba(p["accent"], ha * (1 - out)), _tr(head, p["title_track"]))
            y += th + 40
        elif head:
            y += th + 40
        for lines, a in zip(wrapped, pa):
            if a > 0:
                dx = int(36 * (1 - a))
                _mark(d, p["mark"], x0 + 4 + dx, y + lh // 2 - ms // 2 + 4, ms, G.rgba(p["accent"], a * (1 - out)))
                yy = y
                for ln in lines:
                    G.draw_text(d, (x0 + 4 + ms + 34 + dx, yy), ln, fb, G.rgba(p["text"], a * (1 - out)))
                    yy += lh
            y += lh * len(lines) + 34
        return c
    _loop(item, fr, state, make, 0.5, 0.4)
    return W, H, 0


def lh_number(item, g, fr):
    p = _p(g)
    fv = _f(p["serif_font"], 200, item.get("text", ""))
    fs = _f(p["body_font"], 50, item.get("sub", ""))
    val, sub = str(item.get("text", "")), str(item.get("sub", ""))
    x0 = int(W * max(0.08, p["x"]))
    vh = G.text_size(fv, "Hg")[1]
    y0 = int(H * 0.5 - vh * 0.85)
    bar_w = int(W * 0.5)

    def state(t, pin, out):
        return (_r(E(pin / 0.5)), _r(E((t - 0.1) / 0.6)), _r(E((t - 0.45) / 0.7)), _r(E((t - 0.8) / 0.5)), out)

    def make(dim, va, ba, sa, out):
        c = Image.new("RGBA", (W, H), G.rgba(p["dim_color"], p["dim"] * dim * (1 - out)))
        d = ImageDraw.Draw(c)
        if va > 0:
            G.draw_text(d, (x0, y0 + int(24 * (1 - va))), val, fv, G.rgba(p["soft"], va * (1 - out)))
        by = y0 + vh + 40
        if ba > 0:
            d.rectangle([x0, by, x0 + int(bar_w * ba), by + 9], fill=G.rgba(p["bar"], 0.9 * (1 - out)))
        if sub and sa > 0:
            G.draw_text(d, (x0, by + 40), sub, fs, G.rgba(p["soft"], 0.95 * sa * (1 - out)), _tr(sub, 3))
        return c
    _loop(item, fr, state, make, 0.6, 0.4)
    return W, H, 0


def lh_hook(item, g, fr):
    p = _p(g)
    fq = _f(p["serif_font"], 132, item.get("text", ""))
    txt = str(item.get("text", "")).strip('"“”')
    lines = G.wrap(txt, fq, W * 0.66)
    x0 = int(W * max(0.1, p["x"]))
    lh = int(G.text_size(fq, "Hg")[1] * 1.08)
    y0 = (H - lh * len(lines)) // 2 - 20

    def state(t, pin, out):
        return (_r(E(pin / 0.5)), tuple(_r(E((t - 0.2 - 0.22 * k) / 0.45)) for k in range(len(lines))),
                _r(E((t - 0.3 - 0.22 * len(lines)) / 0.5)), out)

    def make(dim, la, ba, out):
        c = Image.new("RGBA", (W, H), G.rgba(p["dim_color"], (p["dim"] + 0.1) * dim * (1 - out)))
        d = ImageDraw.Draw(c)
        y = y0
        for ln, a in zip(lines, la):
            if a > 0:
                G.draw_text(d, (x0, y + int(20 * (1 - a))), ln, fq, G.rgba(p["text"], a * (1 - out)))
            y += lh
        if ba > 0:
            d.rectangle([x0, y + 26, x0 + int(W * 0.08 * ba), y + 33], fill=G.rgba(p["bar"], 0.95 * (1 - out)))
        return c
    _loop(item, fr, state, make, 0.6, 0.45)
    return W, H, 0


# ---------- more designs (Arjun 30 Dec 2026: "randomly bich bich ma aru pani dheari thari") ----------

def lh_list_center(item, g, fr):
    """centered: the title, a thin rule, the points one under another, each with a short line between"""
    p = _p(g)
    ft = _f(p["title_font"], 84, item.get("text", ""))
    fb = _f(p["body_font"], 60, " ".join(map(str, item.get("points", []))))
    head = item.get("text", "")
    head = head.upper() if p["title_upper"] else head
    pts = [str(x) for x in item.get("points", [])][:4]
    times = item.get("times") or [0.6 + k * max(0.8, (item["dur"] - 1.5) / max(1, len(pts))) for k in range(len(pts))]
    lh, th = G.text_size(fb, "Hg")[1], G.text_size(ft, "Hg")[1]
    total = th + 60 + len(pts) * (lh + 30)

    def state(t, pin, out):
        return (_r(E(pin / 0.5)), _r(E((t - 0.15) / 0.45)), tuple(_r(E((t - tt) / 0.4)) for tt in times), out)

    def make(dim, ha, pa, out):
        c = Image.new("RGBA", (W, H), G.rgba(p["dim_color"], p["dim"] * dim * (1 - out)))
        d = ImageDraw.Draw(c)
        y = (H - total) // 2
        if head and ha > 0:
            tw = G.text_size(ft, head, _tr(head, p["title_track"]))[0]
            G.draw_text(d, ((W - tw) // 2, y), head, ft, G.rgba(p["accent"], ha * (1 - out)), _tr(head, p["title_track"]))
            rw = int(W * 0.12 * ha)
            d.rectangle([(W - rw) // 2, y + th + 22, (W + rw) // 2, y + th + 26], fill=G.rgba(p["bar"], ha * (1 - out)))
        y += th + 60
        for x, a in zip(pts, pa):
            if a > 0:
                tw = G.text_size(fb, x)[0]
                G.draw_text(d, ((W - tw) // 2, y + int(18 * (1 - a))), x, fb, G.rgba(p["text"], a * (1 - out)))
            y += lh + 30
        return c
    _loop(item, fr, state, make, 0.5, 0.4)
    return W, H, 0


def lh_list_num(item, g, fr):
    """numbered: 01 / 02 / 03 in the accent, the points beside them, on the right side over a fade"""
    p = _p(g)
    ft = _f(p["title_font"], 80, item.get("text", ""))
    fn = _f(p["serif_font"], 74, "0123")
    fb = _f(p["body_font"], 58, " ".join(map(str, item.get("points", []))))
    head = item.get("text", "")
    head = head.upper() if p["title_upper"] else head
    pts = [str(x) for x in item.get("points", [])][:4]
    times = item.get("times") or [0.6 + k * max(0.8, (item["dur"] - 1.5) / max(1, len(pts))) for k in range(len(pts))]
    lh, th = int(G.text_size(fn, "Hg")[1] * 1.15), G.text_size(ft, "Hg")[1]
    x0 = int(W * 0.54)
    grad = G._gradient(int(W * 0.62), H, p["dim_color"], 0.0, 0.85)
    total = th + 50 + len(pts) * (lh + 22)

    def state(t, pin, out):
        return (_r(E(pin)), _r(E((t - 0.15) / 0.45)), tuple(_r(E((t - tt) / 0.4)) for tt in times), out)

    def make(ga, ha, pa, out):
        c = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        c.alpha_composite(G._fade_layer(grad, ga * (1 - out)), (W - grad.width, 0))
        d = ImageDraw.Draw(c)
        y = (H - total) // 2
        if head and ha > 0:
            G.draw_text(d, (x0, y), head, ft, G.rgba(p["text"], ha * (1 - out)), _tr(head, p["title_track"]))
        y += th + 50
        for k, (x, a) in enumerate(zip(pts, pa)):
            if a > 0:
                dx = int(30 * (1 - a))
                G.draw_text(d, (x0 + dx, y), f"{k + 1:02d}", fn, G.rgba(p["accent"], a * (1 - out)))
                G.draw_text(d, (x0 + 130 + dx, y + (lh - G.text_size(fb, "Hg")[1]) // 2), x, fb, G.rgba(p["text"], a * (1 - out)))
            y += lh + 22
        return c
    _loop(item, fr, state, make, 0.5, 0.4)
    return W, H, 0


def lh_list_panel(item, g, fr):
    """a soft dark panel (rounded) in one third of the frame holds the title and the points"""
    p = _p(g)
    ft = _f(p["title_font"], 70, item.get("text", ""))
    fb = _f(p["body_font"], 52, " ".join(map(str, item.get("points", []))))
    head = item.get("text", "")
    head = head.upper() if p["title_upper"] else head
    pts = [str(x) for x in item.get("points", [])][:4]
    times = item.get("times") or [0.6 + k * max(0.8, (item["dur"] - 1.5) / max(1, len(pts))) for k in range(len(pts))]
    lh, th = G.text_size(fb, "Hg")[1], G.text_size(ft, "Hg")[1]
    pw = int(W * 0.36)
    ph = th + 70 + len(pts) * (lh + 26) + 50
    left = p.get("x", 0.08) < 0.08
    px = int(W * 0.07) if left else W - pw - int(W * 0.07)
    py = (H - ph) // 2
    ms = int(lh * 0.3)

    def state(t, pin, out):
        return (_r(E(pin / 0.5)), _r(E((t - 0.15) / 0.45)), tuple(_r(E((t - tt) / 0.4)) for tt in times), out)

    def make(ba, ha, pa, out):
        c = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(c)
        d.rounded_rectangle([px, py + int(20 * (1 - ba)), px + pw, py + ph], radius=26,
                            fill=G.rgba(p["dim_color"], 0.62 * ba * (1 - out)))
        d.rectangle([px, py + 30, px + 6, py + ph - 30], fill=G.rgba(p["accent"], ba * (1 - out)))
        y = py + 40
        if head and ha > 0:
            G.draw_text(d, (px + 48, y), head, ft, G.rgba(p["accent"], ha * (1 - out)), _tr(head, p["title_track"]))
        y += th + 30
        for x, a in zip(pts, pa):
            if a > 0:
                _mark(d, p["mark"], px + 50, y + lh // 2 - ms // 2 + 4, ms, G.rgba(p["accent"], a * (1 - out)))
                for k_, ln in enumerate(G.wrap(x, fb, pw - 140)[:2]):
                    G.draw_text(d, (px + 50 + ms + 28, y + k_ * lh), ln, fb, G.rgba(p["text"], a * (1 - out)))
            y += lh + 26
        return c
    _loop(item, fr, state, make, 0.5, 0.4)
    return W, H, 0


def lh_number_center(item, g, fr):
    """centered: a thin rule above and below, the count word in the serif, the subtitle spaced under it"""
    p = _p(g)
    fv = _f(p["serif_font"], 190, item.get("text", ""))
    fs = _f(p["body_font"], 46, item.get("sub", ""))
    val, sub = str(item.get("text", "")), str(item.get("sub", ""))
    vw, vh = G.text_size(fv, val)
    sw = G.text_size(fs, sub, _tr(sub, 4))[0] if sub else 0

    def state(t, pin, out):
        return (_r(E(pin / 0.5)), _r(E((t - 0.1) / 0.6)), _r(E((t - 0.4) / 0.6)), _r(E((t - 0.75) / 0.5)), out)

    def make(dim, va, ra, sa, out):
        c = Image.new("RGBA", (W, H), G.rgba(p["dim_color"], p["dim"] * dim * (1 - out)))
        d = ImageDraw.Draw(c)
        y = H // 2 - vh
        rw = int(W * 0.2 * ra)
        d.rectangle([(W - rw) // 2, y - 40, (W + rw) // 2, y - 36], fill=G.rgba(p["bar"], (1 - out)))
        if va > 0:
            G.draw_text(d, ((W - vw) // 2, y + int(20 * (1 - va))), val, fv, G.rgba(p["soft"], va * (1 - out)))
        d.rectangle([(W - rw) // 2, y + vh + 40, (W + rw) // 2, y + vh + 44], fill=G.rgba(p["bar"], (1 - out)))
        if sub and sa > 0:
            G.draw_text(d, ((W - sw) // 2, y + vh + 80), sub, fs, G.rgba(p["accent"], sa * (1 - out)), _tr(sub, 4))
        return c
    _loop(item, fr, state, make, 0.6, 0.4)
    return W, H, 0


def lh_number_big(item, g, fr):
    """the figure alone, huge and outlined in the accent on the left; the words and subtitle beside it"""
    p = _p(g)
    import re
    val, sub = str(item.get("text", "")), str(item.get("sub", ""))
    m_ = re.match(r"\s*(\d+)\s*(.*)", val)
    num, word = (m_.group(1), m_.group(2)) if m_ else (val[:2], val[2:])
    fn = _f(p["serif_font"], 420, item.get("text", ""))
    fw = _f(p["serif_font"], 120, item.get("text", ""))
    fs = _f(p["body_font"], 46, item.get("sub", ""))
    nw, nh = G.text_size(fn, num)
    x0 = int(W * 0.08)
    xw = x0 + nw + 60

    def state(t, pin, out):
        return (_r(E(pin / 0.5)), _r(E((t - 0.05) / 0.6)), _r(E((t - 0.35) / 0.5)), _r(E((t - 0.7) / 0.5)), out)

    def make(dim, na, wa, sa, out):
        c = Image.new("RGBA", (W, H), G.rgba(p["dim_color"], p["dim"] * dim * (1 - out)))
        d = ImageDraw.Draw(c)
        if na > 0:
            d.text((x0 - int(40 * (1 - na)), (H - nh) // 2 - 60), num, font=fn, fill=(0, 0, 0, 0), stroke_width=4,
                   stroke_fill=G.rgba(p["accent"], na * (1 - out)))
        if word and wa > 0:
            G.draw_text(d, (xw + int(30 * (1 - wa)), H // 2 - 110), word, fw, G.rgba(p["soft"], wa * (1 - out)))
        if sub and sa > 0:
            for k_, ln in enumerate(G.wrap(sub, fs, W - xw - 120)[:2]):
                G.draw_text(d, (xw, H // 2 + 40 + k_ * 58), ln, fs, G.rgba(p["soft"], 0.9 * sa * (1 - out)), _tr(ln, 2))
        return c
    _loop(item, fr, state, make, 0.6, 0.4)
    return W, H, 0


def lh_number_corner(item, g, fr):
    """a quiet chapter-style mark low on the left: a small accent label above, the count words, no full dim"""
    p = _p(g)
    fv = _f(p["serif_font"], 150, item.get("text", ""))
    fs = _f(p["body_font"], 42, item.get("sub", ""))
    val, sub = str(item.get("text", "")), str(item.get("sub", ""))
    x0 = int(W * 0.07)
    vh = G.text_size(fv, "Hg")[1]
    grad = G._gradient(W, int(H * 0.55), p["dim_color"], 0.0, 0.0)
    band = Image.new("RGBA", (W, int(H * 0.55)), (0, 0, 0, 0))
    import numpy as np
    a = (np.linspace(0, 0.85, band.height)[:, None] * np.ones((1, W)) * 255).astype("uint8")
    band = Image.new("RGBA", band.size, G.rgba(p["dim_color"]))
    band.putalpha(Image.fromarray(a, "L"))

    def state(t, pin, out):
        return (_r(E(pin / 0.5)), _r(E((t - 0.1) / 0.6)), _r(E((t - 0.5) / 0.5)), out)

    def make(ba, va, sa, out):
        c = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        c.alpha_composite(G._fade_layer(band, ba * (1 - out)), (0, H - band.height))
        d = ImageDraw.Draw(c)
        y = int(H * 0.86) - vh
        if sub and sa > 0:
            G.draw_text(d, (x0, y - 60), sub.upper(), fs, G.rgba(p["accent"], sa * (1 - out)), _tr(sub, 5))
        if va > 0:
            G.draw_text(d, (x0 + int(30 * (1 - va)), y), val, fv, G.rgba(p["text"], va * (1 - out)))
        return c
    _loop(item, fr, state, make, 0.6, 0.4)
    return W, H, 0


def lh_hook_center(item, g, fr):
    """centered serif lines, a small accent quote mark above, the frame dimmed"""
    p = _p(g)
    fq = _f(p["serif_font"], 112, item.get("text", ""))
    fm = _f(p["serif_font"], 200, item.get("text", ""))
    txt = str(item.get("text", "")).strip('"“”')
    lines = G.wrap(txt, fq, W * 0.7)
    lh = int(G.text_size(fq, "Hg")[1] * 1.1)
    y0 = (H - lh * len(lines)) // 2 + 30

    def state(t, pin, out):
        return (_r(E(pin / 0.5)), tuple(_r(E((t - 0.2 - 0.25 * k) / 0.45)) for k in range(len(lines))), out)

    def make(dim, la, out):
        c = Image.new("RGBA", (W, H), G.rgba(p["dim_color"], (p["dim"] + 0.1) * dim * (1 - out)))
        d = ImageDraw.Draw(c)
        mw = G.text_size(fm, "“")[0]
        G.draw_text(d, ((W - mw) // 2, y0 - 190), "“", fm, G.rgba(p["accent"], dim * (1 - out)))
        y = y0
        for ln, a in zip(lines, la):
            if a > 0:
                tw = G.text_size(fq, ln)[0]
                G.draw_text(d, ((W - tw) // 2, y + int(16 * (1 - a))), ln, fq, G.rgba(p["text"], a * (1 - out)))
            y += lh
        return c
    _loop(item, fr, state, make, 0.6, 0.45)
    return W, H, 0


def lh_hook_words(item, g, fr):
    """the line builds word by word on the left (each word fades up as it lands), accent on the last word"""
    p = _p(g)
    fq = _f(p["serif_font"], 120, item.get("text", ""))
    txt = str(item.get("text", "")).strip('"“”')
    lines = G.wrap(txt, fq, W * 0.64)
    words = [(li, w) for li, ln in enumerate(lines) for w in ln.split()]
    x0 = int(W * max(0.09, p["x"]))
    lh = int(G.text_size(fq, "Hg")[1] * 1.08)
    y0 = (H - lh * len(lines)) // 2
    step = min(0.28, max(0.12, (item["dur"] - 1.6) / max(1, len(words))))
    sp = G.text_size(fq, " ")[0]

    def state(t, pin, out):
        return (_r(E(pin / 0.5)), tuple(_r(E((t - 0.25 - step * k) / 0.3)) for k in range(len(words))), out)

    def make(dim, wa, out):
        c = Image.new("RGBA", (W, H), G.rgba(p["dim_color"], (p["dim"] + 0.08) * dim * (1 - out)))
        d = ImageDraw.Draw(c)
        xs = [x0] * len(lines)
        for k, ((li, w), a) in enumerate(zip(words, wa)):
            if a > 0:
                col = p["accent"] if k == len(words) - 1 else p["text"]
                G.draw_text(d, (xs[li], y0 + li * lh + int(14 * (1 - a))), w, fq, G.rgba(col, a * (1 - out)))
            xs[li] += G.text_size(fq, w)[0] + sp
        return c
    _loop(item, fr, state, make, 0.6, 0.45)
    return W, H, 0


def lh_hook_band(item, g, fr):
    """a soft translucent band across the middle; the line sits on it, a thin accent rule at both ends"""
    p = _p(g)
    fq = _f(p["serif_font"], 96, item.get("text", ""))
    txt = str(item.get("text", "")).strip('"“”')
    lines = G.wrap(txt, fq, W * 0.78)
    lh = int(G.text_size(fq, "Hg")[1] * 1.1)
    bh = lh * len(lines) + 90
    by = (H - bh) // 2

    def state(t, pin, out):
        return (_r(E(pin / 0.5)), tuple(_r(E((t - 0.25 - 0.22 * k) / 0.45)) for k in range(len(lines))), out)

    def make(ba, la, out):
        c = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(c)
        d.rectangle([0, by, W, by + bh], fill=G.rgba(p["dim_color"], 0.58 * ba * (1 - out)))
        rw = int(W * 0.06 * ba)
        d.rectangle([(W - rw) // 2, by + 16, (W + rw) // 2, by + 20], fill=G.rgba(p["accent"], (1 - out)))
        d.rectangle([(W - rw) // 2, by + bh - 20, (W + rw) // 2, by + bh - 16], fill=G.rgba(p["accent"], (1 - out)))
        y = by + 45
        for ln, a in zip(lines, la):
            if a > 0:
                tw = G.text_size(fq, ln)[0]
                G.draw_text(d, ((W - tw) // 2, y), ln, fq, G.rgba(p["text"], a * (1 - out)))
            y += lh
        return c
    _loop(item, fr, state, make, 0.5, 0.45)
    return W, H, 0


KINDS = {"bullets:lh_list": lh_list, "bullets:lh_list_center": lh_list_center, "bullets:lh_list_num": lh_list_num,
         "bullets:lh_list_panel": lh_list_panel,
         "stat:lh_number": lh_number, "stat:lh_number_center": lh_number_center, "stat:lh_number_big": lh_number_big,
         "stat:lh_number_corner": lh_number_corner,
         "quote:lh_hook": lh_hook, "quote:lh_hook_center": lh_hook_center, "quote:lh_hook_words": lh_hook_words,
         "quote:lh_hook_band": lh_hook_band}
VARIANTS = {k: [x.split(":")[1] for x in KINDS if x.startswith(k + ":")] for k in ("bullets", "stat", "quote")}
FULL = set(KINDS)
