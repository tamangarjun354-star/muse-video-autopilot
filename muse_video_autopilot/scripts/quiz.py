"""Quiz videos (style `quiz`, 17 Dec 2026): a title in, a finished quiz video out, like JSF Labs Quiz Studio, made on
Muse with no paid quiz service.

Each question: the voice reads it and its answers (they pop in as they are read), a countdown runs with ticks, the
right answer lights up with a sound, and the voice gives a short fact about it. Intro card, round cards, a score card
at the end, light music made new for every video, YouTube timestamps for the rounds. Works for 2-minute tests and
10-30 minute videos (40-120 questions). English, Spanish, Hindi and Russian.

Not a template: every video draws its own look and sound from quiz_fx.py (100 colour sets, 10 backgrounds, 5 layouts,
12 card shapes, 6 timers, 4 reveals, 10 type sets, 8 picture looks, 5 music moods, ...), never too close to the last
40 quiz videos; the spoken lines are said in several ways chosen per question; and $WORK/quiz_ledger.json keeps every
question ever used so no question comes back in a later video.

  python3 quiz.py recipe     --job <dir> [--notes "<Notes cell>"] [--language en] [--minutes 12]
                             -> quiz_recipe.json (+ how many questions to write for that length)
  python3 quiz.py check-quiz --job <dir>     -> checks quiz.json (Muse writes it), shuffles answers, refuses questions
                                                 already used in an earlier video -> quiz_final.json
  python3 quiz.py script     --job <dir>     -> script.txt (every spoken line) for ai33.py tts
  python3 quiz.py plan       --job <dir>     -> after the voice: quiz_plan.json (the voice cut between lines, timings)
  python3 quiz.py prompts    --job <dir>     -> needs_muse.json: one picture per question
  python3 quiz.py check      --job <dir>     -> every picture there and usable
  python3 quiz.py render     --job <dir> [--music auto|none|file.mp3] [--music-db -21] [--logo png]
                                             -> out/video.mp4, description.txt, timestamps.txt, then verify + ledger
  python3 quiz.py verify     --job <dir>
  python3 quiz.py size       --minutes 30 [--think 7]   -> questions needed for that length
Every command prints one JSON line ({"ok": ...}) like the other scripts.
"""
import argparse
import hashlib
import json
import math
import random
import re
import subprocess
import sys
import time
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import StepError, job_seed, log, main_wrap, probe, read_json, write_json  # noqa: E402
import quiz_fx as FX  # noqa: E402

W, H, FPS, SR = 1920, 1080, 30, 48000
TRANS = 10                 # frames of a screen change
TRANS_LONG = 16            # drip and iris changes need a little longer to read
READ_LEAD = 0.30           # the voice starts this long after a question screen comes in
POP = 7                    # frames an answer takes to pop in


def work_dir(job):
    return Path(job).resolve().parent.parent


def jid(job):
    return Path(job).resolve().name


# ================================================================================================ recipe
TIME_WORDS = r"(?:seconds?|secs?|sec|segundos?|seg|сек\w*|सेकंड|minutes?|mins?|min|minutos?|минут\w*|मिनट|hours?|horas?|час\w*|घंटे)"


def title_spec(title):
    """what the title promises the viewer: '40 Questions' -> 40 questions, '8 Seconds Each' -> 8 s to think,
    '10-Minute' -> 10 minutes. The video must keep that promise (17 Dec 2026: a test video did not match its title)."""
    t = title or ""
    out = {}
    m = re.search(r"(\d+)\s*[- ]?\s*(?:seconds?|secs?|sec|segundos?|seg|сек\w*|सेकंड)", t, re.I)
    if m and 3 <= int(m.group(1)) <= 20:
        out["think"] = int(m.group(1))
    m = re.search(r"(\d+)\s*[- ]?\s*(?:minutes?|mins?|min|minutos?|минут\w*|मिनट)", t, re.I)
    if m:
        out["minutes"] = int(m.group(1))
    nums = []
    for m in re.finditer(r"(\d+)\s*/\s*(\d+)", t):                        # 'Score 20/25' -> 25
        nums.append(int(m.group(2)))
    for m in re.finditer(r"(?<![\d/])(\d+)(?:[ -]+)(?!" + TIME_WORDS + r"\b)(\w+)", t, re.I):
        n = int(m.group(1))
        if 3 <= n <= 200:
            nums.append(n)
    if nums:
        out["questions"] = max(nums)
    return out


# ------------------------------------------------------------------------------------------------ never the same look
_VAL_INDEX = {p: {v: i for i, v in enumerate(FX.POOLS[p])} for p in FX.LOOK_ORDER}
_IS_SCREEN = None


def look_matrix(job):
    """every earlier quiz look of this channel (this Muse's and merged ones), newest first, as value numbers
    (-1 = a value this version doesn't know: never counts as the same)"""
    import numpy as np
    looks = read_json(work_dir(job) / "quiz_looks.json", {}) or {}
    me = jid(job)
    rows = sorted(((v.get("t", 0), v) for k, v in looks.items() if k != me and isinstance(v, dict)),
                  key=lambda tv: -float(tv[0] or 0))
    M = np.full((len(rows), len(FX.LOOK_ORDER)), -1, np.int16)
    for i, (_, v) in enumerate(rows):
        d = FX.unpack(v)
        for j, p in enumerate(FX.LOOK_ORDER):
            M[i, j] = _VAL_INDEX[p].get(d.get(p), -1)
    return M


def _vec(r):
    import numpy as np
    return np.array([_VAL_INDEX[p].get(r.get(p), -2) for p in FX.LOOK_ORDER], np.int16)


def _screen_mask():
    import numpy as np
    global _IS_SCREEN
    if _IS_SCREEN is None:
        _IS_SCREEN = np.array([p in FX.SCREEN_POOLS for p in FX.LOOK_ORDER], bool)
    return _IS_SCREEN


def _penalty(s_scr, s_all):
    """per earlier video: how far over the rules a look is (0 = fine). Rows are newest first."""
    import numpy as np
    pen = 3 * np.maximum(0, s_scr - FX.EVER_SCREEN_MAX) + np.maximum(0, s_all - FX.EVER_ALL_MAX)
    n = min(FX.RECENT_N, len(s_scr))
    if n:
        pen[:n] += 3 * np.maximum(0, s_scr[:n] - FX.RECENT_SCREEN_MAX) + np.maximum(0, s_all[:n] - FX.RECENT_ALL_MAX)
    return pen


def look_search(r, M, fixed, script, rnd, sweeps=6):
    """coordinate descent: for each pool not forced in Notes (random order), try every value and keep the one that
    breaks the look rules least; up to `sweeps` rounds, stop at 0. Changes r in place, returns the penalty."""
    import numpy as np
    if not len(M):
        return 0
    scr = _screen_mask()
    v = _vec(r)
    eq = M == v[None, :]
    s_scr = eq[:, scr].sum(1).astype(np.int32)
    s_all = eq.sum(1).astype(np.int32)
    total = int(_penalty(s_scr, s_all).sum())
    free = [j for j, p in enumerate(FX.LOOK_ORDER) if p not in fixed]
    for _ in range(sweeps):
        if total == 0:
            break
        changed = False
        rnd.shuffle(free)
        for j in free:
            p = FX.LOOK_ORDER[j]
            e = eq[:, j].astype(np.int32)
            isc = int(scr[j])
            sc0, sa0 = s_scr - e * isc, s_all - e
            f0 = _penalty(sc0, sa0)
            delta = _penalty(sc0 + isc, sa0 + 1) - f0
            col = M[:, j]
            ok = col >= 0
            costs = np.bincount(col[ok], weights=delta[ok], minlength=len(FX.POOLS[p]))
            allowed = [_VAL_INDEX[p][x] for x in FX.pool_values(p, script)]
            c = costs[allowed]
            low = c.min()
            cands = [allowed[i] for i in np.flatnonzero(c == low)]
            pick = int(v[j]) if int(v[j]) in cands else rnd.choice(cands)
            if pick != int(v[j]):
                v[j] = pick
                r[p] = FX.POOLS[p][pick]
                changed = True
            ne = (col == v[j]).astype(np.int32)
            s_scr, s_all = sc0 + ne * isc, sa0 + ne
            eq[:, j] = ne.astype(bool)
            total = int((f0 + delta * ne).sum())
            if total == 0:
                break
        if not changed:
            break
    return total


def look_check(r, M):
    """how close the chosen look is to the closest earlier video, and how many look rules it breaks"""
    import numpy as np
    if not len(M):
        return {"ever_screen": 0, "ever_all": 0, "recent_screen": 0, "recent_all": 0, "videos_compared": 0,
                "rules_broken": 0}
    eq = M == _vec(r)[None, :]
    s_scr, s_all = eq[:, _screen_mask()].sum(1), eq.sum(1)
    n = min(FX.RECENT_N, len(M))
    broken = int(((s_scr > FX.EVER_SCREEN_MAX) | (s_all > FX.EVER_ALL_MAX)).sum()
                 + ((s_scr[:n] > FX.RECENT_SCREEN_MAX) | (s_all[:n] > FX.RECENT_ALL_MAX)).sum())
    return {"ever_screen": int(s_scr.max()), "ever_all": int(s_all.max()), "recent_screen": int(s_scr[:n].max()),
            "recent_all": int(s_all[:n].max()), "videos_compared": int(len(M)), "rules_broken": broken}


