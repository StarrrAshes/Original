"""Test the engine on the newest 20% of matches, which it never sees in training.

The older 80% is split again: the engine counts on the first part and learns its
settings on the second, so the test matches influence nothing.

Compared with the simple rule "just pick the highest win rate hero" (heroes with
at least 30 games, so that one lucky game does not win).
"""
import copy
import json
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from engine import PROTECTED, STAGE, Model, Table, block, discount, hit_rate, known, load_matches, train, tune


def simple_rates(t, rows):
    n = np.zeros(t.H); v = np.zeros(t.H)
    for s in (0, 1):
        won = t.won[rows] if s == 0 else 1 - t.won[rows]
        for j in range(5):
            on = (t.ban[rows, s] != j).astype(float)
            n += np.bincount(t.picks[rows, s, j], on, t.H)
            v += np.bincount(t.picks[rows, s, j], on * won, t.H)
    return np.where(n >= 30, v / np.maximum(n, 1), np.nan), n


def agreement(t, rows, scorer):
    """When the real player took a hero this method recommends, how often did they win?"""
    out = {1: [0, 0], 5: [0, 0]}
    decisions = 0
    for step in range(10):
        side, slot, own, other = known(step)
        score = discount(block(t, rows, scorer(side, slot, own, other), side, own, other), t.keep)
        took = t.picks[rows, side, slot]
        won = t.won[rows] if side == 0 else 1 - t.won[rows]
        order = np.argsort(-score, 1, kind="stable")[:, :5]
        decisions += len(rows)
        for k in out:
            hit = (order[:, :k] == took[:, None]).any(1)
            out[k][0] += int(hit.sum()); out[k][1] += float(won[hit].sum())
    return {f"top{k}": {"picks_matched": n, "share": n / decisions, "win_rate": (v / n if n else None),
                        "margin": (1.96 * np.sqrt(0.25 / n) if n else None)} for k, (n, v) in out.items()}


BORROW = (0, 0.1, 0.3, 1)  # how much one match from another server may count


def helped(t, local, borrow, until=None):
    """The table with matches from other servers scaled down, and which rows those are.
    With `until`, none of them is newer than that match."""
    t = copy.copy(t)
    if not borrow:
        return t, np.zeros(0, int)
    t.scale = np.where(local, 1, borrow)
    return t, np.flatnonzero(~local if until is None else ~local & (t.day < t.day[until]))


def run(t, local=None, keep=None):
    """local marks the matches of the server being tested; the others can only help to train.
    keep(rows) says how much each hero counts as a pick, judged from those matches."""
    rows = np.arange(t.M) if local is None else np.flatnonzero(local)
    cut = int(len(rows) * 0.8)
    older, test = rows[:cut], rows[cut:]
    inner = int(cut * 0.8)
    if keep:
        t = copy.copy(t)
        t.keep = keep(older)

    if local is None:
        trials = [(*tune(t, older[:inner], older[inner:]), 0)]
    else:
        with ProcessPoolExecutor(len(BORROW)) as pool:
            jobs = []
            for borrow in BORROW:
                table, others = helped(t, local, borrow, older[inner])
                jobs.append((pool.submit(tune, table, older[:inner], older[inner:], others), borrow))
            trials = [(*job.result(), borrow) for job, borrow in jobs]
    _, cfg, borrow = min(trials, key=lambda x: x[0])
    cfg = dict(cfg, borrow=borrow)
    table, others = helped(t, local, borrow, test[0])
    model = train(table, older, cfg, others)

    rates, _ = simple_rates(t, older)
    flat = np.where(np.isnan(rates), -np.inf, rates)
    P = t.picks

    def engine(side, slot, own, other):
        return model.candidates(side, slot, P[test][:, side, own], P[test][:, 1 - side, other])

    def simple(side, slot, own, other):
        return np.broadcast_to(flat, (len(test), t.H))

    # Guess the winner of each finished draft.
    y = t.won[test]
    draft = model.features(test).sum(1)
    filled = np.where(np.isnan(rates), 0.5, rates)
    on = np.stack([np.arange(5)[None] != t.ban[test, s][:, None] for s in (0, 1)], 1)
    plain = (filled[P[test]] * on).sum(2); plain = plain[:, 0] - plain[:, 1]

    def accuracy(x):
        return float(np.where(x == 0, 0.5, (x > 0) == (y > 0.5)).mean())

    # Enemy prediction against always naming the most popular heroes.
    popular = Model(t, older, cfg); popular.gamma = np.zeros(2)

    # Post-ban: win rate when the player banned what the engine would have banned.
    followed = [0, 0]; ignored = [0, 0]
    for s in (0, 1):
        choice = postban(model, P[test][:, s], P[test][:, 1 - s], 1 - s)
        won = y if s == 0 else 1 - y
        same = choice == t.ban[test, 1 - s]
        followed[0] += int(same.sum()); followed[1] += float(won[same].sum())
        ignored[0] += int((~same).sum()); ignored[1] += float(won[~same].sum())

    return {
        "matches": len(rows), "train": len(older), "test": len(test),
        "engine": {**agreement(t, test, engine), "winner_accuracy": accuracy(draft)},
        "simple": {**agreement(t, test, simple), "winner_accuracy": accuracy(plain)},
        "enemy_top3": {"engine": hit_rate(model, test), "popular": hit_rate(popular, test)},
        "postban": {"followed": followed[1] / max(followed[0], 1), "ignored": ignored[1] / max(ignored[0], 1),
                    "share": followed[0] / (2 * len(test))},
        "settings": cfg, "borrow_loss": {str(b): round(loss, 5) for loss, _, b in trials},
    }, cfg


def postban(model, mine, foes, foe_side):
    """Slot of the enemy hero whose removal helps most (never the protected third pick)."""
    b1, b2, b3, b4 = model.beta
    value = b1 * model.base[foe_side][STAGE[None], foes] \
        + b2 * model.synergy[foes[:, :, None], foes[:, None, :]].sum(2) \
        + b3 * model.matchup[foes[:, :, None], mine[:, None, :]].sum(2) - b4 * model.banned[foes]
    value[:, PROTECTED] = -np.inf
    return value.argmax(1)


if __name__ == "__main__":
    report, _ = run(Table(load_matches()))
    print(json.dumps(report, indent=1))
