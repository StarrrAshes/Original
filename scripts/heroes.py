"""Refresh hero and artifact names from the official lists, so new heroes appear by themselves.
Portraits are not copied: the site loads them from the official image server by hero code."""
import json
import os
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = "https://static-pubcomm.onstove.com/gameRecord/epic7/"
HIDDEN = {"c0001", "c1005"}  # story characters the official site also leaves out


def fetch(name, fields):
    request = urllib.request.Request(f"{BASE}{name}?_={int(time.time())}",
                                     headers={"User-Agent": "Mozilla/5.0 (compatible; e7-rta-draft)"})
    with urllib.request.urlopen(request, timeout=30) as r:
        rows = json.loads(r.read())["en"]
    if len(rows) < 100:
        raise ValueError(f"{name} only has {len(rows)} entries")
    return [{k: row[k] for k in fields} for row in rows if row["code"] not in HIDDEN]


def main():
    try:
        heroes = fetch("epic7_hero.json", ["code", "name", "grade", "job_cd", "attribute_cd"])
        time.sleep(1)
        artifacts = {a["code"]: a["name"] for a in fetch("epic7_artifact.json", ["code", "name"])}
    except Exception as e:
        print(f"STOPPED: hero list: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
    os.makedirs(os.path.join(ROOT, "data"), exist_ok=True)
    for name, value in (("heroes.json", sorted(heroes, key=lambda h: h["name"])), ("artifacts.json", artifacts)):
        with open(os.path.join(ROOT, "data", name), "w", encoding="utf8") as f:
            json.dump(value, f, ensure_ascii=False, indent=0)
    print(f"OK {len(heroes)} heroes, {len(artifacts)} artifacts")


if __name__ == "__main__":
    main()
