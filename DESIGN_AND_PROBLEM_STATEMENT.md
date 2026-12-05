# Code Conquest (v2) — Problem Statement, Key Decisions & Bot Logic

---

## 1. Detailed Problem Statement

### 1.1 Objective
**Code Conquest** is a turn-based, partial-information multi-agent strategy game played on a 2D grid. Each team programs a single autonomous bot that commands a fleet of rovers to mine ore, haul it back to its vault, control contested resources, and raid or eliminate opponents.  
- A standard match lasts up to **300 turns** (`max_turns`).
- **Winning**: If one team is eliminated (wiped out with no rovers and insufficient ore to spawn, crashes, or exceeds 3 timeouts), the surviving team wins. Otherwise, the team with the **highest ore bank** at the end of the game wins (tie-breakers: total ore deposited, then surviving rovers).
- **Important scoring rule**: Only ore **deposited in the bank** counts toward the score—ore still held in rover cargo at Turn 300 is worth 0, and unspent rovers are sunk cost.

### 1.2 Map, Symmetry & Fog of War
- **Grid**: Rectangular `W × H` (`16..96` per side; tournament maps range from `24×40` to `48×32`, default `32×32`).
- **Symmetry**: 2-player maps are 180° rotationally symmetric (`(x, y) ↔ (W-1-x, H-1-y)`); 4-player maps are mirrored across both axes. Both teams start with identical terrain, ore clusters, oil, mines, and portal pairs.
- **Tiles**:
  - `.` **Open ground**: 1 turn to enter.
  - `#` **Rock**: Impassable.
  - `~` **Oil**: Entering oil sets `stuck = 1`, forbidding movement on the next turn (1 extra turn cost).
  - `P` **Portal**: Linked pairs. Stepping onto one warps the rover to its partner on the same turn if the exit tile is unoccupied. Partner links are hidden until a team traverses one.
  - `H` **Concealed Mine**: Deals `60` damage (`hazard_damage`) to a rover that moves onto it, then disappears. Invisible unless within mine-sensing range or revealed by `R <id>` scan (`25` ore, radius `6`).
  - **Ore & Dropped Coins**: Ore crystals can be mined (`X`); destroyed rovers drop their cargo as coins, which are picked up automatically when any rover ends its turn on the tile.
- **Vision**: Each rover and vault sees tiles within `dx² + dy² ≤ r² + r` (`r = 4` base, `7` for Scouts, `+1` per `SENSOR` level). Tiles outside vision are not sent by the engine and must be remembered by the bot.

### 1.3 Rover Classes & Upgrades
Each team starts with `2` `STANDARD` rovers and `100` ore (`max_rovers = 40`, 1 spawn per turn if the vault tile is empty).

| Class | Cost | HP | Cargo | Mine/Turn | Attack | Vision | Mine Sense | Role |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `STANDARD` | 100 | 100 | 60 | 10 | 20 | 4 | 0 | Combat, center control, raiding |
| `MINER` | 115 | 80 | 84 | 20 | 10 | 4 | 0 | High-yield ore extraction |
| `CARRIER` | 75 | 120 | 180 | 0 | 10 | 4 | 0 | High-capacity cargo shuttling |
| `SCOUT` | 70 | 60 | 30 | 5 | 10 | 7 | 2 | Early recon & passive mine sensing |

**Team-wide Upgrades** (levels 1–3 cost `150`, `300`, `600`; max 1 per turn):
- `CARGO` (`+30` base, 3× for Carriers, 1.4× for Miners)
- `DRILL` (`+5` base, 2× for Miners, 0× for Carriers)
- `ARMOR` (`+40` base max HP, **and heals all existing rovers by the same amount**)
- `WEAPON` (`+10` base attack for Standards, `+5` for other classes)
- `SENSOR` (`+1` vision and `+1` mine-sensing range for all rovers)

### 1.4 Exact Turn Resolution Order
1. **Upgrades** (`U <NAME>`)
2. **Attacks** (`A <id> <target>`, Manhattan `≤ 1`, simultaneous from start-of-turn positions; kills pay `60%` of target cost as bounty + drop cargo as coins)
3. **Movement** (`M <id> N|E|S|W`, simultaneous; collisions and head-on swaps bounce) → **Portals** → **Oil** (`stuck = 1`)
4. **Mines** detonate under rovers that just moved onto them
5. **Coins** picked up automatically
6. **Mining** (`X <id>`) and **Scans** (`R <id>`)
7. **Transfers** (`T <id> <target> [amount]`, Manhattan `≤ 1`, resolved in increasing giver ID)
8. **Vault Turrets** (`10` damage to enemies within Manhattan `≤ 2`)
9. **Deposits** (automatic within Manhattan `≤ 1` of own vault), then **Raids** (`25` ore/turn stolen when standing on an enemy vault)
10. **Spawns** (`S [CLASS]` if vault tile is empty)
11. **Elimination check**

### 1.5 Technical & Runtime Constraints
- **Language**: Pure Python 3 standard library only (zero external dependencies).
- **Execution**: Single-threaded, no extra processes, `< 512 MB` RAM.
- **Latency**: `< 3 s` for `INIT`, strictly `< 250 ms` per `TURN` (4th timeout eliminates the bot).
- **Protocol**: `stdin`/`stdout` line-based (`<turn>;cmd1;cmd2;...`), all diagnostics routed to `stderr`.
- **Submission**: `mybot.zip` under `1 MB` containing `bot.cmd` (`python3 bot.py`) and `.py` sources only.

---

## 2. Key Architectural Decisions & Bot Logic

### 2.1 Modular 4-File Architecture (`mybot/`)
- **`bot.py`**: Isolates `INIT`/`TURN` protocol framing, `stdout` flushing, exception recovery (an empty turn is safer than a crash-forfeit), and per-turn latency logging to `stderr`.
- **`state.py`**: Parses all `CONFIG` keys dynamically (zero hardcoded game constants) and implements exact integer-division engine formulas (`upgrade_cost`, `max_hp`, `cargo_cap`, `mine_rate`, `attack_dmg`, `vision_radius`, `sense_radius`).
- **`pathfinding.py`**: Turn-optimal graph search and collision-free multi-rover movement coordination.
- **`strategy.py`**: Macro economy, upgrade ROI, logistics, combat micro, and raiding.

### 2.2 Persistent Fog-of-War & Symmetric Map Inference (`state.py`)
- **Flat `W × H` arrays** (`tile`, `ore`, `sym_ore`, `coins`, `last_seen`) indexed by `idx = y * W + x` avoid `(x, y)` tuple hashing in tight pathfinding loops.
- **Symmetry inference (`orbit_idxs`)**: When an unseen tile is observed, static terrain (`#`, `~`, `P`, `.`) and initial ore (`sym_ore`) are mirrored to its unseen symmetric counterpart(s). `ore` remains strictly ground-truth, while `sym_ore` guides long-range expansion to far-side clusters once local ore depletes.

### 2.3 Turn-Optimal Pathfinding & Oil Cost Analysis (`pathfinding.py`)
- **Reverse Dijkstra from Vault (`compute_home_dist_map`)**: Computed once per turn from all tiles within `deposit_range`, giving `O(1)` exact turn-distance-to-home lookups for every tile.
- **Weighted Dijkstra & Portal-Aware A\*** (`find_best_goal`, `find_best_scored_goal`, `astar_step`):
  - **Oil (`~`)**: Penalized by `+1` turn (`2` turns total)—matching the exact engine freeze cost. *(Benchmarking `+4` turns to force detours around oil reduced average score by ~800 points because 3–4 tile detours are slower than crossing oil in 2 turns.)*
  - **Rocks (`#`) & Known Mines (`H`)**: Treated as impassable by default.
  - **Portals (`P`)**: Known portal pairs are modeled as 1-turn warp edges `u → partner(adj)` when the exit is unblocked.
  - **Speed**: Replaced `dict` distance maps with preallocated `[INF] * N` lists and added `O(4)` `move_along_home_dist` for returning rovers, keeping average turn time around **17 ms** (max **53–60 ms**).

