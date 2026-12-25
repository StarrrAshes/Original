"""Draft engine: turns matches into hero scores. No AI calls, only counting and
logistic regression. Two versions are trained and averaged: one counts each hero, pair
and matchup by itself, the other learns all of them together.

A pick's score is a sum of log-odds:
    win rate (by first/second side and early/middle/late pick)
  + synergy with my picks      (how a pair does beyond what its two heroes do alone)
  + matchup against enemy picks (same idea, for opposing heroes)
  then mixed with what happens when the hero gets post-banned (ban risk).
Recent matches weigh more, and small samples are pulled toward 50%.
"""
import copy
import glob
import gzip
import json
import os
from datetime import datetime

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROTECTED = 2  # the third pick cannot be post-banned
STAGE = np.array([0, 0, 1, 2, 2])  # early, middle, late picks
# Draft order 1-2-2-2-2-1 as (side, slot); side 0 picks first.
ORDER = [(0, 0), (1, 0), (1, 1), (0, 1), (0, 2), (1, 2), (1, 3), (0, 3), (0, 4), (1, 4)]


def load_matches():
    matches, seen, fights = {}, {}, {}
    for path in sorted(glob.glob(os.path.join(ROOT, "data", "matches", "*.jsonl.gz"))):
        with gzip.open(path, "rt", encoding="utf8") as f:
            for line in f:
                m = json.loads(line)
                seen[m["id"]] = seen.get(m["id"], 0) | m["seen"]
                if "fight" in m:
                    fights[m["id"]] = m["fight"]
                if "date" in m:
                    matches.setdefault(m["id"], m)
    for i, m in matches.items():
        m["seen"] = seen[i]
        m["fight"] = fights.get(i)  # matches saved before 2026-12-25 may lack it
    return sorted(matches.values(), key=lambda m: m["date"])


def logit(p):
    return np.log(p / (1 - p))


def sigmoid(x):
    return 1 / (1 + np.exp(-x))


class Table:
    """Matches as arrays, oldest first."""

    def __init__(self, matches):
        self.heroes = sorted({c for m in matches for s in ("first", "second") for c in m[s]["picks"] + m[s]["prebans"]})
        index = {c: i for i, c in enumerate(self.heroes)}
        self.H, self.M = len(self.heroes), len(matches)
        sides = ("first", "second")
        self.picks = np.array([[[index[c] for c in m[s]["picks"]] for s in sides] for m in matches])  # M,2,5
        self.ban = np.array([[m[s]["picks"].index(m[s]["postban"]) for s in sides] for m in matches])  # M,2
        self.won = np.array([m["winner"] == "first" for m in matches], float)
        self.day = np.array([datetime.strptime(m["date"], "%Y-%m-%dT%H:%M:%SZ").timestamp() / 86400 for m in matches])
        # Which side was a tracked top-100 player: used to separate hero strength from player strength.
        self.edge = np.array([(m["seen"] & 1) - (m["seen"] >> 1 & 1) for m in matches], float)
        self.prebanned = np.zeros((self.M, self.H), bool)
        for i, m in enumerate(matches):
            for s in sides:
                for c in m[s]["prebans"]:
                    self.prebanned[i, index[c]] = True
        self.scale = np.ones(self.M)  # how much each match counts
        self.keep = np.ones(self.H)   # how much each hero counts as a pick, see discount()

    def part(self, rows):
        """The same table with only some of its matches."""
        t = copy.copy(self)
        for k in ("picks", "ban", "won", "day", "edge", "prebanned", "scale"):
            setattr(t, k, getattr(self, k)[rows])
        t.M = len(rows)
        return t


DEFAULTS = {"half_life": 30, "k_hero": 50, "k_split": 50, "k_pair": 80, "k_ban": 20}


