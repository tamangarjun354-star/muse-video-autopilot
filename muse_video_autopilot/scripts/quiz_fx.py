"""The look, sound and spoken words of the `quiz` style (17 Dec 2026), drawn per video so 10,000 quiz videos don't
look or sound like one template.

Every pool below is picked once per video (seeded with this Muse's salt + the job name), saved in quiz_recipe.json
and kept on a re-render. quiz.py checks it against EVERY earlier quiz look of the channel ($WORK/quiz_looks.json,
never trimmed; other Muses' looks merged in by history.py) and improves it until no look rule below is broken, so
video 10,000 never looks like video 3. Each palette is also turned by a random hue per video.

  palette     100 colour sets          bg          11 background patterns     layout      5 screen layouts
  card        16 option-card shapes   label       4 answer-label styles       fonts       13 type sets (4 for Hindi)
  timer       7 countdown styles      reveal      5 answer reveals            header      5 progress styles
  transition  5 question changes      intro       3 title-card styles         frame       5 picture frames
  tick        4 tick sounds           chime       3 answer sounds             music       5 music moods (made new)
  pic_look    8 picture looks         voice text  several ways to say every line, chosen per question
  ambient     6 moving backgrounds    zoom        4 picture zooms             sparkle     4 right-answer bursts
  vignette    2                       bg_shift    2 (per_question: a new background colour for every question)

v2 (17 Dec 2026), from the most-watched quiz videos: sticker cards and photo frames, a traffic-light timer bar,
a red-X reveal, a big number badge, ? ! * wallpaper, round friendly type (Fredoka, Lilita One, Baloo 2), a dripping
curtain or a ringed circle opening between questions, a new background colour per question. New values are added at the END of their pools
and bg_shift is the last pool: never reorder, so older recipes keep drawing and rendering exactly as before.

Options a row can force (Notes: "quiz: layout=flank; timer=bar; palette=ocean; music=keys; think=7; ..."):
any pool name above with one of its values, or `random`.
"""
import math
import random
from pathlib import Path

from common import ASSETS_DIR, StepError

FONTS = ASSETS_DIR / "fonts"
W, H = 1920, 1080
SR = 48000

# ------------------------------------------------------------------------------------------------ colours
# bg1 -> bg2 vertical gradient; card / ctext = answer cards; qcard / qtext = question card; accent / atext = labels,
# timer, header; good / gtext = the right answer; head = header text on the background
PALETTES = {
    "midnight": dict(bg1="#10193e", bg2="#3a1c5c", card="#ffffff", ctext="#1d1d3c", qcard="#ffffff", qtext="#1d1d3c",
                     accent="#ffc400", atext="#1e143c", good="#2ecc71", gtext="#ffffff", head="#ffffff"),
    "ocean": dict(bg1="#0b3a5b", bg2="#0f6e8c", card="#e9f7fb", ctext="#0b2a3d", qcard="#ffffff", qtext="#0b2a3d",
                  accent="#ff7a59", atext="#ffffff", good="#22c55e", gtext="#ffffff", head="#ffffff"),
    "sunset": dict(bg1="#ff7e5f", bg2="#feb47b", card="#fff8f0", ctext="#4a1d1d", qcard="#ffffff", qtext="#3b1515",
                   accent="#6a2c70", atext="#ffffff", good="#16a34a", gtext="#ffffff", head="#ffffff"),
    "forest": dict(bg1="#0f3d2e", bg2="#1f6f50", card="#f3fbf6", ctext="#11291f", qcard="#fffbea", qtext="#1b2a1f",
                   accent="#f2c14e", atext="#1b2a1f", good="#16a34a", gtext="#ffffff", head="#ffffff"),
    "candy": dict(bg1="#ff9a9e", bg2="#fad0c4", card="#ffffff", ctext="#5b2245", qcard="#5b2245", qtext="#ffffff",
                  accent="#5b2245", atext="#ffffff", good="#10b981", gtext="#ffffff", head="#5b2245"),
    "slate": dict(bg1="#1f2937", bg2="#111827", card="#374151", ctext="#f9fafb", qcard="#f9fafb", qtext="#111827",
                  accent="#38bdf8", atext="#0b1220", good="#22c55e", gtext="#ffffff", head="#f9fafb"),
    "royal": dict(bg1="#1e3a8a", bg2="#312e81", card="#eef2ff", ctext="#1e1b4b", qcard="#fde68a", qtext="#1e1b4b",
                  accent="#f59e0b", atext="#1e1b4b", good="#16a34a", gtext="#ffffff", head="#ffffff"),
    "paper": dict(bg1="#f5efe1", bg2="#e8dcc2", card="#ffffff", ctext="#2b2b2b", qcard="#2b2b2b", qtext="#f5efe1",
                  accent="#c0392b", atext="#ffffff", good="#2e8b57", gtext="#ffffff", head="#2b2b2b"),
    "mint": dict(bg1="#d9f7ee", bg2="#a8e6cf", card="#ffffff", ctext="#134e4a", qcard="#134e4a", qtext="#ffffff",
                 accent="#ff6b6b", atext="#ffffff", good="#059669", gtext="#ffffff", head="#134e4a"),
    "neon": dict(bg1="#0a0a12", bg2="#1a0b2e", card="#1c1c2e", ctext="#e0e0ff", qcard="#262640", qtext="#ffffff",
                 accent="#ff2e88", atext="#ffffff", good="#00c27a", gtext="#ffffff", head="#ffffff"),
    "sand": dict(bg1="#e9c46a", bg2="#f4a261", card="#fffdf7", ctext="#264653", qcard="#264653", qtext="#ffffff",
                 accent="#e76f51", atext="#ffffff", good="#2a9d8f", gtext="#ffffff", head="#264653"),
    "berry": dict(bg1="#4a0d67", bg2="#9b2c6b", card="#fff0f7", ctext="#3d0a3a", qcard="#ffffff", qtext="#3d0a3a",
                  accent="#ffd166", atext="#3d0a3a", good="#06b88a", gtext="#ffffff", head="#ffffff"),
    "sky": dict(bg1="#74b9ff", bg2="#a29bfe", card="#ffffff", ctext="#2d3436", qcard="#2d3436", qtext="#ffffff",
                accent="#fdcb6e", atext="#2d3436", good="#00a884", gtext="#ffffff", head="#ffffff"),
    "charcoal_gold": dict(bg1="#191919", bg2="#2b2b2b", card="#2f2f2f", ctext="#f1e3b0", qcard="#f1e3b0", qtext="#191919",
                          accent="#d4a017", atext="#191919", good="#3cb371", gtext="#ffffff", head="#f1e3b0"),
}



def _hsl(h, s, l):
    import colorsys
    r, g, b = colorsys.hls_to_rgb((h % 360) / 360, l / 100, s / 100)
    return "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255))


