"""Slow story videos (style folk_celestial, 13 Dec 2026): one AI picture every 5-8 s, never a stock clip.

Measured on PATH OF INSPIRATION (youtube.com/watch?v=JJUe8UL6Jo0, 200+ frames): their pictures stay 32-36 s; ours stay
5-8 s (Arjun, 13 Dec 2026: safer, more variety). Every picture always zooms IN (1.4-3x) while the point it zooms to drifts across the picture (gentler on 5-8 s pictures), pictures change with a 0.3 s
crossfade, falling dust specks, a strong vignette, a soft picture with grain, and one sentence per caption line in a
heavy condensed white font with a black halo at 63% of the height. No cards, no word-by-word captions.

  python3 slowstory.py plan    --job <dir> [--min 5 --max 8]  -> slow_plan.json: picture slots of 5-8 s, cut at sentence
                                                               ends where possible (then at , ; : then between words)
  (Muse writes a "scene" for every slot in slow_plan.json: one symbolic picture that shows those lines)
  python3 slowstory.py prompts --job <dir> --style folk_celestial -> needs_muse.json: one picture prompt per slot
  (Muse makes each picture with its own image tool, 16:9, saved at save_as)
  python3 slowstory.py check   --job <dir>                    -> every picture there and usable
  python3 slowstory.py render  --job <dir> [--music music.mp3|none] [--music-db -22]  -> out/video.mp4

Every command prints one JSON line ({"ok": ...}) like the other scripts. render resumes: finished clips are kept.
"""
import argparse
import math
import random
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ASSETS_DIR, StepError, job_seed, load_style, log, main_wrap, probe, read_json, run, write_json  # noqa: E402
import plan as P  # noqa: E402  (word timing from the AI33 transcript, the same way plan.py times scenes)

W, H, FPS = 1920, 1080, 30
XFADE = 0.3
# the point each picture zooms to: (x, y) as a share of the picture, and how far it zooms
DRIFT = [(0.30, 0.30, 1.70), (0.70, 0.30, 1.65), (0.50, 0.25, 1.75), (0.32, 0.62, 1.60), (0.68, 0.62, 1.70), (0.50, 0.50, 1.55)]
FONT = ASSETS_DIR / "fonts" / "RobotoCondensed-ExtraBold.ttf"
CAP_PX, CAP_Y = 58, 0.635          # caption size (px at 1080p) and the line's centre (share of the height)


# ---------------------------------------------------------------- words and their times
def timed_words(job):
    """[(start_s, token)] for every word of script.txt, timed from the transcript (plan.time_points)."""
    sp = job / "script.txt"
    voice = job / "voice.mp3"
    if not sp.exists() or not voice.exists():
        raise StepError("slow_plan", "script.txt and voice.mp3 are needed first (inputs, script, voice steps)", retry=False)
    toks = sp.read_text(encoding="utf-8").split()
    counts = [len(P.words(t)) for t in toks]
    total = sum(counts)
    if total < 20:
        raise StepError("slow_plan", "script.txt has fewer than 20 words", retry=False)
    dur = probe(voice)["duration"]
    pts, src = P.time_points(job, total, dur)
    out, k = [], 0
    for t, c in zip(toks, counts):
        out.append((P.at(pts, k), t))
        k += c
    return out, dur, src


def sentences(tw):
    """[[(t, token), ...], ...] split after . ! ? (and a closing quote after them)"""
    out, cur = [], []
    for w in tw:
        cur.append(w)
        if re.search(r"[.!?]['\"’”)]*$", w[1]):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


# ---------------------------------------------------------------- plan: picture slots
def cut_slots(tw, dur, lo, hi):
    """word lists for the picture slots: every slot lo..hi seconds (13 Dec 2026: Arjun wants 5-8 s per picture).
    Best cut = a sentence end, then , ; : and only then between two words; length close to the middle.
    Dynamic programming over word boundaries, so the whole video is cut well, not just greedily."""
    n = len(tw)
    t = [w[0] for w in tw] + [dur]
    t[0] = 0.0
    mid = (lo + hi) / 2

    def kind(j):                          # boundary before word j (j = n: the end of the video)
        if j == n:
            return 0
        tok = tw[j - 1][1]
        if re.search(r"[.!?]['\"’”)]*$", tok):
            return 0
        if re.search(r"[,;:—–-]['\"’”)]*$", tok):
            return 1
        return 3

    INF = float("inf")
    best, back = [INF] * (n + 1), [0] * (n + 1)
    best[0] = 0.0
    for j in range(1, n + 1):
        kj = kind(j)
        i = j - 1
        while i >= 0:
            ln = t[j] - t[i]
            if ln > hi + 4 and i < j - 1:
                break
            if best[i] < INF:
                c = kj + 0.15 * (ln - mid) ** 2
                if ln < lo:
                    c += 400 + 100 * (lo - ln)
                elif ln > hi:
                    c += 400 + 100 * (ln - hi)
                if best[i] + c < best[j]:
                    best[j], back[j] = best[i] + c, i
            i -= 1
    cuts, j = [], n
    while j > 0:
        cuts.append(j)
        j = back[j]
    cuts = [0] + cuts[::-1]
    return [tw[cuts[k]:cuts[k + 1]] for k in range(len(cuts) - 1)]


