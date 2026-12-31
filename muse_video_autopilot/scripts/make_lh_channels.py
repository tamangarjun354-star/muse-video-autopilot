"""v6.7 (30 Dec 2026, Arjun): one Muse style per Louise Hay channel, moved over from Arjun Software
(Ambient presets + Studio templates). Every channel is built on lh_ambient (same footage rules, inserts, bans)
but gets its OWN fonts, highlight colours, caption place, pace, effects and logo, so no two channels look alike.

    python3 scripts/make_lh_channels.py          # rewrites styles/<channel>.json
"""
import copy
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lh_looks as L  # noqa: E402
import amb_bridge as A  # noqa: E402
sys.path.insert(0, str(HERE))

STYLES = HERE.parent / "styles"
EN, HI = L.FONTS_EN, L.FONTS_HI

DARK = ["dark_moody", "faded_matte", "night_blue", "dusk_brown", "grey_calm", "deep_teal_dark", "smoky_rose",
        "low_key_warm", "olive_film"]

# from Arjun Software: Ambient preset + Studio template of each channel (read from his PC 30 Dec 2026)
CHANNELS = {
    "ipa_300": dict(tints=[(255, 236, 190), (255, 246, 222), (255, 226, 170)],   # soft gold / cream
        label="Inner Peace Awakening (300 wala) - English, 4h sleep",
        was="Ambient '300 wala' + Studio 1970cf11", lang="en", logo="ipa_300.png",
        fonts=[EN[0], EN[1], EN[5]], colours=["#FFE500", "#00E5FF", "#FF9F1C", "#C08BFF", "#2BFF88", "#FF3EA5"],
        positions=("center", "bottom"), pace=dict(target=3.0, min=1.0, max_plain=5.0, rhythm=[0.35, 0.5, 0.7, 0.9, 1.1, 1.35, 1.6, 1.75]),   # Arjun 31 Dec: random 1-5 s cuts
        overlays=["petals", "snow", "flow", "bokeh", "sparkle", "pollen"], overlay_strength=[0.85, 1.0],
        texture_vignette=0.5, grades=None),
    "hays_healing": dict(tints=[(255, 206, 222), (255, 222, 232), (246, 196, 214)],   # rose pink
        label="Hay's Healing - English", was="Ambient 'Hay's Healing' + Studio ab7ae8eb", lang="en", logo="hays_healing.png",
        fonts=[EN[3], EN[6], EN[10]], colours=["#A6FF00", "#FFC300", "#4FC3FF", "#FF5A4D", "#FFE500", "#C08BFF"],
        positions=("bottom",), pace=dict(target=6.0, min=3.5, max_plain=11.0),
        overlays=["petals", "flow", "bokeh", "pollen", "sparkle"], overlay_strength=[0.8, 1.0],
        texture_vignette=0.5, grades=None),
    "hays_mind": dict(tints=[(200, 236, 255), (214, 246, 255), (190, 226, 250)],   # ice blue
        label="Hay's Mind (LH-06) - English POV", was="Ambient 'only for hay's mind' + Studio 70525552", lang="en", logo=None,
        fonts=[EN[2], EN[4], EN[7]], colours=["#FF3EA5", "#00E5FF", "#FFE500", "#2BFF88", "#FF9F1C", "#4FC3FF"],
        positions=("center",), pace=dict(target=5.0, min=2.8, max_plain=9.0),
        overlays=["flow", "bokeh", "sparkle", "snow", "petals"], overlay_strength=[0.85, 1.0],
        texture_vignette=0.5, grades=None),
    "safe_nights": dict(tints=[(218, 208, 255), (204, 214, 255), (232, 224, 255)],   # moonlight lavender
        label="Hay's Safe Nights (LH-05) - English, 4h sleep", was="Ambient 'Hay's Safe Nights' + Studio 1924390a", lang="en",
        logo=None, fonts=[EN[9], EN[11], EN[13]], colours=["#FFC300", "#C08BFF", "#4FC3FF", "#FF9F1C", "#A6FF00"],
        positions=("bottom",), pace=dict(target=8.5, min=5.0, max_plain=14.0),
        overlays=["snow", "bokeh", "sparkle", "pollen"], overlay_strength=[0.55, 0.75],   # his Safe Nights rule: lighter fx
        texture_vignette=0.25,
        grades=["dark_moody", "night_blue", "deep_teal_dark", "low_key_warm", "dusk_brown", "smoky_rose", "grey_calm",
                "faded_matte", "olive_film", "lavender", "sky_blue", "ice_cool", "teal_cool", "honey_film", "golden_warm"]),
    "sacred_wisdom": dict(tints=[(255, 214, 160), (255, 200, 140), (255, 228, 186)],   # warm amber
        label="Sacred Wisdom - English", was="Ambient 'After Back' + Studio 4d71515b", lang="en", logo="sacred_wisdom.png",
        fonts=[EN[8], EN[12], EN[14]], colours=["#FFE500", "#FF5A4D", "#2BFF88", "#00E5FF", "#FF3EA5", "#FFC300"],
        positions=("center", "bottom"), pace=dict(target=5.5, min=3.0, max_plain=10.0),
        overlays=["petals", "snow", "flow", "bokeh", "sparkle", "pollen"], overlay_strength=[0.85, 1.0],
        texture_vignette=0.5, grades=None),
    "hays_universe": dict(tints=None,
        label="Hay's Universe - English", was="new in Muse (30 Dec 2026)", lang="en", logo=None,
        fonts=[("PaytoneOne-Regular.ttf", None), ("Righteous-Regular.ttf", None), ("Lexend.ttf", "Black")],
        colours=["#FFE500", "#4FC3FF", "#FF9F1C", "#C08BFF", "#2BFF88", "#FF5A4D"],
        positions=("center", "bottom"), pace=dict(target=6.0, min=3.5, max_plain=11.0),
        overlays=None, overlay_strength=None, texture_vignette=0.4, grades=None),
    "hays_sleep_healing": dict(tints=None,
        label="Hay's Sleep Healing - English, sleep", was="new in Muse (30 Dec 2026)", lang="en", logo=None,
        fonts=[("ConcertOne-Regular.ttf", None), ("Sniglet-ExtraBold.ttf", None), ("WorkSans.ttf", "Black")],
        colours=["#C08BFF", "#4FC3FF", "#FFC300", "#A6FF00", "#FF9F1C"],
        positions=("bottom",), pace=dict(target=8.0, min=5.0, max_plain=13.0),
        overlays=None, overlay_strength=None, texture_vignette=0.3, grades=None),
    "ethereal": dict(tints=None,
        label="Ethereal channel - English", was="new in Muse (30 Dec 2026)", lang="en", logo=None,
        fonts=[("AlfaSlabOne-Regular.ttf", None), ("FugazOne-Regular.ttf", None), ("PassionOne-Bold.ttf", None)],
        colours=["#00E5FF", "#FF3EA5", "#FFE500", "#2BFF88", "#C08BFF", "#FF9F1C"],
        positions=("center",), pace=dict(target=5.5, min=3.0, max_plain=10.0),
        overlays=None, overlay_strength=None, texture_vignette=0.45, grades=None),
    "healing_space": dict(tints=None,
        label="Healing Space - English", was="new in Muse (30 Dec 2026)", lang="en", logo=None,
        fonts=[("ChangaOne-Regular.ttf", None), ("RussoOne-Regular.ttf", None), ("BowlbyOne-Regular.ttf", None)],
        colours=["#2BFF88", "#FFC300", "#4FC3FF", "#FF5A4D", "#A6FF00", "#FF3EA5"],
        positions=("bottom", "center"), pace=dict(target=6.5, min=3.5, max_plain=12.0),
        overlays=None, overlay_strength=None, texture_vignette=0.35, grades=None),
    "lh_hindi_1": dict(tints=[(255, 210, 170), (255, 196, 150), (255, 224, 190)],   # saffron peach
        label="LH Hindi 1 - Louise Hay Hindi", was="Ambient 'lh hindi 1' + Studio d4e09161", lang="hi", logo=None,
        fonts=[HI[0], HI[1], HI[2], HI[3]], colours=["#FFE500", "#2BFF88", "#FF9F1C", "#00E5FF", "#FF3EA5"],
        positions=("bottom",), pace=dict(target=5.2, min=2.8, max_plain=9.0),
        overlays=["petals", "flow", "bokeh", "pollen"], overlay_strength=[0.8, 0.95],
        texture_vignette=0.25, grades=None),
    "lh_hindi_2": dict(tints=[(210, 255, 226), (226, 255, 236), (196, 246, 216)],   # mint
        label="LH Hindi 2 - Man Ki Shakti", was="Ambient 'lh hindi 2' + Studio 6079d561", lang="hi", logo=None,
        fonts=[HI[4], HI[5], HI[6], HI[7], HI[8]], colours=["#A6FF00", "#FFC300", "#4FC3FF", "#C08BFF", "#FF5A4D"],
        positions=("center",), pace=dict(target=6.5, min=3.5, max_plain=11.0),
        overlays=["snow", "sparkle", "bokeh", "flow"], overlay_strength=[0.8, 0.95],
        texture_vignette=0.35, grades=None),
}


