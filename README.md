# Epic Seven RTA draft helper

Recommends picks, prebans and the post-ban from recent top-100 matches. It never touches the game.

## Open it on this computer

```
python -m http.server 8787 --bind 127.0.0.1 --directory site
```

Then open http://localhost:8787

## Put it online for free

1. Create a **public** GitHub repository and push this folder to its `main` branch.
2. In the repository: Settings > Pages > Source: **GitHub Actions**.
3. Actions > Update site > **Run workflow**. The link appears on that run when it finishes.

After that it updates itself every day. If an update fails, nothing is published, the last good
version stays up with its old "Last updated" date, and GitHub emails you.

## Parts

| File | What it does |
| --- | --- |
| `scripts/pull.py` | Gets new matches, one request per second. Stops if the source changes or refuses. |
| `scripts/heroes.py` | Refreshes hero and artifact names, so new heroes appear by themselves. |
| `scripts/engine.py` | The scoring. |
| `scripts/backtest.py` | Tests the scoring on the newest 20% of matches. |
| `scripts/build.py` | Runs the test, then writes `site/data`. Needs `numpy`. |
| `site/` | The website. Plain files, nothing to compile. |
| `tests/parity.html` | Checks that the website's engine gives the tested engine's answers. |

`data/matches` holds picks, pick order, prebans, post-bans, winner, season, date, server, sets and
artifacts. No nicknames or player numbers. `seen` records whose match list a match came from
(1 = first pick side, 2 = second, 3 = both), which is how later runs know where to stop.
