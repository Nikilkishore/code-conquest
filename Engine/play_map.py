#!/usr/bin/env python3
"""Play one of the tournament maps:  python3 play_map.py m06 starter_bots/python starter_bots/cpp
List them:                          python3 play_map.py --list
Extra arguments are passed straight to ./conquest (e.g. --replay out.json, -q)."""
import json, os, subprocess, sys

here = os.path.dirname(os.path.abspath(__file__))
maps = {m["id"]: m for m in json.load(open(os.path.join(here, "maps", "maps.json")))["maps"]}

if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help", "--list"):
    print("id   size   ore    rock  mines  oil")
    for m in maps.values():
        print(f'{m["id"]}  {m["width"]}x{m["height"]}  {m["ore"]}  {m["rock_pct"]:>4}%  {m["mines"]:>4}  {m["oil"]:>4}')
    sys.exit(0 if len(sys.argv) > 1 else 1)

m = maps.get(sys.argv[1])
if not m:
    sys.exit(f"unknown map '{sys.argv[1]}' (try --list)")
engine = os.path.join(here, "conquest")
if not os.path.exists(engine):
    sys.exit("build the engine first: make")
os.execv(engine, [engine, "-s", str(m["seed"]), "--width", str(m["width"]), "--height", str(m["height"])] + sys.argv[2:])