# v6.8: each channel owns one of amb_bridge.SLOTS (100): its Ambient effects and colour looks belong to it alone.
# New channels take the next free slot; never reuse a slot.
SLOT = {"ipa_300": 0, "hays_healing": 1, "hays_mind": 2, "safe_nights": 3, "sacred_wisdom": 4, "lh_hindi_1": 5, "lh_hindi_2": 6,
        "hays_universe": 7, "hays_sleep_healing": 8, "ethereal": 9, "healing_space": 10}
# from his Ambient presets (render.fx_strength = effect peak opacity, effect_mix = effects per video, vignette)
AMB = {"ipa_300": (0.55, 2, 0.5), "hays_healing": (0.55, 2, 0.5), "hays_mind": (0.55, 2, 0.5), "safe_nights": (0.10, 1, 0.25),
       "sacred_wisdom": (0.55, 2, 0.5), "lh_hindi_1": (0.26, 2, 0.25), "lh_hindi_2": (0.26, 2, 0.35),
       # no Ambient preset of their own yet: values in the range of his presets, change when he says
       "hays_universe": (0.45, 2, 0.4), "hays_sleep_healing": (0.15, 1, 0.3), "ethereal": (0.5, 2, 0.45),
       "healing_space": (0.4, 2, 0.35)}
