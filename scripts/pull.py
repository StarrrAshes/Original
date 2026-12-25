"""Pull recent RTA matches of the top players on every server.

Uses the same public calls as https://epic7.onstove.com/en/gg/rank/server.
Standard library only. At most one request per second. Nicknames and player
numbers are used in memory to ask for matches and are never written to disk.

    python scripts/pull.py                  top 100 of every server
    python scripts/pull.py --players 5 --servers world_global    small test
    python scripts/pull.py --refill --servers world_steam        also add fight results to matches saved without them

Stops with exit code 1, and says why, if requests keep failing or a field the
site normally sends is missing. Players finished before that point are kept.
"""
import argparse
import glob
import gzip
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MATCH_DIR = os.path.join(ROOT, "data", "matches")
API = "https://e7api.onstove.com/gameApi/"
SERVERS = ["world_global", "world_kor", "world_asia", "world_jpn", "world_eu", "world_steam"]  # world_steam is Foundry
MAX_MATCHES = 100
MIN_GAP = 1.0  # seconds between requests


class Stop(Exception):
    """The data source is not behaving as expected; do not guess, stop."""


class Api:
    def __init__(self):
        self.last = 0.0
        self.requests = 0

    def call(self, endpoint, **query):
        query["lang"] = "en"
        url = API + endpoint + "?" + urllib.parse.urlencode(query)
        error = None
        for attempt in range(3):
            if attempt:
                time.sleep(15 * attempt)
            wait = MIN_GAP - (time.monotonic() - self.last)
            if wait > 0:
                time.sleep(wait)
            self.last = time.monotonic()
            self.requests += 1
            request = urllib.request.Request(url, data=b"", method="POST", headers={
                "Content-Type": "application/json;charset=UTF-8",
                "User-Agent": "Mozilla/5.0 (compatible; e7-rta-draft)",
            })
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    body = json.loads(response.read())
            except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError) as e:
                error = f"{type(e).__name__}: {e}"
                if isinstance(e, urllib.error.HTTPError) and e.code in (401, 403, 429):
                    break  # being refused: do not keep knocking
                continue
            if body.get("code") != 0:
                error = f"code {body.get('code')}: {body.get('message')}"
                continue
            return need(need(body, "value", endpoint), "result_body", endpoint)
        raise Stop(f"{endpoint} failed: {error}")


def need(obj, key, where):
    if not isinstance(obj, dict) or key not in obj or obj[key] is None:
        raise Stop(f"field '{key}' is missing from {where}")
    return obj[key]


def embedded(text, key, where):
    """Some fields hold a JSON fragment without its outer braces."""
    try:
        return need(json.loads("{" + text + "}"), key, where)
    except ValueError:
        raise Stop(f"could not read '{key}' in {where}")


def side(deck, team_text, server):
    heroes = need(deck, "hero_list", "deck")
    team = embedded(team_text, "my_team", "team info") if team_text else []
    if len(heroes) != 5 or len(team) != 5:
        return None  # draft was abandoned
    team = sorted(team, key=lambda h: need(h, "pick_order", "team info"))
    if [h["pick_order"] for h in team] != [1, 2, 3, 4, 5]:
        return None
    picks = [need(h, "hero_code", "team info") for h in team]
    flags = {need(h, "hero_code", "deck"): h for h in heroes}
    if set(flags) != set(picks) or len(set(picks)) != 5:
        raise Stop("the two hero lists of one match do not agree")
    banned = [c for c in picks if need(flags[c], "ban", "deck") == 1]
    if len(banned) != 1:
        return None  # left before the ban phase ended
    return {
        "server": server,
        "picks": picks,
        "prebans": [c for c in need(deck, "preban_list", "deck") if c],
        "postban": banned[0],
        "sets": [need(h, "equip", "team info") for h in team],
        "artifacts": [need(h, "artifact", "team info") for h in team],
    }, any(need(flags[c], "first_pick", "deck") == 1 for c in picks)


