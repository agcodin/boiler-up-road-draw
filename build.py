#!/usr/bin/env python3
"""Build a one-file interactive page from the challenge's games.parquet.

Question: which visiting teams fill other schools' arenas, and does that change
when the roster does?

Needs only the Python standard library and the duckdb command line tool.
Usage: python3 build.py data/games.parquet -o site/index.html [--story story.json] [--synthetic]
"""
import argparse
import json
import random
import statistics as st
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

REQUIRED = [
    "game_id", "season", "season_type", "date", "attendance", "neutral_site",
    "status_type_completed", "home_id", "away_id", "home_location",
    "away_location", "home_conference_id", "away_conference_id",
]
MIN_OTHER_HOME_GAMES = 5  # needed to know what a host normally draws
MIN_ROAD_GAMES = 5        # needed to score a visitor
MIN_HOME_GAMES = 8        # needed to plot a team
SKIP_SEASONS = {2021}     # crowds were capped in 2020-21
FOCUS = "Purdue"


def duck(sql):
    out = subprocess.run(
        ["duckdb", "-no-agent", "-json", "-c", sql],
        capture_output=True, text=True,
    )
    if out.returncode:
        sys.exit(out.stderr.strip())
    return json.loads(out.stdout) if out.stdout.strip() else []


def source(path):
    p = str(path).replace("'", "''")
    reader = "read_csv_auto" if p.endswith(".csv") else "read_parquet"
    return f"{reader}('{p}')"


def load_games(path):
    cols = {r["column_name"] for r in duck(f"DESCRIBE SELECT * FROM {source(path)}")}
    missing = [c for c in REQUIRED if c not in cols]
    if missing:
        sys.exit(f"Missing columns {missing}\nThe file has {sorted(cols)}")
    # ESPN dates are UTC, so shift to US Eastern (roughly) before reading the weekday.
    return duck(f"""
        WITH g AS (
          SELECT *, try_cast(replace(replace(cast(date AS VARCHAR),'T',' '),'Z','')
                             AS TIMESTAMP) - INTERVAL 5 HOUR AS tip
          FROM {source(path)}
        )
        SELECT game_id, season, home_id, away_id, home_location, away_location,
               home_conference_id, away_conference_id, attendance,
               strftime(tip,'%Y-%m-%d') AS day,
               CASE WHEN dayofweek(tip) IN (0,6) THEN 1 ELSE 0 END AS weekend
        FROM g
        WHERE cast(season_type AS INTEGER)=2
          AND lower(cast(neutral_site AS VARCHAR))='false'
          AND lower(cast(status_type_completed AS VARCHAR))='true'
          AND attendance > 0
          AND home_id IS NOT NULL AND away_id IS NOT NULL
        QUALIFY row_number() OVER (PARTITION BY game_id ORDER BY tip) = 1
        ORDER BY season, day, game_id
    """)


def add_lift(games):
    """lift = crowd / median of the host's OTHER home crowds that season,
    then divided by that season's typical weekend bump."""
    by_host = defaultdict(list)
    for g in games:
        by_host[(g["season"], g["home_id"])].append(g)
    scored = []
    for rows in by_host.values():
        for i, g in enumerate(rows):
            others = [r["attendance"] for j, r in enumerate(rows) if j != i]
            if len(others) < MIN_OTHER_HOME_GAMES:
                continue
            g["usual"] = st.median(others)
            g["lift"] = g["attendance"] / g["usual"]
            scored.append(g)
    split = defaultdict(lambda: ([], []))
    for g in scored:
        split[g["season"]][g["weekend"]].append(g["lift"])
    bump = {s: st.median(we) / st.median(wd) if we and wd else 1.0
            for s, (wd, we) in split.items()}
    for g in scored:
        g["adj"] = g["lift"] / (bump[g["season"]] if g["weekend"] else 1.0)
    return scored, bump


