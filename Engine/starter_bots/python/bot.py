#!/usr/bin/env python3
"""Code Conquest — Python starter bot.

Protocol (all text, one item per line):
  engine -> bot   INIT ... END          once, answer with any single line within init_ms
  engine -> bot   TURN ... END          every turn
  bot -> engine   "<turn>;cmd;cmd;..."  one line, within turn_ms

Commands (one action per rover per turn):
  M <id> N|E|S|W        move                  X <id>                 mine the tile you stand on
  A <id> <target>       attack an enemy       T <id> <target> [n]    give cargo to your adjacent rover
  R <id>                scan for mines (costs scan_cost)
Team commands (at most one of each per turn):
  S [STANDARD|MINER|CARRIER|SCOUT]          spawn a rover at your vault
  U CARGO|DRILL|ARMOR|WEAPON|SENSOR         team-wide upgrade

This bot shows every mechanic in a simple way: a mixed team where miners hand ore to carriers,
scouts explore and scan for mines, and everyone grabs dropped coins. Improve it!

RULE #1: stdout is for commands only. Print debug output to stderr (log() below).
"""
import sys
from collections import deque

DIRS = {"N": (0, -1), "E": (1, 0), "S": (0, 1), "W": (-1, 0)}
UPGRADES = ["CARGO", "DRILL", "ARMOR", "WEAPON", "SENSOR"]
SPAWN_CYCLE = ["MINER", "CARRIER", "STANDARD", "MINER", "SCOUT", "STANDARD"]


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def read_block():
    """Read lines until END. Returns the list of lines (without END)."""
    lines = []
    for raw in sys.stdin:
        line = raw.strip()
        if line == "END":
            return lines
        lines.append(line)
    sys.exit(0)  # engine closed stdin: game over