class Model:
    def __init__(self, t, rows, cfg):
        """Count everything over the given rows of the table."""
        self.t, self.cfg = t, cfg
        H = t.H
        picks, ban, won = t.picks[rows], t.ban[rows], t.won[rows]
        w = t.scale[rows] * 0.5 ** ((t.day[rows].max() - t.day[rows]) / cfg["half_life"])
        # Expected result from player strength alone; heroes only get credit beyond it.
        edge = t.edge[rows]
        expected = np.full(len(rows), 0.5)
        for e in (-1, 0, 1):
            hit = edge == e
            if hit.any():
                # symmetric estimate: an edge of +1 for first is an edge of -1 for second
                same, flip = edge == e, edge == -e
                n = (w[same].sum() + w[flip].sum())
                expected[hit] = ((w[same] * won[same]).sum() + (w[flip] * (1 - won[flip])).sum()) / n
        result = np.stack([won - expected + 0.5, 0.5 - (won - expected)], 1)  # M,2
        played = np.stack([np.arange(5)[None, :] != ban[:, [s]] for s in (0, 1)], 1)  # M,2,5

        def count(index, weight, size):
            return np.bincount(index.ravel(), weight.ravel(), size)

        W5 = np.broadcast_to(w[:, None], (len(rows), 5))
        n = np.zeros((2, 3, H)); v = np.zeros((2, 3, H))
        nb = np.zeros(H); vb = np.zeros(H); eligible = np.zeros(H)
        self.pick_n = np.zeros((2, 5, H))
        for s in (0, 1):
            r5 = np.broadcast_to(result[:, [s]], (len(rows), 5))
            for j in range(5):
                on = w * played[:, s, j]
                n[s, STAGE[j]] += count(picks[:, s, j], on, H)
                v[s, STAGE[j]] += count(picks[:, s, j], on * result[:, s], H)
                self.pick_n[s, j] = count(picks[:, s, j], w, H)
                if j != PROTECTED:
                    eligible += count(picks[:, s, j], w, H)
            off = W5 * ~played[:, s]
            nb += count(picks[:, s], off, H)
            vb += count(picks[:, s], off * r5, H)
        k = cfg["k_hero"]
        p = (v.sum((0, 1)) + k * 0.5) / (n.sum((0, 1)) + k)
        self.p = p
        L = logit(p)
        k = cfg["k_split"]
        side = logit((v.sum(1) + k * p) / (n.sum(1) + k)) - L       # 2,H
        stage = logit((v.sum(0) + k * p) / (n.sum(0) + k)) - L      # 3,H
        self.base = L[None, None] + side[:, None] + stage[None]     # 2,3,H
        # Remove the overall advantage of a side or stage: it is the same for every candidate.
        weight = n.sum((0, 1))
        self.L = L
        average = nb.sum() / eligible.sum()
        self.ban_rate = (nb + 10 * average) / (eligible + 10)
        self.banned = logit((vb + cfg["k_hero"] * 0.5) / (nb + cfg["k_hero"]))

        def pair(a, b, weight, value):
            index = a * H + b
            return count(index, weight, H * H).reshape(H, H), count(index, weight * value, H * H).reshape(H, H)

        ns = np.zeros((H, H)); vs = np.zeros((H, H)); nm = np.zeros((H, H)); vm = np.zeros((H, H))
        co = np.zeros((H, H)); vers = np.zeros((H, H))
        for i in range(5):
            for j in range(5):
                if i != j:
                    for s in (0, 1):
                        a, b = picks[:, s, i], picks[:, s, j]
                        x, y = pair(a, b, w * played[:, s, i] * played[:, s, j], result[:, s])
                        ns += x; vs += y
                        co += count(a * H + b, w, H * H).reshape(H, H)
                a, b = picks[:, 0, i], picks[:, 1, j]
                on = w * played[:, 0, i] * played[:, 1, j]
                x, y = pair(a, b, on, result[:, 0]); nm += x; vm += y
                x, y = pair(b, a, on, result[:, 1]); nm += x; vm += y
                x = count(a * H + b, w, H * H).reshape(H, H); vers += x + x.T
        k = cfg["k_pair"]
        together = sigmoid(L[:, None] + L[None])
        self.synergy = logit((vs + k * together) / (ns + k)) - logit(together)
        against = sigmoid(L[:, None] - L[None])
        self.matchup = logit((vm + k * against) / (nm + k)) - logit(against)  # row hero vs column hero
        # Enemy prediction: how much more (or less) often heroes appear together than by chance.
        total = w.sum()
        rate = self.pick_n.sum((0, 1)) / (2 * total)  # chance that one team has the hero
        c = 8
        chance = 2 * total * np.outer(rate, rate)
        # Capped so that growing data can never exceed what the website's file format holds.
        self.with_lift = np.clip(np.log((co + c) / (chance + c)), -6, 6)
        self.vs_lift = np.clip(np.log((vers + c) / (chance + c)), -6, 6)
        self.prior = np.log((self.pick_n + 0.02) / (total + 0.02 * H))  # 2,5,H
        self.beta = np.array([1.0, 1.0, 1.0, 1.0])
        self.gamma = np.array([1.0, 1.0])

    # ---- whole drafts, used to learn how much each factor matters
    def features(self, rows):
        t = self.t
        out = np.zeros((len(rows), 4))
        for s, sign in ((0, 1), (1, -1)):
            h = t.picks[rows, s]
            on = (np.arange(5)[None] != t.ban[rows, s][:, None]).astype(float)
            out[:, 0] += sign * (self.base[s][STAGE[None].repeat(len(rows), 0), h] * on).sum(1)
            pairs = self.synergy[h[:, :, None], h[:, None, :]] * on[:, :, None] * on[:, None, :]
            out[:, 1] += sign * np.triu(pairs, 1).sum((1, 2))
            out[:, 3] += sign * (self.banned[h] * (1 - on)).sum(1)
        a, b = t.picks[rows, 0], t.picks[rows, 1]
        x = (np.arange(5)[None] != t.ban[rows, 0][:, None]) [:, :, None] * (np.arange(5)[None] != t.ban[rows, 1][:, None])[:, None, :]
        out[:, 2] = (self.matchup[a[:, :, None], b[:, None, :]] * x).sum((1, 2))
        return out

    # ---- one pick decision
    def candidates(self, side, slot, mine, foes):
        """Scores for every hero. mine and foes: arrays (matches, picks so far)."""
        b1, b2, b3, b4 = self.beta
        risk = np.zeros(self.t.H) if slot == PROTECTED else self.ban_rate
        fight = b1 * self.base[side, STAGE[slot]][None] \
            + b2 * self.synergy[mine].sum(1) - b3 * self.matchup[foes].sum(1)
        return (1 - risk) * fight + risk * b4 * self.banned

    def next_pick(self, side, slot, own, other):
        """Log-likelihood (unnormalised) of each hero being this side's next pick."""
        g1, g2 = self.gamma
        return self.prior[side, slot][None] + g1 * self.with_lift[own].sum(1) + g2 * self.vs_lift[other].sum(1)


