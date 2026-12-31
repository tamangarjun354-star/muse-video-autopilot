#!/usr/bin/env python3
"""Arjun's REAL Ambient engine inside Muse (v8.0, 31 Dec 2026).                         Made by Arjun Tamang

Arjun (31 Dec): "hamro software jastai proper ... teai format ani rules" - the Muse video must come out like his own
Arjun Ambient Video Maker, not a look-alike.  So this runs the Ambient app's own engine.py (ambient/engine.py, the
same file as on his PC) with his own channel preset (ambient/presets/<name>.json), on the job's voice and footage.

What is the same as on his PC: the preset's colour looks (library + Filmora recipes when their files are there),
code-drawn effects (petals, snow, fireflies, ...), natural touch (breathing light, lens glow, grain), black layer,
logo templates, frame, music bed under the voice, QC check of the finished video.
What Muse adds (his rules for Muse):
  - footage cut into random 1-5 s pieces, every piece another clip, each from a random place in the clip
    (engine RenderSettings cut_random / cut_min / cut_max) - each channel style can set its own min / max
  - captions burned in the same render: white words, black outline, only the spoken word in colour; the font and
    colour come from the channel style's caption set for this video (recipe.json), so they rotate video to video
  - 1080p 30 fps, "balanced" quality (a 4 h video stays a size Drive and YouTube take)

    python3 scripts/ambient_render.py --job <dir> --style ipa_300 [--preset "300 wala"] [--no-captions]

Inputs in <job>: voice.mp3 (or the row's audio), media/ (the clips fetch_media.py fetched), recipe.json,
timeline.json (for the word timings), optional music.mp3.  Output: <job>/out/final.mp4 (+ thumbnail, _qc frames).
"""
import argparse
import json
import os
import subprocess
import random
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
AMB = SKILL / "ambient"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(AMB))

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm"}


def log(m):
    print(f"[ambient] {m}", flush=True)


def load_style(name):
    p = SKILL / "styles" / f"{name}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def preset_names():
    return sorted(p.stem for p in (AMB / "presets").glob("*.json"))


# ---------------------------------------------------------------- captions (.ass burned inside the Ambient render)
def _hex_ass(c, alpha=0):
    c = (c or "#FFFFFF").lstrip("#")
    r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    return f"&H{alpha:02X}{b:02X}{g:02X}{r:02X}"


