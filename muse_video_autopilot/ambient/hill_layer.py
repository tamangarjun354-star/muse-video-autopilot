"""Napoleon Hill format extras for Arjun Ambient Video Maker (23 Nov 2026):
  - captions from the video's .srt in his Filmora Hill style (white, soft black outline, upper-right box)
  - the audio spectrum (mirrored bars, lower right), drawn from the video's own voice
Used only by channels that switch these on (Hill template) - nothing changes for other channels.
Made by Arjun Tamang
"""
from __future__ import annotations

import os
import re
import struct
import subprocess

import numpy as np

# measured on his Filmora m2 frames (1920x1080 picture)
CAP = {"size": 248, "box_cx": 1321, "box_w": 993, "line1_cy": 258, "line2_cy": 456, "one_cy": 357,
       "outline": 11, "outline_blur": 6, "shadow": 2, "shadow_blur": 3, "font": "Nirmala UI"}
# 14 Dec 2026: measured from his own Filmora Hill frame (project "hinid main lai try", Audio Spectrum 03 at scale 0.69,
# X 0.23, Y -0.30): bars every ~32 px, round dots when quiet, the line comes out from BEHIND the author photo and runs
# to the right edge ("hamro always wala ... image ko bhitra bata lamo wala").  Our photo is 0.9 of his Filmora size, so
# the line starts at 720 px (under the coat of every photo, right edge 800-1050) and is cut where the photo covers it.
# Bars go low -> high pitch from left to right like Filmora (frequency 0 - 5000 Hz), not mirrored.
SPEC = {"x0": 720, "x1": 1920, "y": 863, "bars": 38, "bar_w": 10, "min_h": 10, "max_h": 104, "opacity": 0.85,
        "f_lo": 40.0, "f_hi": 5000.0}
SPEC_GREY = 0xEC                      # white after his B&W Style (curve top 0.93)


def _nowin():
    return {"creationflags": 0x08000000} if os.name == "nt" else {}


# ---------------------------------------------------------------- captions
def find_srt(folder: str, video: str):
    """192.mp4 -> 192.srt / 192.docx.srt / '192 something.srt' in the captions folder (or next to the video)"""
    stem = os.path.splitext(os.path.basename(video))[0].strip()
    dirs = [d for d in (folder or "").split("|") if d.strip()] + [os.path.dirname(video)]
    best = None
    for d in dirs:
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for n in names:
            if not n.lower().endswith(".srt"):
                continue
            b = n[:-4]
            if b == stem:
                return os.path.join(d, n)
            if best is None and (b.startswith(stem + ".") or b.startswith(stem + " ")):
                best = os.path.join(d, n)
        if best:
            return best
    return None


def parse_srt(path: str):
    txt = open(path, encoding="utf-8-sig", errors="replace").read().replace("\r", "")
    out = []
    for block in re.split(r"\n\s*\n", txt.strip()):
        lines = [l for l in block.strip().splitlines() if l.strip()]
        i = next((k for k, l in enumerate(lines) if "-->" in l), None)
        if i is None:
            continue
        m = re.match(r"\s*(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)", lines[i])
        if not m:
            continue
        g = list(map(int, m.groups()))
        s = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        e = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        t = " ".join(l.strip() for l in lines[i + 1:]).replace("।", "").strip()
        if t and e > s:
            out.append((s, e, t))
    if out:                                    # his rule: the first caption starts right at 0:00
        out[0] = (0.0, out[0][1], out[0][2])
    return out


def _sfnt_k(path, index=0):
    """libass sizes a font by winAscent+winDescent, PIL by its em -> factor between the two"""
    try:
        d = open(path, "rb").read()
        off = struct.unpack(">I", d[12 + 4 * index:16 + 4 * index])[0] if d[:4] == b"ttcf" else 0
        n = struct.unpack(">H", d[off + 4:off + 6])[0]
        tabs = {}
        for i in range(n):
            tag, _, o, _ = struct.unpack(">4sIII", d[off + 12 + 16 * i: off + 28 + 16 * i])
            tabs[tag] = o
        upm = struct.unpack(">H", d[tabs[b"head"] + 18: tabs[b"head"] + 20])[0]
        wa, wd = struct.unpack(">HH", d[tabs[b"OS/2"] + 74: tabs[b"OS/2"] + 78])
        return upm / (wa + wd)
    except Exception:
        return 0.6