def make_recipe(job, notes, language, title=""):
    forced = FX.parse_notes(notes)
    language = forced.get("lang") or language or "en"
    L = FX.lang(language)
    seed = job_seed(job, 8)            # salted per Muse install (common.channel_salt)
    M = look_matrix(job)
    fixed = {k for k in FX.POOLS if forced.get(k) and forced[k] != "random"}
    best, best_pen = None, None
    for start in range(40):            # fresh starts, each improved by look_search, until one breaks no rule; keep the best
        cand = FX.draw(seed + 7919 * start, L["script"], forced)
        pen = look_search(cand, M, fixed, L["script"], random.Random(seed + start), sweeps=8)
        if best is None or pen < best_pen:
            best, best_pen = cand, pen
        if pen == 0:
            break
    r = best
    check = look_check(r, M)
    if check["rules_broken"]:
        log(f"quiz look: {check['rules_broken']} look rules broken (Notes force {len(fixed)} options)")
    pics = forced.get("pictures", "every")
    if pics not in ("every", "half", "off"):
        raise StepError("quiz_recipe", "pictures must be every, half or off", retry=False)
    # pace=fast (2 Jan 2027, Brain Check Game): the voice says only the question (answers just pop in on screen), a
    # fact on about 1 question in 4, and 4-5 s to answer -> about 10-12 s a question instead of ~26 s.
    pace = forced.get("pace", "classic")
    if pace not in ("classic", "fast"):
        raise StepError("quiz_recipe", "pace must be classic or fast", retry=False)
    speak = forced.get("speak", "question" if pace == "fast" else "all")
    facts = forced.get("facts", "some" if pace == "fast" else "every")
    if speak not in ("all", "question"):
        raise StepError("quiz_recipe", "speak must be all or question", retry=False)
    if facts not in ("every", "some", "off"):
        raise StepError("quiz_recipe", "facts must be every, some or off", retry=False)
    if pace == "fast" and not str(forced.get("think", "")).isdigit():
        r["think"] = random.Random(seed + 31).choice([4, 4, 5])
    if pace == "fast" and forced.get("layout", "random") == "random" and r["layout"] != "side":
        r["layout"] = "big_pic"     # picture-first: the small-picture layouts hide what the viewer has to name
    if pace == "fast":
        r["reveal_hold"] = round(random.Random(seed + 37).uniform(0.8, 1.0), 2)
    spec = title_spec(title)
    if spec.get("think") and not str(forced.get("think", "")).isdigit():
        r["think"] = spec["think"]
    elif spec.get("questions") and spec.get("minutes") and not str(forced.get("think", "")).isdigit():
        # '95 Questions (30-Minute Quiz)': the answer time is what makes both numbers true
        r["think"] = int(max(4, min(10, round((spec["minutes"] * 60 - 30) / spec["questions"] - per_q_of(speak, facts)))))
    r.update(pace=pace, speak=speak, facts=facts, per_q=per_q_of(speak, facts))
    r.update(language=language, pictures=pics, look_check=check, notes=notes or "", title=title or "", title_spec=spec)
    write_json(Path(job) / "quiz_recipe.json", r)
    return r


def cmd_recipe(a):
    job = Path(a.job)
    job.mkdir(parents=True, exist_ok=True)
    have = read_json(job / "quiz_recipe.json", {}) or {}
    want_lang = FX.parse_notes(a.notes).get("lang") or a.language or have.get("language") or "en"
    if (have and have.get("language") == want_lang and (have.get("notes", "") == (a.notes or "") or not a.notes)
            and (have.get("title", "") == (a.title or "") or not a.title)):
        r = have
    else:
        r = make_recipe(job, a.notes, want_lang, a.title)
    out = {"recipe": {k: r[k] for k in FX.POOLS}, "think": r["think"], "language": r["language"], "pictures": r["pictures"],
           "pace": r.get("pace", "classic"), "speak": r.get("speak", "all"), "facts": r.get("facts", "every"),
           "look_check": r.get("look_check", {}), "title_promises": r.get("title_spec", {})}
    spec = r.get("title_spec") or {}
    minutes = spec.get("minutes") or a.minutes
    if spec.get("questions"):
        out["questions_to_write"] = spec["questions"]
        out["exact"] = True
        out["about_minutes"] = round((spec["questions"] * (r["think"] + r.get("per_q", 13.5)) + 30) / 60, 1)
        if spec.get("minutes") and abs(out["about_minutes"] - spec["minutes"]) > spec["minutes"] * 0.15:
            out["title_conflict"] = (f"{spec['questions']} questions take about {out['about_minutes']} min, the title says "
                                     f"{spec['minutes']} min: ask the user to fix the title (FAILED), don't guess")
    elif minutes:
        out["questions_to_write"] = questions_for(minutes, r["think"], r.get("per_q", 13.5))
        out["exact"] = False
    return out


def per_q_of(speak, facts):
    """seconds a question takes besides the answer time. classic (voice reads the answers, a fact every time):
    read ~7 s + reveal ~5.5 s + changes = 13.5, measured 17 Dec 2026. fast: see the 2 Jan 2027 test in quiz.md."""
    if speak == "all" and facts == "every":
        return 13.5
    read = 7.0 if speak == "all" else 4.9       # 4.9 = measured, 2 Jan 2027 test (50 questions, ~7-word questions)
    reveal = {"every": 8.5, "some": 4.5, "off": 3.3}[facts]
    return round(read + reveal, 1)


def questions_for(minutes, think, per_q_extra=13.5):
    per_q = think + per_q_extra
    return max(3, int((minutes * 60 - 30) / per_q))


def cmd_size(a):
    return {"questions": questions_for(a.minutes, a.think), "seconds_per_question": a.think + 13.5}


# pace=fast: the number is on screen, so the voice only says it short (measured 2 Jan 2027: "Question 4 of 50." cost
# ~1.5 s on every question)
FAST_LEADS = {"en": ["Number {n}.", "{n}.", "Next, {n}.", "Number {n}."],
              "hi": ["Number {n}.", "{n}.", "Agla, {n}."]}


def fact_plan(r, fz):
    """which questions get their fact said and shown: every / off / some (about 1 in 4, never two in a row, never the
    first question of the video, always the last one, picked per video so the gaps are not regular)"""
    qs = all_q(fz)
    mode = r.get("facts", "every")
    if mode == "every":
        return {q["n"]: True for q in qs}
    if mode == "off":
        return {q["n"]: False for q in qs}
    rnd = random.Random(r["say_seed"] + 17)
    out, gap = {}, rnd.randint(2, 4)
    for i, q in enumerate(qs):
        gap -= 1
        on = i > 0 and gap <= 0
        if on:
            gap = rnd.randint(4, 6)
        out[q["n"]] = on
    if qs:
        out[qs[-1]["n"]] = True
    return out


def recipe(job):
    r = read_json(Path(job) / "quiz_recipe.json", None)
    if not r:
        raise StepError("quiz", "no quiz_recipe.json: run recipe first", retry=False)
    return r


# ================================================================================================ quiz.json
def norm_sig(text):
    stop = {"the", "a", "an", "of", "is", "are", "was", "which", "what", "who", "in", "on", "to", "and", "or", "for",
            "de", "la", "el", "los", "las", "es", "que", "cual", "cuál", "в", "и", "на", "какой", "какая", "что",
            "का", "की", "के", "है", "में", "कौन", "क्या"}
    toks = [t for t in re.findall(r"\w+", text.lower()) if t not in stop]
    return " ".join(sorted(set(toks)))


def sig_of(q):
    """a question is the same question when its words and its right answer are the same (any order, any case)"""
    return norm_sig(q["q"] + " " + q["options"][q["answer"]])


def load_quiz(job):
    q = read_json(Path(job) / "quiz.json", None)
    if not q:
        raise StepError("quiz_check", "no quiz.json: write it first (references/quiz.md)", retry=False)
    return q


