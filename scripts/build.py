"""Turn the saved matches into the small data files the website loads.

Writes to site/data only when everything succeeded, so a failed update leaves the
last good version in place."""
import base64
import json
import os
import shutil
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone

import numpy as np

import backtest
import patterns
import plan
from engine import ROOT, Table, block, discount, known, load_matches, train

OUT = os.path.join(ROOT, "site", "data")
SIDES = ("first", "second")
ENGINE_DAYS = 120  # older matches stay in the tier list but no longer shape the advice
FOUNDRY = "world_steam"  # plays only against itself and lacks some heroes, so it gets its own engine
USUAL = "c5089"  # Midnight Gala Lilias
ENOUGH_FIGHTS = 1000  # before a server gets a game plan


def read(name):
    with open(os.path.join(ROOT, "data", name), encoding="utf8") as f:
        return json.load(f)


def pack(matrix, scale):
    """Whole numbers in 16 bits, or 32 for counts, as text: small to download and instant to read."""
    whole = np.rint(np.asarray(matrix, float) * scale)
    if scale == 1:
        return base64.b64encode(whole.astype("<i4").tobytes()).decode()
    if np.abs(whole).max(initial=0) > 32767:
        raise ValueError("value does not fit in 16 bits")
    return base64.b64encode(whole.astype("<i2").tobytes()).decode()


def model_file(t, model, matches, fights, keep=()):
    H, rows = t.H, np.arange(t.M)
    b1, b2, b3, b4 = model.beta
    g1, g2 = model.gamma
    # Plain counts, shown to the user next to every claim.
    with_n = np.zeros((H, H), int); with_w = np.zeros((H, H), int)
    vs_n = np.zeros((H, H), int); vs_w = np.zeros((H, H), int)
    won = t.won.astype(int)
    on = np.stack([np.arange(5)[None] != t.ban[:, s][:, None] for s in (0, 1)], 1)
    for i in range(5):
        for j in range(5):
            for s, w in ((0, won), (1, 1 - won)):
                r = on[:, s, i] & on[:, 1 - s, j]
                a, b = t.picks[:, s, i][r], t.picks[:, 1 - s, j][r]
                np.add.at(vs_n, (a, b), 1); np.add.at(vs_w, (a, b), w[r])
                if i != j:
                    r = on[:, s, i] & on[:, s, j]
                    a, b = t.picks[:, s, i][r], t.picks[:, s, j][r]
                    np.add.at(with_n, (a, b), 1); np.add.at(with_w, (a, b), w[r])
    played = np.zeros((2, H), int); wins = np.zeros((2, H), int); picked = np.zeros((2, H), int)
    for s, w in ((0, won), (1, 1 - won)):
        for j in range(5):
            np.add.at(picked[s], t.picks[:, s, j], 1)
            r = on[:, s, j]
            np.add.at(played[s], t.picks[r, s, j], 1); np.add.at(wins[s], t.picks[r, s, j], w[r])

    # Prebans: how often the other side gets to use a hero when nobody bans it, times how much it wins.
    age = t.day.max() - t.day
    weight = 0.5 ** (age / model.cfg["half_life"])
    open_weight = ((~t.prebanned) * weight[:, None]).sum(0)
    has = np.zeros((2, H))
    for s in (0, 1):
        for j in range(5):
            has[s] += np.bincount(t.picks[:, s, j], weight, H)
    presence = has / np.maximum(open_weight, 1e-9)
    preban_rate = (t.prebanned * weight[:, None]).sum(0) / weight.sum()

    def r(x, d=4):
        return np.round(np.asarray(x, float), d).tolist()

    return {
        "plan": plan.learn(fights) if len(fights) >= ENOUGH_FIGHTS else None,
        "speed": patterns.speed_level(fights, read("benchmarks.json")["slow"]),
        "pairs": patterns.pairs(matches),
        "codes": t.heroes, "keep": {**{c: float(k) for c, k in zip(t.heroes, t.keep) if k < 1}, **dict(keep)},
        "base": r(b1 * model.base), "risk": r(model.ban_rate), "banned": r(b4 * model.banned),
        "prior": r(model.prior), "presence": r(presence), "prebanRate": r(preban_rate), "strength": r(model.p),
        "played": played.tolist(), "wins": wins.tolist(), "picked": picked.tolist(),
        "synergy": pack(b2 * model.synergy, 10000), "matchup": pack(b3 * model.matchup, 10000),
        "withLift": pack(g1 * model.with_lift, 5000), "vsLift": pack(g2 * model.vs_lift, 5000),
        "withN": pack(with_n, 1), "withW": pack(with_w, 1), "vsN": pack(vs_n, 1), "vsW": pack(vs_w, 1),
    }