FIGHT = ("attack_damage", "receive_damage", "recovery", "kill_count", "mvp", "respawn")


def fight(raw, first, second, i_first):
    """How the fight went: per hero, in pick order, the FIGHT numbers and the starting turn gauge (100 moves first)."""
    where = "getBattleList"
    gauge = {need(g, "hero_code", "gauge"): need(g, "energy", "gauge")
             for g in embedded(need(raw, "energyGauge", where), "energy_gauge", "gauge")}
    out = {"turns": need(raw, "turn", where), "seconds": need(raw, "battle_time", where)}
    mine, theirs = need(raw, "teamBettleInfo", where), need(raw, "teamBettleInfoenemy", where)
    for name, team, text in (("first", first, mine if i_first else theirs), ("second", second, theirs if i_first else mine)):
        heroes = {h["hero_code"]: h for h in embedded(text, "my_team", "team info")}
        out[name] = [[round(need(heroes[c], k, "team info")) for k in FIGHT] + [gauge.get(c)] for c in team["picks"]]
    return out


def parse(raw):
    """Return (match, seen) or None for a match without a full draft."""
    where = "getBattleList"
    result = need(raw, "iswin", where)
    if result not in (1, 2):
        return None
    mine = side(need(raw, "my_deck", where), need(raw, "teamBettleInfo", where),
                need(raw, "worldCode", where))
    theirs = side(need(raw, "enemy_deck", where), need(raw, "teamBettleInfoenemy", where),
                  need(raw, "enemy_world_code", where))
    if not mine or not theirs:
        return None
    (me, i_first), (foe, they_first) = mine, theirs
    if i_first == they_first:
        return None
    first, second = (me, foe) if i_first else (foe, me)
    # battleCompletedate is Korean time; store UTC.
    try:
        local = datetime.strptime(need(raw, "battleCompletedate", where)[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        raise Stop("match date has a new format")
    date = (local - timedelta(hours=9)).strftime("%Y-%m-%dT%H:%M:%SZ")
    # Both players' lists contain the same match: the id must not depend on whose list it is.
    key = "|".join([str(need(raw, "battle_seq", where)), date[:10], *first["picks"], *second["picks"]])
    match = {
        "id": hashlib.sha1(key.encode()).hexdigest()[:16],
        "date": date,
        "season": need(raw, "season_code", where),
        "winner": "first" if (result == 1) == i_first else "second",
        "first": first,
        "second": second,
        "fight": fight(raw, first, second, i_first),
    }
    return match, 1 if i_first else 2


def compress(path):
    """Turn a finished (or interrupted) run into a .jsonl.gz file."""
    lines = []
    with open(path, encoding="utf8") as f:
        for line in f:
            try:
                json.loads(line)
            except ValueError:
                break  # last line was cut off by an interruption
            lines.append(line)
    if lines:
        tmp = path + ".tmp"
        with gzip.open(tmp, "wt", encoding="utf8") as f:
            f.writelines(lines)
        os.replace(tmp, path + ".gz")
    os.remove(path)


def load_seen(fights=None):
    """Which matches are saved, and from whose list. Adds the ids of those with fight results to `fights`."""
    seen = {}
    for path in glob.glob(os.path.join(MATCH_DIR, "*.jsonl")):
        compress(path)
    for path in sorted(glob.glob(os.path.join(MATCH_DIR, "*.jsonl.gz"))):
        with gzip.open(path, "rt", encoding="utf8") as f:
            for line in f:
                m = json.loads(line)
                seen[m["id"]] = seen.get(m["id"], 0) | m["seen"]
                if fights is not None and "fight" in m:
                    fights.add(m["id"])
    return seen


def pull(args, log):
    api = Api()
    fights = set()
    seen = load_seen(fights)
    before = len(seen)
    seasons = api.call("getSeasonList")
    if not seasons:
        raise Stop("season list is empty")
    now = [s for s in seasons if need(s, "is_now_season", "getSeasonList") == 1]
    by_date = sorted(seasons, key=lambda s: need(s, "startDate", "getSeasonList"), reverse=True)
    # On the first days of a season its ranking can still be empty; use the one before it then.
    codes = [need(s, "season_code", "getSeasonList") for s in now + [s for s in by_date if s not in now]][:2]
    names = {need(s, "season_code", "seasons"): need(s, "name", "seasons") for s in seasons}
    with open(os.path.join(ROOT, "data", "seasons.json"), "w", encoding="utf8") as f:
        json.dump(names, f, indent=1)

    stats = {"players": 0, "new": 0, "duplicates": 0, "incomplete": 0, "refilled": 0}
    os.makedirs(MATCH_DIR, exist_ok=True)
    path = os.path.join(MATCH_DIR, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%M%S") + ".jsonl")
    out = open(path, "a", encoding="utf8")
    try:
        for server in args.servers:
            players = []
            for season in codes:
                page = 1
                while len(players) < args.players:
                    rows = api.call("getWorldUserRankingDetail", season_code=season,
                                    world_code=server, current_page=page)
                    if not rows:
                        break
                    players += [p for p in (need(r, "nick_no", "ranking") for r in rows) if p not in players]
                    page += 1
                if players:
                    break
            if not players:
                raise Stop(f"ranking for {server} is empty")
            for nick_no in players[:args.players]:
                fresh, reached_known, page, got = [], False, 1, 0
                while got < MAX_MATCHES and not reached_known:
                    body = api.call("getBattleList", nick_no=nick_no, world_code=server, current_page=page)
                    rows = body.get("battle_list") or []
                    if args.raw and rows:
                        with open(args.raw, "a", encoding="utf8") as f:
                            f.write(json.dumps({"p": stats["players"], "rows": rows}) + "\n")
                    for raw in rows:
                        got += 1
                        parsed = parse(raw)
                        if parsed is None:
                            stats["incomplete"] += 1
                            continue
                        match, view = parsed
                        if seen.get(match["id"], 0) & view and not args.refill:
                            reached_known = True  # this player's older matches are already here
                            break
                        fresh.append((match, view))
                    if len(rows) < 10:
                        break
                    page += 1
                # Store a player only once their list is complete, oldest match first, so that an
                # interrupted run can never leave a gap that a later run would skip.
                batch = []
                for match, view in reversed(fresh):
                    known = seen.get(match["id"], 0)
                    if known and match["id"] not in fights:
                        stats["refilled"] += 1
                        batch.append({"id": match["id"], "seen": view, "fight": match["fight"]})
                    fights.add(match["id"])
                    if known & view:
                        continue
                    seen[match["id"]] = known | view
                    if known:
                        stats["duplicates"] += 1
                        batch.append({"id": match["id"], "seen": view})
                    else:
                        stats["new"] += 1
                        batch.append({**match, "seen": view})
                out.write("".join(json.dumps(m, separators=(",", ":")) + "\n" for m in batch))
                out.flush()
                stats["players"] += 1
                if stats["players"] % 10 == 0:
                    log(f"{server}: {stats} requests={api.requests}")
    finally:
        out.close()
        compress(path)
        log(f"finished: {stats} requests={api.requests} total={before + stats['new']}")
    return stats


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--players", type=int, default=100, help="players per server")
    p.add_argument("--servers", nargs="+", default=SERVERS, choices=SERVERS)
    p.add_argument("--refill", action="store_true", help="read every list in full and add missing fight results")
    p.add_argument("--raw", help="also append raw responses to this file (debugging only, holds player data)")
    args = p.parse_args()
    os.makedirs(os.path.join(ROOT, "data"), exist_ok=True)

    def log(text):
        with open(os.path.join(ROOT, "pull.log"), "a", encoding="utf8") as f:
            f.write(datetime.now().strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")

    try:
        stats = pull(args, log)
    except Stop as e:
        log(f"STOPPED: {e}")
        print(f"STOPPED: {e}", file=sys.stderr)
        sys.exit(1)
    print(f"OK {stats}")


if __name__ == "__main__":
    main()