class Joint:
    """All effects learned together by logistic regression, each pulled toward zero (50%)."""

    PULL = {"main": 10, "side": 100, "stage": 100, "ban": 30, "syn": 60, "mat": 20}

    def __init__(self, t, rows, cfg, steps=120):
        H, n = t.H, len(rows)
        A, B = t.picks[rows, 0], t.picks[rows, 1]
        a_on, b_on = ((np.arange(5)[None] != t.ban[rows, s][:, None]).astype(float) for s in (0, 1))
        y, edge = t.won[rows], t.edge[rows]
        w = t.scale[rows] * 0.5 ** ((t.day[rows].max() - t.day[rows]) / cfg["half_life"])
        pull = {**self.PULL, "syn": cfg["pull_syn"], "mat": cfg["pull_mat"]}
        stage = STAGE[None].repeat(n, 0) * H
        both, played = np.concatenate([A, B], 1), np.concatenate([a_on, -b_on], 1)
        duo = [(i, j) for i in range(5) for j in range(i + 1, 5)]

        def pair(x, y):
            return np.minimum(x, y) * H + np.maximum(x, y)

        a, b = A[:, :, None].repeat(5, 2).reshape(n, -1), B[:, None, :].repeat(5, 1).reshape(n, -1)
        # name: (which numbers each match uses, with what sign, how many numbers there are)
        parts = {
            "main": (both, played, H),
            "side": (both, np.abs(played), H),
            "stage": (np.concatenate([stage + A, stage + B], 1), played, 3 * H),
            "ban": (both, np.concatenate([1 - a_on, b_on - 1], 1), H),
            "syn": (np.concatenate([np.stack([pair(X[:, i], X[:, j]) for i, j in duo], 1) for X in (A, B)], 1),
                    np.concatenate([np.stack([sign * on[:, i] * on[:, j] for i, j in duo], 1) for on, sign in ((a_on, 1), (b_on, -1))], 1), H * H),
            "mat": (pair(a, b), (a_on[:, :, None] * b_on[:, None, :]).reshape(n, -1) * np.where(a < b, 1, -1), H * H),
            "edge": (np.zeros((n, 1), int), edge[:, None], 1),
            "bias": (np.zeros((n, 1), int), np.ones((n, 1)), 1),
        }
        pull.update(edge=1e-3, bias=1e-3)
        size = {}
        for k, (index, value, count) in parts.items():
            reach = np.abs(value) * np.abs(value).sum(1, keepdims=True) * w[:, None]
            size[k] = 0.25 * np.bincount(index.ravel(), reach.ravel(), count) + pull[k]
        # Accelerated gradient descent with one step size per number.
        now = {k: np.zeros(v[2]) for k, v in parts.items()}
        ahead, pace = now, 1.0
        for _ in range(steps):
            z = sum((ahead[k][i] * v).sum(1) for k, (i, v, _) in parts.items())
            miss = w * (sigmoid(z) - y)
            new = {k: ahead[k] - 1.6 / len(parts) * (np.bincount(i.ravel(), (v * miss[:, None]).ravel(), c) + pull[k] * ahead[k]) / size[k]
                   for k, (i, v, c) in parts.items()}
            if sum(((ahead[k] - new[k]) * (new[k] - now[k]) * size[k]).sum() for k in parts) > 0:
                ahead, pace = new, 1.0
            else:
                faster = (1 + np.sqrt(1 + 4 * pace * pace)) / 2
                ahead = {k: new[k] + (pace - 1) / faster * (new[k] - now[k]) for k in parts}
                pace = faster
            now = new
        syn, mat = now["syn"].reshape(H, H), now["mat"].reshape(H, H)
        self.synergy, self.matchup = syn + syn.T, mat - mat.T
        self.base = np.stack([now["main"] + now["side"], now["main"] - now["side"]])[:, None] + now["stage"].reshape(3, H)[None]
        self.banned = now["ban"]