def dist(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


class Bot:
    def __init__(self):
        it = iter(read_block())
        _, me, n_players, w, h, max_turns = next(it).split()
        self.me, self.P, self.W, self.H, self.max_turns = int(me), int(n_players), int(w), int(h), int(max_turns)
        self.cfg = {}
        for _ in range(int(next(it).split()[1])):
            k, v = next(it).split()
            self.cfg[k] = int(v)
        self.vaults = {}
        for _ in range(int(next(it).split()[1])):
            p, x, y = map(int, next(it).split())
            self.vaults[p] = (x, y)
        self.home = self.vaults[self.me]

        # Memory that persists across turns (you only see what's in vision each turn).
        self.tile = {}      # (x, y) -> '#' rock, '.' open, 'H' known mine, '~' oil, 'P' portal
        self.ore = {}       # (x, y) -> last seen ore
        self.coins = {}     # (x, y) -> last seen dropped coins
        self.portals = {}   # (x, y) -> (x, y) exit, for portals we've been through
        self.spawned = 0
        self.last_scan = -99

    # ------------------------------------------------------------------ parsing
    def read_turn(self):
        it = iter(read_block())
        self.turn = int(next(it).split()[1])

        self.players = {}
        for _ in range(int(next(it).split()[1])):
            q, bank, alive, *lv = map(int, next(it).split())
            self.players[q] = {"bank": bank, "alive": alive, "levels": dict(zip(UPGRADES, lv))}

        self.my_rovers, self.enemies = [], []
        for _ in range(int(next(it).split()[1])):
            rid, owner, x, y, hp, cargo, cls, stuck = next(it).split()
            r = {"id": int(rid), "owner": int(owner), "x": int(x), "y": int(y), "hp": int(hp),
                 "cargo": int(cargo), "cls": cls, "stuck": stuck == "1"}
            (self.my_rovers if r["owner"] == self.me else self.enemies).append(r)

        for _ in range(int(next(it).split()[1])):
            x, y, t, o, c = next(it).split()
            pos = (int(x), int(y))
            self.tile[pos] = t
            self.ore[pos] = int(o)
            self.coins[pos] = int(c)

        for _ in range(int(next(it).split()[1])):
            ax, ay, bx, by = map(int, next(it).split())
            self.portals[(ax, ay)] = (bx, by)
            self.portals[(bx, by)] = (ax, ay)

        for _ in range(int(next(it).split()[1])):
            log(f"[turn {self.turn}] engine warning: {next(it)}")

    # ------------------------------------------------------------------ helpers
    def level(self, name):
        return self.players[self.me]["levels"][name]

    def stat(self, cls, key):
        """Class multiplier in percent (hp/cargo/mine/attack) or bonus (vision/sense)."""
        if cls == "STANDARD":
            return 100 if key in ("hp", "cargo", "mine", "attack") else 0
        return self.cfg[f"{cls.lower()}_{key}"]

    def cost(self, cls):
        return self.cfg["spawn_cost"] if cls == "STANDARD" else self.cfg[f"{cls.lower()}_cost"]

    def cargo_cap(self, r):
        return (self.cfg["base_cargo"] + self.cfg["up_cargo"] * self.level("CARGO")) * self.stat(r["cls"], "cargo") // 100

    def passable(self, pos, blocked):
        x, y = pos
        return 0 <= x < self.W and 0 <= y < self.H and self.tile.get(pos, ".") not in "#H" and pos not in blocked

    def bfs_step(self, start, is_goal, blocked):
        """First direction on a shortest path from start to any cell where is_goal(cell). None if unreachable."""
        if is_goal(start):
            return None
        seen = {start: None}
        q = deque([start])
        while q:
            cur = q.popleft()
            for d, (dx, dy) in DIRS.items():
                nxt = (cur[0] + dx, cur[1] + dy)
                if nxt in seen or not self.passable(nxt, blocked):
                    continue
                seen[nxt] = d if cur == start else seen[cur]
                if is_goal(nxt):
                    return seen[nxt]
                q.append(nxt)
        return None

    # ------------------------------------------------------------------ strategy
    def decide(self):
        cmds = []
        bank = self.players[self.me]["bank"]

        # Team: spawn following a mixed cycle; buy a drill upgrade once rich.
        want = SPAWN_CYCLE[self.spawned % len(SPAWN_CYCLE)]
        if bank >= self.cost(want) and len(self.my_rovers) < self.cfg["max_rovers"]:
            cmds.append(f"S {want}")
            bank -= self.cost(want)
            self.spawned += 1
        lv = self.level("DRILL")
        if lv < self.cfg["max_level"] and bank >= 2 * self.cfg.get(f"up_cost_{lv + 1}", 10**9):
            cmds.append("U DRILL")

        claimed = {(r["x"], r["y"]) for r in self.my_rovers + self.enemies}
        hx, hy = self.home
        near_home = lambda c: dist(c, self.home) <= self.cfg["deposit_range"]
        # Transfers happen after movement, so only hand ore to carriers that will stay put this turn
        # (a carrier heads home once it is 2/3 full).
        carriers = [r for r in self.my_rovers if r["cls"] == "CARRIER" and r["cargo"] < self.cargo_cap(r) * 2 // 3]

        def go(r, goal):
            pos = (r["x"], r["y"])
            if r["stuck"]:
                return False  # in oil: can't move this turn
            d = self.bfs_step(pos, goal, claimed - {pos})
            if d is None:
                return False
            dx, dy = DIRS[d]
            claimed.discard(pos)
            claimed.add((pos[0] + dx, pos[1] + dy))
            cmds.append(f"M {r['id']} {d}")
            return True

        for r in self.my_rovers:
            pos, cls = (r["x"], r["y"]), r["cls"]
            room = self.cargo_cap(r) - r["cargo"]

            # 1. Any rover: hit an adjacent enemy (miners/carriers/scouts hit softly, but it still helps).
            target = next((e for e in self.enemies if dist((e["x"], e["y"]), pos) <= self.cfg["attack_range"]), None)
            if target and cls == "STANDARD":
                cmds.append(f"A {r['id']} {target['id']}")
                continue

            # 2. Dropped coins nearby are free money: grab them if there's room.
            coin_goal = lambda c: self.coins.get(c, 0) > 0 and (c not in claimed or c == pos)
            if room > 0 and any(v > 0 and dist(c, pos) <= 6 for c, v in self.coins.items()) and go(r, coin_goal):
                continue

            if cls == "SCOUT":
                # Scan for mines every so often, otherwise explore unknown ground.
                if self.turn - self.last_scan >= 20 and bank >= self.cfg["scan_cost"] + 100:
                    cmds.append(f"R {r['id']}")
                    bank -= self.cfg["scan_cost"]
                    self.last_scan = self.turn
                    continue
                go(r, lambda c: any((c[0] + dx, c[1] + dy) not in self.tile for dx, dy in DIRS.values()))
                continue

            if cls == "CARRIER":
                # Fill up from miners, then haul home.
                if r["cargo"] >= self.cargo_cap(r) * 2 // 3:
                    go(r, near_home)
                else:
                    miners = {(m["x"], m["y"]) for m in self.my_rovers if m["cls"] == "MINER" and m["cargo"] > 0}
                    go(r, lambda c: any(dist(c, m) <= self.cfg["transfer_range"] for m in miners))
                continue

            # MINER / STANDARD
            if r["cargo"] > 0:
                buddy = next((c for c in carriers if dist((c["x"], c["y"]), pos) <= self.cfg["transfer_range"]
                              and self.cargo_cap(c) > c["cargo"]), None)
                if buddy and cls == "MINER":
                    cmds.append(f"T {r['id']} {buddy['id']}")  # hand off and keep mining next turn
                    continue
            if room <= 0:
                go(r, near_home)
            elif self.ore.get(pos, 0) > 0:
                cmds.append(f"X {r['id']}")
            else:
                go(r, lambda c: self.ore.get(c, 0) > 0 and c not in claimed and self.tile.get(c) != "~")

        return cmds


def main():
    bot = Bot()
    print("READY", flush=True)
    log(f"I am player {bot.me} of {bot.P}, vault at {bot.home}, map {bot.W}x{bot.H}")
    while True:
        bot.read_turn()
        try:
            cmds = bot.decide()
        except Exception as e:  # never crash: an empty turn is better than elimination
            log(f"[turn {bot.turn}] error: {e!r}")
            cmds = []
        print(f"{bot.turn};" + ";".join(cmds), flush=True)


if __name__ == "__main__":
    main()
