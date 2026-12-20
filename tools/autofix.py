"""Render, listen, nudge, repeat: until every cut sounds the way the edit says.

    python tools/autofix.py <edit.json> [--rounds 4]

Each round runs typeset.py --audio (sound only, so a round takes about a minute), then verify.py,
then writes 30 ms nudges into the edit's "nudges" map for every flagged cut:
  clip_start -> in  -0.03     leak_start -> in  +0.03
  clip_end   -> out +0.03     leak_end   -> out -0.03
A cut that is still flagged after 2 nudges was not a cut problem: usually the ASR mishearing a
syllable at a join (了 -> 呢), sometimes a join inside one breath that no cut point can fix.
Its nudges are reverted and it is listed as "listen" in <name>_verify.md. If it is a real
problem, the AI rewrites that line with another take or a cut at a pause.
The loop ends with one full render (picture, review cut, every aspect the edit asks for) that
matches the final nudges, and prints the pause audit. Pauses of 0.25 s or longer are listed in
<name>_pauses.md; the AI shortens them in the edit unless they are meant.
"""
import argparse, json, subprocess, sys
from pathlib import Path

from settings import ASR_PYTHON, load_edit

HERE = Path(__file__).parent
STEP, MAX_TRIES = 0.03, 2
MOVE = {"clip_start": ("in", -STEP), "leak_start": ("in", +STEP),
        "clip_end": ("out", +STEP), "leak_end": ("out", -STEP)}


def render_and_verify(path, out, name, rnd):
    print(f"--- round {rnd}: render + verify", flush=True)
    subprocess.run([sys.executable, str(HERE / "typeset.py"), str(path), "--audio"], check=True,
                   stdout=subprocess.DEVNULL)
    r = subprocess.run([ASR_PYTHON, "-X", "utf8", str(HERE / "verify.py"), str(out / f"{name}_a.wav")], capture_output=True,
                       text=True, encoding="utf-8", errors="ignore")
    if r.returncode not in (0, 2):
        raise RuntimeError(r.stderr)
    print("\n".join(l for l in r.stdout.splitlines() if l.startswith(("-", "|"))), flush=True)
    return json.loads((out / f"{name}_verify.json").read_text(encoding="utf-8"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("edit")
    ap.add_argument("--rounds", type=int, default=4)
    a = ap.parse_args()
    path = Path(a.edit)
    edit = load_edit(path)
    out = edit["out"]
    name = edit["name"]
    tries, given_up = {}, set()
    for rnd in range(1, a.rounds + 1):
        flagged = render_and_verify(path, out, name, rnd)
        edit = json.loads(path.read_text(encoding="utf-8"))
        nudges = edit.setdefault("nudges", {})
        changed = False
        for f in flagged:
            key = f.get("key")
            if not key or key in given_up:
                continue
            if tries.get(key, 0) >= MAX_TRIES:  # nudging did not help: not a cut-point problem
                given_up.add(key)
                if nudges.pop(key, None):
                    changed = True
                continue
            tries[key] = tries.get(key, 0) + 1
            for kind in f["kinds"]:
                side, step = MOVE[kind]
                nudges.setdefault(key, {})[side] = round(nudges.get(key, {}).get(side, 0) + step, 3)
                changed = True
        path.write_text(json.dumps(edit, ensure_ascii=False, indent=1), encoding="utf-8")
        if not flagged or not changed:
            break
    else:
        # last round changed nudges: listen once more so the report matches the edit
        flagged = render_and_verify(path, out, name, "final")
    print("--- full render", flush=True)
    r = subprocess.run([sys.executable, str(HERE / "typeset.py"), str(path), "--review"], check=True,
                       capture_output=True, text=True, encoding="utf-8", errors="ignore")
    for l in r.stdout.splitlines():
        if l.startswith(("wrote", "pauses")):
            print(l, flush=True)
    if not flagged:
        print("clean: every cut says what the edit says")
        return
    left = [f for f in flagged if f.get("key")]
    print(f"done: {len(left)} cut(s) to listen to (nudging did not change what the ASR hears):")
    for f in left:
        print(f"  #{f['id']} {f['key']}  {'; '.join(f['detail'])}")


if __name__ == "__main__":
    main()
