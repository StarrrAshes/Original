"""Checks that the pull stops instead of guessing. Runs offline: python tests/test_pull.py"""
import argparse
import copy
import glob
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import pull


def raw(seq, mine_first=True, win=True):
    """An invented match in the site's format, used only by these tests."""
    def half(codes, first, banned):
        deck = {"hero_list": [{"hero_code": c, "first_pick": int(first and i == 0), "ban": int(i == banned)} for i, c in enumerate(codes)],
                "preban_list": ["x1", "x2"]}
        team = [{"pick_order": i + 1, "hero_code": c, "artifact": "" if i == banned else "a1", "equip": [] if i == banned else ["set_speed"],
                 "attack_damage": int(c[1:]) * 10, "receive_damage": 5.4, "recovery": 0, "kill_count": 1, "mvp": 0, "respawn": 0}
                for i, c in enumerate(codes)]
        return deck, '"my_team":' + json.dumps(team)
    a, ta = half(["h1", "h2", "h3", "h4", "h5"], mine_first, 3)
    b, tb = half(["h6", "h7", "h8", "h9", "h10"], not mine_first, 4)
    return {"battle_seq": str(seq), "iswin": 1 if win else 2, "worldCode": "world_eu", "enemy_world_code": "world_jpn", "season_code": "s1",
            "battleCompletedate": "2026-12-24 03:00:00.0", "my_deck": a, "enemy_deck": b, "teamBettleInfo": ta, "teamBettleInfoenemy": tb,
            "energyGauge": '"energy_gauge":' + json.dumps([{"hero_code": f"h{i}", "energy": 100 if i == 1 else 50} for i in range(1, 11)]),
            "turn": 9, "battle_time": 80, "nickname": "SECRET"}


def flipped(m):
    f = copy.deepcopy(m)
    f["my_deck"], f["enemy_deck"] = m["enemy_deck"], m["my_deck"]
    f["teamBettleInfo"], f["teamBettleInfoenemy"] = m["teamBettleInfoenemy"], m["teamBettleInfo"]
    f["worldCode"], f["enemy_world_code"] = m["enemy_world_code"], m["worldCode"]
    f["iswin"] = 3 - m["iswin"]
    return f


class Fake:
    """Stands in for the site: each player number maps to a list of matches, newest first."""
    def __init__(self, players):
        self.players, self.requests, self.asked = players, 0, []

    def call(self, endpoint, **q):
        self.requests += 1
        if endpoint == "getSeasonList":
            return [{"is_now_season": 1, "season_code": "s1", "name": "One", "startDate": "2026-12-12"}]
        if endpoint == "getWorldUserRankingDetail":
            return [{"nick_no": n, "nickname": "SECRET"} for n in self.players] if q["current_page"] == 1 else []
        self.asked.append((q["nick_no"], q["current_page"]))
        rows = self.players[q["nick_no"]]
        if isinstance(rows, Exception):
            raise rows
        return {"battle_list": rows[(q["current_page"] - 1) * 10:q["current_page"] * 10]}


class PullTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        for name, value in (("ROOT", self.dir.name), ("MATCH_DIR", os.path.join(self.dir.name, "data", "matches"))):
            p = mock.patch.object(pull, name, value); p.start(); self.addCleanup(p.stop)
        os.makedirs(pull.MATCH_DIR)

    def run_pull(self, players, refill=False):
        self.fake = Fake(players)
        with mock.patch.object(pull, "Api", lambda: self.fake):
            return pull.pull(argparse.Namespace(players=100, servers=["world_eu"], raw=None, refill=refill), lambda text: None)

    def test_same_match_from_both_players_is_one(self):
        m = raw(1)
        stats = self.run_pull({1: [m], 2: [flipped(m)]})
        self.assertEqual((stats["new"], stats["duplicates"]), (1, 1))
        self.assertEqual(list(pull.load_seen().values()), [3])

    def test_winner_and_order(self):
        for first in (True, False):
            for win in (True, False):
                m, view = pull.parse(raw(1, first, win))
                self.assertEqual(m["winner"], "first" if first == win else "second")
                self.assertEqual(m["first"]["picks"][0], "h1" if first else "h6")
                self.assertEqual(m["date"], "2026-12-23T18:00:00Z")
                self.assertEqual(view, 1 if first else 2)

    def test_second_run_only_fetches_new(self):
        old = [raw(i) for i in range(30, 0, -1)]
        self.run_pull({1: old})
        self.assertEqual(len(self.fake.asked), 4)
        stats = self.run_pull({1: [raw(31)] + old})
        self.assertEqual((stats["new"], len(self.fake.asked)), (1, 1))

    def test_fight_results_follow_pick_order_on_both_sides(self):
        for first in (True, False):
            m, _ = pull.parse(raw(1, first))
            mine, theirs = ("first", "second") if first else ("second", "first")
            self.assertEqual([h[0] for h in m["fight"][mine]], [10, 20, 30, 40, 50])
            self.assertEqual([h[0] for h in m["fight"][theirs]], [60, 70, 80, 90, 100])
            self.assertEqual((m["fight"][mine][0][-1], m["fight"]["turns"], m["fight"]["seconds"]), (100, 9, 80))

    def test_refill_adds_fights_once_and_no_new_matches(self):
        old = [raw(i) for i in range(12, 0, -1)]
        real = pull.parse

        def without_fight(row):
            match, view = real(row)
            return {k: v for k, v in match.items() if k != "fight"}, view
        with mock.patch.object(pull, "parse", without_fight):
            self.run_pull({1: old})
        self.assertEqual(self.run_pull({1: old, 2: [flipped(m) for m in old]}, refill=True)["refilled"], 12)
        self.assertEqual(self.run_pull({1: old}, refill=True)["refilled"], 0)
        fights = set()
        self.assertEqual((len(pull.load_seen(fights)), len(fights)), (12, 12))

    def test_missing_field_stops_and_keeps_finished_players(self):
        broken = raw(2); del broken["season_code"]
        with self.assertRaisesRegex(pull.Stop, "season_code"):
            self.run_pull({1: [raw(1)], 2: [broken]})
        self.assertEqual(len(pull.load_seen()), 1)

    def test_failure_midway_leaves_no_gap(self):
        with self.assertRaises(pull.Stop):
            self.run_pull({1: [raw(1)], 2: pull.Stop("down")})
        self.assertEqual(self.run_pull({1: [raw(1)], 2: [raw(5)]})["new"], 1)

    def test_no_names_or_player_numbers_saved(self):
        self.run_pull({987654321: [raw(1)]})
        import gzip
        text = "".join(gzip.open(p, "rt").read() for p in glob.glob(os.path.join(pull.MATCH_DIR, "*.gz")))
        self.assertIn("h1", text)
        self.assertNotIn("SECRET", text)
        self.assertNotIn("987654321", text)

    def test_refused_request_stops_at_once(self):
        refuse = mock.Mock(side_effect=urllib.error.HTTPError("u", 403, "Forbidden", {}, io.BytesIO()))
        with mock.patch("urllib.request.urlopen", refuse), self.assertRaisesRegex(pull.Stop, "403"):
            pull.Api().call("getSeasonList")
        self.assertEqual(refuse.call_count, 1)

    def test_one_request_per_second(self):
        now, at = [100.0], []
        reply = mock.MagicMock()
        reply.__enter__.return_value.read.return_value = b'{"code":0,"value":{"result_body":[1]}}'
        with mock.patch("time.monotonic", lambda: now[0]), mock.patch("time.sleep", lambda s: now.__setitem__(0, now[0] + s)), \
                mock.patch("urllib.request.urlopen", lambda *a, **k: (at.append(now[0]), reply)[1]):
            api = pull.Api()
            for _ in range(5):
                api.call("getSeasonList")
        self.assertTrue(all(b - a >= 1 for a, b in zip(at, at[1:])))


if __name__ == "__main__":
    unittest.main()