def blend(count, beta, joint, share=0.5):
    """Average the two versions. Both use the same factors, so the result is one ordinary model."""
    for i, k in enumerate(("base", "synergy", "matchup", "banned")):
        setattr(count, k, (1 - share) * beta[i] * getattr(count, k) + share * getattr(joint, k))
    count.synergy, count.matchup = np.clip(count.synergy, -3, 3), np.clip(count.matchup, -3, 3)
    count.beta = np.ones(4)
    return count


def count(t, rows, cfg, others):
    """Win rates may lean on other servers; who picks and bans what comes from this server alone."""
    if not len(others):
        return Model(t, rows, cfg)
    model, here = Model(t, np.concatenate([others, rows]), cfg), Model(t, rows, cfg)
    for k in ("prior", "pick_n", "with_lift", "vs_lift", "ban_rate"):
        setattr(model, k, getattr(here, k))
    return model


def train(t, rows, cfg, others=()):
    model = blend(count(t, rows, cfg, others), np.array(cfg["beta"]), Joint(t, np.concatenate([others, rows]).astype(int), cfg))
    model.gamma = np.array(cfg["gamma"])
    return model


def discount(score, keep):
    """Heroes with keep below 1 (rarely owned or rarely played here) hold on to only that share of
    their lead over the middle one of all other heroes. keep 0 means nobody here has the hero."""
    if (keep >= 1).all():
        return score
    usual = np.sort(np.where(keep >= 1, -score, np.inf), 1)  # best first, unavailable ones last
    middle = -np.take_along_axis(usual, np.isfinite(usual).sum(1)[:, None] // 2, 1)
    lead = np.where(score > middle, middle + keep * (np.maximum(score, middle) - middle), score)
    return np.where(keep <= 0, -np.inf, np.where(keep < 1, lead, score))


def known(step):
    """Slots of (side, other side) already visible when pick number `step` is made."""
    side, slot = ORDER[step]
    other = 1 - side
    return side, slot, [j for s, j in ORDER[:step] if s == side], [j for s, j in ORDER[:step] if s == other]


def logistic(X, y, usual, ridge=4.0):
    """Logistic regression by Newton steps. With little evidence weights stay near `usual`."""
    beta = usual.copy()
    for _ in range(30):
        p = sigmoid(X @ beta)
        grad = X.T @ (y - p) - ridge * (beta - usual)
        hess = (X * (p * (1 - p))[:, None]).T @ X + ridge * np.eye(X.shape[1])
        step = np.linalg.solve(hess, grad)
        beta += step
        if np.abs(step).max() < 1e-8:
            break
    return beta


def logloss(p, y):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean())