### 2.4 Collision-Free Movement & Deadlock Resolution (`MoveCoordinator`)
- **Swap Prevention**: Head-on swap edges (`incoming_to[r.idx]`) are passed into Dijkstra/A* (`forbidden_first`) so rovers never select a swap move that would bounce.
- **Right-of-Way Ordering**:
  1. Rovers on `home_idx` (to keep the spawn tile clear).
  2. Returning cargo rovers (`is_returning_early`) sorted by `home_dist` ascending (front of convoy clears first).
  3. Non-returning rovers with cargo.
  4. Empty rovers sorted by `home_dist` **descending** (rovers near the vault move last so they don't jam incoming cargo).
- **Convoy Yielding (`_try_yield`) & Lane Tie-Breaking**: Idle rovers whose tiles are claimed by an incoming ally step aside to an unreserved neighbor (penalizing `home_idx`). `move_along_home_dist` penalizes 2-degree dead-end corners.
- **Engine-Mirror Validator (`finalize_and_validate`)**: Replicates `game.hpp` bounce, swap, and portal-exit rules before emitting commands, reroutes bounced movers into open neighbors, and nudges idle rovers off `home_idx` so `S` never fails with `vault tile is occupied`.

### 2.5 Macro Economy, Logistics & Tactical Micro (`strategy.py`)
- **Turn-0 `SCOUT` & `SENSOR 1` Mine Immunity**:
  - Spawning a `SCOUT` (`70` ore) on Turn 0 provides immediate radius-7 vision and radius-2 mine sensing.
  - Buying `SENSOR 1` (`150` ore) at `9+` rovers gives **every** rover `sense = 1` (`dx² + dy² ≤ 2`, covering all 8 surrounding tiles), eliminating blind mine hits for the rest of the match.
- **ROI-Gated Upgrades & Endgame Cutoffs**:
  - `DRILL 1` is prioritized early (`4+` rovers, `2+` Miners) for fast economic snowballing.
  - Higher-tier upgrades (`DRILL 2/3`, `CARGO`, `WEAPON`, `ARMOR`) are gated by fleet size, remaining turns, remaining known ore, and active combat so bank is never wasted on unrecoverable luxury tiers.
  - Non-defensive spawns stop when `turns_left ≤ 24` (or `≤ 32` at `20+` rovers), and cargo rovers return home with a 4-turn traffic buffer (`home_dist ≥ turns_left - 4`).
- **Miner–Carrier & Bucket-Brigade Relays**:
  - Miners only `T` to an adjacent non-yielding Carrier (`allow_yield=False`) when nearly full, on an empty vein, or carrying `≥ 2 × mine_rate` that fills the Carrier to `≥ 75%`.
  - `try_deposit_relay` hands cargo to an anchored ally already inside `deposit_range` (banking it on the same turn).
  - **Post-move bucket-brigade relay**: Using exact post-movement positions from `finalize_and_validate()`, any loaded returning rover that remained stuck in a congested choke passes cargo forward via `T` to an ally strictly closer to home.
- **Focus-Fire Combat & Vault Raiding**:
  - Tracks `enemy_rem_hp` across adjacent allies before movement to secure guaranteed kills (ordered by `bounty + cargo`) without overkill.
  - Healthy `STANDARD`s raid undefended, high-bank enemy vaults (`25` ore/turn) and retreat once HP reaches a safe turret-exit threshold.

---

## 3. Verified Performance
- **`cq check mybot`**: Passed (`0` warnings, `0` timeouts).
- **`cq bench mybot --vs python --vs cpp -n 20` (80 games)**:
  - `vs python`: **40W–0L–0D (100%)**, avg score **9,897 vs 199**, `0` timeouts.
  - `vs cpp`: **40W–0L–0D (100%)**, avg score **8,755 vs 313**, `0` timeouts.
- **All 20 Tournament Maps (`m01`–`m20`, 80 games)**:
  - `vs python`: **40W–0L–0D (100%)**, avg score **11,599 vs 703**, avg **17.2 ms**, `0` timeouts.
  - `vs cpp`: **40W–0L–0D (100%)**, avg score **10,167 vs 942**, avg **16.9 ms**, `0` timeouts.

---

## 4. Complete Source Code (v2)

### `mybot/bot.cmd`
```text
python3 bot.py
```

### `mybot/bot.py`
```python
#!/usr/bin/env python3
"""Code Conquest bot entry point — handles stdin/stdout protocol and diagnostics."""
from __future__ import annotations

import sys
import time
from typing import Dict, List, Tuple

from state import GameState
from strategy import StrategyState, decide


def log(*args: object) -> None:
    print(*args, file=sys.stderr, flush=True)


def read_block() -> List[str]:
    """Read lines from stdin until END. Exits cleanly on EOF."""
    lines: List[str] = []
    for raw in sys.stdin:
        line = raw.strip()
        if line == "END":
            return lines
        lines.append(line)
    sys.exit(0)


def parse_init() -> GameState:
    it = iter(read_block())
    _, me_s, p_s, w_s, h_s, max_t_s = next(it).split()
    me, n_players, width, height, max_turns = (
        int(me_s),
        int(p_s),
        int(w_s),
        int(h_s),
        int(max_t_s),
    )

    cfg: Dict[str, int] = {}
    n_cfg = int(next(it).split()[1])
    for _ in range(n_cfg):
        k, v = next(it).split()
        cfg[k] = int(v)

    vaults: Dict[int, Tuple[int, int]] = {}
    n_vaults = int(next(it).split()[1])
    for _ in range(n_vaults):
        p, x, y = map(int, next(it).split())
        vaults[p] = (x, y)

    return GameState(me, n_players, width, height, max_turns, cfg, vaults)


def read_and_update_turn(state: GameState) -> None:
    it = iter(read_block())
    turn = int(next(it).split()[1])

    n_players = int(next(it).split()[1])
    players_raw = []
    for _ in range(n_players):
        q, bank, alive, *lv = map(int, next(it).split())
        players_raw.append((q, bank, alive, tuple(lv)))

    n_rovers = int(next(it).split()[1])
    rovers_raw = []
    for _ in range(n_rovers):
        rid, owner, x, y, hp, cargo, cls, stuck = next(it).split()
        rovers_raw.append(
            (int(rid), int(owner), int(x), int(y), int(hp), int(cargo), cls, stuck == "1")
        )

    n_cells = int(next(it).split()[1])
    cells_raw = []
    for _ in range(n_cells):
        x, y, t, o, c = next(it).split()
        cells_raw.append((int(x), int(y), t, int(o), int(c)))

    n_portals = int(next(it).split()[1])
    portals_raw = []
    for _ in range(n_portals):
        ax, ay, bx, by = map(int, next(it).split())
        portals_raw.append((ax, ay, bx, by))

    n_warn = int(next(it).split()[1])
    warnings: List[str] = []
    for _ in range(n_warn):
        w = next(it)
        warnings.append(w)
        log(f"[turn {turn}] engine warning: {w}")

    state.update_turn(turn, players_raw, rovers_raw, cells_raw, portals_raw, warnings)


def main() -> None:
    state = parse_init()
    strat = StrategyState()
    print("READY", flush=True)
    log(
        f"Initialized player {state.me}/{state.num_players}, "
        f"vault={state.home_xy}, map={state.W}x{state.H}, max_turns={state.max_turns}"
    )

    max_ms = 0.0
    while True:
        read_and_update_turn(state)
        t0 = time.perf_counter()
        try:
            cmds = decide(state, strat)
        except Exception as exc:
            log(f"[turn {state.turn}] exception: {exc!r}")
            cmds = []
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if elapsed_ms > max_ms:
            max_ms = elapsed_ms
        if elapsed_ms > 50.0:
            log(f"[turn {state.turn}] slow turn: {elapsed_ms:.1f} ms")
        print(f"{state.turn};" + ";".join(cmds), flush=True)


if __name__ == "__main__":
    main()
```

### `mybot/state.py`
```python
"""Dynamic configuration, protocol state, and persistent fog-of-war memory."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

UPGRADES = ("CARGO", "DRILL", "ARMOR", "WEAPON", "SENSOR")
CLASSES = ("STANDARD", "MINER", "CARRIER", "SCOUT")
DIRS: Tuple[Tuple[str, int, int], ...] = (
    ("N", 0, -1),
    ("E", 1, 0),
    ("S", 0, 1),
    ("W", -1, 0),
)


@dataclass(slots=True)
class PlayerState:
    player_id: int
    bank: int = 0
    alive: bool = True
    levels: Dict[str, int] = field(default_factory=lambda: {u: 0 for u in UPGRADES})


@dataclass(slots=True)
class Rover:
    id: int
    owner: int
    x: int
    y: int
    hp: int
    cargo: int
    cls: str
    stuck: bool
    idx: int


class GameState:
    """Complete game state with dynamic CONFIG values and fog-of-war memory."""

    def __init__(
        self,
        me: int,
        num_players: int,
        width: int,
        height: int,
        max_turns: int,
        cfg: Dict[str, int],
        vaults: Dict[int, Tuple[int, int]],
    ) -> None:
        self.me = me
        self.num_players = num_players
        self.W = width
        self.H = height
        self.N = width * height
        self.max_turns = max_turns
        self.cfg = cfg
        self.vaults = vaults

        self.home_xy: Tuple[int, int] = vaults[me]
        self.home_idx: int = self.idx(*self.home_xy)
        self.center_xy: Tuple[int, int] = (self.W // 2, self.H // 2)
        self.center_idx: int = self.idx(*self.center_xy)
        self.enemy_vaults: List[Tuple[int, int]] = [
            xy for p, xy in vaults.items() if p != me
        ]
        self.enemy_vault_idxs: List[int] = [self.idx(*xy) for xy in self.enemy_vaults]

        # Precompute turret danger tiles (Manhattan <= turret_range around enemy vaults)
        turret_r = self.cfg.get("turret_range", 2)
        self.turret_danger: bytearray = bytearray(self.N)
        for ex, ey in self.enemy_vaults:
            for dy in range(-turret_r, turret_r + 1):
                rem = turret_r - abs(dy)
                for dx in range(-rem, rem + 1):
                    nx, ny = ex + dx, ey + dy
                    if 0 <= nx < self.W and 0 <= ny < self.H:
                        self.turret_danger[ny * self.W + nx] = 1

        # Precompute orthogonal neighbor table for fast flat-index graph traversal
        self.neighbors: List[Tuple[Tuple[str, int], ...]] = []
        for y in range(self.H):
            for x in range(self.W):
                nb = []
                for d_char, dx, dy in DIRS:
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < self.W and 0 <= ny < self.H:
                        nb.append((d_char, ny * self.W + nx))
                self.neighbors.append(tuple(nb))

        # Persistent fog-of-war grid memory (flat arrays of length W * H)
        self.tile: List[str] = ["?"] * self.N
        self.ore: List[int] = [0] * self.N
        self.sym_ore: List[int] = [0] * self.N  # symmetric ore estimate for unseen tiles
        self.coins: List[int] = [0] * self.N
        self.last_seen: List[int] = [-1] * self.N

        # Portal memory
        self.portals_idx: Dict[int, int] = {}
        self.known_portal_tiles: Set[int] = set()

        # Per-turn state
        self.turn: int = 0
        self.players: Dict[int, PlayerState] = {
            p: PlayerState(p) for p in range(self.num_players)
        }
        self.my_rovers: List[Rover] = []
        self.enemies: List[Rover] = []
        self.rover_by_id: Dict[int, Rover] = {}
        self.my_at: Dict[int, Rover] = {}
        self.enemy_at: Dict[int, Rover] = {}
        self.last_warnings: List[str] = []

        # Track known ore & coin cells for fast iteration without scanning full grid
        self.known_ore_cells: Set[int] = set()
        self.sym_ore_cells: Set[int] = set()
        self.known_coin_cells: Set[int] = set()

        # Strategic memory across turns
        self.last_scan_turn: int = -999
        self.scanned_centers: List[Tuple[int, int]] = []
        self.enemy_seen_count_max: int = 0

    # ------------------------------------------------------------------ coords & symmetry
    def idx(self, x: int, y: int) -> int:
        return y * self.W + x

    def xy(self, idx: int) -> Tuple[int, int]:
        return idx % self.W, idx // self.W

    def inb(self, x: int, y: int) -> bool:
        return 0 <= x < self.W and 0 <= y < self.H

    def manhattan_idx(self, a: int, b: int) -> int:
        return abs((a % self.W) - (b % self.W)) + abs((a // self.W) - (b // self.W))

    @staticmethod
    def manhattan_xy(a: Tuple[int, int], b: Tuple[int, int]) -> int:
        return abs(a[0] - b[0]) + abs(a[1] - b[1])

    def is_visible_now(self, idx: int) -> bool:
        return self.last_seen[idx] == self.turn

    def is_mapped_portal(self, idx: int) -> bool:
        return idx in self.portals_idx

    def is_unmapped_portal(self, idx: int) -> bool:
        return idx in self.known_portal_tiles and idx not in self.portals_idx

    def orbit_idxs(self, x: int, y: int) -> Tuple[int, ...]:
        """Return symmetric map indices matching game.hpp orbit(x, y)."""
        w1, h1 = self.W - 1, self.H - 1
        if self.num_players == 4:
            return (
                y * self.W + x,
                y * self.W + (w1 - x),
                (h1 - y) * self.W + (w1 - x),
                (h1 - y) * self.W + x,
            )
        return (y * self.W + x, (h1 - y) * self.W + (w1 - x))

    # ------------------------------------------------------------------ engine formulas
    def level(self, name: str, player: Optional[int] = None) -> int:
        p = self.me if player is None else player
        return self.players[p].levels[name]

    def upgrade_cost(self, next_level: int) -> int:
        if next_level == 1:
            return self.cfg["up_cost_1"]
        if next_level == 2:
            return self.cfg["up_cost_2"]
        if next_level == 3:
            return self.cfg["up_cost_3"]
        return self.cfg["up_cost_3"] << (next_level - 3)

    def class_stat(self, cls: str, key: str) -> int:
        if cls == "STANDARD":
            return 100 if key in ("hp", "cargo", "mine", "attack") else 0
        return self.cfg[f"{cls.lower()}_{key}"]

    def class_cost(self, cls: str) -> int:
        if cls == "STANDARD":
            return self.cfg["spawn_cost"]
        return self.cfg[f"{cls.lower()}_cost"]

    def max_hp(
        self, cls: str, player: Optional[int] = None, levels: Optional[Dict[str, int]] = None
    ) -> int:
        p = self.me if player is None else player
        lv = (self.players[p].levels if levels is None else levels)["ARMOR"]
        return max(1, (self.cfg["base_hp"] + self.cfg["up_hp"] * lv) * self.class_stat(cls, "hp") // 100)

    def cargo_cap(
        self, cls: str, player: Optional[int] = None, levels: Optional[Dict[str, int]] = None
    ) -> int:
        p = self.me if player is None else player
        lv = (self.players[p].levels if levels is None else levels)["CARGO"]
        return (self.cfg["base_cargo"] + self.cfg["up_cargo"] * lv) * self.class_stat(cls, "cargo") // 100

    def mine_rate(
        self, cls: str, player: Optional[int] = None, levels: Optional[Dict[str, int]] = None
    ) -> int:
        p = self.me if player is None else player
        lv = (self.players[p].levels if levels is None else levels)["DRILL"]
        return (self.cfg["base_mine"] + self.cfg["up_mine"] * lv) * self.class_stat(cls, "mine") // 100

    def attack_dmg(
        self, cls: str, player: Optional[int] = None, levels: Optional[Dict[str, int]] = None
    ) -> int:
        p = self.me if player is None else player
        lv = (self.players[p].levels if levels is None else levels)["WEAPON"]
        return (self.cfg["base_attack"] + self.cfg["up_attack"] * lv) * self.class_stat(cls, "attack") // 100

    def vision_radius(
        self, cls: str, player: Optional[int] = None, levels: Optional[Dict[str, int]] = None
    ) -> int:
        p = self.me if player is None else player
        lv = (self.players[p].levels if levels is None else levels)["SENSOR"]
        return self.cfg["base_vision"] + self.cfg["up_vision"] * lv + self.class_stat(cls, "vision")

    def sense_radius(
        self, cls: str, player: Optional[int] = None, levels: Optional[Dict[str, int]] = None
    ) -> int:
        p = self.me if player is None else player
        lv = (self.players[p].levels if levels is None else levels)["SENSOR"]
        return self.cfg["base_sense"] + self.cfg["up_sense"] * lv + self.class_stat(cls, "sense")

    # ------------------------------------------------------------------ turn update
    def update_turn(
        self,
        turn: int,
        players_raw: List[Tuple[int, int, int, Tuple[int, ...]]],
        rovers_raw: List[Tuple[int, int, int, int, int, int, str, bool]],
        cells_raw: List[Tuple[int, int, str, int, int]],
        portals_raw: List[Tuple[int, int, int, int]],
        warnings: List[str],
    ) -> None:
        self.turn = turn
        self.last_warnings = warnings

        for q, bank, alive, lv in players_raw:
            ps = self.players[q]
            ps.bank = bank
            ps.alive = bool(alive)
            for u_name, u_val in zip(UPGRADES, lv):
                ps.levels[u_name] = u_val

        self.my_rovers.clear()
        self.enemies.clear()
        self.rover_by_id.clear()
        self.my_at.clear()
        self.enemy_at.clear()

        for rid, owner, x, y, hp, cargo, cls, stuck in rovers_raw:
            i = y * self.W + x
            r = Rover(rid, owner, x, y, hp, cargo, cls, stuck, i)
            self.rover_by_id[rid] = r
            if owner == self.me:
                self.my_rovers.append(r)
                self.my_at[i] = r
            else:
                self.enemies.append(r)
                self.enemy_at[i] = r

        if len(self.enemies) > self.enemy_seen_count_max:
            self.enemy_seen_count_max = len(self.enemies)

        for x, y, t, o, c in cells_raw:
            i = y * self.W + x
            was_unseen = self.last_seen[i] == -1
            self.tile[i] = t
            self.ore[i] = o
            self.coins[i] = c
            self.last_seen[i] = turn
            if self.sym_ore[i]:
                self.sym_ore[i] = 0
                self.sym_ore_cells.discard(i)

            if o > 0:
                self.known_ore_cells.add(i)
            else:
                self.known_ore_cells.discard(i)
            if c > 0:
                self.known_coin_cells.add(i)
            else:
                self.known_coin_cells.discard(i)
            if t == "P":
                self.known_portal_tiles.add(i)

            # Mirror static terrain (#, ~, P) and initial ore estimate to unseen symmetric cells
            if was_unseen:
                for sym_i in self.orbit_idxs(x, y):
                    if sym_i != i and self.last_seen[sym_i] == -1:
                        if t in ("#", "~", "P"):
                            self.tile[sym_i] = t
                            if t == "P":
                                self.known_portal_tiles.add(sym_i)
                        elif t == "." and self.tile[sym_i] == "?":
                            self.tile[sym_i] = "."
                        if o > 0:
                            self.sym_ore[sym_i] = o
                            self.sym_ore_cells.add(sym_i)

        for ax, ay, bx, by in portals_raw:
            ia = ay * self.W + ax
            ib = by * self.W + bx
            self.portals_idx[ia] = ib
            self.portals_idx[ib] = ia
            self.known_portal_tiles.add(ia)
            self.known_portal_tiles.add(ib)
```

### `mybot/pathfinding.py`
```python
"""Turn-optimal pathfinding (Dijkstra/A* with oil & portals) and collision-free move resolution."""
from __future__ import annotations

import heapq
from typing import Callable, Dict, List, Optional, Set, Tuple

from state import GameState, Rover


def compute_home_dist_map(
    state: GameState,
    allow_mines: bool = False,
    mine_penalty: int = 100,
    unknown_penalty: int = 0,
) -> List[int]:
    """Reverse Dijkstra from all tiles within deposit_range of our vault.

    Returns a list `dist[idx]` with the minimum turn-cost from `idx` to
    reach deposit range of `state.home_idx`, accounting for oil (+1 turn),
    known portal shortcuts, and optional `unknown_penalty` on '?' fog tiles.
    Unreachable cells have value `10**9`.
    """
    INF = 10**9
    n = state.N
    dist = [INF] * n
    tile = state.tile
    neighbors = state.neighbors
    portals_idx = state.portals_idx
    known_portals = state.known_portal_tiles
    dr = state.cfg.get("deposit_range", 1)
    hx, hy = state.home_xy

    pq: List[Tuple[int, int]] = []
    for dy in range(-dr, dr + 1):
        rem = dr - abs(dy)
        for dx in range(-rem, rem + 1):
            nx, ny = hx + dx, hy + dy
            if 0 <= nx < state.W and 0 <= ny < state.H:
                i = ny * state.W + nx
                if tile[i] != "#" and (tile[i] != "H" or allow_mines):
                    dist[i] = 0
                    pq.append((0, i))

    heapq.heapify(pq)
    while pq:
        d, v = heapq.heappop(pq)
        if d != dist[v]:
            continue
        t_v = tile[v]
        step_cost = 2 if t_v == "~" else (mine_penalty if t_v == "H" else (1 + unknown_penalty if t_v == "?" else 1))

        # Normal step into v: invalid if v is any portal (mapped portals warp; unmapped portals warp unpredictably)
        if v not in known_portals:
            nd = d + step_cost
            for _, u in neighbors[v]:
                t_u = tile[u]
                if t_u == "#" or (t_u == "H" and not allow_mines):
                    continue
                if nd < dist[u]:
                    dist[u] = nd
                    heapq.heappush(pq, (nd, u))

        # Mapped portal warp into v: step onto partner(v) -> warp to v
        if v in portals_idx:
            p_enter = portals_idx[v]
            nd = d + step_cost
            for _, u in neighbors[p_enter]:
                t_u = tile[u]
                if t_u == "#" or (t_u == "H" and not allow_mines):
                    continue
                if nd < dist[u]:
                    dist[u] = nd
                    heapq.heappush(pq, (nd, u))

    return dist


def find_best_goal(
    state: GameState,
    start_idx: int,
    goal_fn: Callable[[int], bool],
    blocked: Set[int],
    *,
    allow_mines: bool = False,
    mine_penalty: int = 100,
    allow_unmapped_portals: bool = False,
    avoid_turrets: bool = True,
    turret_penalty: int = 25,
    danger_cells: Optional[Set[int]] = None,
    danger_penalty: int = 8,
    max_cost: Optional[int] = None,
    undecided_friendly: Optional[Set[int]] = None,
    forbidden_first: Optional[Set[int]] = None,
) -> Optional[Tuple[int, int, str, int, int]]:
    """Dijkstra from `start_idx` to the lowest-cost tile satisfying `goal_fn(idx)`.

    Returns `(turn_cost, goal_idx, first_dir, first_adj_idx, first_land_idx)` or `None`.
    """
    if goal_fn(start_idx):
        return (0, start_idx, "", start_idx, start_idx)

    SCALE = 10
    INF = 10**9
    tile = state.tile
    neighbors = state.neighbors
    portals_idx = state.portals_idx
    known_portals = state.known_portal_tiles
    turret_danger = state.turret_danger
    max_scaled = None if max_cost is None else max_cost * SCALE + 9

    dist = [INF] * state.N
    dist[start_idx] = 0
    first_step: Dict[int, Tuple[str, int, int]] = {}
    pq: List[Tuple[int, int]] = [(0, start_idx)]

    while pq:
        d, u = heapq.heappop(pq)
        if d != dist[u]:
            continue
        if max_scaled is not None and d > max_scaled:
            break
        if u != start_idx and goal_fn(u):
            fd, fadj, fland = first_step[u]
            return (d // SCALE, u, fd, fadj, fland)
        # Never route routine paths through an unmapped portal (destination is unknown)
        if u != start_idx and u in known_portals and u not in portals_idx:
            continue

        is_start = (u == start_idx)
        for d_char, adj in neighbors[u]:
            t_adj = tile[adj]
            if t_adj == "#" or (t_adj == "H" and not allow_mines):
                continue
            if is_start:
                if adj in blocked:
                    continue
                if forbidden_first and adj in forbidden_first:
                    continue

            if adj in portals_idx:
                land = portals_idx[adj]
                if is_start and (land in blocked or (undecided_friendly and land in undecided_friendly)):
                    continue
            elif adj in known_portals:
                if not allow_unmapped_portals:
                    continue
                land = adj
            else:
                land = adj

            t_land = tile[land]
            if t_land == "#" or (t_land == "H" and not allow_mines):
                continue
            if land != adj and land in known_portals and land not in portals_idx:
                continue

            step_cost = SCALE
            if t_land == "~":
                step_cost += SCALE
            if t_land == "H":
                step_cost += mine_penalty * SCALE
            if avoid_turrets and turret_danger[land]:
                step_cost += turret_penalty * SCALE
            if danger_cells and land in danger_cells:
                step_cost += danger_penalty * SCALE
            if is_start and undecided_friendly and adj in undecided_friendly:
                step_cost += 1

            nd = d + step_cost
            if max_scaled is not None and nd > max_scaled:
                continue
            if nd < dist[land]:
                dist[land] = nd
                first_step[land] = (d_char, adj, land) if is_start else first_step[u]
                heapq.heappush(pq, (nd, land))

    return None


def find_best_scored_goal(
    state: GameState,
    start_idx: int,
    score_fn: Callable[[int, int], Optional[float]],
    blocked: Set[int],
    *,
    allow_mines: bool = False,
    mine_penalty: int = 100,
    allow_unmapped_portals: bool = False,
    avoid_turrets: bool = True,
    turret_penalty: int = 25,
    danger_cells: Optional[Set[int]] = None,
    danger_penalty: int = 8,
    max_cost: int = 20,
    undecided_friendly: Optional[Set[int]] = None,
    forbidden_first: Optional[Set[int]] = None,
) -> Optional[Tuple[int, int, str, int, int, float]]:
    """Bounded Dijkstra evaluating `score_fn(idx, turn_cost)` to pick the highest-ROI target.

    Returns `(turn_cost, goal_idx, first_dir, first_adj_idx, first_land_idx, best_score)` or `None`.
    """
    SCALE = 10
    INF = 10**9
    tile = state.tile
    neighbors = state.neighbors
    portals_idx = state.portals_idx
    known_portals = state.known_portal_tiles
    turret_danger = state.turret_danger
    max_scaled = max_cost * SCALE + 9

    dist = [INF] * state.N
    dist[start_idx] = 0
    first_step: Dict[int, Tuple[str, int, int]] = {}
    pq: List[Tuple[int, int]] = [(0, start_idx)]

    best_score = -1e18
    best_res: Optional[Tuple[int, int, str, int, int, float]] = None

    while pq:
        d, u = heapq.heappop(pq)
        if d != dist[u]:
            continue
        if d > max_scaled:
            break

        if u != start_idx:
            turn_cost = d // SCALE
            sc = score_fn(u, turn_cost)
            if sc is not None and sc > best_score:
                best_score = sc
                fd, fadj, fland = first_step[u]
                best_res = (turn_cost, u, fd, fadj, fland, sc)
            if u in known_portals and u not in portals_idx:
                continue

        is_start = (u == start_idx)
        for d_char, adj in neighbors[u]:
            t_adj = tile[adj]
            if t_adj == "#" or (t_adj == "H" and not allow_mines):
                continue
            if is_start:
                if adj in blocked:
                    continue
                if forbidden_first and adj in forbidden_first:
                    continue

            if adj in portals_idx:
                land = portals_idx[adj]
                if is_start and (land in blocked or (undecided_friendly and land in undecided_friendly)):
                    continue
            elif adj in known_portals:
                if not allow_unmapped_portals:
                    continue
                land = adj
            else:
                land = adj

            t_land = tile[land]
            if t_land == "#" or (t_land == "H" and not allow_mines):
                continue

            step_cost = SCALE
            if t_land == "~":
                step_cost += SCALE
            if t_land == "H":
                step_cost += mine_penalty * SCALE
            if avoid_turrets and turret_danger[land]:
                step_cost += turret_penalty * SCALE
            if danger_cells and land in danger_cells:
                step_cost += danger_penalty * SCALE
            if is_start and undecided_friendly and adj in undecided_friendly:
                step_cost += 1

            nd = d + step_cost
            if nd > max_scaled:
                continue
            if nd < dist[land]:
                dist[land] = nd
                first_step[land] = (d_char, adj, land) if is_start else first_step[u]
                heapq.heappush(pq, (nd, land))

    return best_res


def astar_step(
    state: GameState,
    start_idx: int,
    target_idx: int,
    blocked: Set[int],
    *,
    allow_mines: bool = False,
    mine_penalty: int = 100,
    allow_unmapped_portals: bool = False,
    avoid_turrets: bool = True,
    turret_penalty: int = 25,
    danger_cells: Optional[Set[int]] = None,
    danger_penalty: int = 8,
    undecided_friendly: Optional[Set[int]] = None,
    forbidden_first: Optional[Set[int]] = None,
    use_heuristic: bool = False,
) -> Optional[Tuple[int, str, int, int]]:
    """Shortest-path search to a single `target_idx`.

    When `use_heuristic` is False (h=0), runs exact Dijkstra (guaranteed optimal
    across arbitrary portal chains). When True, uses corrected 1-portal Manhattan
    without the erroneous +1 warp turn penalty.
    Returns `(turn_cost, first_dir, first_adj_idx, first_land_idx)` or `None`.
    """
    if start_idx == target_idx:
        return (0, "", start_idx, start_idx)

    SCALE = 10
    INF = 10**9
    W = state.W
    tx, ty = target_idx % W, target_idx // W
    tile = state.tile
    neighbors = state.neighbors
    portals_idx = state.portals_idx
    known_portals = state.known_portal_tiles
    turret_danger = state.turret_danger
    portal_items = list(portals_idx.items()) if (use_heuristic and portals_idx) else ()

    def heuristic(u: int) -> int:
        if not use_heuristic:
            return 0
        ux, uy = u % W, u // W
        best = abs(ux - tx) + abs(uy - ty)
        for p_in, p_out in portal_items:
            px, py = p_in % W, p_in // W
            qx, qy = p_out % W, p_out // W
            # Stepping onto p_in warps to p_out on the same turn (no extra +1 turn)
            via_p = abs(ux - px) + abs(uy - py) + abs(qx - tx) + abs(qy - ty)
            if via_p < best:
                best = via_p
        return best * SCALE

    g_score = [INF] * state.N
    g_score[start_idx] = 0
    first_step: Dict[int, Tuple[str, int, int]] = {}
    pq: List[Tuple[int, int, int]] = [(heuristic(start_idx), 0, start_idx)]

    while pq:
        _, d, u = heapq.heappop(pq)
        if d != g_score[u]:
            continue
        if u == target_idx:
            fd, fadj, fland = first_step[u]
            return (d // SCALE, fd, fadj, fland)
        if u != start_idx and u in known_portals and u not in portals_idx:
            continue

        is_start = (u == start_idx)
        for d_char, adj in neighbors[u]:
            t_adj = tile[adj]
            if t_adj == "#" or (t_adj == "H" and not allow_mines):
                continue
            if is_start:
                if adj in blocked:
                    continue
                if forbidden_first and adj in forbidden_first:
                    continue

            if adj in portals_idx:
                land = portals_idx[adj]
                if is_start and (land in blocked or (undecided_friendly and land in undecided_friendly)):
                    continue
            elif adj in known_portals:
                if not allow_unmapped_portals:
                    continue
                land = adj
            else:
                land = adj

            t_land = tile[land]
            if t_land == "#" or (t_land == "H" and not allow_mines):
                continue

            step_cost = SCALE
            if t_land == "~":
                step_cost += SCALE
            if t_land == "H":
                step_cost += mine_penalty * SCALE
            if avoid_turrets and turret_danger[land]:
                step_cost += turret_penalty * SCALE
            if danger_cells and land in danger_cells:
                step_cost += danger_penalty * SCALE
            if is_start and undecided_friendly and adj in undecided_friendly:
                step_cost += 1

            nd = d + step_cost
            if nd < g_score[land]:
                g_score[land] = nd
                first_step[land] = (d_char, adj, land) if is_start else first_step[u]
                heapq.heappush(pq, (nd + heuristic(land), nd, land))

    return None


class MoveCoordinator:
    """Tracks per-turn reservations and validates moves identically to engine rules."""

    def __init__(self, state: GameState) -> None:
        self.state = state
        self.enemy_cells: Set[int] = set(state.enemy_at.keys())
        self.reserved_end: Set[int] = set(self.enemy_cells)
        self.undecided_cells: Set[int] = {r.idx for r in state.my_rovers}

        self.commands: Dict[int, str] = {}
        self.anchored: Set[int] = set()
        self.planned_moves: Dict[int, Tuple[int, int, str, int]] = {}
        self.move_edges: Set[Tuple[int, int]] = set()
        # Track cells where an incoming ally wants to step into `r.idx`
        self.incoming_to: Dict[int, int] = {}

    def release_enemy_cells(self, dead_idxs: Set[int]) -> None:
        """Release tiles occupied by enemies predicted to die in step 2 combat before movement."""
        if not dead_idxs:
            return
        self.enemy_cells.difference_update(dead_idxs)
        self.reserved_end.difference_update(dead_idxs)

    def forbidden_first_for(self, r: Rover) -> Optional[Set[int]]:
        """Adjacent tiles that are moving into `r.idx` (must not head-on swap)."""
        src = self.incoming_to.get(r.idx)
        if src is None:
            return None
        return {src}

    def anchor_rover(self, r: Rover, cmd: Optional[str] = None, allow_yield: bool = True) -> None:
        """Mark rover `r` as staying on its current tile this turn.

        If `cmd is None` and `allow_yield` is True and an ally already planned to
        move into `r.idx`, try stepping `r` aside to a safe unreserved neighbor.
        """
        if cmd is None and allow_yield and r.idx in self.reserved_end and not r.stuck:
            if self._try_yield(r):
                return
        self.undecided_cells.discard(r.idx)
        self.reserved_end.add(r.idx)
        self.anchored.add(r.id)
        if cmd:
            self.commands[r.id] = cmd

    def _try_yield(self, r: Rover) -> bool:
        """Step aside into a free adjacent tile when an ally already reserved `r.idx`."""
        tile = self.state.tile
        portals_idx = self.state.portals_idx
        known_portals = self.state.known_portal_tiles
        turret_danger = self.state.turret_danger
        best_opt: Optional[Tuple[int, str, int, int]] = None
        for d_char, adj in self.state.neighbors[r.idx]:
            if (adj, r.idx) in self.move_edges:
                continue
            t_adj = tile[adj]
            if t_adj in ("#", "H"):
                continue
            if adj in known_portals and adj not in portals_idx:
                continue
            land = portals_idx.get(adj, adj)
            if tile[land] in ("#", "H"):
                continue
            if adj in self.reserved_end or land in self.reserved_end:
                continue
            if land != adj and land in self.undecided_cells:
                continue
            pen = (
                (10 if turret_danger[land] else 0)
                + (5 if land == self.state.home_idx else 0)
                + (3 if tile[land] == "~" else 0)
                + (1 if adj in self.undecided_cells else 0)
            )
            if best_opt is None or pen < best_opt[0]:
                best_opt = (pen, d_char, adj, land)
        if best_opt is not None:
            _, d_char, adj, land = best_opt
            return self.commit_move(r, d_char, adj, land, allow_mines=False)
        return False

    def is_step_available(
        self,
        r: Rover,
        adj: int,
        land: int,
        allow_mines: bool = False,
        allow_unmapped_portals: bool = False,
    ) -> bool:
        t_adj = self.state.tile[adj]
        t_land = self.state.tile[land]
        if t_adj == "#" or t_land == "#":
            return False
        if not allow_mines and (t_adj == "H" or t_land == "H"):
            return False
        if not allow_unmapped_portals and self.state.is_unmapped_portal(adj):
            return False
        if adj in self.reserved_end or land in self.reserved_end:
            return False
        if land != adj and land in self.undecided_cells:
            return False
        if (adj, r.idx) in self.move_edges:
            return False
        return True

    def commit_move(
        self,
        r: Rover,
        d_char: str,
        adj: int,
        land: int,
        allow_mines: bool = False,
        allow_unmapped_portals: bool = False,
    ) -> bool:
        if r.stuck:
            self.anchor_rover(r)
            return False
        if not self.is_step_available(
            r, adj, land, allow_mines=allow_mines, allow_unmapped_portals=allow_unmapped_portals
        ):
            return False
        self.undecided_cells.discard(r.idx)
        self.reserved_end.add(land)
        self.move_edges.add((r.idx, adj))
        self.incoming_to[adj] = r.idx
        self.planned_moves[r.id] = (r.idx, adj, d_char, land)
        self.commands[r.id] = f"M {r.id} {d_char}"
        return True

    def blocked_for(self, r: Rover) -> Set[int]:
        return self.reserved_end

    def move_along_home_dist(
        self,
        r: Rover,
        home_dist: List[int],
        *,
        avoid_turrets: bool = True,
        danger_cells: Optional[Set[int]] = None,
    ) -> Optional[int]:
        """O(1) greedy step along precomputed `home_dist`, falling back to full search only if blocked."""
        if r.stuck:
            return None
        cur_d = home_dist[r.idx]
        if cur_d == 0:
            self.anchor_rover(r)
            return 0

        tile = self.state.tile
        portals_idx = self.state.portals_idx
        known_portals = self.state.known_portal_tiles
        best: Optional[Tuple[int, str, int, int]] = None
        for d_char, adj in self.state.neighbors[r.idx]:
            if tile[adj] in ("#", "H") or (adj in known_portals and adj not in portals_idx):
                continue
            land = portals_idx.get(adj, adj)
            if not self.is_step_available(r, adj, land, allow_mines=False):
                continue
            ld = home_dist[land]
            if ld >= cur_d:
                continue
            if avoid_turrets and self.state.turret_danger[land]:
                continue
            if danger_cells and land in danger_cells:
                continue
            deg = sum(1 for _, nb in self.state.neighbors[land] if tile[nb] not in ("#", "H"))
            pen = (
                ld * 100
                + (15 if adj in self.undecided_cells else 0)
                + (10 if deg <= 2 and ld > 0 else 0)
                + (5 if self.state.tile[land] == "~" else 0)
            )
            if best is None or pen < best[0]:
                best = (pen, d_char, adj, land)

        if best is not None:
            _, d_char, adj, land = best
            if self.commit_move(r, d_char, adj, land, allow_mines=False):
                return home_dist[land]

        res = self.move_along_goal(
            r,
            lambda i: home_dist[i] == 0,
            avoid_turrets=avoid_turrets,
            danger_cells=danger_cells,
        )
        return res[0] if res is not None else None

    def move_along_goal(
        self,
        r: Rover,
        goal_fn: Callable[[int], bool],
        *,
        allow_mines: bool = False,
        allow_unmapped_portals: bool = False,
        avoid_turrets: bool = True,
        danger_cells: Optional[Set[int]] = None,
        danger_penalty: int = 8,
        max_cost: Optional[int] = None,
    ) -> Optional[Tuple[int, int]]:
        if r.stuck:
            return None
        res = find_best_goal(
            self.state,
            r.idx,
            goal_fn,
            self.reserved_end,
            allow_mines=allow_mines,
            allow_unmapped_portals=allow_unmapped_portals,
            avoid_turrets=avoid_turrets,
            danger_cells=danger_cells,
            danger_penalty=danger_penalty,
            max_cost=max_cost,
            undecided_friendly=self.undecided_cells,
            forbidden_first=self.forbidden_first_for(r),
        )
        if res is None:
            return None
        cost, goal_idx, d_char, adj, land = res
        if not d_char:
            return (0, goal_idx)
        if self.commit_move(
            r, d_char, adj, land, allow_mines=allow_mines, allow_unmapped_portals=allow_unmapped_portals
        ):
            return (cost, goal_idx)
        return None

    def move_along_scored_goal(
        self,
        r: Rover,
        score_fn: Callable[[int, int], Optional[float]],
        *,
        allow_mines: bool = False,
        allow_unmapped_portals: bool = False,
        avoid_turrets: bool = True,
        danger_cells: Optional[Set[int]] = None,
        danger_penalty: int = 8,
        max_cost: int = 20,
    ) -> Optional[Tuple[int, int, float]]:
        if r.stuck:
            return None
        res = find_best_scored_goal(
            self.state,
            r.idx,
            score_fn,
            self.reserved_end,
            allow_mines=allow_mines,
            allow_unmapped_portals=allow_unmapped_portals,
            avoid_turrets=avoid_turrets,
            danger_cells=danger_cells,
            danger_penalty=danger_penalty,
            max_cost=max_cost,
            undecided_friendly=self.undecided_cells,
            forbidden_first=self.forbidden_first_for(r),
        )
        if res is None:
            return None
        cost, goal_idx, d_char, adj, land, sc = res
        if self.commit_move(
            r, d_char, adj, land, allow_mines=allow_mines, allow_unmapped_portals=allow_unmapped_portals
        ):
            return (cost, goal_idx, sc)
        return None

    def move_to_target(
        self,
        r: Rover,
        target_idx: int,
        *,
        allow_mines: bool = False,
        allow_unmapped_portals: bool = False,
        avoid_turrets: bool = True,
        danger_cells: Optional[Set[int]] = None,
        danger_penalty: int = 8,
    ) -> Optional[int]:
        if r.stuck:
            return None
        res = astar_step(
            self.state,
            r.idx,
            target_idx,
            self.reserved_end,
            allow_mines=allow_mines,
            allow_unmapped_portals=allow_unmapped_portals,
            avoid_turrets=avoid_turrets,
            danger_cells=danger_cells,
            danger_penalty=danger_penalty,
            undecided_friendly=self.undecided_cells,
            forbidden_first=self.forbidden_first_for(r),
        )
        if res is None:
            return None
        cost, d_char, adj, land = res
        if not d_char:
            return 0
        if self.commit_move(
            r, d_char, adj, land, allow_mines=allow_mines, allow_unmapped_portals=allow_unmapped_portals
        ):
            return cost
        return None

    def _plan_vault_clearing_move(self) -> None:
        """If an idle, non-anchored, unstuck rover sits on our vault, commit a move off it before simulation."""
        home_idx = self.state.home_idx
        home_r = self.state.my_at.get(home_idx)
        if (
            home_r is None
            or home_r.id in self.anchored
            or home_r.id in self.commands
            or home_r.idx not in self.undecided_cells
            or home_r.stuck
        ):
            return

        tile = self.state.tile
        portals_idx = self.state.portals_idx
        known_portals = self.state.known_portal_tiles
        best_opt: Optional[Tuple[int, str, int, int]] = None
        for d_char, adj in self.state.neighbors[home_idx]:
            t_adj = tile[adj]
            if t_adj in ("#", "H") or (adj in known_portals and adj not in portals_idx):
                continue
            land = portals_idx.get(adj, adj)
            if not self.is_step_available(home_r, adj, land, allow_mines=False):
                continue
            pen = (
                (20 if self.state.turret_danger[land] else 0)
                + (10 if adj in self.undecided_cells else 0)
                + (4 if tile[land] == "~" else 0)
            )
            if best_opt is None or pen < best_opt[0]:
                best_opt = (pen, d_char, adj, land)
        if best_opt is not None:
            _, d_char, adj, land = best_opt
            self.commit_move(home_r, d_char, adj, land, allow_mines=False)

    def finalize_and_validate(
        self, home_dist: Optional[List[int]] = None
    ) -> Tuple[List[str], bool, Dict[int, int]]:
        """Mirror engine movement rules to drop/reroute bounced moves.

        Returns `(ordered_cmds, vault_clear, final_pos_by_rover_id)`.
        """
        # Plan vault-clearing move before anchoring and simulation so it goes through the unified pipeline
        self._plan_vault_clearing_move()

        # Deterministic iteration over undecided rovers (no hash-order set iteration)
        for r in sorted(
            self.state.my_rovers,
            key=lambda rv: (0 if rv.idx == self.state.home_idx else 1, -rv.cargo, rv.id),
        ):
            if r.idx in self.undecided_cells:
                self.anchor_rover(r)

        rovers = self.state.my_rovers
        n = len(rovers)
        rover_index: Dict[int, int] = {r.id: i for i, r in enumerate(rovers)}
        all_start_occ: Dict[int, int] = {}
        tx: List[int] = []
        ty_moving: List[bool] = []
        src: List[int] = []

        for i, r in enumerate(rovers):
            src.append(r.idx)
            all_start_occ[r.idx] = i
            mv = self.planned_moves.get(r.id)
            if mv is not None and not r.stuck:
                tx.append(mv[1])
                ty_moving.append(True)
            else:
                tx.append(r.idx)
                ty_moving.append(False)

        def resolve_bounces() -> None:
            changed = True
            while changed:
                changed = False
                claims: Dict[int, int] = {}
                for pos in tx:
                    claims[pos] = claims.get(pos, 0) + 1
                for e_pos in self.enemy_cells:
                    claims[e_pos] = claims.get(e_pos, 0) + 1

                for i in range(n):
                    if not ty_moving[i]:
                        continue
                    target = tx[i]
                    bounce = claims.get(target, 0) > 1
                    j = all_start_occ.get(target)
                    if not bounce and j is not None and j != i and ty_moving[j] and tx[j] == src[i]:
                        bounce = True
                    if bounce:
                        tx[i] = src[i]
                        ty_moving[i] = False
                        changed = True

        resolve_bounces()

        # Reroute any bounced mover into a safe vacant neighbor (e.g. if an ally stayed put to mine)
        occ_now: Set[int] = set(tx) | self.enemy_cells
        portals_idx = self.state.portals_idx
        known_portals = self.state.known_portal_tiles
        tile = self.state.tile
        for r in rovers:
            i = rover_index[r.id]
            if r.id in self.planned_moves and not ty_moving[i] and not r.stuck:
                orig_adj = self.planned_moves[r.id][1]
                best_alt: Optional[Tuple[int, str, int, int]] = None
                for d_char, adj in self.state.neighbors[r.idx]:
                    if adj == orig_adj or tile[adj] in ("#", "H"):
                        continue
                    if adj in known_portals and adj not in portals_idx:
                        continue
                    land = portals_idx.get(adj, adj)
                    if tile[land] in ("#", "H") or adj in occ_now or land in occ_now:
                        continue
                    j = all_start_occ.get(adj)
                    if j is not None and ty_moving[j] and tx[j] == r.idx:
                        continue
                    h_score = home_dist[land] if (home_dist is not None and r.cargo > 0) else 0
                    pen = h_score * 5 + (20 if self.state.turret_danger[land] else 0) + (4 if tile[land] == "~" else 0)
                    if best_alt is None or pen < best_alt[0]:
                        best_alt = (pen, d_char, adj, land)
                if best_alt is not None:
                    _, d_char, adj, land = best_alt
                    occ_now.discard(r.idx)
                    occ_now.add(adj)
                    tx[i] = adj
                    ty_moving[i] = True
                    self.commands[r.id] = f"M {r.id} {d_char}"

        resolve_bounces()

        # Portal resolution matching game.hpp step 3b:
        # Stepping onto a mapped portal whose exit `d` is occupied keeps the rover on portal entry `c`
        # with its move command intact.
        occ: Set[int] = set(tx) | self.enemy_cells
        for r in rovers:
            i = rover_index[r.id]
            c = tx[i]
            if ty_moving[i] and c in portals_idx:
                d = portals_idx[c]
                if d in occ:
                    # Exit occupied: teleport fails; rover stays on portal entry `c` (command remains valid)
                    continue
                occ.discard(c)
                occ.add(d)
                tx[i] = d

        for r in rovers:
            i = rover_index[r.id]
            if r.id in self.planned_moves and not ty_moving[i]:
                self.commands.pop(r.id, None)

        vault_clear = self.state.home_idx not in occ
        final_pos = {r.id: tx[rover_index[r.id]] for r in rovers}
        ordered_cmds = [self.commands[r.id] for r in rovers if r.id in self.commands]
        return ordered_cmds, vault_clear, final_pos
```

### `mybot/strategy.py`
```python
"""Macro economy, fleet composition, logistics, combat micro, and raiding strategy."""
from __future__ import annotations

from typing import Dict, List, Optional, Set, Tuple

from pathfinding import MoveCoordinator, compute_home_dist_map
from state import GameState, Rover


class StrategyState:
    """Persistent strategy metadata across turns."""

    def __init__(self) -> None:
        self.spawned_count = 0
        self.last_upgrade_turn = -99


def _pick_upgrade(
    state: GameState,
    bank: int,
    n_std: int,
    n_miner: int,
    n_carrier: int,
    enemies_near_home: int,
) -> Tuple[Optional[str], bool]:
    """Choose strictly positive-ROI upgrades so bank is never wasted on late-game luxury tiers."""
    turns_left = state.max_turns - state.turn
    total_rovers = len(state.my_rovers)
    max_level = state.cfg["max_level"]
    if turns_left < 40 or total_rovers < 4:
        return None, False

    total_known_ore = sum(state.ore[i] for i in state.known_ore_cells) + sum(
        state.sym_ore[i] for i in state.sym_ore_cells
    )
    active_combat = len(state.enemies) >= 2 or enemies_near_home > 0 or state.enemy_seen_count_max >= 4

    best_name: Optional[str] = None
    best_score = 0.0
    best_cost = 10**9

    # 1. DRILL: lv1 (150) early, lv2 (300) midgame, lv3 (600) only with huge remaining ore & turns
    lv_drill = state.level("DRILL")
    if lv_drill < max_level:
        cost = state.upgrade_cost(lv_drill + 1)
        up_mine = state.cfg["up_mine"]
        miner_gain = up_mine * state.class_stat("MINER", "mine") // 100
        std_gain = up_mine * state.class_stat("STANDARD", "mine") // 100
        gain_per_turn = n_miner * miner_gain * 0.65 + n_std * std_gain * 0.30
        horizon = min(turns_left - 18, 70)
        net_val = gain_per_turn * horizon - cost
        ok = (
            (lv_drill == 0 and total_rovers >= 4 and n_miner >= 2 and turns_left >= 40)
            or (lv_drill == 1 and total_rovers >= 14 and n_miner >= 5 and turns_left >= 65 and total_known_ore >= 1500)
            or (lv_drill == 2 and total_rovers >= 26 and n_miner >= 9 and turns_left >= 100 and total_known_ore >= 4000)
        )
        if ok and net_val > cost * 0.5:
            score = net_val / max(1, cost) * 100.0
            if lv_drill == 0:
                score *= 1.8
            if score > best_score:
                best_score, best_name, best_cost = score, "DRILL", cost

    # 2. SENSOR 1 (150): 3x3 passive mine detection for the whole fleet (never buy lv2+)
    lv_sensor = state.level("SENSOR")
    if lv_sensor == 0 and max_level >= 1 and total_rovers >= 9 and turns_left >= 70 and lv_drill >= 1:
        cost = state.upgrade_cost(1)
        score = 175.0
        if score > best_score:
            best_score, best_name, best_cost = score, "SENSOR", cost

    # 3. CARGO: lv1 (150) helpful for Carriers/Miners; lv2 (300) only on large fleets with long horizon
    lv_cargo = state.level("CARGO")
    if lv_cargo < min(max_level, 2) and lv_drill >= 1:
        cost = state.upgrade_cost(lv_cargo + 1)
        ok = (
            (lv_cargo == 0 and total_rovers >= 11 and n_carrier >= 2 and turns_left >= 70 and total_known_ore >= 1500)
            or (lv_cargo == 1 and total_rovers >= 24 and n_carrier >= 5 and turns_left >= 105 and total_known_ore >= 4500)
        )
        if ok:
            gain_val = (n_carrier * 70 + n_miner * 25) * min(turns_left - 20, 60) * 0.10 - cost
            score = gain_val / max(1, cost) * 100.0
            if score > best_score:
                best_score, best_name, best_cost = score, "CARGO", cost

    # 4. WEAPON: only invest when combat is real and enough Standards benefit
    lv_weapon = state.level("WEAPON")
    if lv_weapon < min(max_level, 2) and active_combat:
        cost = state.upgrade_cost(lv_weapon + 1)
        ok = (
            (lv_weapon == 0 and total_rovers >= 10 and n_std >= 4 and turns_left >= 55)
            or (lv_weapon == 1 and total_rovers >= 20 and n_std >= 7 and len(state.enemies) >= 3 and turns_left >= 80)
        )
        if ok:
            score = (n_std * 35.0 + len(state.enemies) * 20.0) / max(1, cost) * 100.0
            if score > best_score:
                best_score, best_name, best_cost = score, "WEAPON", cost

    # 5. ARMOR: only when actually taking damage in combat (instant heal + durability)
    lv_armor = state.level("ARMOR")
    if lv_armor < min(max_level, 2) and active_combat:
        cost = state.upgrade_cost(lv_armor + 1)
        missing_hp = sum(max(0, state.max_hp(r.cls) - r.hp) for r in state.my_rovers)
        ok = (
            (lv_armor == 0 and total_rovers >= 14 and n_std >= 5 and missing_hp >= 160 and turns_left >= 60)
            or (lv_armor == 1 and total_rovers >= 24 and n_std >= 8 and missing_hp >= 320 and turns_left >= 90)
        )
        if ok:
            heal_bonus = min(missing_hp, total_rovers * 35)
            score = (n_std * 20.0 + heal_bonus * 0.6) / max(1, cost) * 100.0
            if score > best_score:
                best_score, best_name, best_cost = score, "ARMOR", cost

    if best_name is None or best_score <= 25.0:
        return None, False

    if bank >= best_cost:
        return best_name, False

    if (
        enemies_near_home == 0
        and turns_left > 50
        and bank >= best_cost * 0.80
        and ((best_name == "DRILL" and lv_drill == 0) or total_rovers >= 18)
    ):
        return None, True

    return None, False


def _pick_spawn_class(
    state: GameState,
    bank: int,
    n_std: int,
    n_miner: int,
    n_carrier: int,
    n_scout: int,
    enemies_near_home: int,
) -> Optional[str]:
    """Select the optimal rover class to spawn this turn (or None)."""
    total = len(state.my_rovers)
    if total >= state.cfg["max_rovers"]:
        return None

    turns_left = state.max_turns - state.turn
    # Emergency vault defense
    if enemies_near_home > 0 and n_std < enemies_near_home + 2 and turns_left >= 8:
        return "STANDARD"

    # Do not waste bank on new rovers late in the game when they can't earn back their build cost
    if turns_left <= 24:
        return None
    if total >= 20 and turns_left <= 32:
        return None

    # Turn 0: immediate Scout for fast vision-7 recon + passive mine sensing
    if state.turn == 0 and n_scout == 0 and bank >= state.class_cost("SCOUT"):
        return "SCOUT"

    # Maintain 1 active Scout early/mid game (2 on large maps)
    large_map = state.N >= 1100
    desired_scouts = 2 if (large_map and total >= 12 and turns_left > 100) else 1
    if n_scout < desired_scouts and turns_left > 65:
        return "SCOUT"

    # Early core economy: get Miners + first Carrier online quickly
    if total < 8:
        if n_miner < 2:
            return "MINER"
        if n_carrier == 0:
            return "CARRIER"
        if n_miner < 3:
            return "MINER"
        if n_std < 3:
            return "STANDARD"
        return "MINER"

    total_known_ore = sum(state.ore[i] for i in state.known_ore_cells) + sum(
        state.sym_ore[i] for i in state.sym_ore_cells
    )
    if turns_left <= 35 or (total_known_ore < 400 and state.turn > 70):
        # Late-game / low-ore: only spawn Standards if there are active enemies to fight/raid
        if len(state.enemies) > 0 and n_std < 14 and turns_left >= 28:
            return "STANDARD"
        return None

    # Mid/late balanced composition: ~42% Miner, ~21% Carrier, ~35% Standard
    desired_carriers = max(1, (n_miner + 1) // 2)
    if n_carrier < desired_carriers and turns_left > 35:
        return "CARRIER"

    desired_miners = max(3, int(total * 0.43))
    if n_miner < desired_miners and turns_left > 30:
        return "MINER"

    desired_stds = max(3, int(total * 0.38))
    if n_std < desired_stds:
        return "STANDARD"

    return "MINER" if turns_left > 38 else "STANDARD"


def decide(state: GameState, strat: StrategyState) -> List[str]:
    """Compute all commands for the current turn, synchronized with engine turn resolution."""
    start_bank = state.players[state.me].bank
    coord = MoveCoordinator(state)
    home_dist = compute_home_dist_map(state)
    # Conservative fog-aware return distance: penalizes unknown '?' tiles (+2 turns) so loaded rovers
    # head home early enough to absorb hidden rock detours before max_turns.
    conservative_home_dist = compute_home_dist_map(state, unknown_penalty=2)

    deposit_r = state.cfg["deposit_range"]
    attack_r = state.cfg["attack_range"]
    transfer_r = state.cfg["transfer_range"]
    scan_cost = state.cfg["scan_cost"]
    scan_radius = state.cfg["scan_radius"]
    turret_dmg = state.cfg["turret_damage"]
    bounty_pct = state.cfg["bounty_pct"]
    raid_rate = state.cfg["raid_rate"]
    turns_left = state.max_turns - state.turn

    n_std = sum(1 for r in state.my_rovers if r.cls == "STANDARD")
    n_miner = sum(1 for r in state.my_rovers if r.cls == "MINER")
    n_carrier = sum(1 for r in state.my_rovers if r.cls == "CARRIER")
    n_scout = sum(1 for r in state.my_rovers if r.cls == "SCOUT")

    enemies_near_home = [
        e for e in state.enemies if state.manhattan_idx(e.idx, state.home_idx) <= 7
    ]

    # ------------------------------------------------------------------ 1. Upgrade planning (Step 1)
    # Upgrades resolve BEFORE combat, movement, mining, transfers, deposits, and spawns.
    effective_levels: Dict[str, int] = dict(state.players[state.me].levels)
    team_cmds: List[str] = []
    up_to_buy, hold_for_upgrade = _pick_upgrade(
        state, start_bank, n_std, n_miner, n_carrier, len(enemies_near_home)
    )
    up_cost = 0
    if up_to_buy is not None:
        cand_cost = state.upgrade_cost(effective_levels[up_to_buy] + 1)
        if start_bank >= cand_cost:
            team_cmds.append(f"U {up_to_buy}")
            up_cost = cand_cost
            effective_levels[up_to_buy] += 1
            strat.last_upgrade_turn = state.turn

    bank_after_upgrade = start_bank - up_cost

    # Post-upgrade effective stat helpers (without mutating raw GameState)
    def eff_level(name: str) -> int:
        return effective_levels[name]

    def eff_max_hp(cls: str) -> int:
        return state.max_hp(cls, levels=effective_levels)

    def eff_cargo_cap(cls: str) -> int:
        return state.cargo_cap(cls, levels=effective_levels)

    def eff_mine_rate(cls: str) -> int:
        return state.mine_rate(cls, levels=effective_levels)

    def eff_attack_dmg(cls: str) -> int:
        return state.attack_dmg(cls, levels=effective_levels)

    # Effective rover HP accounts for ARMOR heal applied at Step 1
    armor_heal_by_cls: Dict[str, int] = {}
    if up_to_buy == "ARMOR":
        up_hp = state.cfg["up_hp"]
        for c_name in ("STANDARD", "MINER", "CARRIER", "SCOUT"):
            armor_heal_by_cls[c_name] = up_hp * state.class_stat(c_name, "hp") // 100
    eff_hp: Dict[int, int] = {
        r.id: r.hp + armor_heal_by_cls.get(r.cls, 0) for r in state.my_rovers
    }

    # ------------------------------------------------------------------ 2. Focus-fire combat (Step 2, before movement!)
    enemy_rem_hp: Dict[int, int] = {e.id: e.hp for e in state.enemies}
    adj_allies_of_enemy: Dict[int, List[Rover]] = {e.id: [] for e in state.enemies}
    adj_enemies_of_ally: Dict[int, List[Rover]] = {}

    for r in state.my_rovers:
        adj_e = [e for e in state.enemies if state.manhattan_idx(r.idx, e.idx) <= attack_r]
        if adj_e:
            adj_enemies_of_ally[r.id] = adj_e
            for e in adj_e:
                adj_allies_of_enemy[e.id].append(r)

    def enemy_value(e: Rover) -> float:
        return state.class_cost(e.cls) * bounty_pct / 100.0 + e.cargo + (35.0 if e.cls == "STANDARD" else 10.0)

    killable_candidates = sorted(
        (
            e
            for e in state.enemies
            if sum(eff_attack_dmg(a.cls) for a in adj_allies_of_enemy[e.id]) >= e.hp
        ),
        key=lambda e: (-enemy_value(e), e.hp, e.id),
    )

    for e in killable_candidates:
        if enemy_rem_hp[e.id] <= 0:
            continue
        avail = [
            a
            for a in adj_allies_of_enemy[e.id]
            if a.id not in coord.anchored and a.id not in coord.commands
        ]
        avail.sort(key=lambda a: (0 if a.cls == "STANDARD" else (1 if a.stuck else 2), a.cargo, a.id))
        potential = sum(eff_attack_dmg(a.cls) for a in avail)
        if potential < enemy_rem_hp[e.id]:
            continue
        for a in avail:
            if enemy_rem_hp[e.id] <= 0:
                break
            coord.anchor_rover(a, f"A {a.id} {e.id}")
            enemy_rem_hp[e.id] -= eff_attack_dmg(a.cls)

    # Second pass: remaining STANDARDs (and stuck rovers) adjacent to live enemies attack best target
    for r in state.my_rovers:
        if r.id in coord.anchored or r.id in coord.commands:
            continue
        adj_e = [e for e in adj_enemies_of_ally.get(r.id, ()) if enemy_rem_hp[e.id] > 0]
        if not adj_e:
            continue
        if r.cls == "STANDARD" or r.stuck:
            target = min(adj_e, key=lambda e: (enemy_rem_hp[e.id], -enemy_value(e), e.id))
            coord.anchor_rover(r, f"A {r.id} {target.id}")
            enemy_rem_hp[target.id] -= eff_attack_dmg(r.cls)

    # Release tiles of enemies predicted dead at Step 2 so allies can enter them in Step 3
    dead_enemy_idxs: Set[int] = {
        e.idx for e in state.enemies if enemy_rem_hp[e.id] <= 0
    }
    coord.release_enemy_cells(dead_enemy_idxs)

    # Threat map built from SURVIVING enemies only
    danger_cells: Set[int] = set()
    surviving_enemies = [e for e in state.enemies if enemy_rem_hp[e.id] > 0]
    for e in surviving_enemies:
        e_dmg = state.attack_dmg(e.cls, e.owner)
        if e.cls == "STANDARD" or e_dmg >= 15:
            danger_cells.add(e.idx)
            for _, nb in state.neighbors[e.idx]:
                danger_cells.add(nb)

    # Handle remaining stuck rovers (cannot move)
    for r in state.my_rovers:
        if r.id in coord.anchored or r.id in coord.commands or not r.stuck:
            continue
        room = eff_cargo_cap(r.cls) - r.cargo
        if room > 0 and eff_mine_rate(r.cls) > 0 and state.ore[r.idx] > 0:
            coord.anchor_rover(r, f"X {r.id}")
        else:
            coord.anchor_rover(r)

    # ------------------------------------------------------------------ 4. Order remaining rovers
    # Priority:
    #   1) Rovers on home_idx (clear spawn tile)
    #   2) Rovers returning home with cargo (closest to vault first so convoy flows!)
    #   3) Combat Standards
    #   4) Miners (before outgoing Carriers so adjacent Miners transfer first)
    #   5) Scouts
    #   6) Outgoing Carriers
    cls_priority = {"STANDARD": 0, "MINER": 1, "SCOUT": 2, "CARRIER": 3}

    def is_returning_early(r: Rover) -> bool:
        if r.cargo <= 0:
            return False
        cap = eff_cargo_cap(r.cls)
        hd = home_dist[r.idx]
        c_hd = conservative_home_dist[r.idx]
        if c_hd < 10**8 and c_hd >= turns_left - 4:
            return True
        if r.cls == "CARRIER":
            return r.cargo >= cap * 2 // 3 or (r.cargo >= 90 and hd <= 8)
        if r.cls == "MINER":
            return (cap - r.cargo) < eff_mine_rate("MINER")
        if r.cls == "STANDARD":
            return (cap - r.cargo) <= 0 or (r.cargo >= cap * 2 // 3 and hd <= 6)
        if r.cls == "SCOUT":
            return r.cargo >= 20 or hd <= 3
        return False

    pending = [
        r for r in state.my_rovers if r.id not in coord.anchored and r.id not in coord.commands
    ]
    pending.sort(
        key=lambda r: (
            0 if r.idx == state.home_idx else 1,
            0 if is_returning_early(r) else (1 if r.cargo > 0 else 2),
            home_dist[r.idx] if is_returning_early(r) else -home_dist[r.idx],
            cls_priority.get(r.cls, 4),
            -r.cargo,
            r.id,
        )
    )

    # Track Carrier projected cargo, deposit-relay room (accounting for tile coins picked up at Step 5)
    carrier_cap = eff_cargo_cap("CARRIER")
    miner_rate = eff_mine_rate("MINER")
    miner_cap = eff_cargo_cap("MINER")

    carrier_room: Dict[int, int] = {
        r.id: max(0, carrier_cap - r.cargo - (state.coins[r.idx] if state.is_visible_now(r.idx) else 0))
        for r in state.my_rovers
        if r.cls == "CARRIER"
    }
    relay_room: Dict[int, int] = {
        r.id: max(0, eff_cargo_cap(r.cls) - r.cargo - (state.coins[r.idx] if state.is_visible_now(r.idx) else 0))
        for r in state.my_rovers
    }
    # Track explicit transfers committed in Step 7 (giver_id, receiver_id, amount)
    committed_transfers: List[Tuple[int, int, int]] = []
    claimed_targets: Set[int] = set()
    assigned_miners_to_carriers: Set[int] = set()
    scan_spend = 0

    # Precompute enemy vaults worth raiding
    raidable_vaults = [
        (p, state.idx(*xy), state.players[p].bank)
        for p, xy in state.vaults.items()
        if p != state.me and state.players[p].alive and state.players[p].bank >= 60
    ]

    # Precompute nearby allies for combat confidence
    def local_balance(idx: int, radius: int = 3) -> int:
        allies = sum(
            2 if r.cls == "STANDARD" else 1
            for r in state.my_rovers
            if state.manhattan_idx(r.idx, idx) <= radius
        )
        enemies = sum(
            2 if e.cls == "STANDARD" else 1
            for e in state.enemies
            if state.manhattan_idx(e.idx, idx) <= radius
        )
        return allies - enemies

    # Helper: transfer cargo to an adjacent staying deposit-range ally with explicit amount
    def try_deposit_relay(r: Rover) -> bool:
        if r.cargo <= 0:
            return False
        for a in state.my_rovers:
            if a.id == r.id or state.manhattan_idx(a.idx, r.idx) > transfer_r:
                continue
            if (
                a.id in coord.anchored
                and a.id not in coord.planned_moves
                and not coord.commands.get(a.id, "").startswith(("X ", "T "))
                and state.manhattan_idx(a.idx, state.home_idx) <= deposit_r
            ):
                a_room = relay_room.get(a.id, 0)
                if a_room >= min(r.cargo, 15):
                    given = min(r.cargo, a_room)
                    if given <= 0:
                        continue
                    relay_room[a.id] -= given
                    if a.id in carrier_room:
                        carrier_room[a.id] = max(0, carrier_room[a.id] - given)
                    coord.anchor_rover(r, f"T {r.id} {a.id} {given}", allow_yield=False)
                    committed_transfers.append((r.id, a.id, given))
                    return True
        return False

    for r in pending:
        if r.id in coord.anchored or r.id in coord.commands:
            continue
        cap = eff_cargo_cap(r.cls)
        room = cap - r.cargo
        r_hp = eff_hp[r.id]
        h_dist = home_dist[r.idx]
        use_danger = danger_cells if r.cls != "STANDARD" else None

        # Emergency retreat if non-combat rover with cargo is threatened adjacent to an enemy fighter
        if r.cls != "STANDARD" and r.idx in danger_cells and r.cargo > 0:
            # Try transferring cargo to a safer/fuller adjacent ally first, else flee toward home
            res = coord.move_along_goal(
                r,
                lambda i: i not in danger_cells and home_dist[i] <= h_dist,
                avoid_turrets=True,
                max_cost=4,
            )
            if res is not None and res[0] > 0:
                continue

        # Endgame deposit deadline: use conservative fog-aware return distance with 4-turn traffic buffer
        c_h_dist = conservative_home_dist[r.idx]
        if r.cargo > 0 and c_h_dist < 10**8 and c_h_dist >= turns_left - 4:
            if state.manhattan_idx(r.idx, state.home_idx) <= deposit_r:
                coord.anchor_rover(r)
                continue
            if try_deposit_relay(r):
                continue
            if coord.move_along_home_dist(r, home_dist, avoid_turrets=True) is not None:
                continue

        # ---------------- STANDARD ----------------
        if r.cls == "STANDARD":
            # Deposit if full (or carrying high cargo and safe/near home)
            if r.cargo > 0 and (room <= 0 or (r.cargo >= cap * 2 // 3 and h_dist <= 6)):
                if try_deposit_relay(r):
                    continue
                if coord.move_along_home_dist(r, home_dist, avoid_turrets=True) is not None:
                    continue

            # 1. Defend home vault if enemies approach
            if enemies_near_home:
                target_e = min(
                    enemies_near_home,
                    key=lambda e: (state.manhattan_idx(r.idx, e.idx), e.hp),
                )
                if state.manhattan_idx(r.idx, target_e.idx) <= 12:
                    cost = coord.move_to_target(r, target_e.idx, avoid_turrets=True)
                    if cost is not None:
                        continue

            # 2. Grab nearby dropped coins worth walking for
            if room >= 15 and state.known_coin_cells:
                res = coord.move_along_scored_goal(
                    r,
                    lambda i, c: (
                        min(state.coins[i], room) / (c + 1.0)
                        if state.coins[i] >= 15 and i not in claimed_targets
                        else None
                    ),
                    avoid_turrets=True,
                    max_cost=8,
                )
                if res is not None:
                    claimed_targets.add(res[1])
                    continue

            # 3. Engage nearby enemies (prefer high-cargo / killable targets, avoid suicidal fights)
            if state.enemies and room > 10:
                best_enemy = None
                best_e_score = -1e9
                for e in state.enemies:
                    d_est = state.manhattan_idx(r.idx, e.idx)
                    if d_est > 14:
                        continue
                    if state.turret_danger[e.idx] and r_hp <= turret_dmg * 4:
                        continue
                    bal = local_balance(e.idx, radius=3)
                    if e.cls == "STANDARD" and bal < -1 and r_hp < e.hp:
                        continue
                    sc = (enemy_value(e) + (25.0 if bal >= 0 else -15.0)) / (d_est + 1.5)
                    if sc > best_e_score:
                        best_e_score = sc
                        best_enemy = e
                if best_enemy is not None:
                    cost = coord.move_to_target(r, best_enemy.idx, avoid_turrets=True)
                    if cost is not None:
                        continue

            # 4. Opportunistic enemy vault raid (when healthy and room >= raid_rate)
            if raidable_vaults and r_hp >= turret_dmg * 5 + 15 and room >= raid_rate:
                _, ev_idx, ev_bank = max(raidable_vaults, key=lambda x: x[2])
                ev_dist = state.manhattan_idx(r.idx, ev_idx)
                defenders = sum(
                    1 for e in surviving_enemies if state.manhattan_idx(e.idx, ev_idx) <= 4
                )
                if ev_idx == r.idx:
                    # Standing on enemy vault: stay and raid until HP or cargo limit
                    if r_hp > turret_dmg * 3 + 10 and room >= raid_rate and ev_bank >= raid_rate:
                        coord.anchor_rover(r)
                        continue
                    else:
                        res = coord.move_along_goal(
                            r,
                            lambda i: state.manhattan_idx(i, state.home_idx) <= deposit_r,
                            avoid_turrets=False,
                        )
                        if res is not None:
                            continue
                elif ev_dist <= 10 and defenders <= 1 and (r_hp > turret_dmg * 4 + 20):
                    cost = coord.move_to_target(r, ev_idx, avoid_turrets=False)
                    if cost is not None:
                        continue

            # If currently inside enemy turret danger with low HP, get out!
            if state.turret_danger[r.idx] and r_hp <= turret_dmg * 4:
                res = coord.move_along_goal(
                    r, lambda i: not state.turret_danger[i], avoid_turrets=False, max_cost=5
                )
                if res is not None:
                    continue

            # 5. Mine rich ore (prefer center ore to guard & harvest contested center!)
            if room > 0 and state.ore[r.idx] > 0:
                coord.anchor_rover(r, f"X {r.id}")
                continue

            if room > 0:
                res = coord.move_along_scored_goal(
                    r,
                    lambda i, c: (
                        (
                            min(state.ore[i], room)
                            + (20.0 if state.manhattan_idx(i, state.center_idx) <= 6 else 0.0)
                        )
                        / (c + 3.0)
                        if state.ore[i] > 0 and i not in claimed_targets and i not in coord.blocked_for(r)
                        else None
                    ),
                    avoid_turrets=True,
                    max_cost=18,
                )
                if res is not None:
                    claimed_targets.add(res[1])
                    continue

            # 6. Head toward center / sym_ore / frontier (allow shared far targets if needed)
            res = coord.move_along_goal(
                r,
                lambda i: (
                    (state.ore[i] > 0 or state.sym_ore[i] > 0) and i not in claimed_targets
                )
                or any(state.tile[nb] == "?" for _, nb in state.neighbors[i]),
                avoid_turrets=True,
            )
            if res is not None:
                claimed_targets.add(res[1])
                continue

            if h_dist <= 2:
                res = coord.move_along_goal(
                    r,
                    lambda i: state.ore[i] > 0 or state.sym_ore[i] > 0,
                    avoid_turrets=True,
                )
                if res is not None:
                    continue

            coord.anchor_rover(r)
            continue

        # ---------------- MINER ----------------
        if r.cls == "MINER":
            # 1. Hand off to an adjacent non-moving Carrier when meaningfully loaded or vein empty
            if r.cargo > 0:
                on_empty_vein = state.ore[r.idx] == 0
                nearly_full = room < miner_rate
                good_chunk = r.cargo >= miner_rate * 2
                if on_empty_vein or nearly_full or good_chunk:
                    best_c = None
                    best_c_score = -1
                    for c_id, c_rem in carrier_room.items():
                        if c_rem <= 0 or c_id in coord.planned_moves:
                            continue
                        c_rov = state.rover_by_id.get(c_id)
                        if c_rov is None or state.manhattan_idx(c_rov.idx, r.idx) > transfer_r:
                            continue
                        if coord.commands.get(c_id, "").startswith(("X ", "T ", "A ", "R ")):
                            continue
                        will_fill = c_rov.cargo + min(r.cargo, c_rem)
                        sc = will_fill if c_rem >= min(r.cargo, miner_rate) else c_rem
                        if nearly_full or on_empty_vein or will_fill >= carrier_cap * 3 // 4:
                            if sc > best_c_score:
                                best_c_score = sc
                                best_c = c_rov
                    if best_c is not None:
                        coord.anchor_rover(best_c, allow_yield=False)
                        given = min(r.cargo, carrier_room[best_c.id])
                        if given > 0:
                            carrier_room[best_c.id] -= given
                            relay_room[best_c.id] = max(0, relay_room.get(best_c.id, 0) - given)
                            coord.anchor_rover(r, f"T {r.id} {best_c.id} {given}", allow_yield=False)
                            committed_transfers.append((r.id, best_c.id, given))
                            continue

            # 2. If full (or can't mine meaningfully), return home (unless a Carrier is 1-2 steps away)
            if room < miner_rate and r.cargo > 0:
                if try_deposit_relay(r):
                    continue
                near_carrier = any(
                    c_rem >= r.cargo and state.manhattan_idx(state.rover_by_id[c_id].idx, r.idx) <= 2
                    for c_id, c_rem in carrier_room.items()
                    if c_id in state.rover_by_id and h_dist > 4
                )
                if near_carrier and state.ore[r.idx] > 0:
                    coord.anchor_rover(r)
                    continue
                if coord.move_along_home_dist(
                    r, home_dist, avoid_turrets=True, danger_cells=use_danger
                ) is not None:
                    continue

            # 3. Grab adjacent/very close rich dropped coins if room allows
            if room >= 20 and state.known_coin_cells:
                res = coord.move_along_scored_goal(
                    r,
                    lambda i, c: (
                        min(state.coins[i], room) / (c + 1.0)
                        if state.coins[i] >= 20 and i not in claimed_targets
                        else None
                    ),
                    avoid_turrets=True,
                    danger_cells=use_danger,
                    max_cost=4,
                )
                if res is not None:
                    claimed_targets.add(res[1])
                    continue

            # 4. Mine current tile if ore > 0 and room > 0
            if room > 0 and state.ore[r.idx] > 0:
                coord.anchor_rover(r, f"X {r.id}")
                continue

            # 5. Move to highest-ROI ore vein (minimizing oil & travel turns, maximizing cluster size)
            m_rate = max(1, miner_rate)
            res = coord.move_along_scored_goal(
                r,
                lambda i, c: (
                    (min(state.ore[i], cap) * (1.2 if state.ore[i] >= 60 else 1.0))
                    / (c + min(state.ore[i], cap) / m_rate + (1.5 if state.tile[i] == "~" else 0.0))
                    if state.ore[i] > 0 and i not in claimed_targets and i not in coord.blocked_for(r)
                    else None
                ),
                avoid_turrets=True,
                danger_cells=use_danger,
                max_cost=24,
            )
            if res is not None:
                claimed_targets.add(res[1])
                continue

            # 6. Fallback: nearest ore anywhere, or symmetric ore / exploration
            res = coord.move_along_goal(
                r,
                lambda i: (
                    (state.ore[i] > 0 or state.sym_ore[i] > 0)
                    and i not in claimed_targets
                    and i not in coord.blocked_for(r)
                ),
                avoid_turrets=True,
                danger_cells=use_danger,
            )
            if res is not None:
                claimed_targets.add(res[1])
                continue

            res = coord.move_along_goal(
                r,
                lambda i: any(state.tile[nb] == "?" for _, nb in state.neighbors[i]),
                avoid_turrets=True,
                danger_cells=use_danger,
            )
            if res is not None:
                continue
            if h_dist <= 2:
                res = coord.move_along_goal(
                    r,
                    lambda i: state.ore[i] > 0 or state.sym_ore[i] > 0,
                    avoid_turrets=True,
                    danger_cells=use_danger,
                )
                if res is not None:
                    continue
            coord.anchor_rover(r)
            continue

        # ---------------- SCOUT ----------------
        if r.cls == "SCOUT":
            # Deposit if carrying significant loot
            if r.cargo >= 20 or (r.cargo > 0 and h_dist <= 3):
                res = coord.move_along_goal(
                    r,
                    lambda i: state.manhattan_idx(i, state.home_idx) <= deposit_r,
                    avoid_turrets=True,
                    danger_cells=use_danger,
                )
                if res is not None:
                    continue

            # Strategic mine scan ONLY before SENSOR 1 is researched, near contested center/chokes
            # Use engine's exact squared Euclidean in_radius check (dx*dx + dy*dy <= r*r + r)
            scan_r2 = scan_radius * scan_radius + scan_radius
            if (
                eff_level("SENSOR") == 0
                and state.turn - state.last_scan_turn >= 18
                and (bank_after_upgrade - scan_spend) >= scan_cost + 140
                and state.manhattan_idx(r.idx, state.home_idx) >= 6
                and all(
                    (r.x - sc_x) * (r.x - sc_x) + (r.y - sc_y) * (r.y - sc_y) > scan_r2
                    for sc_x, sc_y in state.scanned_centers
                )
            ):
                coord.anchor_rover(r, f"R {r.id}")
                scan_spend += scan_cost
                state.last_scan_turn = state.turn
                state.scanned_centers.append((r.x, r.y))
                continue

            # Grab nearby free coins
            if room >= 15 and state.known_coin_cells:
                res = coord.move_along_scored_goal(
                    r,
                    lambda i, c: (
                        min(state.coins[i], room) / (c + 1.0)
                        if state.coins[i] >= 15 and i not in claimed_targets
                        else None
                    ),
                    avoid_turrets=True,
                    danger_cells=use_danger,
                    max_cost=6,
                )
                if res is not None:
                    claimed_targets.add(res[1])
                    continue

            # Discover unlinked portals 'P' (deliberate exploration only; avoid carrying cargo into unknown exit)
            unlinked_p = [
                p
                for p in state.known_portal_tiles
                if p not in state.portals_idx and not state.turret_danger[p]
            ]
            if unlinked_p and r.cargo == 0:
                p_set = set(unlinked_p)
                res = coord.move_along_goal(
                    r,
                    lambda i: i in p_set and i not in claimed_targets,
                    allow_unmapped_portals=True,
                    avoid_turrets=True,
                    danger_cells=use_danger,
                    max_cost=14,
                )
                if res is not None:
                    claimed_targets.add(res[1])
                    continue

            # Explore frontier tiles (preferring high unknown neighbor count)
            res = coord.move_along_scored_goal(
                r,
                lambda i, c: (
                    sum(1 for _, nb in state.neighbors[i] if state.tile[nb] == "?") / (c + 2.0)
                    if i not in claimed_targets and any(state.tile[nb] == "?" for _, nb in state.neighbors[i])
                    else None
                ),
                avoid_turrets=True,
                danger_cells=use_danger,
                max_cost=30,
            )
            if res is not None:
                claimed_targets.add(res[1])
                continue

            # If map fully explored, mine or raid
            if room > 0 and state.ore[r.idx] > 0:
                coord.anchor_rover(r, f"X {r.id}")
                continue
            res = coord.move_along_goal(
                r,
                lambda i: state.ore[i] > 0 and i not in claimed_targets and i not in coord.blocked_for(r),
                avoid_turrets=True,
                danger_cells=use_danger,
                max_cost=20,
            )
            if res is not None:
                claimed_targets.add(res[1])
                continue
            coord.anchor_rover(r)
            continue

        # ---------------- CARRIER ----------------
        if r.cls == "CARRIER":
            c_used = carrier_cap - carrier_room.get(r.id, room)
            c_room = carrier_cap - c_used

            active_miners = [
                m for m in state.my_rovers if m.cls == "MINER" and (m.cargo > 0 or state.ore[m.idx] > 0)
            ]
            should_return = (
                c_used >= cap * 2 // 3
                or (c_used >= 90 and h_dist <= 8)
                or (c_used > 0 and not active_miners)
            )
            if should_return:
                if try_deposit_relay(r):
                    continue
                if coord.move_along_home_dist(
                    r, home_dist, avoid_turrets=True, danger_cells=use_danger
                ) is not None:
                    continue

            # 2. Pick up high-value coins along the way
            if c_room >= 25 and state.known_coin_cells:
                res = coord.move_along_scored_goal(
                    r,
                    lambda i, c: (
                        min(state.coins[i], c_room) / (c + 1.0)
                        if state.coins[i] >= 25 and i not in claimed_targets
                        else None
                    ),
                    avoid_turrets=True,
                    danger_cells=use_danger,
                    max_cost=6,
                )
                if res is not None:
                    claimed_targets.add(res[1])
                    continue

            # 3. Rendezvous with best Miner needing pickup (prefer Miners with cargo or actively mining)
            if active_miners:
                best_m = None
                best_m_score = -1e9
                for m in active_miners:
                    if m.id in assigned_miners_to_carriers and len(active_miners) > 1:
                        continue
                    d_est = state.manhattan_idx(r.idx, m.idx)
                    # Estimated cargo available when Carrier arrives
                    est_cargo = m.cargo + (min(state.ore[m.idx], miner_cap - m.cargo) if state.ore[m.idx] > 0 else 0)
                    if est_cargo < 20 and m.cargo == 0:
                        continue
                    sc = (m.cargo * 1.6 + est_cargo * 0.5) / (d_est + 2.0)
                    if sc > best_m_score:
                        best_m_score = sc
                        best_m = m
                if best_m is None:
                    best_m = max(active_miners, key=lambda m: (m.cargo, -state.manhattan_idx(r.idx, m.idx)))

                assigned_miners_to_carriers.add(best_m.id)
                if state.manhattan_idx(r.idx, best_m.idx) <= transfer_r:
                    # Already next to assigned Miner — wait to receive its next load!
                    coord.anchor_rover(r)
                    continue
                res = coord.move_along_goal(
                    r,
                    lambda i, bm=best_m: state.manhattan_idx(i, bm.idx) <= transfer_r
                    and i not in coord.blocked_for(r),
                    avoid_turrets=True,
                    danger_cells=use_danger,
                )
                if res is not None:
                    continue

            # 4. Fallback: deposit if carrying anything, or move off vault toward center
            if c_used > 0:
                res = coord.move_along_goal(
                    r,
                    lambda i: state.manhattan_idx(i, state.home_idx) <= deposit_r,
                    avoid_turrets=True,
                    danger_cells=use_danger,
                )
                if res is not None:
                    continue
            if r.idx == state.home_idx or h_dist == 0:
                if coord.move_to_target(r, state.center_idx, avoid_turrets=True, danger_cells=use_danger) is not None:
                    continue
            coord.anchor_rover(r)
            continue

    # Finalize and validate all movement commands (exact engine mirror)
    move_and_action_cmds, vault_clear, final_pos = coord.finalize_and_validate(home_dist)

    # Simulate Step 5 (coins on visible tiles) + Step 6 (mining) + Step 7 (transfers in ascending giver ID order)
    proj_cargo: Dict[int, int] = {}
    for r in state.my_rovers:
        c = r.cargo
        cap_r = eff_cargo_cap(r.cls)
        pos = final_pos[r.id]
        # Step 5: coins picked up on final_pos (only count currently visible coins)
        if state.is_visible_now(pos) and state.coins[pos] > 0:
            c += min(state.coins[pos], cap_r - c)
        # Step 6: mining
        if coord.commands.get(r.id, "").startswith("X "):
            rate_r = eff_mine_rate(r.cls)
            c += min(rate_r, state.ore[pos], cap_r - c)
        proj_cargo[r.id] = c

    # Apply already-committed transfers in ascending giver ID order
    for g_id, t_id, amt in sorted(committed_transfers, key=lambda x: x[0]):
        actual = min(amt, proj_cargo[g_id], eff_cargo_cap(state.rover_by_id[t_id].cls) - proj_cargo[t_id])
        if actual > 0:
            proj_cargo[g_id] -= actual
            proj_cargo[t_id] += actual
            coord.commands[g_id] = f"T {g_id} {t_id} {actual}"
        else:
            coord.commands.pop(g_id, None)

    # Bucket-brigade relay in strictly ascending giver ID order:
    # if any loaded returning rover stayed stuck/bounced in a choke, pass cargo forward
    # to an ally strictly closer to home (using exact post-move positions and projected cargo!).
    extra_relays = False
    for r in sorted(state.my_rovers, key=lambda rv: rv.id):
        if r.id in coord.commands or r.cargo <= 0:
            continue
        if not (
            is_returning_early(r)
            or (conservative_home_dist[r.idx] < 10**8 and conservative_home_dist[r.idx] >= turns_left - 5)
        ):
            continue
        r_pos = final_pos[r.id]
        r_hd = home_dist[r_pos]
        best_a = None
        best_hd = r_hd
        for a in state.my_rovers:
            if a.id == r.id:
                continue
            a_cmd = coord.commands.get(a.id, "")
            if a_cmd.startswith(("X ", "T ", "A ", "R ")):
                continue
            a_pos = final_pos[a.id]
            if state.is_unmapped_portal(a_pos):
                continue
            if state.manhattan_idx(r_pos, a_pos) > transfer_r:
                continue
            a_hd = home_dist[a_pos]
            if a_hd >= best_hd:
                continue
            eff_room = eff_cargo_cap(a.cls) - proj_cargo[a.id]
            if eff_room >= min(r.cargo, 20):
                best_hd = a_hd
                best_a = a
        if best_a is not None:
            given = min(r.cargo, eff_cargo_cap(best_a.cls) - proj_cargo[best_a.id])
            if given > 0:
                proj_cargo[r.id] -= given
                proj_cargo[best_a.id] += given
                coord.commands[r.id] = f"T {r.id} {best_a.id} {given}"
                extra_relays = True

    if extra_relays or committed_transfers:
        move_and_action_cmds = [coord.commands[r.id] for r in state.my_rovers if r.id in coord.commands]

    # ------------------------------------------------------------------ 5. Phase-aware bank & Spawn decision (Step 10)
    # Deposits resolve at Step 9 (after Step 2 combat and Step 8 vault turrets) BEFORE Step 10 spawns.
    bank_after_scans = bank_after_upgrade - scan_spend
    expected_same_turn_deposits = 0
    for r in state.my_rovers:
        pos = final_pos[r.id]
        if proj_cargo[r.id] <= 0 or state.manhattan_idx(pos, state.home_idx) > deposit_r:
            continue
        # Conservatively deduct potential Step 2 damage from surviving adj enemies & Step 8 turrets
        adj_enemy_dmg = sum(
            state.attack_dmg(e.cls, e.owner)
            for e in surviving_enemies
            if state.manhattan_idx(r.idx, e.idx) <= attack_r
        )
        turret_hit = turret_dmg if state.turret_danger[pos] else 0
        if eff_hp[r.id] > adj_enemy_dmg + turret_hit:
            expected_same_turn_deposits += proj_cargo[r.id]

    bank_after_deposits = bank_after_scans + expected_same_turn_deposits

    if vault_clear and not hold_for_upgrade:
        want = _pick_spawn_class(
            state, bank_after_deposits, n_std, n_miner, n_carrier, n_scout, len(enemies_near_home)
        )
        if want is not None:
            w_cost = state.class_cost(want)
            if bank_after_deposits >= w_cost:
                team_cmds.append(f"S {want}")
                strat.spawned_count += 1

    return team_cmds + move_and_action_cmds
```
