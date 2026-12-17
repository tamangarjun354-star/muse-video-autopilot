"""Share what was already used between several Muse accounts that make videos for the same channel (17 Dec 2026).

Each Muse keeps its own history in $WORK: fingerprints.json (documentary looks and plans), used_clips.json (stock
clips, 120 days), quiz_looks.json (quiz looks) and quiz_ledger.json (quiz questions). Two Muse accounts never saw
each other's files, so the second one could repeat the first one's looks, clips and questions.

  python3 history.py export --work <WORK> --out <file.json>
      -> this Muse's OWN entries (keys / jobs without "@") of those files, plus its salt
  python3 history.py merge  --work <WORK> --in <file.json> [<file.json> ...]
      -> adds other Muses' entries, the key (job name) or the job field marked "@<first 8 chars of their salt>";
         never changes this Muse's own entries, skips its own export, drops used clips older than 120 days

SKILL.md R1 step 8b downloads every history_*.json from Settings.shared_history_folder and merges them; step 10
exports this Muse's file there after each video. Ends with one JSON line like the other scripts.
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import StepError, main_wrap, read_json, write_json  # noqa: E402

CLIP_DAYS = 120
# file -> how an entry names its video: "key" = the dict key is the job name; "job" = the entry's "job" field
FILES = {
    "fingerprints.json": "key",
    "used_clips.json": "job",
    "quiz_looks.json": "key",       # quiz looks: a second Muse avoids the first one's looks
    "quiz_ledger.json": "job",      # quiz questions: never asked again by any Muse of the channel
}


def salt_of(work):
    p = Path(work) / "channel_salt.txt"
    if not p.exists():   # made the same way common.channel_salt does, so a Muse that has made no video yet can export
        import uuid
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(uuid.uuid4().hex + "\n", encoding="utf-8")
    return p.read_text(encoding="utf-8").strip()


def own(name, mode, entries):
    if mode == "key":
        return {k: v for k, v in entries.items() if "@" not in k}
    return {k: v for k, v in entries.items() if "@" not in str((v or {}).get("job", ""))}


def cmd_export(a):
    work = Path(a.work)
    salt = salt_of(work)
    out = {"salt": salt, "t": time.time(), "files": {}}
    counts = {}
    for name, mode in FILES.items():
        mine = own(name, mode, read_json(work / name, default={}) or {})
        out["files"][name] = mine
        counts[name] = len(mine)
    write_json(a.out, out)
    return {"out": str(a.out), "salt8": salt[:8], "entries": counts}


def cmd_merge(a):
    work = Path(a.work)
    me = salt_of(work)
    now = time.time()
    added = {n: 0 for n in FILES}
    installs, skipped = [], []
    for src in a.inp:
        try:
            data = read_json(src)
        except (StepError, ValueError) as e:
            skipped.append(f"{Path(src).name}: {getattr(e, 'msg', e)}")
            continue
        salt = str(data.get("salt", "")).strip()
        if not salt:
            skipped.append(f"{Path(src).name}: no salt")
            continue
        if salt == me:
            continue                      # this Muse's own export
        tag = "@" + salt[:8]
        installs.append(salt[:8])
        for name, mode in FILES.items():
            theirs = (data.get("files") or {}).get(name) or {}
            if not theirs:
                continue
            cur = read_json(work / name, default={}) or {}
            for k, v in theirs.items():
                if not isinstance(v, dict):
                    continue
                if name == "used_clips.json" and now - float(v.get("t", 0)) > CLIP_DAYS * 86400:
                    continue
                if mode == "key":
                    key = k if "@" in k else k + tag
                    if key in cur and "@" not in key:
                        continue
                    if cur.get(key) != v:
                        cur[key] = v
                        added[name] += 1
                else:
                    if k in cur and "@" not in str(cur[k].get("job", "")):
                        continue          # this Muse's own entry wins
                    job = str(v.get("job", ""))
                    vv = dict(v, job=job if "@" in job else job + tag)
                    if cur.get(k) != vv:
                        cur[k] = vv
                        added[name] += 1
            if name == "used_clips.json":
                cur = {k: v for k, v in cur.items() if now - float(v.get("t", 0)) <= 400 * 86400}
            write_json(work / name, cur)      # quiz_looks.json is never trimmed (every look stays comparable)
    return {"installs": sorted(set(installs)), "videos_added": added, "skipped": skipped}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    x = sp.add_parser("export"); x.add_argument("--work", required=True); x.add_argument("--out", required=True)
    x = sp.add_parser("merge"); x.add_argument("--work", required=True)
    x.add_argument("--in", dest="inp", nargs="+", required=True)
    a = ap.parse_args()
    return {"export": cmd_export, "merge": cmd_merge}[a.cmd](a)


if __name__ == "__main__":
    main_wrap(main)