def cmd_check_quiz(a):
    job = Path(a.job)
    r = recipe(job)
    qz = load_quiz(job)
    if qz.get("language") and qz["language"] != r["language"]:      # the quiz's own language wins: new type, same rules
        FX.lang(qz["language"])
        r = make_recipe(job, r.get("notes", ""), qz["language"], r.get("title", ""))
    L = FX.lang(r["language"])
    probs = []
    for k in ("intro", "outro"):
        if len(str(qz.get(k, "")).split()) < 6:
            probs.append(f"'{k}' needs 1-3 spoken sentences written for this video (at least 6 words)")
    rounds = qz.get("rounds") or ([{"name": "", "questions": qz.get("questions") or []}])
    if len(rounds) > 1 and any(not str(rd.get("name", "")).strip() for rd in rounds):
        probs.append("every round needs a name (e.g. Easy, Medium, Hard)")
    rnd = random.Random(r["shuffle_seed"])
    out_rounds, seen, n, bag = [], {}, 0, {}
    for ri, rd in enumerate(rounds):
        qs = []
        for q in rd.get("questions") or []:
            n += 1
            tag = f"question {n}"
            kind = q.get("kind", "mc")
            text = str(q.get("q", "")).strip()
            if not 8 <= len(text) <= 220:
                probs.append(f"{tag}: 'q' must be 8-220 characters"); continue
            if not text.endswith(("?", ".", "!", "?»", "।")):
                text += "?" if kind != "tf" else "."
            fact = str(q.get("fact", "")).strip()
            if not 15 <= len(fact) <= 260:
                probs.append(f"{tag}: 'fact' must be one true sentence of 15-260 characters")
            if not fact.endswith((".", "!", "?", "।")):
                fact += "."
            if kind == "tf":
                ans = q.get("answer")
                if isinstance(ans, str):
                    ans = ans.strip().lower() in ("true", "t", "yes", "1", L["tf_words"][0].lower())
                elif isinstance(ans, (int, float)) and not isinstance(ans, bool):
                    ans = int(ans) == 0
                if not isinstance(ans, bool):
                    probs.append(f"{tag}: a true/false question needs answer true or false"); continue
                opts, correct = list(L["tf_words"]), 0 if ans else 1
            else:
                opts = [str(o).strip() for o in (q.get("options") or [])]
                if not 2 <= len(opts) <= 4 or any(not o or len(o) > 60 for o in opts):
                    probs.append(f"{tag}: 2-4 answers, each 1-60 characters"); continue
                if len({o.lower() for o in opts}) != len(opts):
                    probs.append(f"{tag}: two answers are the same"); continue
                ans = q.get("answer")
                if isinstance(ans, str):
                    m = [i for i, o in enumerate(opts) if o.lower() == ans.strip().lower()]
                    if not m:
                        probs.append(f"{tag}: answer '{ans}' is not one of its options"); continue
                    correct = m[0]
                elif isinstance(ans, int) and 0 <= ans < len(opts):
                    correct = ans
                else:
                    probs.append(f"{tag}: answer must be the right option's text (or its 0-based number)"); continue
                right = opts[correct]
                if all(re.fullmatch(r"[-\d.,%$€£₹ ]+", o) for o in opts):
                    opts.sort(key=lambda o: float(re.sub(r"[^\d.]", "", o.replace(",", "")) or 0))
                elif not q.get("keep_order"):
                    rnd.shuffle(opts)
                    if not bag.get(len(opts)):         # the right answer goes round every letter evenly
                        bag[len(opts)] = rnd.sample(range(len(opts)), len(opts))
                    want = bag[len(opts)].pop()
                    opts.remove(right); opts.insert(want, right)
                correct = opts.index(right)
            sig = norm_sig(text + " " + opts[correct])
            if sig in seen:
                probs.append(f"{tag}: the same question as question {seen[sig]}")
            seen[sig] = n
            pic = str(q.get("picture", "")).strip()
            qs.append({"n": n, "kind": kind, "q": text, "options": opts, "answer": correct, "fact": fact,
                       "picture": pic, "round": ri})
        out_rounds.append({"name": str(rd.get("name", "")).strip(), "say": str(rd.get("say", "")).strip(), "questions": qs})
    total = sum(len(rd["questions"]) for rd in out_rounds)
    if total < 3:
        probs.append("at least 3 questions")
    promised = (r.get("title_spec") or {}).get("questions")
    if promised and total != promised:
        probs.append(f"the title promises {promised} questions: quiz.json has {total} (write exactly {promised})")
    if r.get("title") and str(qz.get("title", "")).strip() and qz["title"].strip() != r["title"].strip():
        probs.append("'title' must be the row's Title exactly")
    # pictures: every question (or every other one) needs a scene
    if r["pictures"] != "off":
        for rd in out_rounds:
            for q in rd["questions"]:
                if needs_pic(r, q["n"]) and len(q["picture"].split()) < 4:
                    probs.append(f"question {q['n']}: write a 'picture' (at least 4 words: what the picture shows)")
    # balance: the right answer should not sit on one letter too often or 4 times in a row
    seq = [q["answer"] for rd in out_rounds for q in rd["questions"] if q["kind"] != "tf" and len(q["options"]) == 4]
    for _ in range(40):
        bad = [i for i in range(3, len(seq)) if seq[i] == seq[i - 1] == seq[i - 2] == seq[i - 3]]
        if not bad:
            break
        i = bad[0]
        flat = [q for rd in out_rounds for q in rd["questions"] if q["kind"] != "tf" and len(q["options"]) == 4]
        qq = flat[i]
        if not all(re.fullmatch(r"[-\d.,%$€£₹ ]+", o) for o in qq["options"]):
            right = qq["options"][qq["answer"]]
            o = qq["options"]; o.append(o.pop(qq["answer"]))
            qq["answer"] = o.index(right)
            seq[i] = qq["answer"]
        else:
            break
    # never a question from an earlier video
    ledger = read_json(work_dir(job) / "quiz_ledger.json", {}) or {}
    me = jid(job)
    used = [f"question {q['n']} ('{q['q'][:50]}', used in {ledger[sig_of(q)]['job']})"
            for rd in out_rounds for q in rd["questions"]
            if sig_of(q) in ledger and ledger[sig_of(q)]["job"] != me]
    if used:
        probs.append("already used in an earlier video, write new ones: " + "; ".join(used[:15]))
    if probs:
        raise StepError("quiz_check", " | ".join(probs[:25]), retry=False)
    final = {"language": r["language"], "title": str(qz.get("title", "")).strip(), "intro": qz["intro"].strip(),
             "outro": qz["outro"].strip(), "rounds": out_rounds, "total": total}
    write_json(job / "quiz_final.json", final)
    letters = [L["letters"][q["answer"]] for rd in out_rounds for q in rd["questions"] if q["kind"] != "tf"]
    return {"questions": total, "rounds": len(out_rounds),
            "answer_letters": {c: letters.count(c) for c in L["letters"][:4]}, "next": "run script"}


def needs_pic(r, n):
    return r["pictures"] == "every" or (r["pictures"] == "half" and n % 2 == 1)


def final(job):
    f = read_json(Path(job) / "quiz_final.json", None)
    if not f:
        raise StepError("quiz", "no quiz_final.json: run check-quiz first", retry=False)
    return f


def all_q(fz):
    return [q for rd in fz["rounds"] for q in rd["questions"]]


# ================================================================================================ spoken lines
def cmd_script(a):
    job = Path(a.job)
    r, fz = recipe(job), final(job)
    L = FX.lang(r["language"])
    rnd = random.Random(r["say_seed"])
    total = fz["total"]
    lines = [{"kind": "intro", "text": fz["intro"]}]
    speak_all = r.get("speak", "all") == "all"
    fact_on = fact_plan(r, fz)
    multi = len(fz["rounds"]) > 1
    last_tpl = None
    for ri, rd in enumerate(fz["rounds"]):
        if multi:
            say = rd["say"] or rnd.choice(L["round"]).format(n=ri + 1, name=rd["name"])
            lines.append({"kind": "round", "round": ri, "text": say})
        for q in rd["questions"]:
            pool = L["q"] if speak_all else FAST_LEADS.get(r["language"], FAST_LEADS["en"])
            tpl = rnd.choice([p for p in pool if p != last_tpl] or pool)
            lead = tpl.format(n=q["n"], total=total)
            last_tpl = tpl
            toks_before = len(lead.split())
            if q["kind"] == "tf":
                tl = rnd.choice(L["tf_lead"])
                text = f"{lead} {tl} {q['q']}"
                n_all = len(text.split())
                appear = [n_all - 1, n_all - 1]
            elif not speak_all:         # pace=fast: only the question is said; the answers pop in one by one at its end
                text = f"{lead} {q['q']}"
                n_all = len(text.split())
                appear = [n_all - 1] * len(q["options"])
            else:
                parts, appear = [f"{lead} {q['q']}"], []
                k_tok = len(parts[0].split())
                for i, o in enumerate(q["options"]):
                    piece = (f"{L['orw']} " if i == len(q["options"]) - 1 else "") + f"{L['letters'][i]}, {o}."
                    appear.append(k_tok + (1 if i == len(q["options"]) - 1 else 0))
                    k_tok += len(piece.split())
                    parts.append(piece)
                text = " ".join(parts)
            lines.append({"kind": "q", "n": q["n"], "text": text, "appear": appear, "lead_tokens": toks_before})
            right = q["options"][q["answer"]]
            if q["kind"] == "tf":
                rev = rnd.choice(L["reveal_tf"]).format(tf=right.lower() if r["language"] != "hi" else right)
            else:
                tpls = [p for p in L["reveal"] if len(right) > 3 or not p.startswith("{opt}")]
                rev = rnd.choice(tpls).format(L=L["letters"][q["answer"]], opt=right)
            said = f"{rev} {q['fact']}" if fact_on[q["n"]] else rev
            lines.append({"kind": "reveal", "n": q["n"], "text": said, "fact": fact_on[q["n"]]})
    lines.append({"kind": "outro", "text": fz["outro"]})
    for ln in lines:
        ln["text"] = re.sub(r"\s+", " ", ln["text"]).strip()
        ln["tokens"] = len(ln["text"].split())
    (job / "script.txt").write_text("\n".join(ln["text"] for ln in lines) + "\n", encoding="utf-8")
    write_json(job / "quiz_lines.json", lines)
    words = sum(ln["tokens"] for ln in lines)
    return {"lines": len(lines), "words": words, "script": str(job / "script.txt"),
            "next": "voice: ai33.py tts --job <dir> --voice <id> (the whole script.txt in one go), then quiz.py plan"}


# ================================================================================================ plan
def pcm(path):
    import numpy as np
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


def pause_at(x, t, before, after, min_ms=90):
    """the middle of the longest quiet run in [t-before, t+after] (never inside a word); None if there is none"""
    import numpy as np
    a, b = max(0, int((t - before) * SR)), min(len(x), int((t + after) * SR))
    fr = SR // 100
    n = (b - a) // fr
    if n < 5:
        return None
    e = np.abs(x[a:a + n * fr]).reshape(n, fr).mean(axis=1)
    quiet = e < max(0.002, float(np.percentile(e, 8)) * 2.5)
    best, k = (0, 0), 0
    while k < n:
        if quiet[k]:
            j = k
            while j < n and quiet[j]:
                j += 1
            if j - k > best[1] - best[0]:
                best = (k, j)
            k = j
        else:
            k += 1
    if (best[1] - best[0]) * 10 < min_ms:
        return None
    return (a + (best[0] + best[1]) * fr / 2) / SR