def gear_file(matches, artifacts, least=0):
    """Best sets and artifact per hero: highest win rate, pulled toward the hero's own rate,
    among choices used in at least 10% of that hero's games."""
    sets = defaultdict(lambda: defaultdict(lambda: [0, 0])); arts = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    total = defaultdict(lambda: [0, 0])
    for m in matches:
        for s in SIDES:
            team, won = m[s], m["winner"] == s
            for code, equip, art in zip(team["picks"], team["sets"], team["artifacts"]):
                if code == team["postban"]:
                    continue
                total[code][0] += 1; total[code][1] += won
                if equip:
                    x = sets[code][tuple(sorted(equip))]; x[0] += 1; x[1] += won
                if art:
                    x = arts[code][art]; x[0] += 1; x[1] += won

    def best(options, code):
        n, w = total[code]
        rate = (w + 15) / (n + 30)
        ranked = sorted(((v + 30 * rate) / (k + 30), k, v, o) for o, (k, v) in options.items() if k >= 0.1 * n)
        return [{"use": o, "games": k, "wins": v} for _, k, v, o in ranked[::-1][:2]]

    out = {}
    for code in total:
        if total[code][0] < least:
            continue
        a = best(arts[code], code)
        for x in a:
            x["use"] = artifacts.get(x["use"], x["use"])
        out[code] = {"sets": best(sets[code], code), "artifacts": a}
    return out


def season_name(code, seasons):
    """The site gives matches between two seasons the code of the earlier one plus a letter."""
    if code in seasons:
        return seasons[code]
    return f"After {seasons[code[:-1]]}" if code[:-1] in seasons else code


def tier_file(matches, seasons):
    """Counts per season, server and side; the page adds up whatever the filters select."""
    groups = {}
    for m in matches:
        out_of_play = set(m["first"]["prebans"]) | set(m["second"]["prebans"])
        for s in SIDES:
            team = m[s]
            g = groups.setdefault((m["season"], team["server"], s), {"n": 0, "h": defaultdict(lambda: [0, 0, 0, 0])})
            g["n"] += 1
            for code in team["picks"]:
                x = g["h"][code]  # picked, played, won, prebanned
                x[0] += 1
                if code != team["postban"]:
                    x[1] += 1; x[2] += m["winner"] == s
            for code in out_of_play:
                g["h"][code][3] += 1
    used = sorted({k[0] for k in groups}, key=lambda c: max(m["date"] for m in matches if m["season"] == c), reverse=True)
    return {"seasons": [{"code": c, "name": season_name(c, seasons)} for c in used],
            "groups": [{"season": k[0], "server": k[1], "side": k[2], "n": g["n"], "heroes": g["h"]} for k, g in sorted(groups.items())]}


def parity_file(t, model, tips, count=200):
    """Answers from this engine, so tests/parity.html can confirm the website computes the same."""
    rng = np.random.default_rng(7)
    cases = []
    for row in rng.choice(t.M, min(count, t.M), replace=False):
        rows = np.array([row]); step = int(rng.integers(0, 10))
        side, slot, own, other = known(step)
        mine, foes = t.picks[rows][:, side, own], t.picks[rows][:, 1 - side, other]
        score = discount(block(t, rows, model.candidates(side, slot, mine, foes), side, own, other), t.keep)[0]
        enemy = np.where(t.keep > 0, block(t, rows, model.next_pick(side, slot, mine, foes), side, own, other)[0], -np.inf)
        ban = backtest.postban(model, t.picks[rows, side], t.picks[rows, 1 - side], 1 - side)[0]
        name = lambda ids: [t.heroes[i] for i in ids]
        top = np.argsort(-score, kind="stable")[:5]
        likely = np.argsort(-enemy, kind="stable")[:3]
        cases.append({"side": side, "slot": slot, "mine": name(mine[0]), "foes": name(foes[0]),
                      "out": name(np.flatnonzero(t.prebanned[row])), "top": name(top), "scores": score[top].round(4).tolist(),
                      "next": name(likely), "nextScores": enemy[likely].round(4).tolist(),
                      "full": [name(t.picks[row, side]), name(t.picks[row, 1 - side])], "ban": int(ban)})
        if tips:
            left = [[t.heroes[c] for j, c in enumerate(t.picks[row, s]) if j != t.ban[row, s]] for s in (side, 1 - side)]
            cases[-1]["left"], cases[-1]["plan"] = left, plan.advise(tips, *left)
    return cases


def on_foundry(match):
    return FOUNDRY in (match["first"]["server"], match["second"]["server"])