def _measure_font(size):
    from PIL import ImageFont
    windir = os.environ.get("WINDIR", r"C:\Windows")
    for path, want in ((os.path.join(windir, "Fonts", "NirmalaB.ttf"), None),
                       (os.path.join(windir, "Fonts", "Nirmala.ttc"), "Bold")):
        if not os.path.exists(path):
            continue
        for idx in range(4 if path.lower().endswith(".ttc") else 1):
            f = None
            for kw in ({"layout_engine": getattr(getattr(ImageFont, "Layout", None), "RAQM", None)}, {}):
                try:
                    f = ImageFont.truetype(path, size, index=idx, **{k: v for k, v in kw.items() if v is not None})
                    break
                except Exception:
                    f = None
            if f is None or (want and want.lower() not in " ".join(f.getname()).lower()):
                continue
            return f, _sfnt_k(path, idx)
    return None, 0.6


class Captions:
    """all captions of one video, wrapped once; write_part() gives the .ass for one render part"""

    def __init__(self, srt: str, W: int = 1920, H: int = 1080):
        self.W, self.H = W, H
        k = H / 1080.0
        self.c = {key: (v * k if isinstance(v, (int, float)) else v) for key, v in CAP.items()}
        font, fk = _measure_font(int(CAP["size"]))
        self.items = []
        for s, e, t in parse_srt(srt):
            lines = self._wrap(t, font, fk)[:3]
            self.items.append((s, e, lines))
        self.srt = srt

    @staticmethod
    def _wrap(text, font, fk):
        words, lines, cur = text.split(), [], ""
        for w in words:
            t = (cur + " " + w).strip()
            wide = font.getlength(t) * fk if font else len(t) * CAP["size"] * 0.33
            if cur and wide > CAP["box_w"]:
                lines.append(cur)
                cur = w
            else:
                cur = t
        if cur:
            lines.append(cur)
        return lines

    @staticmethod
    def _ts(t):
        t = max(0.0, t)
        return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"

    def write_part(self, out: str, t0: float, dur: float) -> int:
        c = self.c
        head = (f"[Script Info]\nScriptType: v4.00+\nPlayResX: {self.W}\nPlayResY: {self.H}\nWrapStyle: 2\n"
                f"ScaledBorderAndShadow: yes\n\n[V4+ Styles]\n"
                "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
                "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
                "MarginL, MarginR, MarginV, Encoding\n"
                f"Style: SH,{c['font']},{c['size']:.0f},&H00000000,&H00000000,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,"
                f"{c['outline']:.1f},0,5,0,0,0,1\n"
                f"Style: TX,{c['font']},{c['size']:.0f},&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,"
                f"0,{c['shadow']:.1f},5,0,0,0,1\n\n[Events]\n"
                "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
        t1 = t0 + dur
        ev, n = [], 0
        gap = c["line2_cy"] - c["line1_cy"]
        for s, e, lines in self.items:
            if e <= t0 or s >= t1:
                continue
            a, b = max(s, t0) - t0, min(e, t1) - t0
            n += 1
            for i, ln in enumerate(lines):
                y = round(c["one_cy"] + (i - (len(lines) - 1) / 2) * gap)
                pos = f"\\pos({c['box_cx']:.0f},{y})"
                ev.append(f"Dialogue: 0,{self._ts(a)},{self._ts(b)},SH,,0,0,0,,{{{pos}\\blur{c['outline_blur']:.1f}}}{ln}")
                ev.append(f"Dialogue: 1,{self._ts(a)},{self._ts(b)},TX,,0,0,0,,{{{pos}\\blur{c['shadow_blur'] / 3:.1f}}}{ln}")
        with open(out, "w", encoding="utf-8") as f:
            f.write(head + "\n".join(ev) + "\n")
        return n


# ---------------------------------------------------------------- audio spectrum
def make_spectrum(ffmpeg: str, src: str, out: str, dur: float, fps: int = 30, H: int = 1080):
    """Filmora Audio Spectrum 03 look from the voice, as a small grey video (the bar mask): round-ended bars,
    low pitch on the left, high pitch on the right. Returns (width, height, x, y)."""
    k = H / 1080.0
    sp = SPEC
    sr, win, nb = 16000, 2048, int(sp["bars"])
    n = int(round(dur * fps))
    bw = int(round((sp["x1"] - sp["x0"]) * k))
    max_h = max(4, int(round(sp["max_h"] * k)))
    hh = max_h + 4
    hh += hh % 2
    bw += bw % 2
    x, y = int(round(sp["x0"] * k)), int(round(sp["y"] * k)) - hh // 2
    if os.path.exists(out) and os.path.getsize(out) > 1000:
        return bw, hh, x, y
    freqs = np.fft.rfftfreq(win, 1 / sr)
    edges = np.linspace(float(sp.get("f_lo", 40.0)), float(sp.get("f_hi", 5000.0)), nb + 1)
    M = np.zeros((len(freqs), nb), np.float32)
    for i in range(nb):
        b = np.nonzero((freqs >= edges[i]) & (freqs < edges[i + 1]))[0]
        if not len(b):
            b = [int(np.argmin(abs(freqs - edges[i])))]
        M[b, i] = 1.0 / len(b)
    hann = np.hanning(win).astype(np.float32)
    step = sr / fps
    # stream the sound in blocks (a 3 h voice never sits in memory at once)
    p = subprocess.Popen([ffmpeg, "-v", "error", "-i", src, "-vn", "-ac", "1", "-ar", str(sr), "-t", f"{dur:.3f}",
                          "-f", "f32le", "-"], stdout=subprocess.PIPE, **_nowin())
    mags = np.zeros((n, nb), np.float32)
    buf = np.zeros(win // 2, np.float32)          # left padding for frame 0
    base = -(win // 2)                             # sample index of buf[0]
    k_frame = 0
    while k_frame < n:
        raw = p.stdout.read(sr * 4 * 30)
        if raw:
            buf = np.concatenate([buf, np.frombuffer(raw, np.float32)])
        last = not raw
        if last:
            buf = np.concatenate([buf, np.zeros(win, np.float32)])
        ks = []
        while k_frame < n:
            c0 = int(k_frame * step) - win // 2 - base
            if c0 + win > len(buf):
                break
            ks.append((k_frame, c0))
            k_frame += 1
        if ks:
            idx = np.array([c for _, c in ks])
            frames = buf[idx[:, None] + np.arange(win)[None, :]] * hann
            mags[ks[0][0]:ks[-1][0] + 1] = np.abs(np.fft.rfft(frames, axis=1)).astype(np.float32) @ M
            cut = max(0, min(int(k_frame * step) - win // 2 - base, len(buf)))
            buf, base = buf[cut:], base + cut
        if last:
            break
    p.stdout.close()
    p.wait()
    # each band against its own loud level (voice energy sits low; without this the right side never moves)
    peak = np.maximum(np.percentile(mags[:max(1, k_frame)], 99, axis=0), 1e-6)
    peak = np.maximum(peak, float(peak.max()) * 0.08)
    v = np.clip(mags / peak[None, :], 0, 1) ** 0.8
    for i in range(1, n):                          # smooth fall like Filmora
        np.maximum(v[i], v[i - 1] * 0.75, out=v[i])
    bar_w = max(2, int(round(sp["bar_w"] * k)))
    min_h = max(bar_w, int(round(sp["min_h"] * k)))
    hts = np.clip(np.maximum(min_h, v * max_h), min_h, hh - 2).astype(np.int32)
    # one sprite per bar height: a round-ended capsule (Filmora draws its bars with a round dot texture)
    r = bar_w / 2.0
    xs_ = np.arange(bar_w) - (bar_w - 1) / 2.0
    ys_ = np.arange(hh) - (hh - 1) / 2.0
    sprites = np.zeros((hh + 1, hh, bar_w), np.uint8)
    lvl = int(255 * sp["opacity"])
    for hgt in range(1, hh + 1):
        core = max(0.0, hgt / 2.0 - r)
        dy = np.maximum(0.0, np.abs(ys_)[:, None] - core)
        d = np.sqrt(dy ** 2 + xs_[None, :] ** 2)
        sprites[hgt] = (np.clip(r + 0.5 - d, 0, 1) * lvl).astype(np.uint8)
    stepx = bw / nb
    x0s = [int(round(i * stepx + (stepx - bar_w) / 2)) for i in range(nb)]
    cols = np.concatenate([np.arange(xx, xx + bar_w) for xx in x0s])
    cols = np.clip(cols, 0, bw - 1)
    tmp = out + ".tmp.mp4"
    enc = subprocess.Popen([ffmpeg, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{bw}x{hh}",
                            "-r", str(fps), "-i", "-", "-c:v", "libx264", "-preset", "ultrafast", "-qp", "0",
                            "-pix_fmt", "yuv420p", tmp], stdin=subprocess.PIPE, **_nowin())
    frame = np.zeros((hh, bw), np.uint8)
    for i in range(n):
        spr = sprites[hts[i]]                      # (bars, hh, bar_w)
        frame[:, cols] = spr.transpose(1, 0, 2).reshape(hh, -1)
        enc.stdin.write(frame.tobytes())
    enc.stdin.close()
    if enc.wait() != 0:
        raise RuntimeError("spectrum video could not be made")
    os.replace(tmp, out)
    return bw, hh, x, y


# ---------------------------------------------------------------- author on a full-frame canvas (Filmora transform)
def frame_canvas(png: str, W: int, H: int, scale: float = 100.0, px: float = 0.5, py: float = 0.5,
                 size: float = 1.0):
    """his author PNGs are full 16:9 canvases (person on one side): fitted to the picture like Filmora
    (scale 100 = fitted, position 0.5 = centre), then `size` < 1 shrinks it toward the bottom-left corner so the
    person still sits on the bottom edge. Returns an RGBA PIL image of W x H."""
    from PIL import Image
    im = Image.open(png).convert("RGBA")
    fit = min(W / im.width, H / im.height)
    s = fit * scale / 100.0
    aw, ah = max(2, round(im.width * s)), max(2, round(im.height * s))
    ax = round(W / 2 + (px - 0.5) * W - aw / 2)
    ay = round(H / 2 + (py - 0.5) * H - ah / 2)
    if abs(size - 1) > 1e-3:
        bottom = max(ay + ah, H)
        nw, nh = max(2, round(aw * size)), max(2, round(ah * size))
        ax = round(ax * size)
        ay = round(H + (bottom - H) * size - nh)
        aw, ah = nw, nh
    im = im.resize((aw, ah), Image.LANCZOS)
    can = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    can.paste(im, (ax, ay), im)
    return can


def author_mask(ffmpeg: str, clip: str, W: int, H: int, box: tuple, opacity: float, out: str) -> str:
    """the spectrum goes UNDER the author photo (like his Filmora stack): a grey picture of the spectrum box,
    255 where the photo is clear, 0 where the photo covers it (from the photo clip's own alpha, flip etc. included)"""
    if os.path.exists(out) and os.path.getsize(out) > 100:
        return out
    bw, bh, x, y = box
    op = max(0.0, min(1.0, float(opacity)))
    tmp = out + ".tmp.png"
    r = subprocess.run([ffmpeg, "-v", "error", "-y", "-i", clip, "-frames:v", "1", "-vf",
                        f"crop=iw:ih/2:0:ih/2,scale={W}:{H},crop={bw}:{bh}:{x}:{y},format=gray,"
                        f"lut=y='255-val*{op:.3f}'", tmp], capture_output=True, **_nowin())
    if r.returncode != 0 or not os.path.exists(tmp):
        raise RuntimeError("author mask could not be made")
    os.replace(tmp, out)
    return out


# ---- auto placement for author photos that have no Filmora numbers (positions.json) ----
# Measured from his own Filmora placements of the 28 Hellu baby photos (at frame size 1.0, 1920x1080):
# top of the head 44 px from the top, head centre 405 px from the left, head width 387 px,
# person sitting on the bottom edge and cut by the left edge. Spread over the 28 photos: top +-11 px,
# head centre +-23 px, head width +-23 px - so this is how he places every photo.
FIT_TOP = 44 / 1080          # head top, part of the frame height
FIT_HEAD_X = 405 / 1920      # head centre, part of the frame width
FIT_HEAD_W = 387 / 1920      # head width (10% below the head top), part of the frame width
FIT_RIGHT_MAX = 1175 / 1920  # person never reaches further right than his widest placement

_AUTO_CACHE: dict = {}


def person_box(png: str):
    """head top / bottom / head centre / head width / right edge of the person in a cut-out photo
    (alpha >= 200, so the soft shadow around him does not count). None when there is no clear person."""
    import numpy as np
    from PIL import Image
    im = Image.open(png)
    if "A" not in im.getbands():
        return None
    a = np.asarray(im.getchannel("A"))
    core = a >= 200
    rows = np.nonzero(core.sum(1) >= 12)[0]
    if len(rows) < 20:
        return None
    top, bot = int(rows.min()), int(rows.max())
    r = int(top + 0.10 * (bot - top))
    cols = np.nonzero(core[r])[0]
    if len(cols) < 4:
        return None
    xs = np.nonzero(core.any(0))[0]
    return dict(w=im.width, h=im.height, top=top, bot=bot, hx=(cols.min() + cols.max()) / 2.0,
                hw=float(cols.max() - cols.min()), left=int(xs.min()), right=int(xs.max()))


def auto_frame_tf(png: str, W: int = 1920, H: int = 1080):
    """(scale, x, y) for frame_canvas that puts the person exactly where he puts them in Filmora:
    same head height, same head size, same spot on the left, bottom on the edge. Scale = mean of the
    height match and the head-size match (head size alone when the head is cut by the top of the photo)."""
    try:
        st = os.stat(png)
    except OSError:
        return None
    key = (os.path.abspath(png), st.st_size, int(st.st_mtime), W, H)
    if key in _AUTO_CACHE:
        return _AUTO_CACHE[key]
    b = None
    try:
        b = person_box(png)
    except Exception:
        b = None
    if not b:
        _AUTO_CACHE[key] = None
        return None
    fit = min(W / b["w"], H / b["h"])
    tgt_vis = H - FIT_TOP * H
    s_w = FIT_HEAD_W * W / max(b["hw"], 1.0)
    if b["top"] <= 2:                                   # head cut by the top of the photo: keep that cut
        s = max(s_w, H / max(b["bot"] + 1, 1))         # above the frame, so the head never looks chopped
    else:
        s_h = tgt_vis / max(b["bot"] - b["top"], 1)
        s = (s_h * s_w) ** 0.5
    ax = FIT_HEAD_X * W - b["hx"] * s
    if ax + b["right"] * s > FIT_RIGHT_MAX * W:          # very wide photo: keep it off the captions
        s2 = (FIT_RIGHT_MAX * W - FIT_HEAD_X * W) / max(b["right"] - b["hx"], 1.0)
        s = max(min(s, s2), s * 0.8)
        ax = FIT_HEAD_X * W - b["hx"] * s
    ay = H - b["bot"] * s                               # bottom of the person on the bottom edge
    if b["top"] <= 2:
        ay = min(ay, -b["top"] * s)
    aw, ah = b["w"] * s, b["h"] * s
    scale = s / fit * 100.0
    px = (ax + aw / 2 - W / 2) / W + 0.5
    py = (ay + ah / 2 - H / 2) / H + 0.5
    tf = (round(float(scale), 4), round(float(px), 5), round(float(py), 5))
    _AUTO_CACHE[key] = tf
    return tf


def head_cut(png: str) -> bool:
    """True when the head is chopped by the top of the photo - such a photo can't sit like his (head fully
    in the picture with space above), so the rotation leaves it out."""
    try:
        st = os.stat(png)
        key = ("cut", os.path.abspath(png), st.st_size, int(st.st_mtime))
        if key not in _AUTO_CACHE:
            b = person_box(png)
            _AUTO_CACHE[key] = bool(b and b["top"] <= 2)
        return _AUTO_CACHE[key]
    except Exception:
        return False


# ---------------------------------------------------------------- author format (10 Dec 2026)
# OSHO BODH style = fixed title (+ name line) beside the author; JUNG MIND style = running captions in the free side,
# waveform (the spectrum above) and a SUBSCRIBE pill now and then. Everything goes into ONE .ass per render part
# (libass shapes Hindi / Nepali correctly), only for channels that switch it on.
CAP_STYLES = {
    # name: font, size (1080p), colour (RGB hex), italic, case, keyword colour (CAPS style), outline
    "white_lower": ("Montserrat ExtraBold|Arial Black|Arial", 74, "FFFFFF", 0, "lower", None, 5),
    "yellow_italic": ("Montserrat ExtraBold|Arial Black|Arial", 74, "FFD640", 1, "lower", None, 5),
    "caps_pink": ("Montserrat ExtraBold|Arial Black|Arial", 70, "FFFFFF", 0, "upper", "FF5CAA", 5),
}


def _ass_col(rgb_hex: str, alpha: int = 0) -> str:
    h = (rgb_hex or "FFFFFF").lstrip("#")
    h = (h + "FFFFFF")[:6]
    return f"&H{alpha:02X}{h[4:6]}{h[2:4]}{h[0:2]}"


def _font_pick(spec: str) -> str:
    """first font of 'A|B|C' that is installed on Windows (libass falls back by itself anyway)"""
    names = [s.strip() for s in (spec or "").split("|") if s.strip()]
    windir = os.environ.get("WINDIR", r"C:\Windows")
    fdir = os.path.join(windir, "Fonts")
    try:
        have = " ".join(os.listdir(fdir)).lower()
    except OSError:
        have = ""
    local = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts")
    try:
        have += " " + " ".join(os.listdir(local)).lower()
    except OSError:
        pass
    for n in names:
        if n.replace(" ", "").lower()[:10] in have.replace(" ", "").replace("-", ""):
            return n
    return names[-1] if names else "Arial"


_STOP = set("a an the and or but so of to in on at for with from by as is are was were be been it its this that "
             "you your i me my we our he she they them his her what when how why who which there here not no "
             "do does did have has had will would can could just than then into out up down".split())


def _has_deva(t: str) -> bool:
    return any("\u0900" <= ch <= "\u097F" for ch in t or "")


class AuthorText:
    """captions (optional, from the .srt) + fixed title + subscribe pill for the author format"""

    def __init__(self, W: int, H: int, side: str = "left", srt: str = "", style: str = "white_lower",
                 title: str = "", title2: str = "", title_col: str = "FFE23C", subscribe: bool = False,
                 seed: int = 0, dur: float = 0.0):
        self.W, self.H = W, H
        self.k = H / 1080.0
        self.side = side if side in ("left", "right", "center") else "left"
        self.cx = {"left": 0.635, "right": 0.365, "center": 0.5}[self.side] * W
        self.style = style if style in CAP_STYLES else "white_lower"
        self.title, self.title2, self.title_col = (title or "").strip(), (title2 or "").strip(), title_col
        self.items = []
        if srt:
            for s, e, t in parse_srt(srt):              # 3-5 words per caption like the competitors
                words = t.split()
                n = max(1, (len(words) + 3) // 4)
                per = (e - s) / n
                for j in range(n):
                    chunk = " ".join(words[j * len(words) // n:(j + 1) * len(words) // n])
                    if chunk:
                        self.items.append((s + j * per, s + (j + 1) * per, chunk))
        self.pills = []
        if subscribe:                                 # first at 0:20, then every 4-6 minutes, 4 s each
            import random as _r
            rr, t = _r.Random(seed ^ 0x5B5C), 20.0
            while t < max(dur, 30.0) - 6:
                self.pills.append(t)
                t += rr.uniform(240, 360)

    def write_part(self, out: str, t0: float, dur: float) -> int:
        k, W, H = self.k, self.W, self.H
        f, sz, col, ital, case, kw, ol = CAP_STYLES[self.style]
        cfont = _font_pick(f)
        tfont = "Nirmala UI" if _has_deva(self.title + self.title2) else _font_pick("Montserrat ExtraBold|Arial Black|Arial")
        head = (f"[Script Info]\nScriptType: v4.00+\nPlayResX: {W}\nPlayResY: {H}\nWrapStyle: 2\n"
                f"ScaledBorderAndShadow: yes\n\n[V4+ Styles]\n"
                "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
                "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
                "MarginL, MarginR, MarginV, Encoding\n"
                f"Style: CP,{cfont},{sz * k:.0f},{_ass_col(col)},{_ass_col(col)},&H00141414,&H8C000000,-1,{ital},0,0,"
                f"100,100,0,0,1,{ol * k:.1f},{2 * k:.1f},5,0,0,0,1\n"
                f"Style: T1,{tfont},{84 * k:.0f},{_ass_col(self.title_col)},{_ass_col(self.title_col)},&H000A0C0F,"
                f"&H8C000000,-1,0,0,0,100,100,0,0,1,{6 * k:.1f},{2 * k:.1f},5,0,0,0,1\n"
                f"Style: T2,{tfont},{46 * k:.0f},&H00FFFFFF,&H00FFFFFF,&H000A0C0F,&H8C000000,-1,0,0,0,100,100,0,0,1,"
                f"{4 * k:.1f},{1.5 * k:.1f},5,0,0,0,1\n"
                f"Style: SB,Arial,{30 * k:.0f},&H00FFFFFF,&H00FFFFFF,&H001E1EDC,&H001E1EDC,-1,0,0,0,100,100,1,0,3,"
                f"{14 * k:.1f},0,5,0,0,0,1\n\n[Events]\n"
                "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
        ts = Captions._ts
        t1, ev, n = t0 + dur, [], 0
        # fixed title for the whole part (OSHO BODH)
        if self.title:
            box = int(W * 0.56)
            ev.append(f"Dialogue: 2,{ts(0)},{ts(dur)},T1,,0,0,0,,{{\\pos({self.cx:.0f},{H * 0.27:.0f})\\q0}}"
                      f"{self._wrap_title(self.title, box, 84 * k)}")
            if self.title2:
                ev.append(f"Dialogue: 2,{ts(0)},{ts(dur)},T2,,0,0,0,,{{\\pos({self.cx:.0f},{H * 0.43:.0f})}}{self.title2}")
        # running captions in the free side (JUNG MIND)
        for s, e, t in self.items:
            if e <= t0 or s >= t1:
                continue
            a, b = max(s, t0) - t0, min(e, t1) - t0
            n += 1
            if case == "upper":
                ws = t.upper().split()
                cand = [q for q in range(len(ws)) if ws[q].strip(".,!?;:'\"").lower() not in _STOP]
                if cand:
                    j = max(cand, key=lambda q: len(ws[q].strip(".,!?;:")))
                    ws[j] = f"{{\\c{_ass_col(kw)}}}{ws[j]}{{\\c{_ass_col(col)}}}"
                t = " ".join(ws)
            elif case == "lower":
                t = t.lower()
            ev.append(f"Dialogue: 1,{ts(a)},{ts(b)},CP,,0,0,0,,{{\\pos({self.cx:.0f},{H * 0.45:.0f})\\fad(80,60)}}{t}")
        # SUBSCRIBE pill now and then (opposite top corner from the author)
        px = W * (0.87 if self.side != "right" else 0.13)
        for p in self.pills:
            if p + 4 <= t0 or p >= t1:
                continue
            a, b = max(p, t0) - t0, min(p + 4, t1) - t0
            ev.append(f"Dialogue: 3,{ts(a)},{ts(b)},SB,,0,0,0,,{{\\pos({px:.0f},{H * 0.07:.0f})\\fad(200,200)"
                      f"\\t(0,250,\\fscx100\\fscy100)}} SUBSCRIBE ")
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(head + "\n".join(ev) + "\n")
        return n

    @staticmethod
    def _wrap_title(t: str, box: int, size: float) -> str:
        """break a long title into 2 lines near the middle word (rough width: 0.55 x size per character)"""
        if len(t) * size * 0.55 <= box:
            return t
        ws = t.split()
        best, bd = 1, 1e9
        for i in range(1, len(ws)):
            a, b = " ".join(ws[:i]), " ".join(ws[i:])
            d = abs(len(a) - len(b))
            if d < bd:
                best, bd = i, d
        return " ".join(ws[:best]) + "\\N" + " ".join(ws[best:])