BRIGHT_FAMS = [f for f in A.looklib.TONES if f not in ("Sepia", "Noir Soft", "Vintage Film")]   # bright + some dull / dark
NIGHT_FAMS = A.looklib.DARK_FAMILIES + ["Lavender", "Blue Shadows", "Film"]
# the Ambient colour layer (tint_colors): every channel its own six colours
TINTS = {"ipa_300": ["#FFC24D", "#FF7A3B", "#2FC7C7", "#B56BFF", "#FF3B3B", "#36D97A"],
         "hays_healing": ["#FF8FB1", "#FFD166", "#06D6A0", "#118AB2", "#EF476F", "#F4A261"],
         "hays_mind": ["#4CC9F0", "#F72585", "#B8F2E6", "#FFB703", "#8338EC", "#FB8500"],
         "safe_nights": ["#5E60CE", "#4EA8DE", "#7400B8", "#48BFE3", "#6930C3", "#56CFE1"],
         "sacred_wisdom": ["#E9C46A", "#E76F51", "#2A9D8F", "#F4A261", "#C77DFF", "#90BE6D"],
         "lh_hindi_1": ["#FF9F1C", "#FFBF69", "#CBF3F0", "#2EC4B6", "#FF6B6B", "#FFD93D"],
         "lh_hindi_2": ["#80ED99", "#57CC99", "#C7F9CC", "#FFD6A5", "#A0C4FF", "#BDB2FF"],
         "hays_universe": ["#F9C74F", "#90BE6D", "#43AA8B", "#577590", "#F94144", "#F3722C"],
         "hays_sleep_healing": ["#3A0CA3", "#4361EE", "#4CC9F0", "#7209B7", "#560BAD", "#B5179E"],
         "ethereal": ["#FF99C8", "#FCF6BD", "#D0F4DE", "#A9DEF9", "#E4C1F9", "#FFC8DD"],
         "healing_space": ["#2D6A4F", "#52B788", "#B7E4C7", "#E9C46A", "#F4A261", "#264653"]}