def foundry_keep(t, rows, limited):
    """How much each hero counts as a pick on Foundry, judged from the given matches: in full after
    30 games there and in proportion below that. Limited heroes are also measured against Midnight
    Gala Lilias, the one most players took from the selector: picked half as often, counts half."""
    on = np.arange(5)[None, None] != t.ban[rows][:, :, None]
    games = np.bincount(t.picks[rows][on], minlength=t.H)
    picked = np.bincount(t.picks[rows].ravel(), minlength=t.H)
    usual = max([picked[i] for i, c in enumerate(t.heroes) if c == USUAL], default=0)
    keep = np.clip(games / 30, 0.01, 1)
    for i, code in enumerate(t.heroes):
        if code in limited["normal"]:
            keep[i] = 1
        elif code in limited["absent"] and not picked[i]:
            keep[i] = 0
        elif code in limited["absent"] or code in limited["selector"]:
            keep[i] = np.clip(keep[i] * picked[i] / max(usual, 1), 0.01, 1)
    return keep.round(3)


def main():
    matches = load_matches()
    previous = os.path.join(OUT, "meta.json")
    if os.path.exists(previous):
        with open(previous, encoding="utf8") as f:
            before = json.load(f)["matches"]
        if len(matches) < before:
            sys.exit(f"STOPPED: only {len(matches)} matches, there were {before} before")
    if len(matches) < 1000 and "--small" not in sys.argv:
        sys.exit(f"STOPPED: only {len(matches)} matches, not enough to build from")
    newest = datetime.fromisoformat(matches[-1]["date"][:19])
    recent = [m for m in matches if (newest - datetime.fromisoformat(m["date"][:19])).days <= ENGINE_DAYS]
    here, rest = [m for m in recent if on_foundry(m)], [m for m in recent if not on_foundry(m)]
    if len(here) < 1000 and "--small" not in sys.argv:
        sys.exit(f"STOPPED: only {len(here)} Foundry matches, not enough to build from")

    # Foundry: tested on its own newest matches, helped by the other servers only if that proved useful.
    both = Table(recent)
    local = np.array([on_foundry(m) for m in recent])
    limited = read("limited.json")
    t = Table(rest)
    with ProcessPoolExecutor(1) as pool:  # both servers' engines are tested at the same time
        main_job = pool.submit(backtest.run, t)
        f_report, f_cfg = backtest.run(both, local, lambda rows: foundry_keep(both, rows, limited))
        report, cfg = main_job.result()
    model = train(t, np.arange(t.M), cfg)  # the live site learns from every recent match
    table, others = backtest.helped(both, local, f_cfg["borrow"])
    f_model = train(table, np.flatnonzero(local), f_cfg, others)
    foundry = both.part(np.flatnonzero(local))
    foundry.keep = foundry_keep(both, np.flatnonzero(local), limited)
    missing = {c: 0 for c in limited["absent"] if c not in both.heroes}  # not used anywhere lately

    heroes, artifacts = read("heroes.json"), read("artifacts.json")
    names = {h["code"] for h in heroes}
    unnamed = [c for c in both.heroes if c not in names]
    gear = gear_file(rest, artifacts)

    fought = [[m for m in part if m["fight"]] for part in (rest, here)]
    main_file, foundry_file = model_file(t, model, rest, fought[0]), model_file(foundry, f_model, here, fought[1], missing)

    def about(part, test, fights):
        return {"matches": len(part), "oldest": part[0]["date"], "newest": part[-1]["date"], "test": test, "pairs": patterns.test(part),
                "plan": plan.test(fights) if len(fights) >= ENOUGH_FIGHTS else None}

    files = {
        "heroes.json": heroes,
        "benchmarks.json": {k: v for k, v in read("benchmarks.json").items() if k != "about"},
        "kits.json": {k: v for k, v in read("kits.json").items() if k != "about"},
        "model.json": main_file,
        "gear.json": gear,
        "foundry-model.json": foundry_file,
        "foundry-gear.json": {**gear, **gear_file(here, artifacts, least=30)},
        "tiers.json": tier_file(matches, read("seasons.json")),
        "meta.json": {"updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "matches": len(matches),
                      "unnamed": unnamed, "main": about(rest, report, fought[0]), "foundry": about(here, f_report, fought[1])},
    }
    tmp = OUT + ".new"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    for name, value in files.items():
        with open(os.path.join(tmp, name), "w", encoding="utf8") as f:
            json.dump(value, f, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    shutil.rmtree(OUT, ignore_errors=True)
    os.replace(tmp, OUT)
    os.makedirs(os.path.join(ROOT, "tests"), exist_ok=True)
    with open(os.path.join(ROOT, "tests", "parity.json"), "w", encoding="utf8") as f:
        json.dump({"model": parity_file(t, model, main_file["plan"]), "foundry-model": parity_file(foundry, f_model, foundry_file["plan"])}, f, separators=(",", ":"))
    print(f"OK {len(matches)} matches, {len(here)} on Foundry, {both.H} heroes used, unnamed: {unnamed}")


if __name__ == "__main__":
    main()