def interval(values, rng, draws=600):
    """90% bootstrap interval for the median."""
    meds = sorted(st.median(rng.choices(values, k=len(values))) for _ in range(draws))
    return meds[int(0.05 * draws)], meds[int(0.95 * draws) - 1]


def aggregate(games, scored):
    rng = random.Random(0)
    names, home, road, hosted = {}, defaultdict(list), defaultdict(list), defaultdict(list)
    conf = {}
    for g in games:
        for side in ("home", "away"):
            names[g[f"{side}_id"]] = g[f"{side}_location"]
            conf[(g["season"], g[f"{side}_id"])] = g[f"{side}_conference_id"]
        home[(g["season"], g["home_id"])].append(g["attendance"])
    for g in scored:
        road[(g["season"], g["away_id"])].append(g)
        hosted[(g["season"], g["home_id"])].append(g)

    focus_ids = [i for i, n in names.items() if n == FOCUS]
    if not focus_ids:
        sys.exit(f"No team with home/away location exactly '{FOCUS}'")
    focus = focus_ids[0]

    pct = lambda ratio: round((ratio - 1) * 100, 1)
    rows = []
    for key in sorted(set(home) & set(road)):
        season, team = key
        if len(home[key]) < MIN_HOME_GAMES or len(road[key]) < MIN_ROAD_GAMES:
            continue
        vals = [g["adj"] for g in road[key]]
        lo, hi = interval(vals, rng)
        focus_conf = conf.get((season, focus))
        rows.append({
            "s": season, "id": team,
            "home": round(st.median(home[key])), "nh": len(home[key]),
            "lift": pct(st.median(vals)), "lo": pct(lo), "hi": pct(hi), "nr": len(vals),
            "extra": round(st.median(g["attendance"] - g["usual"] for g in road[key])),
            "peer": int(focus_conf is not None and conf.get(key) == focus_conf),
        })
    focus_visits = [
        {"s": g["season"], "day": g["day"], "who": names[g["away_id"]],
         "crowd": round(g["attendance"]), "usual": round(g["usual"])}
        for (season, host), gs in hosted.items() if host == focus for g in gs
    ]
    return {"focus": focus, "names": {r["id"]: names[r["id"]] for r in rows} | {focus: FOCUS},
            "rows": rows, "visits": focus_visits}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("games", type=Path)
    ap.add_argument("-o", "--out", type=Path, default=Path("site/index.html"))
    ap.add_argument("--story", type=Path, default=Path(__file__).with_name("story.json"))
    ap.add_argument("--synthetic", action="store_true", help="stamp the page as fake data")
    args = ap.parse_args()

    games = [g for g in load_games(args.games) if g["season"] not in SKIP_SEASONS]
    if not games:
        sys.exit("No eligible games after filtering")
    scored, bump = add_lift(games)
    data = aggregate(games, scored)
    if not data["rows"]:
        sys.exit("No team-season has enough games to score")
    data["story"] = json.loads(args.story.read_text())
    data["synthetic"] = args.synthetic
    data["counts"] = {"games": len(games), "scored": len(scored),
                      "seasons": sorted({r["s"] for r in data["rows"]})}

    template = Path(__file__).with_name("template.html").read_text()
    blob = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(template.replace("/*DATA*/null", blob))

    print(f"eligible games {len(games)}, scored {len(scored)}, team-seasons {len(data['rows'])}")
    print("weekend bump by season:", {s: round(b, 2) for s, b in sorted(bump.items())})
    latest = max(r["s"] for r in data["rows"])
    top = sorted((r for r in data["rows"] if r["s"] == latest), key=lambda r: -r["lift"])[:10]
    print(f"top road draws {latest}:")
    for r in top:
        print(f"  {data['names'][r['id']]:<24} {r['lift']:+.1f}% [{r['lo']:+.1f}, {r['hi']:+.1f}] n={r['nr']}")
    print("wrote", args.out)
    if any(line.startswith("[") for line in data["story"]):
        print("NOT READY TO SUBMIT, story.json still holds placeholders")


if __name__ == "__main__":
    main()
