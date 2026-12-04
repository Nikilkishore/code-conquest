"""Turn-optimal pathfinding (Dijkstra/A* with oil & portals) and collision-free move resolution."""
from __future__ import annotations

import heapq
from typing import Callable, Dict, List, Optional, Set, Tuple

from state import GameState, Rover


def compute_home_dist_map(state: GameState, allow_mines: bool = False, mine_penalty: int = 100) -> List[int]:
    """Reverse Dijkstra from all tiles within deposit_range of our vault.

    Returns a list `dist[idx]` with the exact minimum turn-cost from `idx` to
    reach deposit range of `state.home_idx`, accounting for oil (+1 turn) and
    known portal shortcuts. Unreachable cells have value `10**9`.
    """
    INF = 10**9
    n = state.N
    dist = [INF] * n
    tile = state.tile
    neighbors = state.neighbors
    portals_idx = state.portals_idx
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
        step_cost = 2 if t_v == "~" else (mine_penalty if t_v == "H" else 1)

        if v not in portals_idx:
            nd = d + step_cost
            for _, u in neighbors[v]:
                t_u = tile[u]
                if t_u == "#" or (t_u == "H" and not allow_mines):
                    continue
                if nd < dist[u]:
                    dist[u] = nd
                    heapq.heappush(pq, (nd, u))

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
    avoid_turrets: bool = True,
    turret_penalty: int = 25,
    danger_cells: Optional[Set[int]] = None,
    danger_penalty: int = 8,
    undecided_friendly: Optional[Set[int]] = None,
    forbidden_first: Optional[Set[int]] = None,
) -> Optional[Tuple[int, str, int, int]]:
    """A* search to a single `target_idx` (portal-aware heuristic).

    Returns `(turn_cost, first_dir, first_adj_idx, first_land_idx)` or `None`.
    """
    if start_idx == target_idx:
        return (0, "", start_idx, start_idx)

    SCALE = 10
    W = state.W
    tx, ty = target_idx % W, target_idx // W
    tile = state.tile
    neighbors = state.neighbors
    portals_idx = state.portals_idx
    turret_danger = state.turret_danger
    portal_items = list(portals_idx.items())

    def heuristic(u: int) -> int:
        ux, uy = u % W, u // W
        best = abs(ux - tx) + abs(uy - ty)
        for p_in, p_out in portal_items:
            px, py = p_in % W, p_in // W
            qx, qy = p_out % W, p_out // W
            via_p = abs(ux - px) + abs(py - uy) + 1 + abs(qx - tx) + abs(qy - ty)
            if via_p < best:
                best = via_p
        return best * SCALE

    g_score: Dict[int, int] = {start_idx: 0}
    first_step: Dict[int, Tuple[str, int, int]] = {}
    pq: List[Tuple[int, int, int]] = [(heuristic(start_idx), 0, start_idx)]

    while pq:
        _, d, u = heapq.heappop(pq)
        if d != g_score[u]:
            continue
        if u == target_idx:
            fd, fadj, fland = first_step[u]
            return (d // SCALE, fd, fadj, fland)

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
            if nd < g_score.get(land, 10**9):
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
        turret_danger = self.state.turret_danger
        best_opt: Optional[Tuple[int, str, int, int]] = None
        for d_char, adj in self.state.neighbors[r.idx]:
            if (adj, r.idx) in self.move_edges:
                continue
            t_adj = tile[adj]
            if t_adj in ("#", "H"):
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

    def is_step_available(self, r: Rover, adj: int, land: int, allow_mines: bool = False) -> bool:
        t_adj = self.state.tile[adj]
        t_land = self.state.tile[land]
        if t_adj == "#" or t_land == "#":
            return False
        if not allow_mines and (t_adj == "H" or t_land == "H"):
            return False
        if adj in self.reserved_end or land in self.reserved_end:
            return False
        if land != adj and land in self.undecided_cells:
            return False
        if (adj, r.idx) in self.move_edges:
            return False
        return True

    def commit_move(self, r: Rover, d_char: str, adj: int, land: int, allow_mines: bool = False) -> bool:
        if r.stuck:
            self.anchor_rover(r)
            return False
        if not self.is_step_available(r, adj, land, allow_mines=allow_mines):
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
        best: Optional[Tuple[int, str, int, int]] = None
        for d_char, adj in self.state.neighbors[r.idx]:
            if tile[adj] in ("#", "H"):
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
        if self.commit_move(r, d_char, adj, land, allow_mines=allow_mines):
            return (cost, goal_idx)
        return None

    def move_along_scored_goal(
        self,
        r: Rover,
        score_fn: Callable[[int, int], Optional[float]],
        *,
        allow_mines: bool = False,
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
        if self.commit_move(r, d_char, adj, land, allow_mines=allow_mines):
            return (cost, goal_idx, sc)
        return None

    def move_to_target(
        self,
        r: Rover,
        target_idx: int,
        *,
        allow_mines: bool = False,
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
        if self.commit_move(r, d_char, adj, land, allow_mines=allow_mines):
            return cost
        return None

    def finalize_and_validate(
        self, home_dist: Optional[List[int]] = None
    ) -> Tuple[List[str], bool, Dict[int, int]]:
        """Mirror engine movement rules to drop/reroute bounced moves.

        Returns `(ordered_cmds, vault_clear, final_pos_by_rover_id)`.
        """
        for idx in list(self.undecided_cells):
            r = self.state.my_at.get(idx)
            if r is not None:
                self.anchor_rover(r)

        rovers = self.state.my_rovers
        n = len(rovers)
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
        tile = self.state.tile
        for i, r in enumerate(rovers):
            if r.id in self.planned_moves and not ty_moving[i] and not r.stuck:
                orig_adj = self.planned_moves[r.id][1]
                best_alt: Optional[Tuple[int, str, int, int]] = None
                for d_char, adj in self.state.neighbors[r.idx]:
                    if adj == orig_adj or tile[adj] in ("#", "H"):
                        continue
                    land = portals_idx.get(adj, adj)
                    if tile[land] in ("#", "H") or adj in occ_now or land in occ_now:
                        continue
                    j = all_start_occ.get(adj)
                    if j is not None and ty_moving[j] and tx[j] == r.idx:
                        continue
                    # Prefer heading toward home if carrying cargo, else avoid oil/turrets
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

        occ: Set[int] = set(tx) | self.enemy_cells
        for i, r in enumerate(rovers):
            c = tx[i]
            if ty_moving[i] and c in portals_idx:
                d = portals_idx[c]
                if d in occ:
                    self.commands.pop(r.id, None)
                    tx[i] = src[i]
                    occ.add(src[i])
                    ty_moving[i] = False
                else:
                    occ.discard(c)
                    occ.add(d)
                    tx[i] = d

        for i, r in enumerate(rovers):
            if r.id in self.planned_moves and not ty_moving[i]:
                self.commands.pop(r.id, None)

        home_idx = self.state.home_idx
        if home_idx in occ:
            home_r = self.state.my_at.get(home_idx)
            if (
                home_r is not None
                and home_r.id not in self.anchored
                and home_r.id not in self.commands
                and not home_r.stuck
            ):
                for d_char, adj in self.state.neighbors[home_idx]:
                    t_adj = tile[adj]
                    if t_adj in ("#", "H", "~"):
                        continue
                    land = portals_idx.get(adj, adj)
                    if tile[land] in ("#", "H") or land in occ:
                        continue
                    occ.discard(home_idx)
                    occ.add(land)
                    tx[i] = land
                    self.commands[home_r.id] = f"M {home_r.id} {d_char}"
                    break

        vault_clear = home_idx not in occ
        final_pos = {r.id: tx[i] for i, r in enumerate(rovers)}
        ordered_cmds = [self.commands[r.id] for r in rovers if r.id in self.commands]
        return ordered_cmds, vault_clear, final_pos