def cmd_plan(a):
    job = Path(a.job)
    tw, dur, src = timed_words(job)
    lo, hi = float(a.min), float(a.max)
    if not 1 <= lo < hi:
        raise StepError("slow_plan", f"--min {lo} / --max {hi}: need 1 <= min < max", retry=False)
    slots = cut_slots(tw, dur, lo, hi)
    target = round((lo + hi) / 2, 2)
    old = {s.get("id"): s for s in (read_json(job / "slow_plan.json", {}) or {}).get("slots", [])}
    out = []
    for i, ws in enumerate(slots):
        a0 = 0.0 if i == 0 else ws[0][0]
        b0 = slots[i + 1][0][0] if i + 1 < len(slots) else dur
        sid = f"p{i + 1:03d}"
        text = " ".join(t for _, t in ws)
        keep = old.get(sid) or {}
        out.append({"id": sid, "start": round(a0, 2), "end": round(b0, 2), "text": text,
                    "scene": keep.get("scene", "") if keep.get("text") == text else ""})
    write_json(job / "slow_plan.json", {"seconds": target, "min": lo, "max": hi, "timing": src, "duration": round(dur, 2), "slots": out})
    lens = [s["end"] - s["start"] for s in out]
    bad = [s["id"] for s, ln in zip(out, lens) if not lo - 0.05 <= ln <= hi + 0.05]
    return {"slots": len(out), "timing": src, "seconds_min": round(min(lens), 1), "seconds_max": round(max(lens), 1),
            "outside_range": bad,
            "next": "write a 'scene' for every slot in slow_plan.json, then run prompts"}


# ---------------------------------------------------------------- prompts for Muse's image tool
def cmd_prompts(a):
    job = Path(a.job)
    sp = read_json(job / "slow_plan.json", {}) or {}
    slots = sp.get("slots") or []
    if not slots:
        raise StepError("slow_prompts", "no slow_plan.json: run plan first", retry=False)
    empty = [s["id"] for s in slots if len((s.get("scene") or "").split()) < 4]
    if empty:
        raise StepError("slow_prompts", f"write a scene (at least 4 words) for: {', '.join(empty[:20])}"
                        + (" …" if len(empty) > 20 else ""), retry=False)
    style = load_style(a.style)
    base = style.get("image_style") or style["ai_image_prompt"]
    need = []
    for s in slots:
        f = job / "media" / f"{s['id']}.png"
        if f.exists() and f.stat().st_size > 10000:
            continue
        need.append({"shot": s["id"], "kind": "muse_image", "dur": round(s["end"] - s["start"], 1),
                     "prompt": f"{s['scene'].strip().rstrip('.')}. {base}", "text": s["text"][:300],
                     "save_as": f"media/{s['id']}.png"})
    write_json(job / "needs_muse.json", need)
    return {"pictures": len(slots), "to_make": len(need),
            "next": "make each picture in needs_muse.json with your image tool (16:9, at least 1280 px wide, use the prompt "
                    "as it is, the same tool and model for the whole video), save it at save_as, then run check"}


# ---------------------------------------------------------------- check the pictures
def cmd_check(a):
    job = Path(a.job)
    slots = (read_json(job / "slow_plan.json", {}) or {}).get("slots") or []
    if not slots:
        raise StepError("slow_check", "no slow_plan.json: run plan first", retry=False)
    missing, bad = [], []
    for s in slots:
        f = job / "media" / f"{s['id']}.png"
        if not f.exists():
            missing.append(s["id"]); continue
        try:
            p = probe(f)
            if p["width"] < 1000 or not (1.5 <= p["width"] / max(1, p["height"]) <= 2.0):
                bad.append(f"{s['id']} ({p['width']}x{p['height']}: needs 16:9, at least 1280 wide)")
        except StepError as e:
            bad.append(f"{s['id']} ({e.msg})")
    if missing or bad:
        raise StepError("slow_check", "pictures missing: " + ", ".join(missing[:30]) + ("; " if missing and bad else "")
                        + ("not usable: " + ", ".join(bad[:10]) if bad else ""), retry=True)
    return {"pictures": len(slots)}


