"""Dynamic configuration, seat-symmetric geometry, fog-of-war memory, and opponent intelligence (v6)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

UPGRADES = ("CARGO", "DRILL", "ARMOR", "WEAPON", "SENSOR")
CLASSES = ("STANDARD", "MINER", "CARRIER", "SCOUT")
BASE_DIRS: Tuple[Tuple[str, int, int], ...] = (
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
    """Complete game state with dynamic CONFIG, seat-symmetric indexing, and enemy memory."""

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

        # Seat-symmetric center coordinate: on even grids (e.g. 32x32), P0 gets (15, 15) and P1 gets (16, 16)
        mid_x = (self.W - 1) / 2.0
        mid_y = (self.H - 1) / 2.0
        cx = (self.W - 1) // 2 if self.home_xy[0] <= mid_x else self.W // 2
        cy = (self.H - 1) // 2 if self.home_xy[1] <= mid_y else self.H // 2
        self.center_xy: Tuple[int, int] = (cx, cy)
        self.center_idx: int = self.idx(cx, cy)

        # Forward unit-direction vector from our vault toward exact map midpoint (seat-symmetric!)
        fx = 1 if self.home_xy[0] <= mid_x else -1
        fy = 1 if self.home_xy[1] <= mid_y else -1
        self.forward_sign: Tuple[int, int] = (fx, fy)

        # Order orthogonal directions so forward-toward-center steps always tie-break first for EVERY seat
        ordered_dirs = sorted(
            BASE_DIRS,
            key=lambda d: -(d[1] * fx * 2 + d[2] * fy * 3),
        )
        self.ordered_dirs: Tuple[Tuple[str, int, int], ...] = tuple(ordered_dirs)

        # Seat-canonical index `canon_idx[i]` in [0, N-1]: smaller = further forward toward center/enemy for BOTH P0 & P1!
        self.canon_idx: List[int] = [0] * self.N
        self.sym_tie: List[int] = [0] * self.N
        max_span = max(1, (self.W - 1) + (self.H - 1))
        for y in range(self.H):
            ry = (self.H - 1 - y) if fy > 0 else y
            for x in range(self.W):
                rx = (self.W - 1 - x) if fx > 0 else x
                i = y * self.W + x
                self.canon_idx[i] = ry * self.W + rx
                # Small sub-turn tie-breaker [0..7]: lower value = closer to center / forward axis
                dist_center = abs(x - mid_x) + abs(y - mid_y)
                self.sym_tie[i] = min(7, int(dist_center * 8.0 / max_span))

        self.enemy_vaults: List[Tuple[int, int]] = [
            xy for p, xy in vaults.items() if p != me
        ]
        self.enemy_vault_idxs: List[int] = [self.idx(*xy) for xy in self.enemy_vaults]

        turret_r = self.cfg.get("turret_range", 2)
        self.turret_danger: bytearray = bytearray(self.N)
        for ex, ey in self.enemy_vaults:
            for dy in range(-turret_r, turret_r + 1):
                rem = turret_r - abs(dy)
                for dx in range(-rem, rem + 1):
                    nx, ny = ex + dx, ey + dy
                    if 0 <= nx < self.W and 0 <= ny < self.H:
                        self.turret_danger[ny * self.W + nx] = 1

        self.neighbors: List[Tuple[Tuple[str, int], ...]] = []
        for y in range(self.H):
            for x in range(self.W):
                nb = []
                for d_char, dx, dy in self.ordered_dirs:
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < self.W and 0 <= ny < self.H:
                        nb.append((d_char, ny * self.W + nx))
                self.neighbors.append(tuple(nb))

        # Persistent fog-of-war grid memory
        self.tile: List[str] = ["?"] * self.N
        self.ore: List[int] = [0] * self.N
        self.sym_ore: List[int] = [0] * self.N
        self.coins: List[int] = [0] * self.N
        self.last_seen: List[int] = [-1] * self.N
        self.mine: bytearray = bytearray(self.N)
        self.unseen_count: int = self.N
        self.has_seen_mine: bool = False
        self.inferred_mine_hits: int = 0
        self.map_version: int = 0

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

        # Candidate sets
        self.known_ore_cells: Set[int] = set()
        self.sym_ore_cells: Set[int] = set()
        self.known_coin_cells: Set[int] = set()

        # Strategic & opponent intelligence memory across turns
        self.last_scan_turn: int = -999
        self.scanned_centers: List[Tuple[int, int]] = []
        self.enemy_seen_count_max: int = 0
        self.enemy_std_seen_max: int = 0
        # Recent enemy sightings: rid -> (idx, cls, hp, owner, turn_seen)
        self.enemy_memory: Dict[int, Tuple[int, str, int, int, int]] = {}
        self.prev_my_hp: Dict[int, Tuple[int, int]] = {}  # rid -> (hp, idx)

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

    @property
    def unexplored_frac(self) -> float:
        return self.unseen_count / max(1, self.N)

    def orbit_idxs(self, x: int, y: int) -> Tuple[int, ...]:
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

    def _sensed_mask(self) -> bytearray:
        mask = bytearray(self.N)
        w, h = self.W, self.H
        sources: List[Tuple[int, int, int]] = [
            (self.home_xy[0], self.home_xy[1], self.sense_radius("STANDARD"))
        ]
        for r in self.my_rovers:
            sources.append((r.x, r.y, self.sense_radius(r.cls)))
        for cx, cy, rad in sources:
            if rad <= 0:
                continue
            r2 = rad * rad + rad
            x0, x1 = max(0, cx - rad), min(w - 1, cx + rad)
            y0, y1 = max(0, cy - rad), min(h - 1, cy + rad)
            for yy in range(y0, y1 + 1):
                dy2 = (yy - cy) * (yy - cy)
                row = yy * w
                for xx in range(x0, x1 + 1):
                    if (xx - cx) * (xx - cx) + dy2 <= r2:
                        mask[row + xx] = 1
        return mask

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
        prev_armor = self.players[self.me].levels["ARMOR"]
        prev_enemy_positions = [e.idx for e in self.enemies]

        self.turn = turn
        self.last_warnings = warnings

        for q, bank, alive, lv in players_raw:
            ps = self.players[q]
            ps.bank = bank
            ps.alive = bool(alive)
            for u_name, u_val in zip(UPGRADES, lv):
                ps.levels[u_name] = u_val

        armor_gained = max(0, self.players[self.me].levels["ARMOR"] - prev_armor)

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
                self.enemy_memory[rid] = (i, cls, hp, owner, turn)

        # Detect concealed mine detonations from sudden HP drops when moving onto safe-looking tiles
        haz_dmg = self.cfg.get("hazard_damage", 60)
        if self.prev_my_hp and haz_dmg > 0:
            for r in self.my_rovers:
                old = self.prev_my_hp.get(r.id)
                if old is None:
                    continue
                old_hp, old_idx = old
                if r.idx == old_idx:
                    continue
                expected_heal = (
                    armor_gained * self.cfg["up_hp"] * self.class_stat(r.cls, "hp") // 100
                )
                drop = (old_hp + expected_heal) - r.hp
                if drop >= haz_dmg - 5 and not self.turret_danger[r.idx]:
                    near_prev_e = any(self.manhattan_idx(old_idx, ep) <= 1 for ep in prev_enemy_positions)
                    if not near_prev_e:
                        self.inferred_mine_hits += 1
                        self.has_seen_mine = True
                        # Symmetric counterpart also spawned a mine initially if still unvisited!
                        for sym_i in self.orbit_idxs(r.x, r.y):
                            if sym_i != r.idx and self.last_seen[sym_i] == -1:
                                self.mine[sym_i] = 1
                                self.tile[sym_i] = "H"
        self.prev_my_hp = {r.id: (r.hp, r.idx) for r in self.my_rovers}

        # Prune stale enemy sightings (> 18 turns old or tile now visible & empty)
        if len(self.enemies) > self.enemy_seen_count_max:
            self.enemy_seen_count_max = len(self.enemies)

        sensed = self._sensed_mask()
        terrain_changed = False
        for x, y, t, o, c in cells_raw:
            i = y * self.W + x
            was_unseen = self.last_seen[i] == -1
            if was_unseen:
                self.unseen_count -= 1
            if t == "H":
                if not self.mine[i]:
                    terrain_changed = True
                self.mine[i] = 1
                self.has_seen_mine = True
            elif sensed[i] or i in self.my_at or i in self.enemy_at:
                if self.mine[i]:
                    terrain_changed = True
                self.mine[i] = 0
            if self.mine[i]:
                t = "H"
            if self.tile[i] != t:
                terrain_changed = True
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

            if was_unseen or self.mine[i]:
                for sym_i in self.orbit_idxs(x, y):
                    if sym_i != i and self.last_seen[sym_i] == -1:
                        if self.mine[i]:
                            if not self.mine[sym_i]:
                                terrain_changed = True
                            self.mine[sym_i] = 1
                            self.tile[sym_i] = "H"
                        elif was_unseen:
                            if t in ("#", "~", "P"):
                                if self.tile[sym_i] != t:
                                    terrain_changed = True
                                self.tile[sym_i] = t
                                if t == "P":
                                    self.known_portal_tiles.add(sym_i)
                            elif t == "." and self.tile[sym_i] == "?":
                                self.tile[sym_i] = "."
                                terrain_changed = True
                        if was_unseen and o > 0:
                            self.sym_ore[sym_i] = o
                            self.sym_ore_cells.add(sym_i)

        for ax, ay, bx, by in portals_raw:
            for pa, pb in zip(self.orbit_idxs(ax, ay), self.orbit_idxs(bx, by)):
                if pa not in self.portals_idx:
                    terrain_changed = True
                self.portals_idx[pa] = pb
                self.portals_idx[pb] = pa
                self.known_portal_tiles.add(pa)
                self.known_portal_tiles.add(pb)

        # Clean enemy memory if cell is currently visible without that enemy, or too old
        stale_rids = [
            rid
            for rid, (eidx, _, _, eown, t_seen) in self.enemy_memory.items()
            if (turn - t_seen > 20)
            or not self.players[eown].alive
            or (self.last_seen[eidx] == turn and rid not in self.rover_by_id)
        ]
        for rid in stale_rids:
            self.enemy_memory.pop(rid, None)

        recent_stds = sum(1 for _, cls, _, _, _ in self.enemy_memory.values() if cls == "STANDARD")
        if recent_stds > self.enemy_std_seen_max:
            self.enemy_std_seen_max = recent_stds

        if terrain_changed:
            self.map_version += 1