def _ts(t):
    cs = int(round(max(0.0, t) * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


WEIGHTS = {"thin": 100, "extralight": 200, "light": 300, "regular": 400, "medium": 500, "semibold": 600,
           "bold": 700, "extrabold": 800, "black": 900, "heavy": 900}


def static_font(font_path, weight, cache):
    """libass shows a variable font (Nunito.ttf, Rubik.ttf ...) at its default = often ExtraLight.  The caption set
    asks for a weight (Black, Bold ...): make that one static instance once, under its own family name."""
    try:
        from fontTools.ttLib import TTFont
        f = TTFont(str(font_path))
        if "fvar" not in f:                       # a static font: put it where libass looks (fontsdir)
            Path(cache).mkdir(parents=True, exist_ok=True)
            dst = Path(cache) / Path(font_path).name
            if not dst.exists():
                shutil.copy2(font_path, dst)
            return dst, _family(font_path)
        axes = {a.axisTag: (a.minValue, a.maxValue) for a in f["fvar"].axes}
        w = WEIGHTS.get(str(weight or "bold").lower().replace(" ", ""), 700)
        lo, hi = axes.get("wght", (w, w))
        w = max(lo, min(hi, w))
        fam = f"{Path(font_path).stem} W{int(w)}"
        out = Path(cache) / f"{Path(font_path).stem}-W{int(w)}.ttf"
        if not out.exists():
            from fontTools.varLib import instancer
            inst = instancer.instantiateVariableFont(f, {k: (w if k == "wght" else (lo2 + hi2) / 2 if False else None)
                                                         for k, (lo2, hi2) in axes.items() if k == "wght"})
            for rec in inst["name"].names:
                if rec.nameID in (1, 16):
                    rec.string = fam
                elif rec.nameID in (2, 17):
                    rec.string = "Regular"
                elif rec.nameID in (4, 6):
                    rec.string = fam if rec.nameID == 4 else fam.replace(" ", "-")
            Path(cache).mkdir(parents=True, exist_ok=True)
            inst.save(str(out))
        return out, fam
    except Exception as e:
        log(f"static font failed ({e}) - using the file as is")
        return font_path, _family(font_path)


def _family(font_path):
    try:
        from fontTools.ttLib import TTFont
        f = TTFont(str(font_path), lazy=True)
        for rec in f["name"].names:
            if rec.nameID in (16, 1) and rec.platformID in (3, 1):
                return rec.toUnicode()
    except Exception:
        pass
    return Path(font_path).stem


def pages(words, max_words):
    """[(word, t0, t1)] -> pages of at most max_words words; a new page after a pause or a full stop"""
    out, cur = [], []
    for i, (w, t0, t1) in enumerate(words):
        if cur and (len(cur) >= max_words or t0 - cur[-1][2] > 0.6 or re.search(r"[.!?…]$", cur[-1][0])):
            out.append(cur)
            cur = []
        cur.append((w, t0, t1))
    if cur:
        out.append(cur)
    return out


def write_ass(words, cs, path, fonts_dir, W=1920, H=1080):
    """one event per spoken word: the page's words in white, the spoken one in the set's colour"""
    font_file = fonts_dir / cs.get("font", "Nunito.ttf")
    cache = Path(path).parent / "cap_fonts"
    cache.mkdir(parents=True, exist_ok=True)
    if font_file.exists():
        sf, fam = static_font(font_file, cs.get("weight", "Bold"), cache)
        if Path(sf) != font_file:
            shutil.copy2(font_file, cache / font_file.name) if not (cache / font_file.name).exists() else None
    else:
        fam = "Arial"
    size = int(round(float(cs.get("size", 96)) * 0.85))        # PIL pixel size -> libass font size (same look)
    stroke = max(2, int(cs.get("stroke", 7) * 0.8))
    up = bool(cs.get("uppercase"))
    pos = cs.get("pos", "bottom")
    an, mv = (5, 0) if pos == "center" else (2, int(H * 0.09))
    hl = _hex_ass(cs.get("hl_color", "#FFE500"))
    sh = (cs.get("soft_shadow") or {}).get("offset", [0, 4])[1] if cs.get("soft_shadow") else 3
    bold = 0                                  # a variable-font instance already has its weight (no fake bold on top)
    if font_file.exists() and " W" not in fam:  # a static file: ask libass for its own weight
        try:
            from fontTools.ttLib import TTFont
            bold = -1 if TTFont(str(font_file), lazy=True)["OS/2"].usWeightClass >= 600 else 0
        except Exception:
            bold = 0
    head = ("[Script Info]\nScriptType: v4.00+\n"
            f"PlayResX: {W}\nPlayResY: {H}\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
            "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
            "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding\n"
            f"Style: Cap,{fam},{size},{_hex_ass(cs.get('color', '#FFFFFF'))},{hl},"
            f"{_hex_ass(cs.get('stroke_color', '#000000'))},&H96000000,{bold},0,0,0,100,100,0,0,1,{stroke},{sh},"
            f"{an},120,120,{mv},1\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, "
            "Effect, Text\n")
    ev = []
    for pg in pages(words, int(cs.get("max_words", 4) or 4)):
        toks = [(w.upper() if up else w) for w, _, _ in pg]
        for k, (w, t0, t1) in enumerate(pg):
            end = pg[k + 1][1] if k + 1 < len(pg) else t1 + 0.25
            txt = " ".join((r"{\c" + hl + "}" + tk + r"{\r}") if j == k else tk for j, tk in enumerate(toks))
            ev.append([t0, end, txt])
    ev.sort(key=lambda e: e[0])
    lines = []
    for i, (t0, t1, txt) in enumerate(ev):          # one caption on screen at a time - never two lines over each other
        if i + 1 < len(ev):
            t1 = min(t1, ev[i + 1][0])
        if t1 - t0 < 0.04:
            continue
        lines.append(f"Dialogue: 0,{_ts(t0)},{_ts(t1)},Cap,,0,0,0,,{txt}")
    path.write_text(head + "\n".join(lines) + "\n", encoding="utf-8")
    return fam, len(lines)


def _ass_col(c, alpha=0):
    c = (c or "#FFFFFF").lstrip("#")[:6].rjust(6, "0")
    return f"&H{alpha:02X}{c[4:6]}{c[2:4]}{c[0:2]}".upper()


ALIGN = {"bottom": 2, "center": 5, "top": 8, "middle": 5, "mid": 5}


def _case(words, st):
    c = "upper" if st.get("upper") else (st.get("case") or "none")
    if c == "upper":
        return [w.upper() for w in words]
    if c == "lower":
        return [w.lower() for w in words]
    if c == "title":
        return [(w[:1].upper() + w[1:]) if w else w for w in words]
    return list(words)


def write_ass_cm(words, st, path, fonts_dir, W=1920, H=1080):
    """Arjun Caption Maker's own way (caption_engine.py): his size/outline/shadow/box/margin as he set them; plain white,
    full-colour text or the spoken word in colour (hi_on), underline on the spoken word (emph_ul), rotating hi_colors"""
    font_file = fonts_dir / st["font"]
    cache = Path(path).parent / "cap_fonts"
    cache.mkdir(parents=True, exist_ok=True)
    sf, fam = static_font(font_file, "Bold", cache) if font_file.exists() else (None, "Arial")
    if st.get("back"):
        oc, ow, bs = _ass_col(st["back"]), max(int(st.get("outline_w") or 0), int(st.get("box_pad", 14))), 3
    else:
        oc, ow, bs = _ass_col(st.get("outline") or "#000000"), int(st.get("outline_w", 4) or 0), 1
    op = st.get("shadow_opacity", 100 if st.get("shadow_color") else 50)
    back = _ass_col(st.get("shadow_color") or "#000000", alpha=int(round(255 - max(0, min(100, int(op or 0))) * 2.55)))
    bold = -1 if st.get("bold", True) and " W" not in fam else 0
    size = int(float(st.get("size") or 96) * H / 1080)
    margin = int(float(st.get("margin", 120) if st.get("margin") not in (None, "") else 120) * H / 1080)
    pos = st.get("pos") or "bottom"
    al = ALIGN.get(pos, 2)
    if al == 5:
        margin = 0
    box = int(W * max(20, min(100, float(st.get("box_w") or 100))) / 100)
    mh = int(float(st.get("margin_h") or 60) * H / 1080)
    ml = mr = max(mh, (W - box) // 2)
    head = ("[Script Info]\nScriptType: v4.00+\n"
            f"PlayResX: {W}\nPlayResY: {H}\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
            "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
            "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding\n"
            f"Style: Cap,{fam},{size},{_ass_col(st.get('text'))},{_ass_col(st.get('hi'))},{oc},{back},{bold},"
            f"{-1 if st.get('italic') else 0},0,0,100,100,{st.get('spacing', 0) or 0},0,{bs},{ow},{st.get('shadow', 2) or 0},"
            f"{al},{ml},{mr},{margin},1\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, "
            "Effect, Text\n")
    hi_on = bool(st.get("hi_on", True))
    cols = [c for c in (st.get("hi_colors") or []) if c] or [st.get("hi") or "#FFE500"]
    anim = st.get("anim") or "none"
    pop = anim in ("pop", "rise", "slowzoom") and hi_on
    sc = int(st.get("hi_scale") or 108)
    ev = []
    for pi, pg in enumerate(pages(words, int(st.get("words") or 4))):
        toks = _case([w for w, _, _ in pg], st)
        hc = _ass_col(cols[pi % len(cols)])
        for k, (w, t0, t1) in enumerate(pg):
            end = pg[k + 1][1] if k + 1 < len(pg) else t1 + 0.25
            parts = []
            for j, tk in enumerate(toks):
                tk = tk.replace("{", "(").replace("}", ")")
                if j == k and (hi_on or st.get("emph_ul")):
                    tags = (f"\\c{hc}" if hi_on else "") + ("\\u1" if st.get("emph_ul") else "") + \
                           (f"\\fscx{sc}\\fscy{sc}" if pop else "")
                    parts.append("{" + tags + "}" + tk + "{\\r}")
                else:
                    parts.append(tk)
            fade = "{\\fad(160,0)}" if k == 0 and anim in ("fade", "blur", "reveal", "slide", "rise") else ""
            ev.append([t0, end, fade + " ".join(parts)])
    ev.sort(key=lambda e: e[0])
    lines = []
    for i, (t0, t1, txt) in enumerate(ev):
        if i + 1 < len(ev):
            t1 = min(t1, ev[i + 1][0])
        if t1 - t0 < 0.02:
            continue
        lines.append(f"Dialogue: 0,{_ts(t0)},{_ts(t1)},Cap,,0,0,0,,{txt}")
    Path(path).write_text(head + "\n".join(lines) + "\n", encoding="utf-8")
    return fam, len(lines)


def caption_pool(lang):
    """v8.1 (Arjun 31 Dec 2026): ONE caption pool for all LH / Hill channels of a language (every caption set of
    every ambient style, duplicates out) - like his PC software, every channel rotates through all of them"""
    real = SKILL / "assets" / "caption_pool" / f"{lang}.json"     # v8.2: his REAL Caption Maker styles (262)
    if real.exists():
        return json.loads(real.read_text(encoding="utf-8"))
    seen, out = set(), []
    for f in sorted((SKILL / "styles").glob("*.json")):
        try:
            st = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(st, dict) or st.get("engine") != "ambient" or (st.get("channel") or {}).get("lang") != lang:
            continue
        for c in (st.get("variety") or {}).get("caption_sets") or []:
            key = (c.get("font"), c.get("weight"), c.get("hl_color"), c.get("pos"), bool(c.get("uppercase")))
            if key not in seen:
                seen.add(key)
                out.append(c)
    return out


def pick_shared_caption(style, job):
    """a set from the shared pool, never one of this channel's last 40 (history in ambient/data/caption_used.json)"""
    lang = (style.get("channel") or {}).get("lang", "en")
    pool = caption_pool(lang)
    if not pool:
        return None
    hist_f = AMB / "data" / "caption_used.json"
    try:
        hist = json.loads(hist_f.read_text(encoding="utf-8"))
    except Exception:
        hist = {}
    ch = style.get("name") or "default"
    used = hist.get(ch, [])
    key = lambda c: c.get("name") if c.get("cm") else f"{c.get('font')}|{c.get('weight')}|{c.get('hl_color')}|{c.get('pos')}|{bool(c.get('uppercase'))}"
    flt = style.get("_cap_filter") or ""
    if flt in ("lh_colour", "lh_colour_center"):        # coloured: spoken word in colour, or the whole line in colour
        pool = [c for c in pool if c.get("kind", "").split("+")[0] in ("highlight", "full_colour")] or pool
    if flt in ("lh_center", "lh_colour_center"):        # in the middle of the picture
        pool = [c for c in pool if (c.get("pos") or "bottom") in ("center", "middle", "mid")] or pool
    fresh = [c for c in pool if key(c) not in used[-40:]] or pool
    seed = 0
    if (job / "recipe.json").exists():
        seed = int(json.loads((job / "recipe.json").read_text(encoding="utf-8")).get("seed", 0))
    c = random.Random(f"{ch}:{seed}:{job.name}").choice(fresh)
    hist[ch] = (used + [key(c)])[-200:]
    hist_f.parent.mkdir(parents=True, exist_ok=True)
    hist_f.write_text(json.dumps(hist, indent=1), encoding="utf-8")
    return dict(c, name=c.get("name") or key(c))


def caption_set(style, job):
    if style.get("caption_pool") == "shared":
        c = pick_shared_caption(style, job)
        if c:
            return c
    sets = (style.get("variety") or {}).get("caption_sets") or []
    if not sets:
        return None
    name = None
    rp = job / "recipe.json"
    if rp.exists():
        name = json.loads(rp.read_text(encoding="utf-8")).get("caption_sets")
    return next((c for c in sets if c.get("name") == name), None) or sets[0]


def word_times(job, style):
    import render
    tl = json.loads((job / "timeline.json").read_text(encoding="utf-8"))
    return render.word_times(job, tl, style)


# ---------------------------------------------------------------- run
def _lufs(path):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-map", "0:a:0", "-af",
                        "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"],
                       capture_output=True, text=True)
    txt = r.stderr[r.stderr.rfind("{"):]
    try:
        return json.loads(txt[: txt.rfind("}") + 1])
    except Exception:
        return None


def loudness_fix(path):
    """measure; if not -14 LUFS (+-0.7), a 2-pass loudnorm on the sound only (the picture is copied, not re-encoded)"""
    m = _lufs(path)
    if not m:
        return None
    li = float(m["input_i"])
    if abs(li + 14) <= 0.7:
        return round(li, 1)
    tmp = Path(path).with_suffix(".loud.mp4")
    af = (f"loudnorm=I=-14:TP=-1.5:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
          f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(path), "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy",
                    "-af", af, "-ar", "48000", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(tmp)],
                   check=True)
    os.replace(tmp, path)
    m2 = _lufs(path)
    log(f"loudness {li:.1f} -> {float(m2['input_i']):.1f} LUFS" if m2 else "loudness fixed")
    return round(float(m2["input_i"]), 1) if m2 else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", required=True)
    ap.add_argument("--style", default="")
    ap.add_argument("--preset", default="", help="Ambient preset name (default: the style's amb_preset)")
    ap.add_argument("--audio", default="")
    ap.add_argument("--footage", default="", help="folder of clips (default: <job>/media)")
    ap.add_argument("--music", default="", help="music file or folder (default: <job>/music.mp3 if there)")
    ap.add_argument("--out", default="")
    ap.add_argument("--logo", default="", help="the channel's logo PNG (Settings.watermark_link, downloaded); wins over the style's")
    ap.add_argument("--lang", default="", help="caption language en|hi (default: the style's)")
    ap.add_argument("--captions", default="", help="the row's Captions value: lh_mix | lh_colour | lh_center | lh_colour_center "
                    "(Arjun's LH caption styles: all / only coloured / only in the middle / both); none = no captions")
    ap.add_argument("--no-captions", action="store_true")
    ap.add_argument("--no-cuts", action="store_true", help="play footage straight through (the PC app's default)")
    ap.add_argument("--list", action="store_true", help="list the Ambient presets")
    a = ap.parse_args()
    if a.list:
        print("\n".join(preset_names()))
        return
    job = Path(a.job).resolve()
    style = load_style(a.style) if a.style else {}
    preset = a.preset or style.get("amb_preset") or ""
    pf = AMB / "presets" / f"{preset}.json"
    if not pf.exists():
        sys.exit(f"Ambient preset not found: {preset!r}. Presets: {', '.join(preset_names())}")
    import engine
    project = engine.Project.from_json(pf.read_text(encoding="utf-8"))
    rs = project.render

    # footage: the clips fetched for this job (a link per clip, never the PC's folders)
    foot = Path(a.footage) if a.footage else job / "media"
    clips = sorted(str(p) for p in foot.rglob("*") if p.suffix.lower() in VIDEO_EXT and p.stat().st_size > 50_000)
    if not clips:
        sys.exit(f"no footage clips in {foot}")
    tmp_foot = Path(tempfile.mkdtemp(prefix="amb_foot_"))
    for i, c in enumerate(clips):                       # one flat folder (the engine lists a folder)
        dst = tmp_foot / f"{i:05d}{Path(c).suffix.lower()}"
        try:
            dst.symlink_to(c)
        except OSError:
            shutil.copy2(c, dst)
    project.footage_folder, project.footage_files = str(tmp_foot), []
    project.output_folder = str(job / "out")

    # music under the voice: the job's music file (the preset's PC folder is never used)
    mus = Path(a.music) if a.music else (job / "music.mp3")
    if mus.exists() and isinstance(getattr(project, "music", None), object) and hasattr(project, "music"):
        mdir = mus if mus.is_dir() else Path(tempfile.mkdtemp(prefix="amb_music_"))
        if mus.is_file():
            shutil.copy2(mus, mdir / mus.name)
        try:
            project.music.folder = str(mdir)
            project.music.enabled = True
        except Exception:
            pass
    else:
        try:
            project.music.folder = ""
        except Exception:
            pass

    # logo: only THIS channel's own logo (a preset may carry another channel's logo from the PC)
    own = (style.get("channel") or {}).get("logo")
    own = (SKILL / own) if own else None
    if a.logo and Path(a.logo).exists():          # the channel's own logo from its sheet (spare / new channels)
        own = Path(a.logo).resolve()
    if a.lang:
        style.setdefault("channel", {})["lang"] = a.lang
    if a.captions == "none":
        a.no_captions = True
    elif a.captions.startswith("lh_"):
        style["caption_pool"] = "shared"
        style["_cap_filter"] = a.captions
    for ov in list(getattr(project, "overlays", []) or []):
        pth = getattr(ov, "path", "") or ""
        if getattr(ov, "kind", "") == "image" and "logos/" in pth.replace("\\", "/"):
            if own and own.exists():
                ov.path = str(own)
            else:
                ov.enabled = False
        elif pth and not Path(pth).is_absolute():
            ov.path = str(AMB / pth)
            if not Path(ov.path).exists():
                ov.enabled = False
    has_logo = any(getattr(o, "kind", "") == "image" and getattr(o, "enabled", False) and getattr(o, "path", "") == str(own)
                   for o in (getattr(project, "overlays", []) or []))
    if own and own.exists() and not has_logo:      # the preset has no logo slot: add one (top right, 13 %)
        project.overlays = list(getattr(project, "overlays", []) or []) + [
            engine.Overlay(kind="image", enabled=True, path=str(own), width_pct=13.0, position="top-right", opacity=0.95,
                           shadow=False, margin_x=48, margin_y=40)]

    # Arjun's Muse rules
    cuts = style.get("pace_override") or {}
    rs.cut_random = not a.no_cuts
    rs.cut_min = float(cuts.get("min", 1.0))
    rs.cut_max = float(cuts.get("max_plain", 5.0))
    rs.width, rs.height, rs.fps = 1920, 1080, 30
    rs.quality = os.environ.get("AMB_QUALITY", "balanced")
    rs.smooth_fps = True                    # no repeated frames from 24/25 fps stock (qc.py stutter rule)
    rs.encoder = "auto"
    rs.allow_footage_repeat = True          # Muse fetches fresh clips per video; the channel's no-repeat rule is the
    rs.delete_used_footage = False          # library ledger (used_clips.json), not the engine's folder cursor
    rs.move_used_footage = rs.trim_used_footage = False
    rs.footage_cut_after = False

    audio = Path(a.audio) if a.audio else next((job / n for n in ("voice.mp3", "voice.wav", "audio.mp3")
                                                if (job / n).exists()), None)
    if not audio or not Path(audio).exists():
        sys.exit("no voice file in the job")
    out = Path(a.out) if a.out else job / "out" / "video.mp4"      # qc.py reads out/video.mp4
    out.parent.mkdir(parents=True, exist_ok=True)
    seed = None
    if (job / "recipe.json").exists():
        seed = int(json.loads((job / "recipe.json").read_text(encoding="utf-8")).get("seed", 0)) & 0x3FFFFFFF

    audio, out = Path(audio).resolve(), Path(out).resolve()
    os.chdir(AMB)                                  # preset paths like effects/... are relative to the engine folder
    eng = engine.Engine(AMB, log=log)
    eng.channel = style.get("name") or preset      # each channel keeps its own used-looks / used-effects history
    sub = None
    cs = caption_set(style, job) if not a.no_captions else None
    if cs and (job / "timeline.json").exists():
        ws = word_times(job, style)
        sub = job / "captions.ass"
        if cs.get("cm"):
            fam, n = write_ass_cm(ws, cs, sub, SKILL / "assets" / "fonts")
        else:
            fam, n = write_ass(ws, cs, sub, SKILL / "assets" / "fonts")
        eng.sub_fontsdir = str(job / "cap_fonts")
        log(f"captions: {cs.get('name')} [{cs.get('kind', 'highlight')}] ({fam}), {n} word events")
    t = time.time()
    log(f"preset {preset!r} · {len(clips)} clips · cuts {'off' if a.no_cuts else f'{rs.cut_min:g}-{rs.cut_max:g} s'}")
    res = eng.make_video(project, str(audio), str(out), seed=seed, subtitle_file=str(sub) if sub else None)
    log(f"done in {time.time() - t:.0f} s -> {res}")
    res = Path(res) if res else out
    if res != out and Path(res).exists():
        shutil.move(str(res), out)
    loud = loudness_fix(out)                      # the pipeline's rule: -14 LUFS (+-1)
    (job / "render").mkdir(exist_ok=True)
    (job / "render" / "report.json").write_text(json.dumps({
        "engine": "ambient", "preset": preset, "text_rules": False, "lufs": loud}, indent=1), encoding="utf-8")
    shutil.rmtree(tmp_foot, ignore_errors=True)
    (job / "ambient_report.json").write_text(json.dumps({
        "preset": preset, "clips": len(clips), "seconds": round(time.time() - t, 1), "out": str(res),
        "captions": cs.get("name") if cs else None, "recipe": getattr(eng, "recipe", {})}, indent=1, default=str),
        encoding="utf-8")


if __name__ == "__main__":
    main()