def cmd_plan(a):
    import eyewisdom as E      # borrowed, not changed: word timings from the AI33 transcript
    job = Path(a.job)
    r, fz = recipe(job), final(job)
    lines = read_json(job / "quiz_lines.json", None)
    if not lines:
        raise StepError("quiz_plan", "no quiz_lines.json: run script first", retry=False)
    if not (job / "voice.mp3").exists():
        raise StepError("quiz_plan", "no voice.mp3: make the voice from script.txt first", retry=False)
    have = (job / "script.txt").read_text(encoding="utf-8").split()
    if len(have) != sum(ln["tokens"] for ln in lines):
        raise StepError("quiz_plan", "script.txt was changed after 'script': run script again, then the voice", retry=False)
    tw, vdur, src = E.timed_words(job)
    x = pcm(job / "voice.mp3")
    starts, k = [], 0
    for ln in lines:
        starts.append(k); k += ln["tokens"]
    wide = src == "word_count"
    cuts, fallback = [0.0], 0
    for i in range(1, len(lines)):
        t = tw[starts[i]][0]
        c = pause_at(x, t, 2.5 if wide else 1.2, 1.2 if wide else 0.25)
        if c is None or c <= cuts[-1] + 0.3:
            c = max(cuts[-1] + 0.3, t - 0.06); fallback += 1
        cuts.append(c)
    cuts.append(vdur)
    think, hold = r["think"], r["reveal_hold"]
    segs, t = [], 0.0
    qmap = {q["n"]: q for q in all_q(fz)}
    for i, ln in enumerate(lines):
        va, vb = cuts[i], cuts[i + 1]
        vlen = vb - va
        if ln["kind"] == "intro":
            d = READ_LEAD + vlen + 0.8
            segs.append({"type": "intro", "t": t, "dur": d, "voice": [va, vb], "voice_at": t + READ_LEAD})
        elif ln["kind"] == "round":
            d = READ_LEAD + vlen + 0.7
            segs.append({"type": "round", "round": ln["round"], "t": t, "dur": d, "voice": [va, vb], "voice_at": t + READ_LEAD})
        elif ln["kind"] == "q":
            appear = [max(0.0, tw[starts[i] + o][0] - va) + READ_LEAD for o in ln["appear"]]
            q = qmap[ln["n"]]
            if q["kind"] == "tf":
                appear = [min(vlen + READ_LEAD, appear[0])] * 2
            elif r.get("speak", "all") == "question":     # not read out: pop in 0.18 s apart as the question ends
                a0 = min(vlen + READ_LEAD, appear[0])
                appear = [a0 + 0.18 * j for j in range(len(appear))]
            d = READ_LEAD + vlen + 0.25 + (0.18 * (len(q["options"]) - 1) if r.get("speak", "all") == "question" and q["kind"] != "tf" else 0)
            segs.append({"type": "read", "n": ln["n"], "t": t, "dur": d, "voice": [va, vb], "voice_at": t + READ_LEAD,
                         "appear": [round(v, 3) for v in appear]})
            t += d
            segs.append({"type": "think", "n": ln["n"], "t": t, "dur": float(think)})
            d = float(think)
        elif ln["kind"] == "reveal":
            d = 0.15 + vlen + hold
            segs.append({"type": "reveal", "n": ln["n"], "t": t, "dur": d, "voice": [va, vb], "voice_at": t + 0.15,
                         "fact": ln.get("fact", True)})
        else:
            d = READ_LEAD + vlen + 2.6
            segs.append({"type": "outro", "t": t, "dur": d, "voice": [va, vb], "voice_at": t + READ_LEAD})
        t += d
    for s in segs:      # whole frames, so video and audio stay together
        s["f0"] = int(round(s["t"] * FPS))
    for s, nx in zip(segs, segs[1:] + [None]):
        s["f1"] = nx["f0"] if nx else int(round(t * FPS))
    # YouTube timestamps: one per round (and the intro), only when there are 3+ and each lasts 10 s+
    ts = []
    if len(fz["rounds"]) > 1:
        ts.append((0.0, "Intro"))
        L = FX.lang(r["language"])
        for s in segs:
            if s["type"] == "round":
                rd = fz["rounds"][s["round"]]
                ts.append((s["t"], f"{L['ui']['round'].title()} {s['round'] + 1}: {rd['name']}"))
        if len(ts) > 1 and ts[1][0] < 10:        # a short intro belongs to round 1
            ts = [(0.0, ts[1][1])] + ts[2:]
        ends = [b for b, _ in ts[1:]] + [t]
        if len(ts) < 3 or any(e - b < 10 for (b, _), e in zip(ts, ends)):
            ts = []
    pl = {"segments": segs, "duration": round(t, 3), "frames": int(round(t * FPS)), "voice_seconds": round(vdur, 3),
          "timing": src, "cuts_without_pause": fallback,
          "timestamps": [f"{E.fmt_ts(b)} {name}" for b, name in ts]}
    write_json(job / "quiz_plan.json", pl)
    return {"duration": round(t, 1), "minutes": round(t / 60, 1), "segments": len(segs), "timing": src,
            "cuts_without_pause": fallback, "timestamps": len(pl["timestamps"])}


# ================================================================================================ pictures
def cmd_prompts(a):
    job = Path(a.job)
    r, fz = recipe(job), final(job)
    look = FX.PIC_LOOKS[r["pic_look"]]
    need = []
    for q in all_q(fz):
        if r["pictures"] == "off" or not needs_pic(r, q["n"]):
            continue
        f = job / "media" / f"q{q['n']:03d}.png"
        if f.exists() and f.stat().st_size > 10000:
            continue
        need.append({"shot": f"q{q['n']:03d}", "kind": "muse_image", "look": r["pic_look"],
                     "prompt": f"{q['picture'].rstrip('.')}. {look}. {FX.PIC_TAIL}", "question": q["q"],
                     "save_as": f"media/q{q['n']:03d}.png"})
    write_json(job / "needs_muse.json", need)
    return {"to_make": len(need), "look": r["pic_look"],
            "next": "make each picture in needs_muse.json (16:9, at least 1280 px wide, prompt as it is, one tool and "
                    "model for the whole video), save it at save_as, look at it, then run check"}


def cmd_check(a):
    job = Path(a.job)
    r, fz = recipe(job), final(job)
    missing, bad = [], []
    for q in all_q(fz):
        if r["pictures"] == "off" or not needs_pic(r, q["n"]):
            continue
        f = job / "media" / f"q{q['n']:03d}.png"
        if not f.exists():
            missing.append(f.stem); continue
        try:
            p = probe(f)
            if p["width"] < 1000 or not (1.4 <= p["width"] / max(1, p["height"]) <= 2.0):
                bad.append(f"{f.stem} ({p['width']}x{p['height']}: needs 16:9, at least 1280 wide)")
        except StepError as e:
            bad.append(f"{f.stem} ({e.msg})")
    if r["language"] == "hi":
        from PIL import features
        if not features.check("raqm"):
            raise StepError("quiz_check", "Hindi text needs Pillow with raqm (pip install --upgrade pillow)", retry=False)
    if missing or bad:
        raise StepError("quiz_check", "pictures missing: " + ", ".join(missing[:40]) + ("; " if missing and bad else "")
                        + ("not usable: " + ", ".join(bad[:10]) if bad else ""), retry=True)
    return {"ok_pictures": sum(1 for q in all_q(fz) if r["pictures"] != "off" and needs_pic(r, q["n"]))}


