"""v6.7 (30 Dec 2026, Arjun): grade + caption pools for the Louise Hay channel styles.
Grades use channel gains + curves (colorbalance measured as a no-op). Captions: white words, black outline + drop
shadow, ONLY the spoken word in one colour; font and colour change video to video."""
import random

def mix(r=1.0, g=1.0, b=1.0, curves=""):
    s = f"colorchannelmixer=rr={r}:gg={g}:bb={b}"
    return s + ("," + curves if curves else "")

G = [  # name, contrast, brightness, saturation, gamma, sepia, extra (channel gains + split-tone curves)
 ("golden_warm", 1.05, 0.0, 1.12, 1.0, 0, mix(1.10, 1.02, 0.84)),
 ("teal_cool", 1.05, 0.0, 1.05, 1.0, 0, mix(0.86, 1.0, 1.10, "curves=r='0/0 0.5/0.45 1/0.95':b='0/0.05 0.5/0.55 1/1'")),
 ("rose_pink", 1.03, 0.01, 1.08, 1.0, 0, mix(1.10, 0.92, 1.02)),
 ("mint_green", 1.03, 0.01, 1.08, 1.0, 0, mix(0.92, 1.08, 0.95)),
 ("amber_sunset", 1.07, 0.0, 1.18, 1.0, 0, mix(1.14, 0.98, 0.76, "curves=r='0/0.04 1/1'")),
 ("lavender", 1.03, 0.01, 1.05, 1.0, 0, mix(1.03, 0.90, 1.12)),
 ("sea_aqua", 1.04, 0.0, 1.10, 1.0, 0, mix(0.84, 1.04, 1.06)),
 ("peach_light", 1.0, 0.03, 1.06, 1.0, 0, mix(1.08, 1.0, 0.90, "curves=all='0/0.04 1/1'")),
 ("vivid_nature", 1.10, 0.0, 1.35, 1.0, 0, mix(1.0, 1.04, 0.96)),
 ("sky_blue", 1.03, 0.02, 1.06, 1.0, 0, mix(0.92, 0.98, 1.14)),
 ("honey_film", 1.04, 0.0, 1.05, 1.0, 0.22, mix(1.04, 1.0, 0.92)),
 ("forest_deep", 1.08, -0.03, 1.10, 1.0, 0, mix(0.88, 1.08, 0.86)),
 ("magenta_dream", 1.04, 0.0, 1.10, 1.0, 0, mix(1.15, 0.85, 1.05)),
 ("citrus", 1.05, 0.01, 1.15, 1.0, 0, mix(1.04, 1.08, 0.78)),
 ("ice_cool", 1.02, 0.03, 0.68, 1.0, 0, mix(0.86, 1.03, 1.10, "curves=all='0/0.03 1/1'")),
 # dull / dark / moody ones ("halka maduro, dark")
 ("dark_moody", 1.12, -0.07, 0.78, 0.92, 0, mix(0.96, 0.98, 1.04)),
 ("faded_matte", 0.86, 0.02, 0.72, 1.0, 0, mix(1.0, 1.0, 0.96, "curves=all='0/0.10 1/0.92'")),
 ("night_blue", 1.06, -0.06, 0.70, 1.0, 0, mix(0.82, 0.94, 1.18)),
 ("dusk_brown", 1.06, -0.05, 0.80, 1.0, 0.30, ""),
 ("grey_calm", 0.95, -0.02, 0.50, 1.0, 0, "curves=all='0/0.05 1/0.95'"),
 ("deep_teal_dark", 1.15, -0.08, 0.85, 1.0, 0, mix(0.82, 1.02, 1.06)),
 ("smoky_rose", 1.0, -0.04, 0.70, 1.0, 0, mix(1.08, 0.94, 0.98, "curves=all='0/0.06 1/0.94'")),
 ("low_key_warm", 1.18, -0.09, 0.90, 0.90, 0, mix(1.10, 0.98, 0.84)),
 ("olive_film", 0.95, 0.0, 0.75, 1.0, 0, mix(1.0, 1.06, 0.82, "curves=all='0/0.07 1/0.96'")),
]

def grades(names=None):
    out = []
    for n, c, b, s, gm, sp, ex in G:
        if names and n not in names:
            continue
        out.append({"name": n, "contrast": c, "brightness": b, "saturation": s, "gamma": gm, "sepia": sp, "extra": ex})
    return out

