"""Recreated 'Zenith_Spartans' archetype: 0 Scouts, heavy Miner/Carrier relay + early DRILL/CARGO 3 mega-economy."""
from __future__ import annotations

from typing import Dict, List, Set, Tuple

from pathfinding import MoveCoordinator, compute_home_dist_map
from state import GameState, Rover


class StrategyState:
    def __init__(self) -> None:
        self.spawned_count = 0
        self.up_idx = 0


# Observed Zenith_Spartans upgrade path: DRILL1 -> CARGO1 -> CARGO2 -> DRILL2 -> DRILL3 -> CARGO3 -> ARMOR1 -> WEAPON1 -> ARMOR2 -> WEAPON2
UP_SEQUENCE = ("DRILL", "CARGO", "CARGO", "DRILL", "DRILL", "CARGO", "ARMOR", "WEAPON", "ARMOR", "WEAPON")
EARLY_SPAWNS = (
    "MINER", "MINER", "CARRIER", "MINER", "MINER", "CARRIER", "CARRIER",
    "MINER", "MINER", "STANDARD", "CARRIER", "CARRIER", "CARRIER", "CARRIER", "STANDARD", "CARRIER",
)


def decide(state: GameState, strat: StrategyState) -> List[str]:
    bank = state.players[state.me].bank
    coord = MoveCoordinator(state)
    home_dist = compute_home_dist_map(state)

    deposit_r = state.cfg["deposit_range"]
    attack_r = state.cfg["attack_range"]
    transfer_r = state.cfg["transfer_range"]
    turns_left = state.max_turns - state.turn

    n_std = sum(1 for r in state.my_rovers if r.cls == "STANDARD")
    n_miner = sum(1 for r in state.my_rovers if r.cls == "MINER")
    n_carrier = sum(1 for r in state.my_rovers if r.cls == "CARRIER")

    effective_levels = dict(state.players[state.me].levels)
    team_cmds: List[str] = []

    if len(state.my_rovers) >= 8 and turns_left > 40 and strat.up_idx < len(UP_SEQUENCE):
        u_name = UP_SEQUENCE[strat.up_idx]
        if effective_levels[u_name] < state.cfg["max_level"]:
            u_cost = state.upgrade_cost(effective_levels[u_name] + 1)
            if bank >= u_cost:
                team_cmds.append(f"U {u_name}")
                bank -= u_cost
                effective_levels[u_name] += 1
                strat.up_idx += 1

    eff_cap = lambda cls: state.cargo_cap(cls, levels=effective_levels)
    eff_mine = lambda cls: state.mine_rate(cls, levels=effective_levels)
    eff_atk = lambda cls: state.attack_dmg(cls, levels=effective_levels)

    enemy_rem_hp: Dict[int, int] = {e.id: e.hp for e in state.enemies}
    for r in state.my_rovers:
        adj_e = [e for e in state.enemies if enemy_rem_hp[e.id] > 0 and state.manhattan_idx(r.idx, e.idx) <= attack_r]
        if adj_e and (r.cls == "STANDARD" or r.stuck or any(enemy_rem_hp[e.id] <= eff_atk(r.cls) for e in adj_e)):
            tgt = min(adj_e, key=lambda e: (enemy_rem_hp[e.id], e.id))
            coord.anchor_rover(r, f"A {r.id} {tgt.id}")
            enemy_rem_hp[tgt.id] -= eff_atk(r.cls)

    coord.release_enemy_cells({e.idx for e in state.enemies if enemy_rem_hp[e.id] <= 0})

    for r in state.my_rovers:
        if r.id not in coord.anchored and r.id not in coord.commands and r.stuck:
            if eff_cap(r.cls) - r.cargo > 0 and eff_mine(r.cls) > 0 and state.ore[r.idx] > 0:
                coord.anchor_rover(r, f"X {r.id}")
            else:
                coord.anchor_rover(r)

    carrier_cap = eff_cap("CARRIER")
    miner_rate = eff_mine("MINER")
    carrier_room = {r.id: max(0, carrier_cap - r.cargo) for r in state.my_rovers if r.cls == "CARRIER"}
    claimed_targets: Set[int] = set()
    assigned_miners: Set[int] = set()

    def is_ret(r: Rover) -> bool:
        if r.cargo <= 0:
            return False
        cap = eff_cap(r.cls)
        hd = home_dist[r.idx]
        if hd < 10**8 and hd >= turns_left - 4:
            return True
        if r.cls == "CARRIER":
            return r.cargo >= cap * 3 // 4 or (r.cargo >= 120 and hd <= 8)
        if r.cls == "MINER":
            return (cap - r.cargo) < eff_mine("MINER")
        return (cap - r.cargo) <= 0

    pending = [r for r in state.my_rovers if r.id not in coord.anchored and r.id not in coord.commands]
    pending.sort(
        key=lambda r: (
            0 if r.idx == state.home_idx else 1,
            0 if is_ret(r) else (1 if r.cargo > 0 else 2),
            home_dist[r.idx] if is_ret(r) else -home_dist[r.idx],
            0 if r.cls == "MINER" else (1 if r.cls == "STANDARD" else 2),
            -r.cargo,
            r.id,
        )
    )

    for r in pending:
        if r.id in coord.anchored or r.id in coord.commands:
            continue
        cap = eff_cap(r.cls)
        room = cap - r.cargo
        hd = home_dist[r.idx]

        if r.cargo > 0 and hd < 10**8 and hd >= turns_left - 4:
            if coord.move_along_home_dist(r, home_dist, avoid_turrets=True) is not None:
                continue

        if r.cls == "STANDARD":
            if r.cargo > 0 and room <= 0:
                if coord.move_along_home_dist(r, home_dist, avoid_turrets=True) is not None:
                    continue
            if state.enemies:
                tgt_e = min(state.enemies, key=lambda e: (state.manhattan_idx(r.idx, e.idx), e.hp))
                if state.manhattan_idx(r.idx, tgt_e.idx) <= 10:
                    if coord.move_to_target(r, tgt_e.idx, avoid_turrets=True) is not None:
                        continue
            if room > 0 and state.ore[r.idx] > 0:
                coord.anchor_rover(r, f"X {r.id}")
                continue
            res = coord.move_along_scored_goal(
                r, lambda i, c: min(state.ore[i], room) / (c + 2.0) if state.ore[i] > 0 and i not in claimed_targets else None, max_cost=20
            )
            if res is not None:
                claimed_targets.add(res[1])
                continue
            if coord.move_along_goal(r, lambda i: state.ore[i] > 0 or state.sym_ore[i] > 0) is not None:
                continue
            if coord.move_along_goal(r, lambda i: any(state.tile[nb] == "?" for _, nb in state.neighbors[i])) is not None:
                continue
            if r.idx != state.home_idx:
                coord.anchor_rover(r)
            continue

        if r.cls == "MINER":
            if r.cargo > 0 and (room < miner_rate or state.ore[r.idx] == 0 or r.cargo >= miner_rate * 2):
                best_c = next(
                    (
                        state.rover_by_id[cid]
                        for cid, rem in carrier_room.items()
                        if rem > 0 and cid not in coord.planned_moves and cid in state.rover_by_id
                        and state.manhattan_idx(state.rover_by_id[cid].idx, r.idx) <= transfer_r
                    ),
                    None,
                )
                if best_c is not None:
                    given = min(r.cargo, carrier_room[best_c.id])
                    if given > 0:
                        coord.anchor_rover(best_c, allow_yield=False)
                        carrier_room[best_c.id] -= given
                        coord.anchor_rover(r, f"T {r.id} {best_c.id} {given}", allow_yield=False)
                        continue
            if room < miner_rate and r.cargo > 0:
                if coord.move_along_home_dist(r, home_dist, avoid_turrets=True) is not None:
                    continue
            if room > 0 and state.ore[r.idx] > 0:
                coord.anchor_rover(r, f"X {r.id}")
                continue
            res = coord.move_along_scored_goal(
                r, lambda i, c: min(state.ore[i], cap) / (c + 2.0) if state.ore[i] > 0 and i not in claimed_targets else None, max_cost=24
            )
            if res is not None:
                claimed_targets.add(res[1])
                continue
            if coord.move_along_goal(r, lambda i: state.ore[i] > 0 or state.sym_ore[i] > 0) is not None:
                continue
            if coord.move_along_goal(r, lambda i: any(state.tile[nb] == "?" for _, nb in state.neighbors[i])) is not None:
                continue
            if r.idx != state.home_idx:
                coord.anchor_rover(r)
            continue

        if r.cls == "CARRIER":
            used = carrier_cap - carrier_room.get(r.id, room)
            if used >= cap * 3 // 4 or (used >= 120 and hd <= 8):
                if coord.move_along_home_dist(r, home_dist, avoid_turrets=True) is not None:
                    continue
            miners = [m for m in state.my_rovers if m.cls == "MINER" and (m.cargo > 0 or state.ore[m.idx] > 0)]
            if miners:
                avail_m = [m for m in miners if m.id not in assigned_miners] or miners
                bm = max(
                    avail_m,
                    key=lambda m: (m.cargo, -state.manhattan_idx(r.idx, m.idx)),
                )
                assigned_miners.add(bm.id)
                if state.manhattan_idx(r.idx, bm.idx) <= transfer_r:
                    coord.anchor_rover(r)
                    continue
                if coord.move_along_goal(r, lambda i, t=bm: state.manhattan_idx(i, t.idx) <= transfer_r) is not None:
                    continue
            if r.idx == state.home_idx:
                if coord.move_to_target(r, state.center_idx, avoid_turrets=True) is not None:
                    continue
            if r.idx != state.home_idx:
                coord.anchor_rover(r)

    cmds, vault_clear, _ = coord.finalize_and_validate(home_dist)

    if vault_clear and len(state.my_rovers) < state.cfg["max_rovers"] and turns_left > 22:
        if strat.spawned_count < len(EARLY_SPAWNS):
            want = EARLY_SPAWNS[strat.spawned_count]
        elif n_carrier < max(1, int(n_miner * 1.3)):
            want = "CARRIER"
        elif n_miner < 14:
            want = "MINER"
        else:
            want = "STANDARD"
        if bank >= state.class_cost(want):
            team_cmds.append(f"S {want}")
            strat.spawned_count += 1

    return team_cmds + cmds
