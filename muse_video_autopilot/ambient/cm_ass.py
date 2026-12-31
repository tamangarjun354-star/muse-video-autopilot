r"""cm_ass - Caption Maker captions burned INSIDE the Ambient render (one encode).                  Made by Arjun Tamang

10 Dec 2026 (Arjun: "abended wala ma content banayra caption walama deda jhan xeto huni hudai na"): Caption Maker makes
only the .ass of the voice (make_captions.py), Ambient burns it while it renders - no second full encode afterwards.

Ambient renders long videos in parallel parts; write_part() gives each part its own .ass with times moved to the part.
A caption that runs across a part's edge is cut in two: the second half starts at 0 of the next part with its animation
continued, not restarted (\t / \move / \fade / \fad / karaoke times are moved by the time already shown)."""
import re

_TS = re.compile(r"^(\d+):(\d{1,2}):(\d{1,2}(?:\.\d+)?)$")


def _sec(ts):
    m = _TS.match(ts.strip())
    if not m:
        return 0.0
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def _ts(t):
    t = max(0.0, t)
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _num(x):
    return f"{x:g}" if abs(x - round(x)) > 1e-9 else str(int(round(x)))


def _shift_tags(text, cut_ms, dur_ms):
    """the override tags of a caption whose first cut_ms are already shown in the part before"""
    if cut_ms <= 0:
        return text

    def t_repl(m):
        body = m.group(1)
        parts = body.split(",")
        nums = []
        for p in parts[:3]:
            try:
                nums.append(float(p))
            except ValueError:
                break
        if len(nums) >= 2:                       # \t(t1,t2[,accel],tags)
            t1, t2 = nums[0] - cut_ms, nums[1] - cut_ms
            rest = ",".join(parts[len(nums):]) if len(nums) == 3 else ",".join(parts[2:])
            acc = (_num(nums[2]) + ",") if len(nums) == 3 else ""
            if t2 <= 0:
                return rest                      # finished already: its end state from the start
            if t1 < 0:                           # half way: start at the state it has reached now (linear guess)
                return f"\\t({_num(t1)},{_num(t2)},{acc}{rest})"
            return f"\\t({_num(t1)},{_num(t2)},{acc}{rest})"
        return m.group(0)                        # \t(tags) / \t(accel,tags): over the whole caption - kept

    text = re.sub(r"\\t\(((?:[^()]|\([^()]*\))*)\)", t_repl, text)

    def move_repl(m):
        v = [float(x) for x in m.group(1).split(",")]
        if len(v) == 6:
            x1, y1, x2, y2, t1, t2 = v
        elif len(v) == 4:
            x1, y1, x2, y2 = v
            t1, t2 = 0.0, dur_ms + cut_ms
        else:
            return m.group(0)
        t1, t2 = t1 - cut_ms, t2 - cut_ms
        if t2 <= 0:
            return f"\\pos({_num(x2)},{_num(y2)})"
        if t1 < 0:                               # where it is now
            k = -t1 / max(1e-6, t2 - t1)
            x1, y1, t1 = x1 + (x2 - x1) * k, y1 + (y2 - y1) * k, 0.0
        return f"\\move({_num(x1)},{_num(y1)},{_num(x2)},{_num(y2)},{_num(t1)},{_num(t2)})"

    text = re.sub(r"\\move\(([^()]*)\)", move_repl, text)

    def fad_repl(m):
        a, b = [float(x) for x in m.group(1).split(",")[:2]]
        a = max(0.0, a - cut_ms)                 # the fade-in already happened in the part before
        return f"\\fad({_num(a)},{_num(b)})"

    text = re.sub(r"\\fad\(([^()]*)\)", fad_repl, text)

    def fade_repl(m):
        v = [float(x) for x in m.group(1).split(",")]
        if len(v) != 7:
            return m.group(0)
        a1, a2, a3, t1, t2, t3, t4 = v
        t = [x - cut_ms for x in (t1, t2, t3, t4)]
        t = [max(0.0, x) for x in t]
        return "\\fade(" + ",".join(_num(x) for x in (a1, a2, a3, *t)) + ")"

    text = re.sub(r"\\fade\(([^()]*)\)", fade_repl, text)

    left = [cut_ms / 10.0]                       # karaoke: \k \K \kf \ko in centiseconds

    def k_repl(m):
        kind, cs = m.group(1), float(m.group(2))
        if left[0] <= 0:
            return m.group(0)
        take = min(cs, left[0])
        left[0] -= take
        return f"\\{kind}{_num(cs - take)}"

    text = re.sub(r"\\(kf|ko|K|k)(\d+(?:\.\d+)?)", k_repl, text)
    return text


class CMAss:
    """all captions of one video from a Caption Maker .ass; write_part() = the .ass of one render part"""

    def __init__(self, path, fontsdir=""):
        self.path, self.fontsdir = path, fontsdir or ""
        raw = open(path, encoding="utf-8-sig").read().splitlines()
        self.head, self.items, self.fmt = [], [], None
        in_ev = False
        for ln in raw:
            if ln.strip().lower() == "[events]":
                in_ev = True
                self.head.append(ln)
                continue
            if in_ev and ln.lower().startswith("format:"):
                self.fmt = [x.strip().lower() for x in ln.split(":", 1)[1].split(",")]
                self.head.append(ln)
                continue
            if in_ev and ln.startswith(("Dialogue:", "Comment:")):
                if ln.startswith("Comment:"):
                    continue
                n = len(self.fmt or []) or 10
                body = ln.split(":", 1)[1].lstrip()
                f = body.split(",", n - 1)
                if len(f) < n:
                    continue
                si, ei = (self.fmt.index("start"), self.fmt.index("end")) if self.fmt else (1, 2)
                self.items.append((_sec(f[si]), _sec(f[ei]), f, si, ei))
                continue
            if not in_ev:
                self.head.append(ln)
        if not self.fmt:
            raise ValueError("not a captions .ass (no [Events] Format line)")

    def end(self):
        return max((e for s, e, *_ in self.items), default=0.0)

    def write_part(self, out, t0, dur):
        t1 = t0 + dur
        ti = len(self.fmt) - 1                   # Text is the last field
        ev = []
        for s, e, f, si, ei in self.items:
            if e <= t0 or s >= t1:
                continue
            a, b = max(s, t0) - t0, min(e, t1) - t0
            if b - a < 0.005:
                continue
            g = list(f)
            g[si], g[ei] = _ts(a), _ts(b)
            cut = max(0.0, t0 - s)
            if cut > 0:
                g[ti] = _shift_tags(g[ti], cut * 1000.0, (b - a) * 1000.0)
            ev.append("Dialogue: " + ",".join(g))
        with open(out, "w", encoding="utf-8") as fh:
            fh.write("\n".join(self.head) + "\n" + "\n".join(ev) + "\n")
        return len(ev)