# text cards (list / count / hook): fonts, accent and mark per channel
CARD_EN = {
    "ipa_300": dict(title=[["Oswald.ttf", "Bold"], ["Teko.ttf", "SemiBold"]], serif=[["InstrumentSerif-Regular.ttf", None]],
                    body=[["Montserrat.ttf", "SemiBold"]], accent=["#C9A55C", "#E2C17A"], mark=["square", "diamond"]),
    "hays_healing": dict(title=[["BebasNeue-Regular.ttf", None]], serif=[["PlayfairDisplay.ttf", None], ["PlayfairDisplay-Italic.ttf", None]],
                         body=[["Nunito.ttf", "Bold"]], accent=["#E8A0B4", "#F2C6A0"], mark=["dot", "ring"]),
    "hays_mind": dict(title=[["Anton-Regular.ttf", None]], serif=[["DMSerifDisplay-Regular.ttf", None]],
                      body=[["Rubik.ttf", "Medium"]], accent=["#8FD3F4", "#B5E48C"], mark=["dash", "square"]),
    "safe_nights": dict(title=[["RobotoCondensed-ExtraBold.ttf", None]], serif=[["CormorantGaramond-Italic.ttf", None]],
                        body=[["FiraSans-SemiBold.ttf", None]], accent=["#B8B5FF", "#9DB4FF"], mark=["dot", "diamond"]),
    "sacred_wisdom": dict(title=[["ArchivoBlack-Regular.ttf", None]], serif=[["Merriweather-BlackItalic.ttf", None], ["InstrumentSerif-Italic.ttf", None]],
                          body=[["Inter.ttf", "SemiBold"]], accent=["#D4A373", "#E9C46A"], mark=["square", "dash"]),
    "hays_universe": dict(title=[["Antonio.ttf", "Bold"]], serif=[["Lora.ttf", "Bold"]],
                          body=[["Lexend.ttf", "Medium"]], accent=["#F2D16B", "#9AD1D4"], mark=["diamond", "dot"]),
    "hays_sleep_healing": dict(title=[["Cinzel.ttf", "Bold"]], serif=[["EBGaramond.ttf", "SemiBold"]],
                               body=[["WorkSans.ttf", "Medium"]], accent=["#B9A7FF", "#8EC5FF"], mark=["ring", "dot"]),
    "ethereal": dict(title=[["FjallaOne-Regular.ttf", None]], serif=[["Marcellus-Regular.ttf", None]],
                     body=[["Lexend.ttf", "Regular"]], accent=["#FFB3D1", "#C9B6FF"], mark=["diamond", "dash"]),
    "healing_space": dict(title=[["Antonio.ttf", "SemiBold"]], serif=[["EBGaramond.ttf", "Bold"]],
                          body=[["WorkSans.ttf", "SemiBold"]], accent=["#8FD694", "#F2C57C"], mark=["square", "ring"]),
    "lh_hindi_1": dict(title=[["Khand-Bold.ttf", None]], serif=[["YatraOne-Regular.ttf", None]],
                       body=[["Mukta-ExtraBold.ttf", None]], accent=["#FFB347", "#FFD166"], mark=["square", "dot"]),
    "lh_hindi_2": dict(title=[["Teko.ttf", "Bold"]], serif=[["RozhaOne-Regular.ttf", None]],
                       body=[["Hind-Bold.ttf", None]], accent=["#9EF0B0", "#FFD6A5"], mark=["diamond", "ring"]),
}
TYPEWRITER = {"hays_mind", "sacred_wisdom", "safe_nights", "ethereal"}   # also the typewriter caption on a torn black bar