# ================================================================================================ screens
class Screens:
    """draws every screen of the video once (PIL) and hands out numpy frames"""

    def __init__(self, job, r, fz, logo=None):
        import numpy as np
        self.np = np
        self.job, self.r, self.fz = Path(job), r, fz
        self.pal = FX.tint(FX.PALETTES[r["palette"]], r.get("hue", 0))
        r["_pal"] = self.pal              # FX.card outlines use the tinted palette too (not saved)
        self.L = FX.lang(r["language"])
        self.fs = FX.FONT_SETS[r["fonts"]]
        self.bg = FX.background(r, self.pal)
        self._qbg = {}
        self.total = fz["total"]
        self.logo = None
        if logo and Path(logo).exists():
            from PIL import Image
            lg = Image.open(logo).convert("RGBA")
            lg.thumbnail((150, 80))
            self.logo = lg

    # ---------------------------------------------------------------- geometry
    def has_pic(self, q):
        f = self.job / "media" / f"q{q['n']:03d}.png"
        return self.r["pictures"] != "off" and needs_pic(self.r, q["n"]) and f.exists()

    def geom(self, q):
        lay, pic = self.r["layout"], self.has_pic(q)
        n = len(q["options"])
        if lay in ("flank", "top_pic") and not pic:
            lay = "grid"
        if lay in ("side", "big_pic") and not pic:
            lay = "list"
        g = {"layout": lay, "pic": None}

        def row(y0, y1, x0=140, x1=1780, cnt=n, gap=24):
            w = (x1 - x0 - gap * (cnt - 1)) / cnt
            return [(x0 + k * (w + gap), y0, x0 + k * (w + gap) + w, y1) for k in range(cnt)]

        def col(x0, x1, y0, y1, cnt=n, gap=16):
            h = (y1 - y0 - gap * (cnt - 1)) / cnt
            return [(x0, y0 + k * (h + gap), x1, y0 + k * (h + gap) + h) for k in range(cnt)]

        if lay == "grid":
            g["q"] = (140, 135, 1780, 415)
            g["qtext"] = (660, 150, 1760, 400) if pic else (180, 150, 1740, 400)
            if pic:
                g["pic"] = (165, 152, 635, 398)
            if n == 4:
                g["opts"] = row(448, 588, cnt=2) + row(612, 752, cnt=2)
            else:
                g["opts"] = row(470, 650)
            g["timer"] = ("c", 960, 868, 150)
            g["bar"] = (560, 856, 800, 26)
            g["fact"] = (140, 790, 1780, 1010)
        elif lay == "flank":
            g["q"] = (140, 128, 1780, 330)
            g["qtext"] = (180, 140, 1740, 318)
            g["pic"] = (600, 362, 1320, 767)
            left, right = (140, 570), (1350, 1780)
            if n == 2:
                g["opts"] = [(left[0], 470, left[1], 660), (right[0], 470, right[1], 660)]
            else:
                rows = [(362, 556), (574, 767)]
                g["opts"] = [((left if k % 2 == 0 else right)[0], rows[k // 2][0], (left if k % 2 == 0 else right)[1],
                              rows[k // 2][1]) for k in range(n)]
            g["timer"] = ("c", 960, 880, 140)
            g["bar"] = (600, 868, 720, 24)
            g["fact"] = (140, 796, 1780, 1010)
        elif lay == "side":
            g["pic"] = (100, 140, 900, 590)
            g["q"] = (960, 140, 1820, 430)
            g["qtext"] = (995, 155, 1785, 415)
            g["opts"] = col(960, 1820, 456, 900)
            g["timer"] = ("c", 500, 752, 180)
            g["bar"] = (180, 740, 640, 28)
            g["fact"] = (100, 922, 1820, 1052)
        elif lay == "big_pic":      # pace=fast: the picture is the question (1080x608, like the top picture quizzes)
            g["pic"] = (90, 128, 1170, 736)
            g["q"] = (90, 756, 1170, 902)
            g["qtext"] = (120, 764, 1140, 894)
            g["opts"] = col(1220, 1830, 128, 736, gap=18)
            g["timer"] = ("c", 1525, 826, 128)
            g["bar"] = (1240, 814, 570, 24)
            g["fact"] = (90, 922, 1830, 1052)
        elif lay == "top_pic":
            g["pic"] = (600, 116, 1320, 521)
            g["q"] = (140, 540, 1780, 692)
            g["qtext"] = (180, 548, 1740, 684)
            g["opts"] = row(712, 842)
            g["timer"] = ("c", 1560, 318, 170)
            g["bar"] = (1380, 306, 360, 26)
            g["fact"] = (140, 862, 1780, 1052)
        else:   # list
            g["q"] = (100, 140, 880, 900)
            if pic:
                g["pic"] = (130, 170, 850, 575)
                g["qtext"] = (140, 595, 840, 880)
            else:
                g["qtext"] = (140, 170, 840, 870)
            g["opts"] = col(940, 1820, 150, 900, gap=20)
            g["timer"] = ("c", 960, 988, 118)
            g["bar"] = (560, 976, 800, 26)
            g["fact"] = (100, 922, 1820, 1052)
        return g

    # ---------------------------------------------------------------- pieces
    def header(self, img, q):
        from PIL import ImageDraw
        d = ImageDraw.Draw(img)
        pal, r, n = self.pal, self.r, q["n"]
        head = FX.hexrgb(pal["head"])
        f = FX.font(self.fs[0], 34)
        txt = f"{self.L['ui']['question']} {n} / {self.total}"
        rd = self.fz["rounds"][q["round"]]["name"] if len(self.fz["rounds"]) > 1 else ""
        if r["header"] == "badge":     # a big number badge top left, "/ total" beside it, nothing on the right
            fb = FX.font(self.fs[0], 52)
            num = str(n)
            bw = max(84, int(d.textlength(num, font=fb)) + 40)
            d.rounded_rectangle((94, 18, 100 + bw + 6, 108), 26, fill=(255, 255, 255, 255))
            d.rounded_rectangle((100, 24, 100 + bw, 102), 22, fill=FX.hexrgb(pal["accent"]))
            d.text((100 + bw / 2, 63), num, font=fb, fill=FX.hexrgb(pal["atext"]), anchor="mm")
            ft = FX.font(self.fs[0], 38)
            tot = f"/ {self.total}"
            d.text((100 + bw + 22, 66), tot, font=ft, fill=head, anchor="lm")
            x_after = 100 + bw + 22 + d.textlength(tot, font=ft) + 30
            if rd:
                fr = FX.font(self.fs[0], 30)
                w = d.textlength(rd.upper(), font=fr) + 44
                d.rounded_rectangle((x_after, 38, x_after + w, 88), 25, fill=FX.hexrgb(pal["accent"]))
                d.text((x_after + w / 2, 63), rd.upper(), font=fr, fill=FX.hexrgb(pal["atext"]), anchor="mm")
                x_after += w + 30
            if self.logo is not None:
                img.alpha_composite(self.logo, (int(x_after), 63 - self.logo.height // 2))
            return
        if r["header"] == "pill":
            w = d.textlength(txt, font=f) + 56
            d.rounded_rectangle((1820 - w, 34, 1820, 92), 29, fill=FX.hexrgb(pal["accent"]))
            d.text((1820 - w / 2, 63), txt, font=f, fill=FX.hexrgb(pal["atext"]), anchor="mm")
        else:
            d.text((1820, 63), txt, font=f, fill=head, anchor="rm")
        x_end = 1820 - d.textlength(txt, font=f) - (90 if r["header"] == "pill" else 40)
        x_start = 100
        if rd:
            fr = FX.font(self.fs[0], 30)
            w = d.textlength(rd.upper(), font=fr) + 44
            d.rounded_rectangle((100, 38, 100 + w, 88), 25, fill=FX.hexrgb(pal["accent"]))
            d.text((100 + w / 2, 63), rd.upper(), font=fr, fill=FX.hexrgb(pal["atext"]), anchor="mm")
            x_start = 100 + w + 36
        if self.logo is not None:
            img.alpha_composite(self.logo, (int(x_start), 63 - self.logo.height // 2))
            x_start += self.logo.width + 30
        if r["header"] == "bar" or (r["header"] == "dots" and self.total > 25):
            track = (255, 255, 255, 60) if FX.lum(pal["bg1"]) < 150 else (0, 0, 0, 40)
            d.rounded_rectangle((x_start, 56, x_end, 70), 7, fill=track)
            d.rounded_rectangle((x_start, 56, x_start + (x_end - x_start) * n / self.total, 70), 7, fill=FX.hexrgb(pal["accent"]))
        elif r["header"] == "dots":
            step = min(46, (x_end - x_start) / max(1, self.total))
            for k in range(self.total):
                cx = x_start + step * (k + 0.5)
                rr = 8 if k + 1 != n else 12
                col = FX.hexrgb(pal["accent"]) if k + 1 <= n else ((255, 255, 255, 70) if FX.lum(pal["bg1"]) < 150 else (0, 0, 0, 50))
                d.ellipse((cx - rr, 63 - rr, cx + rr, 63 + rr), fill=col)

    def picture(self, img, q, box):
        from PIL import Image, ImageDraw, ImageOps
        src = Image.open(self.job / "media" / f"q{q['n']:03d}.png").convert("RGB")
        x0, y0, x1, y1 = [int(v) for v in box]
        w, h = x1 - x0, y1 - y0
        fr = self.r["frame"]
        if fr == "polaroid":
            m, mb = 14, 14
            ph = ImageOps.fit(src, (w - 2 * m, h - m - mb), Image.LANCZOS)
            card = Image.new("RGBA", (w, h), (255, 255, 255, 255))
            card.paste(ph, (m, m))
            ang = (q["n"] % 5 - 2) * 0.8
            card = card.rotate(ang, resample=Image.BICUBIC, expand=True)
            FX.card(img, (x0 + 6, y0 + 6, x1 - 6, y1 - 6), (0, 0, 0, 0), {"card": "soft_shadow", "palette": self.r["palette"]})
            img.alpha_composite(card, (x0 + (w - card.width) // 2, y0 + (h - card.height) // 2))
            return
        if fr == "sticker":       # photo inset 12 px, radius 18, in a white rounded card with a drop shadow
            FX.card(img, box, (255, 255, 255, 255), {"card": "round_shadow", "palette": self.r["palette"]})
            m = 12
            ph = ImageOps.fit(src, (w - 2 * m, h - 2 * m), Image.LANCZOS).convert("RGBA")
            mask = Image.new("L", ph.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, ph.width - 1, ph.height - 1), 18, fill=255)
            ph.putalpha(mask)
            img.alpha_composite(ph, (x0 + m, y0 + m))
            return
        ph = ImageOps.fit(src, (w, h), Image.LANCZOS).convert("RGBA")
        rad = {"rounded": 26, "plain": 0, "border": 18}[fr]
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), rad, fill=255)
        ph.putalpha(mask)
        FX.card(img, box, (0, 0, 0, 0), {"card": "soft_shadow", "palette": self.r["palette"]})
        img.alpha_composite(ph, (x0, y0))
        if fr == "border":
            ImageDraw.Draw(img).rounded_rectangle((x0, y0, x1, y1), rad, outline=FX.hexrgb(self.pal["accent"]), width=8)

    def option_patch(self, q, k, box, state):
        """one answer card as a small RGBA patch (box padded 40 px for its shadow) -> (patch, x, y)"""
        from PIL import Image, ImageDraw
        pad = 44
        x0, y0, x1, y1 = [int(v) for v in box]
        im = Image.new("RGBA", (x1 - x0 + 2 * pad, y1 - y0 + 2 * pad), (0, 0, 0, 0))
        lb = (pad, pad, pad + x1 - x0, pad + y1 - y0)
        pal, r = self.pal, self.r
        fill, tcol, outline, glow = FX.hexrgb(pal["card"]), FX.hexrgb(pal["ctext"]), None, None
        cross = r["reveal"] == "cross"
        if state == "good":
            if r["reveal"] == "outline":
                outline, glow = FX.hexrgb(pal["good"]), FX.hexrgb(pal["good"], 170)
            else:
                fill, tcol = FX.hexrgb(pal["good"]), FX.hexrgb(pal["gtext"])
        FX.card(im, lb, fill, r, outline=outline, glow=glow)
        if state == "good" and r["reveal"] == "outline":
            rad, _ = FX.card_geom(r, lb)
            ImageDraw.Draw(im).rounded_rectangle(lb, rad, outline=FX.hexrgb(pal["good"]), width=9)
        tx = FX.label(im, k, lb, r, self.L["letters"], state, pal, filled=not (state == "good" and r["reveal"] == "outline"))
        d = ImageDraw.Draw(im)
        right = lb[2] - (80 if state == "good" or cross else 26)
        f, lines, lh = FX.fit(d, q["options"][k], self.fs[2], right - tx, lb[3] - lb[1] - 20, 58, 26, max_lines=2)
        FX.draw_lines(d, lines, f, lh, 0, (lb[1] + lb[3]) / 2, tcol, x_left=tx)
        if state == "good" and r["reveal"] != "stamp":
            cx, cy = lb[2] - 46, (lb[1] + lb[3]) / 2
            ck = FX.hexrgb(pal["gtext"]) if r["reveal"] != "outline" else FX.hexrgb(pal["good"])
            d.line([(cx - 20, cy), (cx - 6, cy + 15), (cx + 20, cy - 16)], fill=ck, width=10, joint="curve")
        if state == "dim":
            a = im.getchannel("A").point(lambda v: int(v * 0.42))
            im.putalpha(a)
            if cross:              # a red circle with a white X on every wrong answer (drawn after the dimming)
                d = ImageDraw.Draw(im)
                cx, cy = lb[2] - 46, (lb[1] + lb[3]) / 2
                rr = min(28, (lb[3] - lb[1]) / 2 - 8)
                d.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), fill=(229, 57, 53, 255), outline=(255, 255, 255, 255), width=3)
                q_ = rr * 0.45
                d.line([(cx - q_, cy - q_), (cx + q_, cy + q_)], fill=(255, 255, 255, 255), width=6)
                d.line([(cx - q_, cy + q_), (cx + q_, cy - q_)], fill=(255, 255, 255, 255), width=6)
        return im, x0 - pad, y0 - pad

    def stamp_patch(self, size):
        from PIL import Image, ImageDraw
        s = max(8, int(size))
        im = Image.new("RGBA", (s * 2, s * 2), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.ellipse((0, 0, s * 2 - 1, s * 2 - 1), fill=(255, 255, 255, 255))
        d.ellipse((7, 7, s * 2 - 8, s * 2 - 8), fill=FX.hexrgb(self.pal["good"]))
        c = s
        d.line([(c - s * 0.45, c), (c - s * 0.12, c + s * 0.32), (c + s * 0.48, c - s * 0.36)], fill=(255, 255, 255, 255),
               width=max(4, s // 5), joint="curve")
        return im.resize((s, s), Image.LANCZOS)

    def fact_patch(self, q, box):
        from PIL import Image, ImageDraw
        x0, y0, x1, y1 = [int(v) for v in box]
        im = Image.new("RGBA", (x1 - x0, y1 - y0), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        dark = FX.lum(self.pal["bg1"]) < 150
        d.rounded_rectangle((0, 0, x1 - x0 - 1, y1 - y0 - 1), 24, fill=(0, 0, 0, 120) if dark else (255, 255, 255, 190))
        fl = FX.font(self.fs[0], 28)
        lab = self.L["ui"]["fact"]
        lw = d.textlength(lab, font=fl) + 40
        d.rounded_rectangle((24, 18, 24 + lw, 62), 22, fill=FX.hexrgb(self.pal["accent"]))
        d.text((24 + lw / 2, 40), lab, font=fl, fill=FX.hexrgb(self.pal["atext"]), anchor="mm")
        tc = (255, 255, 255, 255) if dark else (30, 30, 40, 255)
        f, lines, lh = FX.fit(d, q["fact"], self.fs[2], x1 - x0 - 80, y1 - y0 - 86, 40, 24, max_lines=3)
        FX.draw_lines(d, lines, f, lh, (x1 - x0) / 2, 72 + (y1 - y0 - 72) / 2, tc)
        return im, x0, y0

    # ---------------------------------------------------------------- screens
    def bg_arr(self, bg=None):
        if bg is not None and bg is not self.bg:
            return self.arr(bg)
        if not hasattr(self, "_bga"):
            self._bga = self.arr(self.bg)
        return self._bga

    def bg_for(self, q):
        """bg_shift=per_question: question n gets background copy (n-1) % count (same layout, a new colour)"""
        if self.r.get("bg_shift", "off") != "per_question":
            return self.bg
        if "pals" not in self._qbg:
            self._qbg["pals"] = FX.question_palettes(self.pal)
        pals = self._qbg["pals"]
        i = (q["n"] - 1) % len(pals)
        if i == 0:
            return self.bg
        if i not in self._qbg:
            self._qbg[i] = FX.background(self.r, pals[i])
        return self._qbg[i]

    def arr(self, img):
        return self.np.ascontiguousarray(self.np.asarray(img.convert("RGB")))

    def question(self, q):
        """-> dict of numpy frames and patches for one question"""
        from PIL import ImageDraw
        g = self.geom(q)
        qbg = self.bg_for(q)
        base = qbg.copy()
        self.header(base, q)
        FX.card(base, g["q"], FX.hexrgb(self.pal["qcard"]), self.r)
        d = ImageDraw.Draw(base)
        tx0, ty0, tx1, ty1 = g["qtext"]
        mx = 72 if g["layout"] != "list" else 66
        f, lines, lh = FX.fit(d, q["q"], self.fs[1], tx1 - tx0, ty1 - ty0, mx, 30, max_lines=5)
        FX.draw_lines(d, lines, f, lh, (tx0 + tx1) / 2, (ty0 + ty1) / 2, FX.hexrgb(self.pal["qtext"]))
        if g["pic"]:
            self.picture(base, q, g["pic"])
        normal = [self.option_patch(q, k, b, "normal") for k, b in enumerate(g["opts"])]
        full = base.copy()
        for im, x, y in normal:
            full.alpha_composite(im, (x, y))
        rev = base.copy()
        good_k = q["answer"]
        for k, b in enumerate(g["opts"]):
            if k != good_k:
                im, x, y = self.option_patch(q, k, b, "dim")
                rev.alpha_composite(im, (x, y))
        gim, gx, gy = self.option_patch(q, good_k, g["opts"][good_k], "good")
        rev_nofact = rev.copy()
        rev_nofact.alpha_composite(gim, (gx, gy))
        fim, fx, fy = self.fact_patch(q, g["fact"])
        rev_fact = rev_nofact.copy()
        rev_fact.alpha_composite(fim, (fx, fy))
        gb = g["opts"][good_k]
        A = {"base": self.arr(base), "full": self.arr(full), "rev_fact": self.arr(rev_fact)}
        bga = self.bg_arr(qbg)
        m = (A["base"] == bga).all(2) & (A["full"] == bga).all(2) & (A["rev_fact"] == bga).all(2)
        if self.r["timer"] in ("bar", "traffic"):
            bx, by, bw, bh = g["bar"]; m[max(0, by - 60):by + bh + 60, max(0, bx - 40):bx + bw + 150] = False
        else:
            _, cx, cy, sz = g["timer"]; m[max(0, cy - sz):cy + sz, max(0, cx - sz):cx + sz] = False
        zoom = None
        if g["pic"] and self.r.get("zoom", "off") != "off" and self.r["frame"] != "polaroid":
            from PIL import Image, ImageDraw, ImageOps
            x0, y0, x1, y1 = [int(v) for v in g["pic"]]
            w, h = x1 - x0, y1 - y0
            src = Image.open(self.job / "media" / f"q{q['n']:03d}.png").convert("RGB")
            big = self.np.asarray(ImageOps.fit(src, (int(w * 1.12), int(h * 1.12)), Image.LANCZOS))
            rad = {"rounded": 26, "plain": 0, "border": 18, "sticker": 18}[self.r["frame"]]
            inset = 5 if self.r["frame"] == "border" else 0
            if self.r["frame"] == "sticker":          # the photo sits 12 px inside its white card
                x0, y0, w, h, inset = x0 + 12, y0 + 12, w - 24, h - 24, 0
                big = self.np.asarray(ImageOps.fit(src, (int(w * 1.12), int(h * 1.12)), Image.LANCZOS))
            mk = Image.new("L", (w, h), 0)
            ImageDraw.Draw(mk).rounded_rectangle((inset, inset, w - 1 - inset, h - 1 - inset), rad, fill=255)
            zoom = {"big": big, "a": (self.np.asarray(mk).astype(self.np.float32) / 255)[..., None], "box": (x0, y0, w, h)}
        return {"g": g, "base": A["base"], "full": A["full"], "rev": self.arr(rev_nofact), "mask": m.astype(self.np.float32),
                "zoom": zoom, "good_box": gb, "rev_fact": A["rev_fact"], "rev_dims": self.arr(rev),
                "pops": [(self.np.asarray(im), x, y) for im, x, y in normal],
                "good": (gim, gx, gy), "stamp_at": (gb[2] - 46, (gb[1] + gb[3]) / 2)}

    def title_card(self, kind, rnd=None):
        from PIL import ImageDraw
        img = self.bg.copy()
        d = ImageDraw.Draw(img)
        pal, st = self.pal, self.r["intro"]
        head = FX.hexrgb(pal["head"])
        if kind == "intro":
            title = self.fz["title"] or ""
            sub = self.L["ui"]["sub"].format(n=self.total, t=self.r["think"])
            if st == "stripe":
                d.polygon([(0, 330), (W, 250), (W, 650), (0, 730)], fill=FX.hexrgb(pal["accent"], 235))
                tcol = FX.hexrgb(pal["atext"])
            elif st == "boxed":
                FX.card(img, (220, 290, 1700, 690), FX.hexrgb(pal["qcard"]), self.r)
                tcol = FX.hexrgb(pal["qtext"])
            else:
                tcol = head
            f, lines, lh = FX.fit(d, title, self.fs[0], 1380, 330, 104, 44, max_lines=3, lh=1.12)
            FX.draw_lines(d, lines, f, lh, W / 2, 490, tcol)
            fs = FX.font(self.fs[2], 44)
            d.text((W / 2, 800), sub, font=fs, fill=FX.hexrgb(pal["accent"]) if st != "stripe" else head, anchor="mm")
        elif kind == "round":
            rd = self.fz["rounds"][rnd]
            fl = FX.font(self.fs[0], 54)
            d.text((W / 2, 400), f"{self.L['ui']['round']} {rnd + 1}", font=fl, fill=FX.hexrgb(pal["accent"]), anchor="mm")
            f, lines, lh = FX.fit(d, rd["name"], self.fs[0], 1500, 300, 150, 60, max_lines=2, lh=1.1)
            FX.draw_lines(d, lines, f, lh, W / 2, 590, head)
        else:   # outro: what the score means
            n = self.total
            edges = [0, int(n * 0.4) + 1, int(n * 0.65) + 1, int(n * 0.85) + 1, n + 1]
            bands = [(edges[i], edges[i + 1] - 1) for i in range(4)]
            names = self.L["ui"]["tiers"]
            keep = [i for i, (lo, hi) in enumerate(bands) if lo <= hi]
            bands, names = [bands[i] for i in keep], names[-len(keep):]
            fh = FX.font(self.fs[0], 70)
            d.text((W / 2, 230), self.L["ui"]["score"], font=fh, fill=head, anchor="mm")
            for k, ((lo, hi), name) in enumerate(zip(bands, names)):
                y0 = 340 + k * 150
                FX.card(img, (460, y0, 1460, y0 + 124), FX.hexrgb(pal["card"]), self.r)
                d = ImageDraw.Draw(img)
                fr = FX.font(self.fs[0], 50)
                d.rounded_rectangle((482, y0 + 18, 742, y0 + 106), 20, fill=FX.hexrgb(pal["accent"]))
                d.text((612, y0 + 62), f"{lo}–{hi}" if lo != hi else str(lo), font=fr, fill=FX.hexrgb(pal["atext"]), anchor="mm")
                f2, lines, lh = FX.fit(d, name, self.fs[1], 660, 100, 52, 28, max_lines=1)
                d.text((780, y0 + 62), lines[0], font=f2, fill=FX.hexrgb(pal["ctext"]), anchor="lm")
        return self.arr(img)


# ================================================================================================ render
def blit(frame, patch, x, y, alpha=1.0):
    """composite an RGBA numpy patch onto an RGB numpy frame at (x, y), clipped"""
    import numpy as np
    ph, pw = patch.shape[:2]
    x, y = int(round(x)), int(round(y))
    fx0, fy0, fx1, fy1 = max(0, x), max(0, y), min(W, x + pw), min(H, y + ph)
    if fx1 <= fx0 or fy1 <= fy0:
        return
    p = patch[fy0 - y:fy1 - y, fx0 - x:fx1 - x]
    a = p[..., 3:4].astype(np.float32) * (alpha / 255.0)
    reg = frame[fy0:fy1, fx0:fx1].astype(np.float32)
    frame[fy0:fy1, fx0:fx1] = (reg + (p[..., :3].astype(np.float32) - reg) * a).astype(np.uint8)


def blend(a, b, t):
    try:
        import cv2
        return cv2.addWeighted(a, 1 - t, b, t, 0)
    except ImportError:
        import numpy as np
        return (a.astype(np.float32) * (1 - t) + b.astype(np.float32) * t).astype(np.uint8)


_DRIP = {}


def drip_profile():
    """per-column drip lengths (fixed): two sine waves plus 16 half-ellipse drops, 0..max"""
    import numpy as np
    if "p" not in _DRIP:
        x = np.arange(W, dtype=np.float32)
        p = 22 * np.sin(x / 97.0) + 14 * np.sin(x / 37.0 + 1.3)
        rnd = random.Random(1717)
        for _ in range(16):
            cx, hw, ln = rnd.uniform(0, W), rnd.uniform(14, 36), rnd.uniform(60, 170)
            u = (x - cx) / hw
            p += np.where(np.abs(u) < 1, ln * np.sqrt(np.clip(1 - u * u, 0, 1)), 0)
        p -= p.min()
        _DRIP["p"] = p.astype(np.float32)
    return _DRIP["p"]


def change(prev, new, kind, k, n, col=None):
    """frame k of n of a screen change from prev to new (col = the accent colour for drip / iris)"""
    import numpy as np
    t = (k + 1) / n
    e = 1 - (1 - t) ** 3
    if kind == "fade" or prev is None:
        return blend(prev if prev is not None else new, new, e)
    if kind == "drip":         # a curtain in the accent colour pours down with drops, its top edge follows and uncovers
        prof = drip_profile()
        D = float(prof.max())
        ease = lambda v: v * v * (3 - 2 * v)
        e1 = ease(min(1.0, t / 0.62))
        e2 = ease(max(0.0, (t - 0.38) / 0.62))
        bottom = e1 * (H + D) - D + prof
        top = e2 * (H + D) - D + 0.6 * prof
        y = np.arange(H, dtype=np.float32)[:, None]
        newm = y < top[None, :]
        curm = (y < bottom[None, :]) & ~newm
        c = np.array(col if col is not None else (255, 196, 0), np.uint8)
        out = prev.copy()
        out[curm] = c
        out[newm] = new[newm]
        return out
    if kind == "iris":         # the new screen opens as a circle from the centre, ringed white and accent, over the old one
        if "d" not in _DRIP:
            yy, xx = np.mgrid[0:H, 0:W]
            _DRIP["d"] = np.sqrt((xx - W / 2) ** 2 + (yy - H / 2) ** 2).astype(np.float32)
        dist = _DRIP["d"]
        rad = e * (math.hypot(W, H) / 2 + 24)
        R = int(min(math.hypot(W, H) / 2 + 2, rad + 20))
        x0, x1 = max(0, int(W / 2 - R)), min(W, int(W / 2 + R) + 1)
        y0, y1 = max(0, int(H / 2 - R)), min(H, int(H / 2 + R) + 1)
        dd = dist[y0:y1, x0:x1]
        out = prev.copy()
        reg = prev[y0:y1, x0:x1].astype(np.float32)
        c = np.array(col if col is not None else (255, 196, 0), np.float32)
        for edge, src in ((rad + 18, c), (rad + 12, np.array((255, 255, 255), np.float32)),
                          (rad, new[y0:y1, x0:x1].astype(np.float32))):   # outermost first
            a = np.clip(edge - dd + 0.5, 0, 1)[..., None]
            reg = reg + (src - reg) * a
        out[y0:y1, x0:x1] = reg.astype(np.uint8)
        return out
    s = int(W * e)
    out = np.empty_like(new)
    if kind == "slide":
        out[:, :W - s] = prev[:, s:]
        out[:, W - s:] = new[:, :s]
    else:   # wipe
        out[:] = prev
        out[:, :s] = new[:, :s]
    return out


def mix_audio(job, r, pl, music_path, music_db):
    import numpy as np
    x = pcm(job / "voice.mp3")
    total = int(pl["frames"] / FPS * SR) + SR
    voice = np.zeros(total, np.float32)
    fx = np.zeros(total, np.float32)
    act = np.zeros(total // 480 + 2, np.float32)          # 100 Hz voice-activity map for the music ducking
    tk, tk_hi = FX.tick(r["tick"]), FX.tick(r["tick"], urgent=True)
    ch, wh, pp = FX.chime(r["chime"]), FX.whoosh(), FX.pop()

    def put(buf, y, t):
        o = int(t * SR)
        if 0 <= o < len(buf):
            e = min(len(buf), o + len(y))
            buf[o:e] += y[:e - o]
    for s in pl["segments"]:
        t0 = s["f0"] / FPS
        if s.get("voice"):
            a, b = int(s["voice"][0] * SR), int(s["voice"][1] * SR)
            seg = x[a:b].copy()
            n = min(len(seg), SR // 100)
            if n:
                seg[:n] *= np.linspace(0, 1, n, dtype=np.float32); seg[-n:] *= np.linspace(1, 0, n, dtype=np.float32)
            put(voice, seg, s["voice_at"])
            act[int(s["voice_at"] * 100):int((s["voice_at"] + len(seg) / SR) * 100)] = 1
        if s["type"] in ("read", "intro", "round", "outro"):
            put(fx, wh, t0)
        if s["type"] == "read":
            for ap in sorted(set(s["appear"])):
                put(fx, pp, t0 + ap)
        if s["type"] == "think":
            secs = int(round(s["dur"]))
            for k in range(secs):
                put(fx, tk_hi if secs - k <= 3 else tk, t0 + k)
        if s["type"] == "reveal":
            put(fx, ch, t0)
    mus = np.zeros(total, np.float32)
    if music_path == "auto":
        mus = FX.music(r["music"], r["music_seed"], total / SR)
    elif music_path and music_path != "none":
        mus = pcm(music_path)
        if len(mus):
            mus = np.tile(mus, int(math.ceil(total / len(mus))))[:total]
            fade = 2 * SR
            mus[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
    if len(mus) < total:
        mus = np.pad(mus, (0, total - len(mus)))
    g_hi, g_lo = 10 ** (music_db / 20), 10 ** ((music_db - 6) / 20)
    k = np.ones(25, np.float32) / 25                     # 0.25 s ramps
    sm = np.convolve(act, k, mode="same")
    env = np.interp(np.arange(total) / 480, np.arange(len(sm)), g_hi + (g_lo - g_hi) * np.clip(sm, 0, 1)).astype(np.float32)
    y = voice + fx * 0.7 + mus[:total] * env
    peak = float(np.abs(y).max()) or 1
    y = (y / max(peak / 0.97, 1.0))[:int(pl["frames"] / FPS * SR)]
    out = job / "render" / "quiz_mix.wav"
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((np.clip(y, -1, 1) * 32767).astype("<i2").tobytes())
    return out


def cmd_render(a):
    import numpy as np
    job = Path(a.job)
    r, fz = recipe(job), final(job)
    pl = read_json(job / "quiz_plan.json", None)
    if not pl:
        raise StepError("quiz_render", "no quiz_plan.json: run plan first", retry=False)
    if r["pictures"] != "off":
        cmd_check(a)
    t_start = time.time()
    audio = mix_audio(job, r, pl, a.music, a.music_db)
    sc = Screens(job, r, fz, a.logo)
    qmap = {q["n"]: q for q in all_q(fz)}
    (job / "out").mkdir(parents=True, exist_ok=True)
    tmp = job / "out" / "video.tmp.mp4"
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-i", str(audio), "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "veryfast", "-tune", "animation",
           "-crf", "20", "-g", "240", "-pix_fmt", "yuv420p", "-af", "loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000",
           "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest", str(tmp)]
    ff = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    written = [0]
    prog = job / "state" / "render_progress.json"
    effects = r.get("ambient", "none") != "none" or r.get("zoom", "off") != "off" or r.get("sparkle", "none") != "none"
    amb = FX.Ambient(r.get("ambient", "none"), r["music_seed"], sc.pal) if r.get("ambient", "none") != "none" else None
    ctx = {"mask": None, "zoom": None, "z0": 0, "zlen": 1, "burst": None, "b0": 0, "no_zoom": False}
    last = [None]
    qframes = {}
    for s_ in pl["segments"]:
        if s_.get("n"):
            qframes[s_["n"]] = qframes.get(s_["n"], 0) + s_["f1"] - s_["f0"]

    def zoomed(out):
        z = ctx["zoom"]
        x0, y0, w, h = z["box"]
        big = z["big"]
        bh, bw = big.shape[:2]
        p = min(1.0, max(0.0, (written[0] - ctx["z0"]) / max(1, ctx["zlen"])))
        e = p * p * (3 - 2 * p)
        c = 1.0 - 0.13 * e
        cw, chh = int(bw * c), int(bh * c)
        shift = {"slow_in": 0.0, "in_left": -0.5, "in_right": 0.5}[r["zoom"]] * (bw - cw)
        cx0 = int((bw - cw) / 2 + shift)
        cy0 = int((bh - chh) / 2)
        cx0 = max(0, min(bw - cw, cx0))
        crop = big[cy0:cy0 + chh, cx0:cx0 + cw]
        try:
            import cv2
            img = cv2.resize(crop, (w, h), interpolation=cv2.INTER_LINEAR)
        except ImportError:
            from PIL import Image
            img = np.asarray(Image.fromarray(crop).resize((w, h), Image.BILINEAR))
        reg = out[y0:y0 + h, x0:x0 + w].astype(np.float32)
        out[y0:y0 + h, x0:x0 + w] = (reg + (img.astype(np.float32) - reg) * z["a"]).astype(np.uint8)

    def decorate(fr):
        out = fr.copy()
        if ctx["zoom"] is not None and not ctx["no_zoom"]:
            zoomed(out)
        if amb is not None and ctx["mask"] is not None:
            amb.draw(out, written[0] / FPS, ctx["mask"])
        if ctx["burst"] is not None:
            ctx["burst"].draw(out, (written[0] - ctx["b0"]) / FPS)
        return out

    def emit(fr, times=1):
        for _ in range(times):
            w_ = decorate(fr) if effects else fr
            ff.stdin.write(w_.data)
            last[0] = w_
            written[0] += 1
            if written[0] % (FPS * 20) == 0:
                write_json(prog, {"frames": written[0], "of": pl["frames"], "t": time.time()})

    def pulse_of(f_in_sec):
        return 1 + 0.14 * max(0.0, 1 - f_in_sec / 7)

    cur_q = None
    timer_kind = r["timer"]
    accent = FX.hexrgb(sc.pal["accent"])[:3]
    for s in pl["segments"]:
        nf = s["f1"] - s["f0"]
        if nf <= 0:
            continue
        typ = s["type"]
        if typ in ("intro", "round", "outro"):
            scr = sc.title_card(typ, s.get("round"))
            ctx.update(mask=(scr == sc.bg_arr()).all(2).astype(np.float32), zoom=None, burst=None)
            k = min(TRANS_LONG if r["transition"] in ("drip", "iris") else TRANS, nf)
            prev = last[0]
            for i in range(k):
                emit(change(prev, scr, r["transition"], i, k, accent))
            emit(scr, nf - k)
            continue
        q = qmap[s["n"]]
        if typ == "read":
            cur_q = sc.question(q)
            base = cur_q["base"]
            k = min(TRANS_LONG if r["transition"] in ("drip", "iris") else TRANS, nf)
            prev = last[0]
            ctx.update(mask=cur_q["mask"], zoom=cur_q["zoom"], z0=s["f0"] + k, zlen=qframes[q["n"]] - k, burst=None,
                       no_zoom=True)
            for i in range(k):
                emit(change(prev, base, r["transition"], i, k, accent))
            ctx["no_zoom"] = False
            cur = base.copy()
            pops = [int(round(t * FPS)) for t in s["appear"]]
            done = [False] * len(pops)
            for f in range(k, nf):
                anim = False
                fr = None
                for j, p0 in enumerate(pops):
                    if done[j] or f < p0:
                        continue
                    pr = (f - p0 + 1) / POP
                    pim, px, py = cur_q["pops"][j]
                    if pr >= 1:
                        blit(cur, pim, px, py); done[j] = True
                    else:
                        if fr is None:
                            fr = cur.copy()
                        e = 1 - (1 - pr) ** 3
                        blit(fr, pim, px, py + 30 * (1 - e), e)
                        anim = True
                emit(fr if anim else cur)
            if not all(done):       # an answer whose word came too late still shows before the countdown
                cur = cur_q["full"]
            prev = cur
        elif typ == "think":
            full = cur_q["full"]
            g = cur_q["g"]
            fr = full.copy()
            last_key = None
            sec_prev, f_in = None, 0
            for f in range(nf):
                left = 1 - f / nf
                secs = max(1, math.ceil(s["dur"] * left - 1e-6))
                f_in = 0 if secs != sec_prev else f_in + 1
                sec_prev = secs
                pu = round(pulse_of(f_in), 3)
                if timer_kind in ("bar", "traffic"):
                    bx, by, bw, bh = g["bar"]
                    key = (round(left * bw), secs, pu)
                    if key != last_key:
                        fr[:] = full
                        patch = np.asarray(FX.timer_patch(timer_kind, left, secs, sc.pal, (bw, bh)))
                        if timer_kind == "traffic":      # the patch is padded by the bar height on every side
                            blit(fr, patch, bx - bh, by - bh)
                        else:
                            blit(fr, patch, bx, by)
                        fnum = FX.font(("Inter.ttf", "Black"), int(40 * pu))
                        from PIL import Image, ImageDraw
                        lab = Image.new("RGBA", (110, 70), (0, 0, 0, 0))
                        ImageDraw.Draw(lab).text((45, 35), str(secs), font=fnum, fill=FX.hexrgb(sc.pal["head"]), anchor="mm")
                        blit(fr, np.asarray(lab), bx + bw + 14 + (16 if timer_kind == "traffic" else 0), by + bh / 2 - 35)
                        last_key = key
                else:
                    _, cx, cy, size = g["timer"]
                    key = (round(left * 240), secs, pu)
                    if key != last_key:
                        fr[:] = full
                        patch = np.asarray(FX.timer_patch(timer_kind, left, secs, sc.pal, (size, size), pulse=pu))
                        blit(fr, patch, cx - size / 2, cy - size / 2)
                        last_key = key
                emit(fr)
            prev = fr.copy()
        elif typ == "reveal":
            rev, rev_fact = cur_q["rev"], cur_q["rev_fact"]
            if not s.get("fact", True):     # pace=fast: this question's fact is not said, so no fact card either
                rev_fact = rev
            if r.get("sparkle", "none") != "none":
                ctx.update(burst=FX.Burst(r["sparkle"], cur_q["good_box"], sc.pal, q["n"]), b0=s["f0"] + 3)
            k = min(9, nf)
            for i in range(k):
                fr = blend(prev, rev, (i + 1) / k)
                if r["reveal"] in ("pop", "cross"):
                    gim, gx, gy = cur_q["good"]
                    sc_ = 1 + 0.07 * math.sin(math.pi * (i + 1) / k)
                    from PIL import Image
                    big = gim.resize((int(gim.width * sc_), int(gim.height * sc_)), Image.BILINEAR)
                    fr = cur_q["rev_dims"].copy()
                    blit(fr, np.asarray(big), gx - (big.width - gim.width) / 2, gy - (big.height - gim.height) / 2)
                emit(fr)
            stamp_frames = 8 if r["reveal"] == "stamp" else 0
            sx, sy = cur_q["stamp_at"]
            fact_in = int(0.35 * FPS)
            settled = None
            for f in range(k, nf):
                if f < k + fact_in:
                    fr = blend(rev, rev_fact, (f - k + 1) / fact_in)
                else:
                    if settled is None:
                        settled = rev_fact.copy()
                        if stamp_frames:
                            blit(settled, np.asarray(sc.stamp_patch(74)), sx - 37, sy - 37)
                    fr = settled
                if stamp_frames and f < k + stamp_frames:
                    size = 74 * (1.6 - 0.6 * (f - k + 1) / stamp_frames)
                    fr = fr.copy()
                    blit(fr, np.asarray(sc.stamp_patch(size)), sx - size / 2, sy - size / 2)
                elif stamp_frames and f < k + fact_in:
                    fr = fr.copy()
                    blit(fr, np.asarray(sc.stamp_patch(74)), sx - 37, sy - 37)
                emit(fr)
    ff.stdin.close()
    rc = ff.wait()
    if rc != 0 or not tmp.exists():
        raise StepError("quiz_render", f"ffmpeg failed ({rc})", retry=True)
    tmp.replace(job / "out" / "video.mp4")
    write_texts(job, pl, fz)
    res = cmd_verify(a)
    record(job, r, fz)
    res.update(render_seconds=round(time.time() - t_start), speed=round(pl["duration"] / max(1, time.time() - t_start), 2))
    return res


def write_texts(job, pl, fz):
    ts = pl["timestamps"]
    (job / "timestamps.txt").write_text(("\n".join(ts) + "\n") if ts else "", encoding="utf-8")
    intro = job / "description_intro.txt"
    head = intro.read_text(encoding="utf-8").strip() if intro.exists() else ""
    body = head
    if ts:
        body = (head + "\n\n" if head else "") + "Timestamps:\n" + "\n".join(ts)
    (job / "description.txt").write_text(body + "\n", encoding="utf-8")


def record(job, r, fz):
    """remember the questions (never again in a later video) and the look (the next videos keep away from it)"""
    wd = work_dir(job)
    led = read_json(wd / "quiz_ledger.json", {}) or {}
    me, now = jid(job), int(time.time())
    for q in all_q(fz):
        led[sig_of(q)] = {"job": me, "t": now, "a": q["options"][q["answer"]][:60]}
    write_json(wd / "quiz_ledger.json", led)
    looks = read_json(wd / "quiz_looks.json", {}) or {}
    looks[me] = {"t": now, "v": FX.pack(r)}       # every video, never trimmed (about 180 bytes a video)
    write_json(wd / "quiz_looks.json", looks)


def cmd_verify(a):
    import numpy as np
    job = Path(a.job)
    pl = read_json(job / "quiz_plan.json", {}) or {}
    v = job / "out" / "video.mp4"
    if not v.exists():
        raise StepError("quiz_verify", "no out/video.mp4: render first", retry=False)
    p = probe(v)
    probs = []
    if (p.get("width"), p.get("height")) != (W, H):
        probs.append(f"size {p.get('width')}x{p.get('height')}")
    if not p.get("has_audio"):
        probs.append("no audio")
    if abs(p["duration"] - pl["duration"]) > 0.6:
        probs.append(f"video {p['duration']:.2f} s, planned {pl['duration']:.2f} s")
    # a frame in every 10th reveal must not be black or empty
    revs = [s for s in pl["segments"] if s["type"] == "reveal"][::10] or []
    for s in revs[:12]:
        t = (s["f0"] + s["f1"]) / 2 / FPS
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", str(v), "-frames:v", "1", "-vf",
                              "scale=96:54", "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True).stdout
        if len(raw) == 96 * 54:
            fr = np.frombuffer(raw, np.uint8)
            if fr.std() < 6:
                probs.append(f"flat frame at {t:.1f} s")
    if probs:
        raise StepError("quiz_verify", "; ".join(probs), retry=False)
    return {"video_s": round(p["duration"], 2), "minutes": round(p["duration"] / 60, 1), "checked_frames": len(revs[:12]),
            "timestamps": len(pl.get("timestamps") or [])}


# ================================================================================================ cli
def cli():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    x = sp.add_parser("recipe"); x.add_argument("--job", required=True); x.add_argument("--notes", default="")
    x.add_argument("--language", default=""); x.add_argument("--minutes", type=float, default=0)
    x.add_argument("--title", default="", help="the row's Title: its numbers are kept (40 Questions, 8 Seconds Each)")
    x = sp.add_parser("size"); x.add_argument("--minutes", type=float, required=True); x.add_argument("--think", type=int, default=7)
    for name in ("check-quiz", "script", "plan", "prompts", "check", "verify"):
        x = sp.add_parser(name); x.add_argument("--job", required=True)
    x = sp.add_parser("render"); x.add_argument("--job", required=True)
    x.add_argument("--music", default="auto", help="auto (made new for this video) | none | a music file")
    x.add_argument("--music-db", type=float, default=-21.0); x.add_argument("--logo", default="")
    a = ap.parse_args()
    fn = {"recipe": cmd_recipe, "size": cmd_size, "check-quiz": cmd_check_quiz, "script": cmd_script, "plan": cmd_plan,
          "prompts": cmd_prompts, "check": cmd_check, "render": cmd_render, "verify": cmd_verify}[a.cmd]
    main_wrap(lambda: fn(a))


if __name__ == "__main__":
    cli()