def _contrast(a, b):
    def L(h):
        c = [int(h.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        c = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    x, y = sorted((L(a), L(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


def _readable(text, bg, dark="#141420", light="#ffffff"):
    """keep the text colour if it reads well on bg (4.5:1), else the better of near-black / white"""
    if _contrast(text, bg) >= 4.5:
        return text
    return dark if _contrast(dark, bg) >= _contrast(light, bg) else light


HUES = {"red": 0, "coral": 12, "orange": 28, "amber": 42, "lime": 80, "green": 135, "teal": 170, "cyan": 188,
        "sky": 205, "blue": 222, "indigo": 245, "violet": 268, "magenta": 300, "rose": 335}


def _gen_palettes():
    """86 more colour sets made by rule (14 hues x 6 schemes + 2 greys), each checked for readable text"""
    out = {}
    for hn, h in HUES.items():
        greenish = 70 <= h <= 180
        good = "#0f9d58" if not greenish else "#0e7490"
        sets = {
            "night": dict(bg1=_hsl(h, 55, 9), bg2=_hsl(h + 25, 50, 20), card="#ffffff", ctext=_hsl(h, 50, 14),
                          qcard="#ffffff", qtext=_hsl(h, 50, 14), accent=_hsl(h + 180, 90, 60), atext=_hsl(h, 60, 10),
                          good="#22c55e" if not greenish else "#38bdf8", head="#ffffff"),
            "deep": dict(bg1=_hsl(h, 65, 26), bg2=_hsl(h + 18, 60, 38), card=_hsl(h, 60, 96), ctext=_hsl(h, 60, 16),
                         qcard=_hsl(h + 45, 85, 88), qtext=_hsl(h, 60, 14), accent=_hsl(h + 150, 85, 55), atext="#ffffff",
                         good=good, head="#ffffff"),
            "vivid": dict(bg1=_hsl(h, 85, 52), bg2=_hsl(h + 40, 85, 62), card="#ffffff", ctext=_hsl(h, 70, 18),
                          qcard=_hsl(h, 60, 15), qtext="#ffffff", accent=_hsl(h, 70, 22), atext="#ffffff",
                          good=good, head="#ffffff"),
            "pastel": dict(bg1=_hsl(h, 70, 88), bg2=_hsl(h + 30, 60, 80), card="#ffffff", ctext=_hsl(h, 50, 20),
                           qcard=_hsl(h, 45, 22), qtext="#ffffff", accent=_hsl(h + 180, 70, 45), atext="#ffffff",
                           good=good, head=_hsl(h, 50, 20)),
            "paper": dict(bg1=_hsl(h, 35, 95), bg2=_hsl(h, 30, 87), card="#ffffff", ctext="#22222a",
                          qcard=_hsl(h, 50, 30), qtext="#ffffff", accent=_hsl(h + 25, 75, 46), atext="#ffffff",
                          good=good, head="#22222a"),
            "duo": dict(bg1=_hsl(h, 70, 38), bg2=_hsl(h + 50, 65, 30), card=_hsl(h, 25, 12), ctext="#ffffff",
                        qcard="#ffffff", qtext=_hsl(h, 50, 15), accent=_hsl(h + 60, 95, 62), atext=_hsl(h, 50, 10),
                        good="#22c55e", head="#ffffff"),
        }
        for sn, p in sets.items():
            out[f"{hn}_{sn}"] = p
    out["mono_dark"] = dict(bg1="#121212", bg2="#2a2a2a", card="#f5f5f5", ctext="#121212", qcard="#ffffff", qtext="#121212",
                            accent="#ffffff", atext="#121212", good="#22c55e", head="#ffffff")
    out["mono_light"] = dict(bg1="#fafafa", bg2="#e6e6e6", card="#ffffff", ctext="#111111", qcard="#111111", qtext="#ffffff",
                             accent="#111111", atext="#ffffff", good="#16a34a", head="#111111")
    for p in out.values():
        p["gtext"] = _readable("#ffffff", p["good"])
        p["ctext"] = _readable(p["ctext"], p["card"])
        p["qtext"] = _readable(p["qtext"], p["qcard"])
        p["atext"] = _readable(p["atext"], p["accent"])
    return out


PALETTES.update(_gen_palettes())

# (title font, weight) , (question font, weight), (answer font, weight)   weight None = a static font file
FONT_SETS = {
    "montserrat": [("Montserrat.ttf", "ExtraBold"), ("Montserrat.ttf", "Bold"), ("Montserrat.ttf", "SemiBold")],
    "inter": [("Inter.ttf", "Black"), ("Inter.ttf", "Bold"), ("Inter.ttf", "SemiBold")],
    "oswald": [("Oswald.ttf", "Bold"), ("Inter.ttf", "Bold"), ("Inter.ttf", "SemiBold")],
    "condensed": [("RobotoCondensed-ExtraBold.ttf", None), ("FiraSans-SemiBold.ttf", None), ("FiraSans-SemiBold.ttf", None)],
    "playfair": [("PlayfairDisplay.ttf", "Black"), ("Montserrat.ttf", "Bold"), ("Montserrat.ttf", "SemiBold")],
    "merri": [("Merriweather-BlackItalic.ttf", None), ("FiraSans-SemiBold.ttf", None), ("FiraSans-SemiBold.ttf", None)],
    "archivo": [("ArchivoBlack-Regular.ttf", None), ("Inter.ttf", "Bold"), ("Inter.ttf", "SemiBold")],
    "anton": [("Anton-Regular.ttf", None), ("Montserrat.ttf", "Bold"), ("Montserrat.ttf", "SemiBold")],
    "grotesk": [("SpaceGrotesk.ttf", "Bold"), ("SpaceGrotesk.ttf", "Bold"), ("SpaceGrotesk.ttf", "Medium")],
    "dmserif": [("DMSerifDisplay-Regular.ttf", None), ("Inter.ttf", "Bold"), ("Inter.ttf", "Medium")],
    # Devanagari (Hindi): these three only
    "hind": [("Hind-Bold.ttf", None), ("Hind-Bold.ttf", None), ("Hind-SemiBold.ttf", None)],
    "mukta": [("Mukta-ExtraBold.ttf", None), ("Hind-Bold.ttf", None), ("Hind-SemiBold.ttf", None)],
    "kalam": [("Kalam-Bold.ttf", None), ("Hind-Bold.ttf", None), ("Hind-SemiBold.ttf", None)],
    # v2 (17 Dec 2026): the round, friendly type of the most-watched quiz channels
    "fredoka": [("Fredoka.ttf", "Bold"), ("Fredoka.ttf", "SemiBold"), ("Fredoka.ttf", "Medium")],
    "lilita": [("LilitaOne-Regular.ttf", None), ("Fredoka.ttf", "SemiBold"), ("Fredoka.ttf", "Medium")],
    "baloo": [("Baloo2.ttf", "ExtraBold"), ("Baloo2.ttf", "Bold"), ("Baloo2.ttf", "SemiBold")],      # Latin + Devanagari
}
FONTS_FOR = {
    "latin": ["montserrat", "inter", "oswald", "condensed", "playfair", "merri", "archivo", "anton", "grotesk", "dmserif",
              "fredoka", "lilita", "baloo"],
    "cyrillic": ["montserrat", "inter", "oswald", "condensed", "playfair", "merri"],
    "devanagari": ["hind", "mukta", "kalam", "baloo"],
}

POOLS = {
    "palette": list(PALETTES),            # 100 colour sets
    "bg": ["plain", "dots", "stars", "stripes", "blobs", "grid", "rays", "waves", "confetti", "rings", "icons"],
    "layout": ["grid", "flank", "side", "top_pic", "list"],
    "card": [f"{s}_{d}" for s in ("round", "pill", "soft", "sharp") for d in ("shadow", "outline", "flat")]
            + [f"{s}_sticker" for s in ("round", "pill", "soft", "sharp")],
    "label": ["circle", "square", "plain", "number"],
    "fonts": list(FONT_SETS),
    "timer": ["ring", "bar", "pie", "dots", "number", "segments", "traffic"],
    "reveal": ["fill", "outline", "stamp", "pop", "cross"],
    "header": ["bar", "dots", "pill", "minimal", "badge"],
    "transition": ["fade", "slide", "wipe", "drip", "iris"],
    "intro": ["center", "stripe", "boxed"],
    "frame": ["rounded", "polaroid", "plain", "border", "sticker"],
    "tick": ["wood", "click", "beep", "soft"],
    "chime": ["bell", "marimba", "rise"],
    "music": ["pluck", "mallet", "keys", "lofi", "bounce"],
    "pic_look": ["flat_vector", "watercolor", "paper_cut", "digital_paint", "vintage_poster", "photo", "clay", "pencil"],
    # light effects (17 Dec 2026): soft, never busy
    "ambient": ["particles", "bokeh", "twinkle", "rise", "none", "snow"],
    "zoom": ["slow_in", "in_left", "in_right", "off"],
    "sparkle": ["sparkle", "confetti", "ring", "none"],
    "vignette": ["soft", "off"],
    # v2: a new background colour for every question, as the top channels do (added last: older recipes keep theirs)
    "bg_shift": ["per_question", "off"],
}
PIC_LOOKS = {
    "flat_vector": "clean flat vector illustration, bold simple shapes, smooth gradients",
    "watercolor": "soft watercolor painting on textured paper, gentle washes of colour",
    "paper_cut": "layered paper-cut collage, soft shadows between the paper layers",
    "digital_paint": "bright detailed digital painting, warm light, rich colour",
    "vintage_poster": "vintage travel-poster print, limited colours, slight grain",
    "photo": "realistic photograph, natural light, sharp focus, shallow depth of field",
    "clay": "handmade clay miniature diorama, soft studio light",
    "pencil": "coloured pencil drawing, visible strokes, white paper background",
}
PIC_TAIL = ("16:9 wide frame, one clear subject, uncluttered background. No text, no letters, no numbers, no signs, "
            "no logos, no watermark, no real or famous person's face.")
POOL_LIMIT = 10         # (old rule, kept for reference) picks a recipe may share with one of the last 40 videos

# Every video different at 10,000-100,000 videos (17 Dec 2026). A new look is compared with EVERY earlier quiz look of
# this channel (quiz_looks.json, never trimmed, other Muses' looks merged in by history.py), not only the last 40:
#   ever:   at most EVER_SCREEN_MAX of the 10 SCREEN_POOLS (what a viewer sees first) and EVER_ALL_MAX of all pools
#           the same as any earlier video;
#   recent: at most RECENT_SCREEN_MAX screen picks and RECENT_ALL_MAX of all picks the same as any of the last
#           RECENT_N videos.
# quiz.look_search() finds such a look by coordinate descent (a few ms for 3,000 videos, ~1-15 s for 100,000).
SCREEN_POOLS = ("palette", "bg", "layout", "card", "fonts", "timer", "header", "reveal", "transition", "frame")
EVER_SCREEN_MAX, EVER_ALL_MAX = 6, 12
RECENT_N, RECENT_SCREEN_MAX, RECENT_ALL_MAX = 40, 4, 8
THINK_CHOICES = [5, 6, 7, 8]

# ------------------------------------------------------------------------------------------------ languages
LANG = {
    "en": dict(script="latin", letters="ABCD",
               q=["Question {n}.", "Number {n}.", "Here's question {n}.", "Next up, question {n}.", "Question {n} of {total}."],
               tf_lead=["True or false?", "True or false:"], tf_words=("True", "False"), orw="Or",
               reveal=["The answer is {L}, {opt}.", "It's {L}, {opt}.", "Correct answer: {L}, {opt}.",
                       "The right answer is {L}: {opt}.", "{opt}. That's {L}."],
               reveal_tf=["That's {tf}.", "It's {tf}.", "The answer is {tf}."],
               round=["Round {n}. {name}.", "On to round {n}: {name}.", "Round {n}, {name}."],
               ui=dict(sub="{n} questions  ·  {t} seconds each", fact="DID YOU KNOW?", round="ROUND",
                       score="HOW DID YOU DO?", question="Question", tiers=["Keep going", "Good effort", "Sharp mind",
                                                                         "Quiz master"])),
    "es": dict(script="latin", letters="ABCD",
               q=["Pregunta {n}.", "Número {n}.", "Vamos con la pregunta {n}.", "Siguiente: la pregunta {n}."],
               tf_lead=["¿Verdadero o falso?"], tf_words=("Verdadero", "Falso"), orw="O",
               reveal=["La respuesta es la {L}: {opt}.", "Es la {L}, {opt}.", "Respuesta correcta: {L}, {opt}."],
               reveal_tf=["Es {tf}.", "La respuesta es: {tf}."],
               round=["Ronda {n}. {name}.", "Pasamos a la ronda {n}: {name}."],
               ui=dict(sub="{n} preguntas  ·  {t} segundos cada una", fact="¿SABÍAS QUE...?", round="RONDA",
                       score="¿CÓMO TE FUE?", question="Pregunta", tiers=["Sigue practicando", "Buen intento",
                                                                         "Mente brillante", "Maestro del quiz"])),
    "hi": dict(script="devanagari", letters="ABCD",
               q=["सवाल नंबर {n}.", "अगला सवाल, नंबर {n}.", "प्रश्न {n}.", "चलिए, सवाल नंबर {n}."],
               tf_lead=["सही या गलत?"], tf_words=("सही", "गलत"), orw="या",
               reveal=["सही जवाब है {L}, {opt}.", "जवाब है {L}, {opt}.", "सही उत्तर: {L}, {opt}."],
               reveal_tf=["जवाब है: {tf}.", "यह बात {tf} है."],
               round=["राउंड {n}. {name}.", "अब राउंड {n}: {name}."],
               ui=dict(sub="{n} सवाल  ·  हर सवाल के लिए {t} सेकंड", fact="क्या आप जानते हैं?", round="राउंड",
                       score="आपका स्कोर कितना रहा?", question="सवाल", tiers=["अभ्यास जारी रखें", "अच्छी कोशिश",
                                                                              "तेज़ दिमाग", "क्विज़ मास्टर"])),
    "ru": dict(script="cyrillic", letters="АБВГ",
               q=["Вопрос {n}.", "Вопрос номер {n}.", "Следующий вопрос, номер {n}."],
               tf_lead=["Правда или ложь?"], tf_words=("Правда", "Ложь"), orw="Или",
               reveal=["Правильный ответ: {L}, {opt}.", "Ответ: {L}, {opt}.", "Верно — {L}, {opt}."],
               reveal_tf=["Это {tf}.", "Ответ: {tf}."],
               round=["Раунд {n}. {name}.", "Переходим к раунду {n}: {name}."],
               ui=dict(sub="{n} вопросов  ·  {t} сек. на ответ", fact="А ВЫ ЗНАЛИ?", round="РАУНД",
                       score="КАК ВАШ РЕЗУЛЬТАТ?", question="Вопрос", tiers=["Тренируйтесь дальше", "Неплохо",
                                                                            "Острый ум", "Мастер викторин"])),
}


def lang(code):
    if code not in LANG:
        raise StepError("quiz", f"language '{code}' is not supported: use one of {', '.join(LANG)}", retry=False)
    return LANG[code]


# ------------------------------------------------------------------------------------------------ recipe
def parse_notes(notes):
    """'quiz: layout=flank; timer=bar; think=7' (any line of the Notes cell) -> dict"""
    out = {}
    for line in (notes or "").splitlines():
        line = line.strip()
        if not line.lower().startswith("quiz:"):
            continue
        for part in line[5:].split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                out[k.strip().lower()] = v.strip()
    return out


def pool_values(pool, script):
    """the values a video in this script may use for a pool"""
    return FONTS_FOR[script] if pool == "fonts" else POOLS[pool]


def pick_pool(pool, rnd, script):
    return rnd.choice(pool_values(pool, script))


def draw(seed, script, forced):
    rnd = random.Random(seed)
    r = {}
    for pool in POOLS:
        items = pool_values(pool, script)
        want = forced.get(pool)
        if want and want != "random":
            if want not in items:
                raise StepError("quiz_recipe", f"{pool}={want} is not one of: {', '.join(items)}", retry=False)
            r[pool] = want
        else:
            r[pool] = pick_pool(pool, rnd, script)
    r["think"] = int(forced["think"]) if str(forced.get("think", "")).isdigit() else rnd.choice(THINK_CHOICES)
    if not 3 <= r["think"] <= 20:
        raise StepError("quiz_recipe", "think must be 3-20 seconds", retry=False)
    r["reveal_hold"] = round(rnd.uniform(0.9, 1.5), 2)
    r["music_seed"] = rnd.randrange(1 << 30)
    r["say_seed"] = rnd.randrange(1 << 30)
    r["shuffle_seed"] = rnd.randrange(1 << 30)
    h = forced.get("hue", "")
    if str(h).lstrip("-").isdigit():
        r["hue"] = max(-30, min(30, int(h)))
    else:
        r["hue"] = rnd.randint(-14, 14)        # every palette turned a little: 100 sets become thousands of shades
    return r


LOOK_ORDER = tuple(POOLS)


def pack(r):
    """a look as one short string ("v" in quiz_looks.json: about 180 bytes a video)"""
    return "|".join(str(r.get(k, "")) for k in LOOK_ORDER)


def unpack(entry):
    """quiz_looks.json entry -> {pool: value}: the new {"v": "a|b|..."} or the old {"recipe": {...}}"""
    if isinstance(entry, dict) and isinstance(entry.get("v"), str):
        return dict(zip(LOOK_ORDER, entry["v"].split("|")))
    if isinstance(entry, dict) and isinstance(entry.get("recipe"), dict):
        return dict(entry["recipe"])
    return {}


def tint(pal, deg):
    """the palette turned by deg degrees of hue (bg1, bg2, accent, qcard, card; greys stay), text re-checked"""
    import colorsys
    if not deg:
        return dict(pal)

    def turn(h):
        r_, g_, b_, _ = hexrgb(h)
        hh, ll, ss = colorsys.rgb_to_hls(r_ / 255, g_ / 255, b_ / 255)
        if ss < 0.08:
            return h
        r2, g2, b2 = colorsys.hls_to_rgb((hh + deg / 360) % 1, ll, ss)
        return "#%02x%02x%02x" % (int(round(r2 * 255)), int(round(g2 * 255)), int(round(b2 * 255)))
    p = dict(pal)
    for k in ("bg1", "bg2", "accent", "qcard", "card"):
        p[k] = turn(p[k])
    p["ctext"] = _readable(p["ctext"], p["card"])
    p["qtext"] = _readable(p["qtext"], p["qcard"])
    p["atext"] = _readable(p["atext"], p["accent"])
    if min(_contrast(p["head"], p["bg1"]), _contrast(p["head"], p["bg2"])) < 3:
        p["head"] = _readable(p["head"], p["bg1"]) if _contrast(p["head"], p["bg1"]) < 3 else _readable(p["head"], p["bg2"])
    return p


def overlap(a, b):
    return sum(1 for k in POOLS if a.get(k) == b.get(k))


# ------------------------------------------------------------------------------------------------ helpers
def hexrgb(h, a=255):
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), a)


def lum(h):
    r, g, b, _ = hexrgb(h)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


_font_cache = {}


def font(spec, px):
    from PIL import ImageFont
    fname, weight = spec
    key = (fname, weight, px)
    if key not in _font_cache:
        f = ImageFont.truetype(str(FONTS / fname), px)
        if weight:
            try:
                f.set_variation_by_name(weight)
            except Exception:
                pass
        _font_cache[key] = f
    return _font_cache[key]


def wrap(d, text, f, maxw):
    words, lines, cur = text.split(), [], ""
    for w_ in words:
        t = (cur + " " + w_).strip()
        if not cur or d.textlength(t, font=f) <= maxw:
            cur = t
        else:
            lines.append(cur); cur = w_
    if cur:
        lines.append(cur)
    return lines


def fit(d, text, spec, w, h, max_px, min_px, max_lines=4, lh=1.18):
    """largest size (step 2 px) whose wrapped lines fit in w x h -> (font, lines, line height)"""
    px = max_px
    while px >= min_px:
        f = font(spec, px)
        lines = wrap(d, text, f, w)
        if len(lines) <= max_lines and len(lines) * px * lh <= h and all(d.textlength(l, font=f) <= w for l in lines):
            return f, lines, int(px * lh)
        px -= 2
    f = font(spec, min_px)
    lines = wrap(d, text, f, w)[:max_lines]
    return f, lines, int(min_px * lh)


def draw_lines(d, lines, f, lh, cx, cy, fill, anchor="mm", x_left=None):
    y = cy - (len(lines) - 1) * lh / 2
    for ln in lines:
        if x_left is None:
            d.text((cx, y), ln, font=f, fill=fill, anchor=anchor)
        else:
            d.text((x_left, y), ln, font=f, fill=fill, anchor="lm")
        y += lh


# ------------------------------------------------------------------------------------------------ background
def background(r, pal=None):
    import hashlib
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter
    pal = pal or PALETTES[r["palette"]]
    a, b = np.array(hexrgb(pal["bg1"])[:3], float), np.array(hexrgb(pal["bg2"])[:3], float)
    y = np.linspace(0, 1, H)[:, None, None]
    g = (a + (b - a) * y).astype(np.uint8)
    img = Image.fromarray(np.repeat(g, W, axis=1), "RGB").convert("RGBA")
    light = lum(pal["bg1"]) > 150
    ink = (0, 0, 0) if light else (255, 255, 255)
    lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    rnd = random.Random(int(hashlib.md5((r["palette"] + r["bg"]).encode()).hexdigest()[:8], 16))
    kind = r["bg"]
    if kind == "dots":
        for yy in range(30, H, 60):
            for xx in range(30 + (yy // 60 % 2) * 30, W, 60):
                d.ellipse((xx - 3, yy - 3, xx + 3, yy + 3), fill=ink + (34,))
    elif kind == "stars":
        for _ in range(160):
            x, yy, s = rnd.randrange(W), rnd.randrange(H), rnd.choice([1, 1, 2, 2, 3])
            d.ellipse((x - s, yy - s, x + s, yy + s), fill=ink + (rnd.randrange(40, 120),))
    elif kind == "stripes":
        for k in range(-H, W, 90):
            d.polygon([(k, 0), (k + 40, 0), (k + 40 + H, H), (k + H, H)], fill=ink + (14,))
    elif kind == "blobs":
        for _ in range(9):
            x, yy, s = rnd.randrange(W), rnd.randrange(H), rnd.randrange(120, 360)
            d.ellipse((x - s, yy - s, x + s, yy + s), fill=ink + (rnd.randrange(14, 30),))
        lay = lay.filter(ImageFilter.GaussianBlur(40))
    elif kind == "grid":
        for xx in range(0, W, 80):
            d.line([(xx, 0), (xx, H)], fill=ink + (18,), width=2)
        for yy in range(0, H, 80):
            d.line([(0, yy), (W, yy)], fill=ink + (18,), width=2)
    elif kind == "rays":
        cx, cy = W // 2, H + 200
        for k in range(0, 360, 12):
            a1, a2 = math.radians(k), math.radians(k + 6)
            d.polygon([(cx, cy), (cx + 3000 * math.cos(a1), cy + 3000 * math.sin(a1)),
                       (cx + 3000 * math.cos(a2), cy + 3000 * math.sin(a2))], fill=ink + (16,))
    elif kind == "waves":
        for k in range(8):
            base = 120 + k * 130
            pts = [(x, base + 26 * math.sin(x / 140 + k)) for x in range(0, W + 20, 20)]
            d.line(pts, fill=ink + (26,), width=4)
    elif kind == "confetti":
        cols = [hexrgb(pal["accent"])[:3], hexrgb(pal["good"])[:3], ink]
        for _ in range(110):
            x, yy = rnd.randrange(W), rnd.randrange(H)
            ang, L = rnd.uniform(0, math.pi), rnd.randrange(10, 22)
            d.line([(x, yy), (x + L * math.cos(ang), yy + L * math.sin(ang))], fill=rnd.choice(cols) + (70,), width=5)
    elif kind == "icons":      # faint tilted ? ! * glyphs on a loose grid (quiz-channel wallpaper)
        f = font(("Fredoka.ttf", "Bold"), 110)
        for gy in range(-40, H + 80, 230):
            for gx in range(-40 + (gy // 230 % 2) * 130, W + 80, 260):
                ch = rnd.choice("??!*")
                g = Image.new("RGBA", (180, 180), (0, 0, 0, 0))
                ImageDraw.Draw(g).text((90, 90), ch, font=f, fill=ink + (30,), anchor="mm")
                g = g.rotate(rnd.uniform(-28, 28), resample=Image.BICUBIC)
                lay.alpha_composite(g, (gx + rnd.randrange(-40, 40), gy + rnd.randrange(-30, 30)))
    elif kind == "rings":
        for _ in range(14):
            x, yy, s = rnd.randrange(W), rnd.randrange(H), rnd.randrange(40, 180)
            d.ellipse((x - s, yy - s, x + s, yy + s), outline=ink + (24,), width=4)
    img.alpha_composite(lay)
    if r.get("vignette", "off") == "soft":     # corners 18 % darker, baked in once
        yy, xx = np.mgrid[0:H, 0:W]
        d2 = ((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2
        k = (1 - 0.18 * np.clip(d2 - 0.35, 0, 1.2) / 1.2)[..., None]
        a = np.asarray(img).astype(np.float32)
        a[..., :3] *= k
        img = Image.fromarray(a.astype(np.uint8), "RGBA")
    return img


def question_palettes(pal):
    """bg_shift=per_question: the palette plus up to 5 copies whose background is turned in hue (same lightness and
    saturation; greys stay grey), kept only while the header text and the accent still read on it"""
    import colorsys
    out = [pal]

    def turn(h, deg):
        r_, g_, b_, _ = hexrgb(h)
        hh, ll, ss = colorsys.rgb_to_hls(r_ / 255, g_ / 255, b_ / 255)
        if ss < 0.08:
            return h
        r2, g2, b2 = colorsys.hls_to_rgb((hh + deg / 360) % 1, ll, ss)
        return "#%02x%02x%02x" % (int(r2 * 255), int(g2 * 255), int(b2 * 255))
    base_head = min(_contrast(pal["head"], pal["bg1"]), _contrast(pal["head"], pal["bg2"]))
    for deg in (55, 110, 165, 220, 290):
        p = dict(pal, bg1=turn(pal["bg1"], deg), bg2=turn(pal["bg2"], deg))
        if p["bg1"] == pal["bg1"] and p["bg2"] == pal["bg2"]:
            continue
        need = min(3.0, base_head)
        if (_contrast(p["head"], p["bg1"]) >= need and _contrast(p["head"], p["bg2"]) >= need
                and _contrast(p["accent"], p["bg1"]) >= 1.5):
            out.append(p)
        if len(out) == 6:
            break
    return out


# ------------------------------------------------------------------------------------------------ cards
def card_geom(r, box):
    shape, deco = r["card"].split("_")
    x0, y0, x1, y1 = box
    hgt = y1 - y0
    rad = {"round": 28, "pill": min(hgt // 2, 70), "soft": 12, "sharp": 0}[shape]
    return rad, deco


def card(img, box, fill, r, outline=None, glow=None):
    """an answer / question card on img (RGBA) with the recipe's shape and decoration"""
    from PIL import Image, ImageDraw, ImageFilter
    rad, deco = card_geom(r, box)
    x0, y0, x1, y1 = [int(v) for v in box]
    pad = 40
    edge = 9 if deco == "sticker" else 0       # sticker: a white edge round the card, like a cut-out sticker
    if deco in ("shadow", "sticker") or glow:
        sh = Image.new("RGBA", (x1 - x0 + 2 * pad, y1 - y0 + 2 * pad), (0, 0, 0, 0))
        ImageDraw.Draw(sh).rounded_rectangle((pad - edge, pad + 10 - edge, pad + x1 - x0 + edge, pad + y1 - y0 + 10 + edge),
                                             rad + edge, fill=glow or (0, 0, 0, 105))
        sh = sh.filter(ImageFilter.GaussianBlur(14))
        img.alpha_composite(sh, (x0 - pad, y0 - pad))
    d = ImageDraw.Draw(img)
    if edge:
        white = len(fill) >= 3 and min(fill[:3]) >= 240 and (len(fill) < 4 or fill[3] > 200)
        d.rounded_rectangle((x0 - edge, y0 - edge, x1 + edge, y1 + edge), rad + edge, fill=(255, 255, 255, 255),
                            outline=(170, 170, 180, 150) if white else None, width=2 if white else 0)
    ow = 0
    if deco == "outline":
        ow = 5
        outline = outline or hexrgb((r.get("_pal") or PALETTES[r["palette"]])["accent"])
    d.rounded_rectangle((x0, y0, x1, y1), rad, fill=fill, outline=outline, width=ow if outline else 0)


def label(img, k, box, r, letters, state, pal, filled=True):
    """the A/B/C/D (or 1-4) badge at the left of an answer card"""
    from PIL import ImageDraw
    d = ImageDraw.Draw(img)
    x0, y0, x1, y1 = box
    cy, s = (y0 + y1) / 2, min(84, (y1 - y0) - 24)
    cx = x0 + 22 + s / 2
    txt = str(k + 1) if r["label"] == "number" else letters[k]
    fill = hexrgb(pal["accent"])
    tcol = hexrgb(pal["atext"])
    if state == "good" and filled:
        fill, tcol = (255, 255, 255, 255), hexrgb(pal["good"])
    elif state == "good":
        fill, tcol = hexrgb(pal["good"]), hexrgb(pal["gtext"])
    elif state == "dim":
        fill = hexrgb(pal["accent"], 120)
    f = font(FONT_SETS["inter"][0] if r["fonts"] in FONTS_FOR["latin"] else FONT_SETS["montserrat"][0], int(s * 0.55))
    if r["label"] == "circle":
        d.ellipse((cx - s / 2, cy - s / 2, cx + s / 2, cy + s / 2), fill=fill)
    elif r["label"] in ("square", "number"):
        d.rounded_rectangle((cx - s / 2, cy - s / 2, cx + s / 2, cy + s / 2), 14, fill=fill)
    else:   # plain: a bold letter in the accent colour, no badge
        ink = pal["accent"] if _contrast(pal["accent"], pal["card"]) >= 3 else pal["ctext"]   # 17 Dec: yellow on white was faint
        tcol = (hexrgb(pal["gtext"]) if filled else hexrgb(pal["good"])) if state == "good" else \
            hexrgb(ink, 130 if state == "dim" else 255)
        f = font(FONT_SETS["inter"][0] if r["fonts"] in FONTS_FOR["latin"] else FONT_SETS["montserrat"][0], int(s * 0.7))
    d.text((cx, cy), txt, font=f, fill=tcol, anchor="mm")
    return x0 + 22 + s + 22


# ------------------------------------------------------------------------------------------------ timers
def timer_patch(kind, frac, secs_left, pal, size, pulse=1.0):
    """the countdown drawn at 2x and scaled down (smooth edges). frac = share of time left (1 -> 0)."""
    from PIL import Image, ImageDraw
    S = 2
    acc = hexrgb(pal["accent"])
    warn = (239, 68, 68, 255)
    col = acc if secs_left > 2 else warn
    track = (255, 255, 255, 70) if lum(pal["bg1"]) < 150 else (0, 0, 0, 50)
    if kind == "traffic":      # green -> yellow -> red bar with a knob on its edge; padded by h on every side
        w, h = size
        P = h
        im = Image.new("RGBA", ((w + 2 * P) * S, (h + 2 * P) * S), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        x0, y0, x1, y1 = P * S, P * S, (P + w) * S, (P + h) * S
        rim = 4 * S
        d.rounded_rectangle((x0 - rim, y0 - rim, x1 + rim, y1 + rim), (h * S) // 2 + rim, fill=(255, 255, 255, 255))
        d.rounded_rectangle((x0, y0, x1, y1), (h * S) // 2, fill=(40, 40, 52, 255))
        tc = (34, 197, 94, 255) if frac > 0.5 else (250, 204, 21, 255) if frac > 0.25 else (239, 68, 68, 255)
        xe = x0 + max(h * S, int(w * S * frac))
        if frac > 0:
            d.rounded_rectangle((x0, y0, xe, y1), (h * S) // 2, fill=tc)
        kr = int(h * S * 0.95)
        cy = (y0 + y1) // 2
        d.ellipse((xe - kr, cy - kr, xe + kr, cy + kr), fill=(255, 255, 255, 255), outline=tc, width=max(3, kr // 3))
        return im.resize(((w + 2 * P), (h + 2 * P)), Image.LANCZOS)
    if kind == "bar":
        w, h = size
        im = Image.new("RGBA", (w * S, h * S), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle((0, 0, w * S - 1, h * S - 1), h * S // 2, fill=track)
        if frac > 0:
            d.rounded_rectangle((0, 0, max(h * S, int(w * S * frac)), h * S - 1), h * S // 2, fill=col)
        return im.resize((w, h), Image.LANCZOS)
    n = size[0]
    im = Image.new("RGBA", (n * S, n * S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    c, rr = n * S / 2, n * S / 2 - 6 * S
    disc = (15, 15, 30, 215) if lum(pal["bg1"]) < 150 else (255, 255, 255, 235)
    numcol = (255, 255, 255, 255) if lum(pal["bg1"]) < 150 else (30, 30, 40, 255)
    f = font(("Inter.ttf", "Black"), int(n * S * 0.42 * pulse))
    if kind == "ring":
        d.ellipse((c - rr, c - rr, c + rr, c + rr), fill=disc)
        d.arc((c - rr, c - rr, c + rr, c + rr), 0, 360, fill=track, width=12 * S)
        if frac > 0:
            d.arc((c - rr, c - rr, c + rr, c + rr), -90, -90 + 360 * frac, fill=col, width=12 * S)
    elif kind == "pie":
        d.ellipse((c - rr, c - rr, c + rr, c + rr), fill=disc)
        if frac > 0:
            d.pieslice((c - rr + 10 * S, c - rr + 10 * S, c + rr - 10 * S, c + rr - 10 * S), -90, -90 + 360 * frac,
                       fill=col[:3] + (150,))
    elif kind == "segments":
        d.ellipse((c - rr, c - rr, c + rr, c + rr), fill=disc)
        segs = 12
        on = math.ceil(frac * segs)
        for k in range(segs):
            a0 = -90 + k * 30 + 4
            d.arc((c - rr, c - rr, c + rr, c + rr), a0, a0 + 22, fill=col if k < on else track, width=14 * S)
    elif kind == "dots":
        d.ellipse((c - rr, c - rr, c + rr, c + rr), fill=disc)
        tot = 10
        on = math.ceil(frac * tot)
        for k in range(tot):
            ang = math.radians(-90 + k * 36)
            x, y = c + rr * 0.78 * math.cos(ang), c + rr * 0.78 * math.sin(ang)
            q = rr * 0.12
            d.ellipse((x - q, y - q, x + q, y + q), fill=col if k < on else track)
        f = font(("Inter.ttf", "Black"), int(n * S * 0.36 * pulse))
        d.text((c, c), str(secs_left), font=f, fill=numcol, anchor="mm")
        return im.resize((n, n), Image.LANCZOS)
    elif kind == "number":
        f = font(("Inter.ttf", "Black"), int(n * S * 0.56 * pulse))
        d.ellipse((c - rr, c - rr, c + rr, c + rr), fill=col[:3] + (235,))
        d.text((c, c), str(secs_left), font=f, fill=(255, 255, 255, 255), anchor="mm")
        return im.resize((n, n), Image.LANCZOS)
    d.text((c, c), str(secs_left), font=f, fill=numcol, anchor="mm")
    return im.resize((n, n), Image.LANCZOS)


# ------------------------------------------------------------------------------------------------ sound
def _tone(f, dur, amp, decay, partials=((1, 1.0),)):
    import numpy as np
    t = np.arange(int(dur * SR)) / SR
    y = np.zeros_like(t)
    for m, w in partials:
        y += w * np.sin(2 * np.pi * f * m * t)
    return (amp * y * np.exp(-t * decay)).astype(np.float32)


def _noise(dur, amp, decay, seed=1):
    import numpy as np
    n = int(dur * SR)
    y = np.random.default_rng(seed).standard_normal(n).astype(np.float32)
    y = np.convolve(y, np.ones(6) / 6, mode="same")
    return (amp * y * np.exp(-np.arange(n) / SR * decay)).astype(np.float32)


def _add(*ys):
    import numpy as np
    out = np.zeros(max(len(y) for y in ys), np.float32)
    for y in ys:
        out[:len(y)] += y
    return out


def tick(kind, urgent=False):
    p = 1.35 if urgent else 1.0
    if kind == "wood":
        return _add(_tone(820 * p, 0.06, 0.40, 70, ((1, 1), (2.7, 0.3))), _noise(0.03, 0.08, 120))
    if kind == "click":
        return _add(_tone(2100 * p, 0.025, 0.30, 180), _noise(0.015, 0.12, 300))
    if kind == "beep":
        return _tone(1000 * p, 0.07, 0.22, 25, ((1, 1), (3, 0.15)))
    return _tone(620 * p, 0.05, 0.30, 55)


def chime(kind):
    import numpy as np
    if kind == "bell":
        return _add(_tone(1046.5, 1.1, 0.24, 3.5, ((1, 1), (2.76, 0.4), (5.4, 0.2))), _tone(1568, 1.1, 0.14, 4))
    if kind == "marimba":
        a = _tone(784, 0.5, 0.3, 9, ((1, 1), (4, 0.25)))
        b = _tone(1175, 0.7, 0.3, 7, ((1, 1), (4, 0.25)))
        out = np.zeros(int(0.85 * SR), np.float32)
        out[:len(a)] += a
        o = int(0.11 * SR)
        out[o:o + len(b)] += b[:len(out) - o]
        return out
    out = np.zeros(int(0.9 * SR), np.float32)
    for k, f in enumerate((659.3, 830.6, 987.8)):
        n = _tone(f, 0.6, 0.22, 6, ((1, 1), (2, 0.3)))
        o = int(k * 0.08 * SR)
        out[o:o + len(n)] += n[:len(out) - o]
    return out


def whoosh():
    import numpy as np
    n = int(0.35 * SR)
    y = np.random.default_rng(3).standard_normal(n).astype(np.float32)
    k = np.ones(24) / 24
    y = np.convolve(y, k, mode="same")
    env = np.sin(np.linspace(0, math.pi, n)) ** 2
    return (0.10 * y * env).astype(np.float32)


def pop():
    return _tone(520, 0.07, 0.14, 40, ((1, 1), (2, 0.2)))


MUSIC = {   # bpm range, instrument, hat?, scale
    "pluck": dict(bpm=(100, 118), inst="pluck", hat=True),
    "mallet": dict(bpm=(96, 112), inst="mallet", hat=False),
    "keys": dict(bpm=(88, 104), inst="keys", hat=True),
    "lofi": dict(bpm=(76, 88), inst="keys", hat=True, lofi=True),
    "bounce": dict(bpm=(108, 124), inst="stab", hat=True),
}
PROGS = [[0, 5, 3, 4], [0, 4, 5, 3], [5, 3, 0, 4], [0, 3, 4, 4], [0, 5, 1, 4], [3, 4, 0, 5]]
MAJOR = [0, 2, 4, 5, 7, 9, 11]


def music(kind, seed, seconds):
    """light, bright quiz music made new for every video (never the same loop twice): 4 different 8-bar sections
    in a random key, tempo and chord order, played in turn for the whole video."""
    import numpy as np
    rnd = random.Random(seed)
    cfg = MUSIC[kind]
    bpm = rnd.uniform(*cfg["bpm"])
    beat = 60 / bpm
    root = 48 + rnd.randrange(0, 8)
    hz = lambda m: 440 * 2 ** ((m - 69) / 12)

    def chord(deg):
        return [root + MAJOR[(deg + k) % 7] + 12 * ((deg + k) // 7) for k in (0, 2, 4)]

    def inst(f, dur):
        if cfg["inst"] == "pluck":
            return _tone(f, dur, 0.13, 6.5, ((1, 1), (2, 0.45), (3, 0.2)))
        if cfg["inst"] == "mallet":
            return _tone(f, dur, 0.14, 5.0, ((1, 1), (4, 0.3), (10, 0.05)))
        if cfg["inst"] == "stab":
            return _tone(f, dur, 0.10, 9.0, ((1, 1), (2, 0.5), (3, 0.35), (4, 0.2)))
        t = np.arange(int(dur * SR)) / SR      # keys: soft electric piano with a little tremolo
        y = _tone(f, dur, 0.10, 2.6, ((1, 1), (2, 0.25)))
        return y * (1 + 0.15 * np.sin(2 * np.pi * 5 * t[:len(y)])).astype(np.float32)

    sections = []
    for s in range(4):
        prog = rnd.choice(PROGS)
        pattern = rnd.choice([[0, 1, 2, 1], [0, 2, 1, 2], [0, 1, 2, 0], [2, 1, 0, 1]])
        bars = 8
        n = int(bars * 4 * beat * SR) + SR
        sec = np.zeros(n, np.float32)
        for bar in range(bars):
            ch = chord(prog[bar % 4])
            for e in range(8):     # eighth notes
                t0 = (bar * 4 + e / 2) * beat
                if cfg["inst"] == "keys" and e % 4 != 0:
                    continue
                if cfg["inst"] == "stab" and e % 2 == 0:
                    continue
                notes = ch if cfg["inst"] in ("keys",) else [ch[pattern[e % 4]] + 12]
                for m in notes:
                    y = inst(hz(m + (12 if cfg["inst"] != "keys" else 0)), beat * (2 if cfg["inst"] == "keys" else 0.9))
                    o = int(t0 * SR)
                    sec[o:o + len(y)] += y[:n - o]
            for q in range(4):      # bass on every beat
                y = _tone(hz(ch[0] - 12), beat * 0.9, 0.16, 4, ((1, 1), (2, 0.3)))
                o = int((bar * 4 + q) * beat * SR)
                sec[o:o + len(y)] += y[:n - o]
            if cfg["hat"]:
                for e in range(8):
                    if e % 2 == 1:
                        y = _noise(0.04, 0.035, 90, seed=bar * 8 + e)
                        o = int((bar * 4 + e / 2) * beat * SR)
                        sec[o:o + len(y)] += y[:n - o]
        sec = sec[:int(bars * 4 * beat * SR)]
        if cfg.get("lofi"):
            sec = np.convolve(sec, np.ones(5) / 5, mode="same").astype(np.float32)
            sec += _noise(len(sec) / SR, 0.006, 0, seed=s)[:len(sec)]
        sections.append(sec)
    total = int(seconds * SR)
    out = np.zeros(total, np.float32)
    o, k = 0, 0
    while o < total:
        sec = sections[[0, 1, 0, 2, 0, 3][k % 6]]
        e = min(total, o + len(sec))
        out[o:e] += sec[:e - o]
        o, k = e, k + 1
    fade = int(2 * SR)
    out[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
    peak = float(np.abs(out).max()) or 1.0
    return (out / peak * 0.9).astype(np.float32)


# ------------------------------------------------------------------------------------------------ light effects
def _sprite(radius, rgb, alpha, blur):
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter
    pad = int(blur * 3) + 2
    n = int(radius * 2 + pad * 2)
    im = Image.new("RGBA", (n, n), rgb + (0,))
    ImageDraw.Draw(im).ellipse((pad, pad, n - pad, n - pad), fill=rgb + (alpha,))
    if blur:
        im = im.filter(ImageFilter.GaussianBlur(blur))
    return np.asarray(im)


class Ambient:
    """slow soft things moving in the background only (never over a card, text, picture or timer)"""

    def __init__(self, kind, seed, pal):
        self.kind = kind
        rnd = random.Random(seed)
        dark = lum(pal["bg1"]) < 150
        ink = (255, 255, 255) if dark else (40, 30, 60)
        acc = hexrgb(pal["accent"])[:3]
        self.items = []
        if kind == "particles":
            for _ in range(46):
                r = rnd.uniform(2, 5)
                self.items.append(dict(x=rnd.uniform(0, W), y=rnd.uniform(0, H), vx=rnd.uniform(-14, 14), vy=rnd.uniform(-18, -6),
                                       sp=_sprite(r, ink, rnd.randrange(70, 140), 1), tw=0))
        elif kind == "bokeh":
            for _ in range(13):
                r = rnd.uniform(28, 78)
                self.items.append(dict(x=rnd.uniform(0, W), y=rnd.uniform(0, H), vx=rnd.uniform(-9, 9), vy=rnd.uniform(-7, 7),
                                       sp=_sprite(r, rnd.choice([ink, acc]), rnd.randrange(22, 44), r / 4), tw=0))
        elif kind == "twinkle":
            for _ in range(70):
                r = rnd.uniform(1.5, 3.5)
                self.items.append(dict(x=rnd.uniform(0, W), y=rnd.uniform(0, H), vx=0, vy=0,
                                       sp=_sprite(r, ink, 200, 0.8), tw=rnd.uniform(0.4, 1.1), ph=rnd.uniform(0, 6.3)))
        elif kind == "snow":       # a light snowfall: small, faint flakes, behind the cards only
            flake = (255, 255, 255) if dark else (150, 162, 188)
            for _ in range(rnd.randint(30, 44)):
                r = rnd.uniform(1.8, 4.6)
                fall = rnd.uniform(22, 55) * (0.75 + 0.5 * (r - 1.8) / 2.8)      # bigger flakes fall a bit faster
                self.items.append(dict(x=rnd.uniform(0, W), y=rnd.uniform(0, H), vx=rnd.uniform(-6, 6), vy=fall,
                                       sp=_sprite(r, flake, rnd.randrange(80, 150), 1.1), tw=0, wob=rnd.uniform(0, 6.3)))
        elif kind == "rise":
            for _ in range(32):
                r = rnd.uniform(3, 9)
                self.items.append(dict(x=rnd.uniform(0, W), y=rnd.uniform(0, H), vx=rnd.uniform(-4, 4), vy=rnd.uniform(-38, -18),
                                       sp=_sprite(r, ink, rnd.randrange(40, 90), 1.5), tw=0, wob=rnd.uniform(0, 6.3)))

    def draw(self, frame, t, mask):
        import numpy as np
        for it in self.items:
            sp = it["sp"]
            h, w = sp.shape[:2]
            x = (it["x"] + it["vx"] * t) % (W + w) - w
            y = (it["y"] + it["vy"] * t) % (H + h) - h
            if "wob" in it:
                x += 14 * math.sin(t * 0.8 + it["wob"])
            a = 1.0
            if it["tw"]:
                a = 0.25 + 0.75 * (0.5 + 0.5 * math.sin(t * it["tw"] * 2 * math.pi + it["ph"]))
            blit_masked(frame, sp, x, y, a, mask)


def blit_masked(frame, patch, x, y, alpha, mask):
    import numpy as np
    ph, pw = patch.shape[:2]
    x, y = int(x), int(y)
    fx0, fy0, fx1, fy1 = max(0, x), max(0, y), min(W, x + pw), min(H, y + ph)
    if fx1 <= fx0 or fy1 <= fy0:
        return
    p = patch[fy0 - y:fy1 - y, fx0 - x:fx1 - x]
    a = p[..., 3].astype(np.float32) * (alpha / 255.0)
    if mask is not None:
        a = a * mask[fy0:fy1, fx0:fx1]
    if not a.any():
        return
    a = a[..., None]
    reg = frame[fy0:fy1, fx0:fx1].astype(np.float32)
    frame[fy0:fy1, fx0:fx1] = (reg + (p[..., :3].astype(np.float32) - reg) * a).astype(np.uint8)


class Burst:
    """a short celebration on the right answer: sparkle stars, falling confetti, or a ring opening out (0.9 s)"""

    def __init__(self, kind, box, pal, seed):
        import numpy as np
        from PIL import Image, ImageDraw
        self.kind, self.box = kind, box
        rnd = random.Random(seed)
        x0, y0, x1, y1 = box
        self.cx, self.cy = (x0 + x1) / 2, (y0 + y1) / 2
        cols = [hexrgb(pal["accent"])[:3], hexrgb(pal["good"])[:3], (255, 255, 255)]
        self.parts = []
        if kind == "sparkle":
            for k in range(12):
                ang = 2 * math.pi * k / 12 + rnd.uniform(-0.2, 0.2)
                s = rnd.randrange(14, 26)
                im = Image.new("RGBA", (s * 2, s * 2), (0, 0, 0, 0))
                d = ImageDraw.Draw(im)
                c = rnd.choice(cols)
                d.polygon([(s, 0), (s * 1.2, s * 0.8), (s * 2, s), (s * 1.2, s * 1.2), (s, s * 2), (s * 0.8, s * 1.2), (0, s),
                           (s * 0.8, s * 0.8)], fill=c + (235,))
                self.parts.append(dict(sp=np.asarray(im), ang=ang, dist=rnd.uniform(120, 220),
                                       sx=(x1 - x0) / 2, sy=(y1 - y0) / 2))
        elif kind == "confetti":
            for _ in range(34):
                w_, h_ = rnd.randrange(8, 14), rnd.randrange(14, 22)
                im = Image.new("RGBA", (w_, h_), rnd.choice(cols) + (235,))
                im = im.rotate(rnd.uniform(0, 180), expand=True)
                self.parts.append(dict(sp=np.asarray(im), x=rnd.uniform(x0, x1), vy0=rnd.uniform(-260, -120),
                                       vx=rnd.uniform(-120, 120)))
            self.y0 = y0
        elif kind == "ring":
            self.col = hexrgb(pal["good"])[:3]

    def draw(self, frame, t):
        import numpy as np
        from PIL import Image, ImageDraw
        if t < 0 or t > 0.9 or self.kind == "none":
            return
        fade = 1 - max(0.0, (t - 0.5) / 0.4)
        if self.kind == "sparkle":
            e = 1 - (1 - min(1, t / 0.6)) ** 3
            for p in self.parts:
                x = self.cx + math.cos(p["ang"]) * (p["sx"] * 0.9 + p["dist"] * e) - p["sp"].shape[1] / 2
                y = self.cy + math.sin(p["ang"]) * (p["sy"] * 0.9 + p["dist"] * 0.45 * e) - p["sp"].shape[0] / 2
                blit_masked(frame, p["sp"], x, y, fade, None)
        elif self.kind == "confetti":
            for p in self.parts:
                x = p["x"] + p["vx"] * t
                y = self.y0 + p["vy0"] * t + 0.5 * 900 * t * t
                blit_masked(frame, p["sp"], x, y, fade, None)
        elif self.kind == "ring":
            x0, y0, x1, y1 = self.box
            g = 10 + 70 * (1 - (1 - min(1, t / 0.7)) ** 2)
            w_, h_ = int(x1 - x0 + 2 * g + 20), int(y1 - y0 + 2 * g + 20)
            im = Image.new("RGBA", (w_, h_), (0, 0, 0, 0))
            ImageDraw.Draw(im).rounded_rectangle((10, 10, w_ - 10, h_ - 10), int(30 + g / 2), outline=self.col + (int(200 * fade),),
                                                 width=6)
            blit_masked(frame, np.asarray(im), x0 - g - 10, y0 - g - 10, 1.0, None)