def card_sets(cid, seed):
    import random
    c = CARD_EN[cid]
    r = random.Random(seed)
    import gfx  # noqa: F401  (loads cards -> lhcards in the right order)
    import lhcards
    allow = {kind: r.sample(v, 3) for kind, v in sorted(lhcards.VARIANTS.items())}   # each channel: 3 of the 4 designs
    out = []
    for k in range(16):
        out.append({"name": f"K{k + 1:02d}", "bullets": r.choice(allow["bullets"]), "stat": r.choice(allow["stat"]),
                    "quote": r.choice(allow["quote"]),
                    "lh": {"title_font": r.choice(c["title"]), "title_upper": cid not in ("lh_hindi_1", "lh_hindi_2") and r.random() < 0.8,
                           "title_track": r.choice([0, 2, 4]), "body_font": r.choice(c["body"]), "serif_font": r.choice(c["serif"]),
                           "accent": r.choice(c["accent"]), "mark": r.choice(c["mark"]), "dim": round(r.uniform(0.42, 0.6), 2),
                           "dim_color": r.choice(["#0B0906", "#07090C", "#0A0A0A", "#120C08"]), "x": round(r.uniform(0.06, 0.1), 3),
                           "soft": "#ECE6DA", "bar": r.choice(["#E6DCCB", "#FFFFFF", c["accent"][0]]), "text": "#FFFFFF"}})
    return out


# v7.1 (Arjun 31 Dec: "sabai ma chaixa"): every channel cuts at random 1-5 s, like his randomizer, never longer
# than 5 s. Each channel keeps its own centre and spread (by slot), so the cut rhythm still differs channel to channel.
CUT_TARGETS = [3.0, 2.8, 3.2, 2.9, 3.1, 2.7, 3.3, 2.85, 3.15, 2.95, 3.05]
CUT_RHYTHMS = [[0.35, 0.5, 0.7, 0.9, 1.1, 1.35, 1.6, 1.75],
               [0.38, 0.55, 0.75, 1.0, 1.2, 1.45, 1.7],
               [0.4, 0.6, 0.8, 0.95, 1.15, 1.3, 1.55, 1.7],
               [0.36, 0.52, 0.68, 0.85, 1.05, 1.25, 1.5, 1.66]]


def cut_rule(slot):
    return dict(target=CUT_TARGETS[slot % len(CUT_TARGETS)], min=1.0, max_plain=5.0,
                rhythm=CUT_RHYTHMS[slot % len(CUT_RHYTHMS)])


# v8.0 (Arjun 31 Dec 2026): every channel renders with his REAL Ambient engine + its own PC preset (ambient/presets)
AMB_PRESET = {"ipa_300": "300 wala", "hays_healing": "Hay's Healing", "hays_mind": "only for hay's mind",
              "safe_nights": "Hay's Safe Nights", "sacred_wisdom": "After Back", "lh_hindi_1": "lh hindi 1",
              "lh_hindi_2": "lh hindi 2", "hays_universe": "all good louise hay chanenl only",
              "hays_sleep_healing": "Night Healing", "ethereal": "Hay Infinito ES", "healing_space": "louise hay hindi wala",
              "hill_1": "Hill 1 - Pragmatic Protocol", "hill_2": "Hill 2 - Real Psychology",
              "hill_3": "Hill 3 - Mindshift Psychology", "hill_english_1": "Hill English 1 - Hills Evening Study"}