FONTS_EN = [("LilitaOne-Regular.ttf", None), ("TitanOne-Regular.ttf", None), ("LuckiestGuy-Regular.ttf", None),
 ("Fredoka.ttf", "Bold"), ("Rubik.ttf", "Black"), ("Nunito.ttf", "Black"), ("Montserrat.ttf", "Black"),
 ("ArchivoBlack-Regular.ttf", None), ("Anton-Regular.ttf", None), ("Grandstander-ExtraBold.ttf", None),
 ("BalsamiqSans-Bold.ttf", None), ("RobotoCondensed-ExtraBold.ttf", None), ("BebasNeue-Regular.ttf", None),
 ("Oswald.ttf", "Bold"), ("DMSerifDisplay-Regular.ttf", None)]
FONTS_HI = [("Baloo2.ttf", "ExtraBold"), ("Mukta-ExtraBold.ttf", None), ("Khand-Bold.ttf", None), ("YatraOne-Regular.ttf", None),
 ("Poppins-Black.ttf", None), ("Hind-Bold.ttf", None), ("RozhaOne-Regular.ttf", None), ("Teko.ttf", "Bold"), ("Kalam-Bold.ttf", None)]
HL = ["#FFE500", "#A6FF00", "#00E5FF", "#FF9F1C", "#FF3EA5", "#2BFF88", "#FFC300", "#4FC3FF", "#FF5A4D", "#C08BFF"]


def font_size(fn, wt, lang):
    """same visual text height for every font: x-height 62px (Latin) or Devanagari body 84px at 1080p"""
    import gfx
    f = gfx.font(fn, 100, wt)
    if lang == "hi":
        b = f.getbbox("नमस्ते")
        return int(100 * 84 / max(1, b[3] - b[1]))
    b = f.getbbox("x")
    return int(100 * 62 / max(1, b[3] - b[1]))


def caption_sets(fonts, colours=None, positions=("center", "bottom"), seed=1, tag="C", lang="en"):
    fonts = [(fn, wt, font_size(fn, wt, lang)) for fn, wt in fonts]
    colours = colours or HL
    rnd = random.Random(seed)
    combos = [(f, c) for f in fonts for c in colours]
    rnd.shuffle(combos)
    # no font and no colour twice in a row
    order, left = [], combos[:]
    while left:
        for i, (f, c) in enumerate(left):
            if not order or (f != order[-1][0] and c != order[-1][1]):
                order.append(left.pop(i)); break
        else:
            order.append(left.pop(0))
    out = []
    for k, ((fn, wt, sz), col) in enumerate(order, 1):
        r = random.Random(seed * 1000 + k)
        out.append({
            "name": f"{tag}{k:03d}", "label": f"{tag}{k:03d} {fn.split('.')[0]} {col}",
            "font": fn, "weight": wt, "size": sz, "uppercase": lang != "hi" and (fn.startswith(("Anton", "Luckiest", "Oswald", "Bebas")) or r.random() < 0.15),
            "color": "#FFFFFF", "hl_color": col, "hl_colors": None, "hl_per_word": False, "hl_trail": False,
            "hl_box": None, "dim_future": False, "box": None,
            "stroke": r.choice([7, 8, 9]), "stroke_color": "#000000",
            "soft_shadow": {"blur": r.choice([1.5, 2, 3]), "alpha": 1.0, "offset": r.choice([[5, 7], [6, 8], [4, 6], [0, 8]]), "spread": 7},
            "max_words": r.choice([3, 4, 4]), "box_w": 0.8, "pos": positions[k % len(positions)],
        })
    return out


def typewriter_sets(seed, tag="T", n=6):
    """the typewriter caption on a torn black bar (Arjun's 4th example): white Courier, no highlight"""
    r = random.Random(seed * 3 + 1)
    out = []
    for k in range(1, n + 1):
        out.append({"name": f"{tag}{k:02d}", "label": f"{tag}{k:02d} typewriter bar", "font": "CourierPrime-Bold.ttf", "weight": None,
                    "size": r.choice([44, 46, 48]), "uppercase": False, "color": "#FFFFFF", "hl_color": "#FFFFFF",
                    "hl_colors": None, "hl_per_word": False, "hl_trail": False, "hl_box": None, "dim_future": False,
                    "box": {"shape": "banner", "color": "#000000", "alpha": round(r.uniform(0.78, 0.9), 2), "tooth": r.choice([18, 22, 26]),
                            "teeth": r.choice([2, 3, 4]), "padx": 34, "pady": 10, "extend": r.choice([40, 80, 120])},
                    "stroke": 0, "stroke_color": "#000000", "soft_shadow": None, "max_words": r.choice([7, 8, 9]), "box_w": 0.82,
                    "pos": "bottom"})
    return out