def hit_rate(model, rows, k=3):
    t, hits, total = model.t, 0, 0
    for step in range(1, 10):
        side, slot, own, other = known(step)
        score = model.next_pick(side, slot, t.picks[rows][:, side, own], t.picks[rows][:, 1 - side, other])
        score = block(t, rows, score, side, own, other)
        top = np.argpartition(-score, k, 1)[:, :k]
        hits += (top == t.picks[rows, side, slot][:, None]).any(1).sum()
        total += len(rows)
    return hits / total


def block(t, rows, score, side, own, other):
    """Prebanned and already picked heroes are not available."""
    score = np.where(t.prebanned[rows], -np.inf, score)
    line = np.arange(len(rows))[:, None]
    for s, slots in ((side, own), (1 - side, other)):
        if slots:
            score[line, t.picks[rows][:, s, slots]] = -np.inf
    return score


def tune(t, fit_rows, check_rows, others=()):
    """Choose memory length, shrinkage and factor weights on check_rows. Returns (loss, settings)."""
    best = None
    y = t.won[check_rows]
    for half_life in (7, 21, 60):
        for k_hero in (30, 100):
            for k_pair in (30, 100, 300):
                cfg = dict(DEFAULTS, half_life=half_life, k_hero=k_hero, k_pair=k_pair)
                model = count(t, fit_rows, cfg, others)
                X = np.column_stack([model.features(check_rows), t.edge[check_rows], np.ones(len(check_rows))])
                beta = logistic(X, y, np.array([1.0, 1, 1, 1, 0, 0]))
                loss = logloss(sigmoid(X @ beta), y)
                if best is None or loss < best[0]:
                    best = (loss, cfg, beta, model)
    loss, cfg, beta, model = best
    joint_best = None
    for pull_syn, pull_mat in ((60, 20), (60, 60), (150, 60)):
        trial = dict(cfg, pull_syn=pull_syn, pull_mat=pull_mat)
        joint = Joint(t, np.concatenate([others, fit_rows]).astype(int), trial, steps=80)
        joint.t, joint.beta = t, np.ones(4)
        X = np.column_stack([Model.features(joint, check_rows).sum(1), t.edge[check_rows], np.ones(len(check_rows))])
        joint_loss = logloss(sigmoid(X @ logistic(X, y, np.array([1.0, 0, 0]))), y)
        if joint_best is None or joint_loss < joint_best[0]:
            joint_best = (joint_loss, trial)
    cfg = joint_best[1]
    gamma_best = None
    for g1 in (0, 0.25, 0.5, 0.75, 1.0):
        for g2 in (0, 0.25, 0.5, 0.75, 1.0):
            model.gamma = np.array([g1, g2])
            rate = hit_rate(model, check_rows[-3000:])
            if gamma_best is None or rate > gamma_best[0]:
                gamma_best = (rate, g1, g2)
    return loss + joint_best[0], dict(cfg, beta=np.maximum(beta[:4], 0).round(4).tolist(), gamma=[float(g) for g in gamma_best[1:]])