def build(cid, c, base, seed):
    s = copy.deepcopy(base)
    s["amb_preset"] = c.get("amb_preset") or AMB_PRESET.get(cid) or "all good louise hay chanenl only"
    s["engine"] = "ambient"
    s["caption_pool"] = "shared"   # v8.1 (Arjun 31 Dec): all LH/Hill channels rotate through ONE caption pool per language
    s["name"], s["label"] = cid, c["label"]
    s["description"] = (f"{c['label']}. Moved from Arjun Software ({c['was']}). Built on lh_ambient: calm nature from the "
                        f"Clip Library, meditation + flower inserts, no people/vehicles/AI. White captions, only the spoken "
                        f"word in colour; font, colour, grade and effect change every video. Effects max 15% opacity.")
    s["channel"] = {"id": cid, "lang": c["lang"], "logo": f"assets/logos/{c['logo']}" if c["logo"] else None, "was": c["was"]}
    cuts = cut_rule(SLOT[cid])
    s["pace"] = {"min_shot_s": cuts["min"], "max_shot_s": cuts["max_plain"]}
    s["pace_override"] = cuts
    s["clip_inpoint"] = "random"   # v7.0 (Arjun 31 Dec, like his randomizer): each shot starts at a random place in its clip
    v = s["variety"]
    fx_a, fx_mix, vig = AMB[cid]
    slot = SLOT[cid]
    sleepy = cid in ("safe_nights", "hays_sleep_healing") or c.get("kind") == "sleep"
    fams = NIGHT_FAMS if sleepy else BRIGHT_FAMS
    v["grades"] = [{"name": "lk:" + lid, "lut_id": lid, "strong": True, "contrast": 1.0, "brightness": 0.0, "saturation": 1.0,
                    "gamma": 1.0, "sepia": 0, "extra": ""} for lid in A.look_ids(slot, fams)]
    styles_ = A.fxlib.FIT_DARK if sleepy else None
    v["overlays"] = [{"name": "amb:" + e} for e in A.effect_ids(slot, styles_)]
    s["overlay_alpha"], s["overlay_pair"] = fx_a, fx_mix > 1
    s["tint_layer"] = {"colors": TINTS[cid], "min": 8, "max": 18, "gradient": 0.5}
    s["grade"]["extra"] = ""
    s["channel"]["slot"] = slot
    v["card_sets"] = card_sets(cid, seed)
    s["rotate_pools"] = ["caption_sets", "grades", "overlays", "card_sets"]
    s["card_gap_s"] = 150 if (sleepy or cid == "ipa_300") else 60   # sleep channels: fewer cards
    s["layout_hint"] = ("Mostly full. Text cards only where the words call for them: `bullets` when a line lists 2-4 things "
                        "(title + the points, `card.at` the spoken words of each point), `stat` for a count that opens a "
                        "section ('5 ideas' + a short subtitle: value = the count words, label = the subtitle), `quote` for the "
                        "hook line or the one sentence that matters most in a part (text = that line word for word, who empty). "
                        "At most one card a minute, never two in a row, nothing in the first 8 s except a `quote` hook.")
    v["texture"] = [{"name": n, "grain": g, "vignette": round(vig * k, 2)}
                    for n, g, k in (("clean", 0, 0.6), ("light", 2, 0.8), ("soft_edge", 1, 1.0))]
    v["overlay_strength"] = [0.85, 1.0]
    v["caption_sets"] = L.caption_sets(c["fonts"], c["colours"], c["positions"], seed=seed, tag=cid.upper()[:3], lang=c["lang"])
    if cid in TYPEWRITER:
        v["caption_sets"] += L.typewriter_sets(seed, tag=cid.upper()[:3] + "T", n=max(3, len(v["caption_sets"]) // 3))
    v["grade_jitter"] = {"rgb": 0.035, "saturation": 0.08, "brightness": 0.02}
    return s


# ---------- any number of new channels (Arjun 31 Dec 2026: "4 ota matrai haina, dherai") ----------
REGISTRY = HERE / "channel_registry.json"   # not in styles/: every file there is a style
CAPTION_POOL = ["LilitaOne-Regular.ttf", "TitanOne-Regular.ttf", "LuckiestGuy-Regular.ttf", "Fredoka.ttf", "Rubik.ttf",
                "Nunito.ttf", "Montserrat.ttf", "ArchivoBlack-Regular.ttf", "Anton-Regular.ttf", "Grandstander-ExtraBold.ttf",
                "BalsamiqSans-Bold.ttf", "RobotoCondensed-ExtraBold.ttf", "BebasNeue-Regular.ttf", "Oswald.ttf",
                "DMSerifDisplay-Regular.ttf", "PaytoneOne-Regular.ttf", "Righteous-Regular.ttf", "Lexend.ttf",
                "ConcertOne-Regular.ttf", "Sniglet-ExtraBold.ttf", "WorkSans.ttf", "AlfaSlabOne-Regular.ttf",
                "FugazOne-Regular.ttf", "PassionOne-Bold.ttf", "ChangaOne-Regular.ttf", "RussoOne-Regular.ttf",
                "BowlbyOne-Regular.ttf", "Poppins-Black.ttf", "Baloo2.ttf", "Mukta-ExtraBold.ttf", "Bangers-Regular.ttf",
                "Teko.ttf", "Khand-Bold.ttf", "Hind-Bold.ttf", "YatraOne-Regular.ttf", "RozhaOne-Regular.ttf", "Kalam-Bold.ttf"]
HEAVY = {"Fredoka.ttf": "Bold", "Rubik.ttf": "Black", "Nunito.ttf": "Black", "Montserrat.ttf": "Black", "Oswald.ttf": "Bold",
         "Lexend.ttf": "Black", "WorkSans.ttf": "Black", "Baloo2.ttf": "ExtraBold", "Teko.ttf": "Bold"}
CARD_TITLES = [["Oswald.ttf", "Bold"], ["BebasNeue-Regular.ttf", None], ["Anton-Regular.ttf", None], ["Antonio.ttf", "Bold"],
               ["FjallaOne-Regular.ttf", None], ["Cinzel.ttf", "Bold"], ["RobotoCondensed-ExtraBold.ttf", None], ["Teko.ttf", "SemiBold"]]
CARD_SERIFS = [["InstrumentSerif-Regular.ttf", None], ["PlayfairDisplay.ttf", None], ["DMSerifDisplay-Regular.ttf", None],
               ["Lora.ttf", "Bold"], ["EBGaramond.ttf", "SemiBold"], ["Marcellus-Regular.ttf", None],
               ["CormorantGaramond-Italic.ttf", None], ["Merriweather-BlackItalic.ttf", None], ["PlayfairDisplay-Italic.ttf", None]]
CARD_BODIES = [["Montserrat.ttf", "SemiBold"], ["Inter.ttf", "SemiBold"], ["Nunito.ttf", "Bold"], ["Rubik.ttf", "Medium"],
               ["Lexend.ttf", "Medium"], ["WorkSans.ttf", "Medium"], ["FiraSans-SemiBold.ttf", None]]
LANG_TEST = {"en": "The quiet mind", "es": "¿Por qué sueñas así? ñ á é", "ru": "Почему ты так спишь", "hi": "मन की शक्ति"}


def registry():
    return json.loads(REGISTRY.read_text()) if REGISTRY.exists() else {}


def used_fonts():
    out = {}
    for cid, c in CHANNELS.items():
        for f in c["fonts"]:
            out[f[0]] = out.get(f[0], 0) + 1
    for cid, c in registry().items():
        for f in c["fonts"]:
            out[f[0]] = out.get(f[0], 0) + 1
    return out


def add_channel(cid, label, lang="en", kind="talk", logo=None):
    """a new channel: the next free slot (own colour looks + effects), the 3 least-used caption fonts that have the
    language's letters, its own highlight colours, tints, card fonts and accent. Written to channel_registry.json."""
    import colorsys
    import random
    import gfx
    reg = registry()
    if cid in CHANNELS or cid in reg:
        raise SystemExit(f"channel '{cid}' already exists")
    taken = set(SLOT.values()) | {c["slot"] for c in reg.values()}
    slot = next(k for k in range(A.SLOTS) if k not in taken)
    r = random.Random(f"ch:{cid}")
    use = used_fonts()
    ok = [f for f in CAPTION_POOL if gfx.covers(f, LANG_TEST.get(lang, "a"))]
    ok.sort(key=lambda f: (use.get(f, 0), r.random()))   # never-used fonts first, then the least used
    fonts = [[f, HEAVY.get(f)] for f in ok[:3]]
    cols = r.sample(L.HL, 6)
    tints = []
    for _ in range(6):
        h, s_, v = r.random(), r.uniform(0.45, 0.8), r.uniform(0.7, 0.95)
        tints.append("#%02X%02X%02X" % tuple(int(x * 255) for x in colorsys.hsv_to_rgb(h, s_, v)))
    cardok = lambda lst: [x for x in lst if gfx.covers(x[0], LANG_TEST.get(lang, "a"))]
    hi_cards = [[f[0], f[1]] for f in L.FONTS_HI] if lang == "hi" else []

    def pick(lst, n):          # Hindi etc.: card fonts that have the letters, else the language's own fonts
        ok_ = cardok(lst) or cardok(hi_cards) or [[f, HEAVY.get(f)] for f in ok[:3]]
        return r.sample(ok_, min(n, len(ok_)))
    acc = []
    for _ in range(2):
        h = r.random()
        acc.append("#%02X%02X%02X" % tuple(int(x * 255) for x in colorsys.hsv_to_rgb(h, 0.4, 0.95)))
    sleep = kind == "sleep"
    reg[cid] = {"slot": slot, "label": label, "lang": lang, "kind": kind, "logo": logo, "fonts": fonts, "colours": cols,
                "positions": ["bottom"] if sleep else r.choice([["center"], ["bottom"], ["center", "bottom"]]),
                "pace": dict(target=8.0, min=5.0, max_plain=13.0) if sleep else
                        dict(target=round(r.uniform(5.0, 7.0), 1), min=round(r.uniform(2.8, 4.0), 1), max_plain=round(r.uniform(9, 12), 1)),
                "amb": [0.15, 1, 0.3] if sleep else [round(r.uniform(0.35, 0.55), 2), 2, round(r.uniform(0.3, 0.5), 2)],
                "tints": tints,
                "card": {"title": pick(CARD_TITLES, 2), "serif": pick(CARD_SERIFS, 2),
                         "body": pick(CARD_BODIES, 1), "accent": acc, "mark": r.sample(["square", "dot", "dash", "diamond", "ring"], 2)},
                "typewriter": r.random() < 0.35}
    REGISTRY.write_text(json.dumps(reg, indent=1, ensure_ascii=False))
    return reg[cid]


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "add":
        import argparse
        ap = argparse.ArgumentParser()
        ap.add_argument("cmd"); ap.add_argument("--id", required=True); ap.add_argument("--label", required=True)
        ap.add_argument("--lang", default="en", choices=["en", "hi", "es", "ru"]); ap.add_argument("--kind", default="talk", choices=["talk", "sleep"])
        ap.add_argument("--logo"); ap.add_argument("--preset", help="Ambient preset name (ambient/presets/<name>.json)")
        a = ap.parse_args()
        rc = add_channel(a.id, a.label, a.lang, a.kind, a.logo)
        if a.preset:
            reg = registry(); reg[a.id]["amb_preset"] = a.preset; rc = reg[a.id]
            REGISTRY.write_text(json.dumps(reg, indent=1, ensure_ascii=False))
        print(json.dumps(rc, ensure_ascii=False))
    for cid, rc in registry().items():   # registry channels join the build like the hand-made ones
        SLOT[cid] = rc["slot"]
        AMB[cid] = tuple(rc["amb"])
        TINTS[cid] = rc["tints"]
        CARD_EN[cid] = rc["card"]
        if rc.get("typewriter"):
            TYPEWRITER.add(cid)
        CHANNELS[cid] = dict(label=rc["label"], was="added with make_lh_channels.py add", lang=rc["lang"], logo=rc.get("logo"),
                             fonts=[tuple(f) for f in rc["fonts"]], colours=rc["colours"], positions=tuple(rc["positions"]),
                             pace=rc["pace"], texture_vignette=rc["amb"][2], kind=rc["kind"], amb_preset=rc.get("amb_preset"))
    base = json.loads((STYLES / "lh_ambient.json").read_text())
    for k, (cid, c) in enumerate(CHANNELS.items(), 1):
        s = build(cid, c, base, seed=101 + SLOT[cid])   # by slot: adding channels never reshuffles existing ones
        (STYLES / f"{cid}.json").write_text(json.dumps(s, indent=1, ensure_ascii=False))
        v = s["variety"]
        print(f"{cid:14s} slot={SLOT[cid]} caption_sets={len(v['caption_sets'])} colour_looks={len(v['grades'])} "
              f"effects={len(v['overlays'])} card_sets={len(v['card_sets'])} fx_peak={s['overlay_alpha']} pair={s['overlay_pair']}")


if __name__ == "__main__":
    main()