# ---------------------------------------------------------------- render pieces
def dust_loop(work):
    """12 s of falling dust specks, white on black, made once and kept (a seamless loop)."""
    f = work / "assets" / "slow_dust_12s.mp4"
    if f.exists() and f.stat().st_size > 50000:
        return f
    from PIL import Image, ImageDraw, ImageFilter
    f.parent.mkdir(parents=True, exist_ok=True)
    T, N = 12, 12 * FPS
    rnd = random.Random(21)
    parts = [dict(x=rnd.uniform(0, W), y=rnd.uniform(0, H), r=rnd.uniform(1.2, 3.2), a=rnd.uniform(.35, .75),
                  n=rnd.choice([1, 1, 1, 2]), sx=rnd.uniform(6, 22), m=rnd.choice([1, 2]), ph=rnd.uniform(0, 6.283),
                  tw=rnd.choice([1, 2, 3])) for _ in range(95)]
    tmp = f.with_suffix(".part.mp4")
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{W}x{H}", "-r", str(FPS),
                          "-i", "-", "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-pix_fmt", "yuv420p", str(tmp)],
                         stdin=subprocess.PIPE)
    for k in range(N):
        t = k / FPS
        im = Image.new("L", (W, H), 0)
        d = ImageDraw.Draw(im)
        for q in parts:
            y = (q["y"] + q["n"] * H * t / T) % H
            x = (q["x"] + q["sx"] * math.sin(2 * math.pi * q["m"] * t / T + q["ph"])) % W
            v = int(235 * q["a"] * (0.65 + 0.35 * math.sin(2 * math.pi * q["tw"] * t / T + q["ph"])))
            r = q["r"]
            d.ellipse([x - r, y - r, x + r, y + r], fill=v)
        p.stdin.write(im.filter(ImageFilter.GaussianBlur(1.3)).tobytes())
    p.stdin.close()
    if p.wait() != 0:
        raise StepError("slow_render", "could not make the dust loop")
    tmp.replace(f)
    return f


def captions(tw, dur):
    """[(start, end, text)]: one sentence per line; long ones split at a comma, else in the middle (max ~10 words)."""
    lines = []
    for s in sentences(tw):
        parts = [s]
        while any(len(x) > 10 or len(" ".join(t for _, t in x)) > 58 for x in parts):
            nxt = []
            for x in parts:
                if len(x) <= 10 and len(" ".join(t for _, t in x)) <= 58:
                    nxt.append(x); continue
                mid = len(x) / 2
                commas = [i + 1 for i, (_, t) in enumerate(x[:-1]) if re.search(r"[,;:—–-]$", t) and 2 <= i + 1 <= len(x) - 2]
                cut = min(commas, key=lambda i: abs(i - mid)) if commas else int(round(mid))
                nxt += [x[:cut], x[cut:]]
            parts = nxt
        lines += parts
    out = []
    for i, x in enumerate(lines):
        a0 = max(0.0, x[0][0] - 0.05)
        b0 = (lines[i + 1][0][0] - 0.03) if i + 1 < len(lines) else dur
        out.append((a0, max(a0 + 0.6, b0), " ".join(t for _, t in x)))
    return out


def caption_track(job, caps, dur):
    """PNG pages + an ffconcat list (a blank page between lines), overlaid as one input."""
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
    d = job / "render" / "slow_caps"
    d.mkdir(parents=True, exist_ok=True)
    font = ImageFont.truetype(str(FONT), CAP_PX)
    blank = d / "blank.png"
    Image.new("RGBA", (W, 160), (0, 0, 0, 0)).save(blank)
    rows, t = [], 0.0
    for i, (a0, b0, txt) in enumerate(caps):
        f = d / f"c{i:05d}.png"
        if not f.exists():
            im = Image.new("RGBA", (W, 160), (0, 0, 0, 0))
            tw_ = ImageDraw.Draw(im).textlength(txt, font=font)
            x, y = (W - tw_) / 2, 40
            halo = Image.new("RGBA", im.size, (0, 0, 0, 0))
            ImageDraw.Draw(halo).text((x, y), txt, font=font, fill=(0, 0, 0, 255), stroke_width=6, stroke_fill=(0, 0, 0, 255))
            halo = halo.filter(ImageFilter.GaussianBlur(7))
            al = halo.getchannel("A").point(lambda v: int(v * 0.8))
            halo.putalpha(al)
            im = Image.alpha_composite(halo, im)
            ImageDraw.Draw(im).text((x, y), txt, font=font, fill=(255, 255, 255, 255), stroke_width=2, stroke_fill=(20, 16, 12, 255))
            im.save(f)
        if a0 > t + 0.02:
            rows.append((blank, a0 - t))
        rows.append((f, b0 - max(a0, t)))
        t = b0
    if dur > t:
        rows.append((blank, dur - t))
    lst = d / "captions.ffconcat"
    with open(lst, "w", encoding="utf-8") as fh:
        fh.write("ffconcat version 1.0\n")
        for f, du in rows:
            fh.write(f"file '{f.name}'\nduration {max(0.04, du):.3f}\n")
        fh.write(f"file '{rows[-1][0].name}'\n")
    return lst


