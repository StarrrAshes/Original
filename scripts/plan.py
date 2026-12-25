"""Game plan after the draft, learned from how past fights went.

Attack first: for every hero, compare fights where the enemy hit it more than usual (its share of
all hits its team took) with the rest. The hero whose focusing goes together with the most wins is
the target; on my own side the same number says whom to protect.
Goal: some heroes win more in short fights, others in long ones. The two teams' leanings are compared."""
import numpy as np

LEAST = 30     # fights a hero needs before anything is said about it
PULL = 40      # small samples are pulled toward 50%
CLEAR = 0.02   # a smaller difference than this is not called a target
AVOID = 0.05   # and "leave for last" needs at least this much


def teams(matches):
    """One row per team that was attacked: heroes left after the ban, their numbers, and who won."""
    rows = []
    for m in matches:
        for s in ("first", "second"):
            live = [i for i, c in enumerate(m[s]["picks"]) if c != m[s]["postban"]]
            dealt, took, healed = (np.array([m["fight"][s][i][k] for i in live], float) for k in range(3))
            if took.sum() > 0:
                rows.append(([m[s]["picks"][i] for i in live], took / took.sum(), dealt / max(dealt.sum(), 1),
                             m["winner"] == s, m["fight"]["turns"]))
    return rows


def rate(won, n):
    return (won + PULL / 2) / (n + PULL)


def logit(p):
    return float(np.log(p / (1 - p)))


def lean(plan, codes):
    return sum(plan["heroes"][c]["lean"] for c in codes if c in plan["heroes"])


def learn(matches):
    rows = teams(matches)
    middle = float(np.median([m["fight"]["turns"] for m in matches]))
    each = {}
    for codes, took, dealt, won, turns in rows:
        for c, a, b in zip(codes, took, dealt):
            each.setdefault(c, []).append((a, b, won, turns <= middle))
    heroes = {}
    for c, v in each.items():
        a = np.array(v, float)
        if len(a) < LEAST:
            continue
        usual = float(np.median(a[:, 0]))
        hit, won, short = a[:, 0] > usual, a[:, 2] == 1, a[:, 3] == 1

        def count(mask, result):
            return [int(mask.sum()), int((mask & result).sum())]

        # hit and rest count wins of the attackers; short and long count wins of the hero's own team
        more, rest, fast, slow = count(hit, ~won), count(~hit, ~won), count(short, won), count(~short, won)
        heroes[c] = {"focus": round(rate(more[1], more[0]) - rate(rest[1], rest[0]), 4),
                     "lean": round(logit(rate(fast[1], fast[0])) - logit(rate(slow[1], slow[0])), 4),
                     "usual": round(usual, 4), "dealt": round(float(a[:, 1].mean()), 4),
                     "hit": more, "rest": rest, "short": fast, "long": slow}
    plan = {"fights": len(matches), "turns": middle, "heroes": heroes, "clear": 0}
    gaps = [abs(lean(plan, x[0]) - lean(plan, y[0])) for x, y in zip(rows[::2], rows[1::2])]
    plan["clear"] = round(float(np.median(gaps)), 4) if gaps else 0  # the clearer half of drafts gets a goal
    return plan


def advise(plan, mine, foes):
    """mine and foes: heroes left after the bans. Mirrored by plan() in site/engine.js."""
    H = plan["heroes"]
    order = sorted((c for c in foes if c in H), key=lambda c: -H[c]["focus"])
    own = sorted((c for c in mine if c in H), key=lambda c: -H[c]["focus"])
    target, sure = (order[0], True) if order and H[order[0]]["focus"] >= CLEAR else (None, False)
    if order and not sure:
        target = max(order, key=lambda c: H[c]["dealt"])  # no clear target: their main damage dealer
    edge = lean(plan, mine) - lean(plan, foes)
    return {"target": target, "sure": sure,
            "last": order[-1] if order and H[order[-1]]["focus"] <= -AVOID and order[-1] != target else None,
            "protect": own[0] if own and H[own[0]]["focus"] >= CLEAR else None,
            "goal": "fast" if edge > plan["clear"] else "slow" if edge < -plan["clear"] else "even"}


def test(matches):
    """Learn on the older 80%, then see whether teams that did what the plan says won more."""
    cut = int(len(matches) * 0.8)
    plan, newer = learn(matches[:cut]), matches[cut:]
    out = {k: [0, 0] for k in ("focused", "not", "last_hit", "last_not", "fast_short", "fast_long")}

    def add(key, won):
        out[key][0] += 1; out[key][1] += bool(won)

    drafts = 0
    for m in newer:
        rows = teams([m])
        if len(rows) < 2:
            continue
        for me, foe in ((rows[0], rows[1]), (rows[1], rows[0])):
            drafts += 1
            tip = advise(plan, me[0], foe[0])
            share = dict(zip(foe[0], foe[1]))
            if tip["sure"]:
                add("focused" if share[tip["target"]] > plan["heroes"][tip["target"]]["usual"] else "not", me[3])
            if tip["last"]:
                add("last_hit" if share[tip["last"]] > plan["heroes"][tip["last"]]["usual"] else "last_not", me[3])
            if tip["goal"] == "fast":
                add("fast_short" if me[4] <= plan["turns"] else "fast_long", me[3])
    return {"test": len(newer), "drafts": drafts, **{k: {"n": n, "win_rate": w / n if n else None} for k, (n, w) in out.items()}}
