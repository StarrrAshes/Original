"""Patterns for the site: pairs that do better or worse together than their own win rates explain,
and roughly how fast the fastest hero in a fight is.

Only pairs are used. Groups of three looked great in older matches but not in newer ones: luck."""
import itertools
from collections import defaultdict

import numpy as np

LEAST = 40    # games together before a pair is judged
PULL = 60     # small samples are pulled toward "no bonus"
STRONG = 0.04  # a pair is named when it is this far from what is expected


def teams(matches):
    """The four heroes that fought, and whether they won."""
    for m in matches:
        for s in ("first", "second"):
            yield sorted(c for c in m[s]["picks"] if c != m[s]["postban"]), m["winner"] == s


def single(matches):
    count = defaultdict(lambda: [0, 0])
    for team, won in teams(matches):
        for c in team:
            count[c][0] += 1; count[c][1] += won
    return {c: float(np.log((w + 25) / (n - w + 25))) for c, (n, w) in count.items()}


def tally(matches, alone):
    """games, wins and expected wins of every pair."""
    out = defaultdict(lambda: [0, 0, 0.0])
    for team, won in teams(matches):
        chance = 1 / (1 + np.exp(-sum(alone.get(c, 0) for c in team)))
        for pair in itertools.combinations(team, 2):
            x = out[pair]; x[0] += 1; x[1] += won; x[2] += chance
    return out


def pairs(matches):
    """[hero, hero, games, wins, expected win rate, bonus], best first."""
    out = []
    for (a, b), (n, w, e) in tally(matches, single(matches)).items():
        bonus = (w - e) / (n + PULL)
        if n >= LEAST and abs(bonus) >= STRONG:
            out.append([a, b, n, int(w), round(e / n, 3), round(bonus, 3)])
    return sorted(out, key=lambda x: -x[5])


def test(matches):
    """Name pairs on the older 80%, then see how they did in the newer 20%."""
    cut = int(len(matches) * 0.8)
    alone, named = single(matches[:cut]), pairs(matches[:cut])
    newer = tally(matches[cut:], alone)
    out = {}
    for label, group in (("good", [p for p in named if p[5] > 0]), ("bad", [p for p in named if p[5] < 0])):
        n, w, e = (sum(newer[a, b][i] for a, b, *_ in group if (a, b) in newer) for i in range(3))
        out[label] = {"pairs": len(group), "games": n, "win_rate": w / n if n else None, "expected": e / n if n else None}
    return out


def speed_level(matches, slow):
    """Roughly how fast the fastest hero is. The turn gauge starts at 100 for the fastest hero and in proportion for
    the rest, so a hero whose speed is known gives away the fastest one. Players' speeds are not published; `slow` holds
    heroes that are not built for speed, with the speed of a modest build. One fight is off by about 20%, but the four
    heroes agree on the middle within about 6% of each other's average."""
    found = []
    for m in matches:
        each = [slow[c] * 100 / f[6] for s in ("first", "second") for c, f in zip(m[s]["picks"], m["fight"][s])
                if c in slow and c != m[s]["postban"] and f[6]]
        if each:
            found.append(float(np.median(each)))
    if len(found) < 500:
        return None
    quarter, half = np.percentile(found, [25, 50]).round()
    return {"quarter": int(quarter), "half": int(half), "fights": len(found)}