def clip(img, dur, out, k, seed):
    """one picture -> one moving clip: made 2x bigger first so the slow zoom stays sharp, then zoompan."""
    tx, ty, zz = DRIFT[(seed + k * 5) % len(DRIFT)]
    # the DRIFT zooms are for a 32 s picture; a 5-8 s picture zooms the same speed or a little faster, never a jump
    zz = 1 + (zz - 1) * min(1.0, max(0.2, dur / 32))
    tx, ty = 0.5 + (tx - 0.5) * min(1.0, max(0.35, dur / 32)), 0.5 + (ty - 0.5) * min(1.0, max(0.35, dur / 32))
    n = max(2, int(round(dur * FPS)))
    z = f"min(1+{zz - 1:.2f}*on/{n},{zz:.2f})"
    vf = (f"scale={2 * W}:{2 * H}:force_original_aspect_ratio=increase:flags=lanczos,crop={2 * W}:{2 * H},setsar=1,"
          f"zoompan=z='{z}':x='(iw-iw/zoom)*(0.5+{tx - 0.5:.2f}*on/{n})':y='(ih-ih/zoom)*(0.5+{ty - 0.5:.2f}*on/{n})'"
          f":d={n}:s={W}x{H}:fps={FPS},format=yuv420p")
    tmp = out.with_suffix(".part.mp4")
    run(["ffmpeg", "-v", "error", "-y", "-loop", "1", "-i", str(img), "-t", f"{dur:.3f}", "-vf", vf, "-r", str(FPS), "-an",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", str(tmp)], "slow_render", timeout=3600)
    tmp.replace(out)


def xfade_join(parts, durs, out):
    """join with a 0.3 s crossfade; every clip but the last is XFADE longer, so the video keeps the voice's length.
    More than 40 clips: joined in groups first."""
    if len(parts) > 40:
        groups, gd, k = [], [], 0
        while k < len(parts):
            j = min(len(parts), k + 40)
            g = out.with_name(f"xg{len(groups):03d}.mp4")
            xfade_join(parts[k:j], durs[k:j], g)
            groups.append(g); gd.append(sum(durs[k:j]))
            k = j
        return xfade_join(groups, gd, out)
    if len(parts) == 1:
        out.write_bytes(Path(parts[0]).read_bytes())
        return
    args = ["ffmpeg", "-v", "error", "-y"]
    for p in parts:
        args += ["-i", str(p)]
    fc, last, off = [], "0:v", 0.0
    for i in range(1, len(parts)):
        off += durs[i - 1]
        fc.append(f"[{last}][{i}:v]xfade=transition=fade:duration={XFADE}:offset={off:.3f}[x{i}]")
        last = f"x{i}"
    fc[-1] = fc[-1][:fc[-1].rfind("[")] + ",format=yuv420p[v]"
    run(args + ["-filter_complex", ";".join(fc), "-map", "[v]", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                str(out)], "slow_render", timeout=7200)


def cmd_render(a):
    job = Path(a.job)
    sp = read_json(job / "slow_plan.json", {}) or {}
    slots = sp.get("slots") or []
    if not slots:
        raise StepError("slow_render", "no slow_plan.json: run plan first", retry=False)
    cmd_check(a)
    t0 = time.time()
    tw, dur, _ = timed_words(job)
    rd = job / "render" / "slow"
    rd.mkdir(parents=True, exist_ok=True)
    seed = job_seed(job, 6)   # salted per Muse install
    durs = [s["end"] - s["start"] for s in slots]
    parts = []
    for k, s in enumerate(slots):
        o = rd / f"{s['id']}.mp4"
        want = durs[k] + (XFADE if k < len(slots) - 1 else 0)
        if not (o.exists() and abs(probe(o)["duration"] - want) < 0.1):
            clip(job / "media" / f"{s['id']}.png", want, o, k, seed)
        parts.append(o)
        el = time.time() - t0
        write_json(job / "state" / "render_progress.json",
                   {"done": k + 1, "total": len(slots) + 2, "eta_min": round(el / (k + 1) * (len(slots) + 6 - k) / 60, 1)})
    joined = rd / "joined.mp4"
    if not (joined.exists() and abs(probe(joined)["duration"] - sum(durs)) < 0.2):
        xfade_join(parts, durs, joined)
    dust = dust_loop(Path(a.work).expanduser())
    caps = captions(tw, dur)
    lst = caption_track(job, caps, dur)
    music = None if (a.music or "none") == "none" else Path(a.music)
    if music and not music.is_absolute():
        music = job / music
    out = job / "out" / "video.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".part.mp4")
    args = ["ffmpeg", "-v", "error", "-y", "-i", str(joined), "-stream_loop", "-1", "-i", str(dust),
            "-f", "concat", "-safe", "0", "-i", str(lst), "-i", str(job / "voice.mp3")]
    fc = ("[0:v]gblur=sigma=0.9,eq=saturation=1.04:contrast=1.03,colorbalance=rm=0.02:bm=-0.02:rh=0.02:bh=-0.03[b];"
          f"[1:v]format=gray,scale={W}:{H},setpts=PTS-STARTPTS[m];color=c=white:s={W}x{H}:r={FPS},format=rgba[w];"
          "[w][m]alphamerge[d];[b][d]overlay=shortest=1:format=auto[v1];"
          f"[2:v]format=rgba[c];[v1][c]overlay=0:{int(H * CAP_Y) - 80}:eof_action=pass:format=auto[v2];"
          "[v2]vignette=angle=0.9,noise=c0s=10:c0f=t+u,format=yuv420p[v];")
    if music and music.exists():
        args += ["-stream_loop", "-1", "-i", str(music)]
        fc += (f"[4:a]aresample=48000,volume={a.music_db}dB,afade=t=out:st={max(0, dur - 3):.2f}:d=3[mu];"
               "[3:a]aresample=48000[vo];[vo][mu]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14:TP=-1.0,aresample=48000[a]")
    else:
        fc += "[3:a]aresample=48000,loudnorm=I=-14:TP=-1.0,aresample=48000[a]"
    run(args + ["-filter_complex", fc, "-map", "[v]", "-map", "[a]", "-t", f"{dur:.3f}", "-c:v", "libx264", "-preset", "veryfast",
                "-crf", "21", "-maxrate", "12M", "-bufsize", "24M", "-c:a", "aac", "-ar", "48000", "-b:a", "192k", "-movflags", "+faststart", str(tmp)],
        "slow_render", timeout=6 * 3600)
    p = probe(tmp)
    if (p["width"], p["height"]) != (W, H) or not p["has_audio"] or abs(p["duration"] - dur) > 1.0:
        raise StepError("slow_render", f"render check failed: {p['width']}x{p['height']}, audio {p['has_audio']}, "
                                       f"{p['duration']:.1f} s for a {dur:.1f} s voice")
    tmp.replace(out)
    credits = job / "CREDITS.md"
    if not credits.exists():
        credits.write_text("# Credits\n\nPictures: AI-generated with Muse for this video.\n"
                           + ("Music: see the music file's source.\n" if music else ""), encoding="utf-8")
    write_json(job / "state" / "render_progress.json", {"done": len(slots) + 2, "total": len(slots) + 2, "eta_min": 0})
    return {"video": str(out), "duration": round(p["duration"], 2), "pictures": len(slots), "captions": len(caps),
            "minutes_taken": round((time.time() - t0) / 60, 1)}


def cli():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["plan", "prompts", "check", "render"])
    ap.add_argument("--job", required=True)
    ap.add_argument("--style", default="folk_celestial")
    ap.add_argument("--min", type=float, default=5, help="shortest picture, seconds")
    ap.add_argument("--max", type=float, default=8, help="longest picture, seconds")
    ap.add_argument("--music", default="none")
    ap.add_argument("--music-db", type=float, default=-22)
    ap.add_argument("--work", default="~/workspace/video-autopilot")
    a = ap.parse_args()
    return {"plan": cmd_plan, "prompts": cmd_prompts, "check": cmd_check, "render": cmd_render}[a.cmd](a)


if __name__ == "__main__":
    main_wrap(cli)
