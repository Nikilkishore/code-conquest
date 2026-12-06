"""Macro economy, fleet composition, logistics, combat micro, and raiding strategy."""
from __future__ import annotations

import os
import sys
from typing import Dict, List, Optional, Set, Tuple

from pathfinding import MoveCoordinator, compute_home_dist_map, compute_vault_dist_map
from state import GameState, Rover


class StrategyState:
    """Persistent strategy metadata across turns."""

    def __init__(self) -> None:
        self.spawned_count = 0
        self.last_upgrade_turn = -99
        self.wait_turns: Dict[int, int] = {}
        self.prev_bank: Optional[int] = None
        self.prev_spend: int = 0
        self.income_ema: float = 0.0
        self.stall_turns: int = 0
        self.idle_turns: Dict[int, int] = {}
        self.last_key: Dict[int, Tuple[int, int]] = {}


def _pick_upgrade(
    state: GameState,
    bank: int,
    n_std: int,
    n_miner: int,
    n_carrier: int,
    enemies_near_home: int,
) -> Tuple[Optional[str], bool]:
    """Choose positive-ROI upgrades with reactive counter-tech against enemy WEAPON/ARMOR."""
    turns_left = state.max_turns - state.turn
    total_rovers = len(state.my_rovers)
    max_level = state.cfg["max_level"]
    if turns_left < 35 or total_rovers < 4:
        return None, False

    total_known_ore = sum(state.ore[i] for i in state.known_ore_cells) + sum(
        state.sym_ore[i] for i in state.sym_ore_cells
    )
    enemy_max_wpn = max(
        (ps.levels["WEAPON"] for p, ps in state.players.items() if p != state.me and ps.alive),
        default=0,
    )
    enemy_max_arm = max(
        (ps.levels["ARMOR"] for p, ps in state.players.items() if p != state.me and ps.alive),
        default=0,
    )
    active_combat = (
        len(state.enemies) >= 2
        or enemies_near_home > 0
        or state.enemy_seen_count_max >= 3
        or enemy_max_wpn > 0
        or enemy_max_arm > 0
    )

    best_name: Optional[str] = None
    best_score = 0.0
    best_cost = 10**9

    # 1. DRILL: lv1 once 4+ Miners online; lv2/lv3 only after core fleet scales
    lv_drill = state.level("DRILL")
    if lv_drill < max_level:
        cost = state.upgrade_cost(lv_drill + 1)
        up_mine = state.cfg["up_mine"]
        miner_gain = up_mine * state.class_stat("MINER", "mine") // 100
        std_gain = up_mine * state.class_stat("STANDARD", "mine") // 100
        gain_per_turn = n_miner * miner_gain * 0.65 + n_std * std_gain * 0.25
        horizon = min(turns_left - 18, 75)
        net_val = gain_per_turn * horizon - cost
        ok = (
            (lv_drill == 0 and ((n_miner >= 4 and total_rovers >= 9) or (n_miner >= 3 and n_carrier >= 2)) and turns_left >= 45)
            or (lv_drill == 1 and n_miner >= 6 and n_carrier >= 4 and total_rovers >= 15 and turns_left >= 70 and total_known_ore >= 1800)
            or (lv_drill == 2 and n_miner >= 11 and total_rovers >= 28 and turns_left >= 115 and total_known_ore >= 5000)
        )
        if ok and net_val > cost * 0.50:
            score = net_val / max(1, cost) * 100.0
            if lv_drill == 0 and n_miner >= 4:
                score *= 1.35
            if score > best_score:
                best_score, best_name, best_cost = score, "DRILL", cost

    # 2. WEAPON: proactive once core Miners are up + immediate reactive counter-tech if behind
    lv_weapon = state.level("WEAPON")
    if lv_weapon < max_level and turns_left >= 38:
        cost = state.upgrade_cost(lv_weapon + 1)
        behind_wpn = lv_weapon < enemy_max_wpn
        behind_arm = lv_weapon < enemy_max_arm
        ok = (
            (behind_wpn and (n_std >= 2 or enemies_near_home > 0 or total_rovers >= 7))
            or (behind_arm and n_std >= 3 and total_rovers >= 9)
            or (lv_weapon == 0 and total_rovers >= 10 and n_std >= 3 and active_combat)
            or (lv_weapon == 1 and total_rovers >= 15 and n_std >= 5 and active_combat and turns_left >= 58)
            or (lv_weapon == 2 and n_std >= 6 and (enemy_max_wpn >= 2 or enemy_max_arm >= 2) and turns_left >= 62)
        )
        if ok:
            urgency = 5.5 if behind_wpn else (3.2 if behind_arm else 1.4)
            score = ((n_std * 55.0 + max(3, len(state.enemies)) * 28.0) / max(1, cost) * 100.0) * urgency
            if behind_wpn:
                score = max(score, 3200.0)
            elif behind_arm:
                score = max(score, 2200.0)
            if score > best_score:
                best_score, best_name, best_cost = score, "WEAPON", cost

    # 3. ARMOR: instant team-wide heal + counter-tech against enemy WEAPON/ARMOR
    lv_armor = state.level("ARMOR")
    if lv_armor < max_level and turns_left >= 38:
        cost = state.upgrade_cost(lv_armor + 1)
        missing_hp = sum(max(0, state.max_hp(r.cls) - r.hp) for r in state.my_rovers)
        behind_arm = lv_armor < enemy_max_arm
        behind_wpn = lv_armor < enemy_max_wpn
        ok = (
            (behind_arm and (n_std >= 2 or enemies_near_home > 0 or total_rovers >= 8))
            or (behind_wpn and n_std >= 3 and total_rovers >= 10)
            or (lv_armor == 0 and total_rovers >= 11 and n_std >= 4 and (missing_hp >= 100 or active_combat))
            or (lv_armor == 1 and total_rovers >= 16 and n_std >= 5 and (missing_hp >= 160 or active_combat) and turns_left >= 58)
            or (lv_armor == 2 and n_std >= 6 and (enemy_max_arm >= 2 or enemy_max_wpn >= 2) and turns_left >= 62)
        )
        if ok:
            heal_bonus = min(missing_hp, total_rovers * 35)
            urgency = 4.8 if (behind_arm or behind_wpn) else 1.25
            score = ((n_std * 42.0 + total_rovers * 8.0 + heal_bonus * 0.85) / max(1, cost) * 100.0) * urgency
            if behind_arm or behind_wpn:
                score = max(score, 2700.0)
            if score > best_score:
                best_score, best_name, best_cost = score, "ARMOR", cost

    # 4. SENSOR 1 (150): only buy when mines have actually been observed on the map
    lv_sensor = state.level("SENSOR")
    has_mines_seen = state.has_seen_mine or any(t == "H" for t in state.tile)
    if (
        lv_sensor == 0
        and max_level >= 1
        and total_rovers >= 14
        and turns_left >= 75
        and lv_drill >= 1
        and lv_weapon >= enemy_max_wpn
        and lv_armor >= enemy_max_arm
        and has_mines_seen
    ):
        cost = state.upgrade_cost(1)
        score = 110.0
        if score > best_score:
            best_score, best_name, best_cost = score, "SENSOR", cost

    # 5. CARGO: lv1 after 3+ Carriers & 4+ Miners; lv2/lv3 after heavy fleet & combat parity
    lv_cargo = state.level("CARGO")
    if lv_cargo < min(max_level, 3) and lv_drill >= 1 and lv_weapon >= enemy_max_wpn:
        cost = state.upgrade_cost(lv_cargo + 1)
        ok = (
            (lv_cargo == 0 and n_carrier >= 3 and n_miner >= 4 and turns_left >= 65 and total_known_ore >= 1500)
            or (lv_cargo == 1 and n_carrier >= 5 and n_miner >= 6 and total_rovers >= 18 and turns_left >= 85 and total_known_ore >= 3000 and lv_armor >= enemy_max_arm)
            or (lv_cargo == 2 and n_carrier >= 6 and n_miner >= 7 and total_rovers >= 24 and turns_left >= 95 and total_known_ore >= 2800 and lv_armor >= enemy_max_arm)
        )
        if ok:
            gain_val = (n_carrier * 75 + n_miner * 25) * min(turns_left - 20, 60) * 0.10 - cost
            score = gain_val / max(1, cost) * 100.0
            if score > best_score:
                best_score, best_name, best_cost = score, "CARGO", cost

    if best_name is None or best_score <= 25.0:
        return None, False

    if bank >= best_cost:
        return best_name, False

    # Only pause spawning when genuinely close to an urgent combat counter-tech or late high-tier upgrade
    urgent_combat_tech = (
        (best_name == "WEAPON" and lv_weapon < enemy_max_wpn)
        or (best_name == "ARMOR" and (lv_armor < enemy_max_arm or lv_armor < enemy_max_wpn))
    )
    if (
        enemies_near_home == 0
        and turns_left > 45
        and (
            (urgent_combat_tech and n_std >= 2 and bank >= best_cost * 0.55)
            or (total_rovers >= 16 and bank >= best_cost * 0.72)
        )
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
    home_dist: Optional[List[int]] = None,
    jam: bool = False,
) -> Optional[str]:
    """Select the optimal rover class to spawn this turn (or None)."""
    total = len(state.my_rovers)
    if total >= state.cfg["max_rovers"]:
        return None

    turns_left = state.max_turns - state.turn
    # Emergency vault defense
    if enemies_near_home > 0 and n_std < enemies_near_home + 2 and turns_left >= 8:
        return "STANDARD"

    # Throttle spawns during a corridor/income jam so we don't pack more rovers into a clogged lane
    if jam:
        return None

    # Do not waste bank on new rovers late in the game when they can't earn back their build cost
    if turns_left <= 24:
        return None
    if total >= 20 and turns_left <= 32:
        return None

    # Prioritize immediate Miner + Carrier economic engine before adding a midgame Scout
    large_map = state.N >= 1100
    if total < 10:
        if n_miner < 2:
            return "MINER"
        if n_carrier < 1:
            return "CARRIER"
        if n_miner < 4:
            return "MINER"
        if n_carrier < 2:
            return "CARRIER"
        if n_scout < 1 and turns_left > 85 and (large_map or len(state.known_portal_tiles) > len(state.portals_idx)):
            return "SCOUT"
        if n_std < 3:
            return "STANDARD"
        return "CARRIER"

    desired_scouts = 2 if (state.N >= 1300 and total >= 16 and turns_left > 110) else (1 if turns_left > 90 and (large_map or len(state.known_portal_tiles) > len(state.portals_idx)) else 0)
    if n_scout < desired_scouts:
        return "SCOUT"

    total_known_ore = sum(state.ore[i] for i in state.known_ore_cells) + sum(
        state.sym_ore[i] for i in state.sym_ore_cells
    )
    if turns_left <= 35 or (total_known_ore < 400 and state.turn > 70):
        # Late-game / low-ore: only spawn Standards if there are active enemies to fight/raid
        if len(state.enemies) > 0 and n_std < 14 and turns_left >= 28:
            return "STANDARD"
        return None

    # Mid/late balanced composition: scale Miners + Carriers to 14/9 while maintaining strong Standards
    enemy_combat_pressure = any(
        ps.levels["WEAPON"] > 0 or ps.levels["ARMOR"] > 0
        for p, ps in state.players.items()
        if p != state.me and ps.alive
    ) or len(state.enemies) >= 3 or state.enemy_seen_count_max >= 5
    std_ratio = 0.44 if enemy_combat_pressure else 0.36

    car_cap = min(n_miner + 2, 11)
    if home_dist is not None and n_miner >= 3:
        m_rate_v = max(1, state.mine_rate("MINER"))
        c_cap_v = max(1, state.cargo_cap("CARRIER"))
        need = sum(
            m_rate_v * (2 * min(20, home_dist[m.idx]) + 2) / c_cap_v
            for m in state.my_rovers
            if m.cls == "MINER" and home_dist[m.idx] < 10**8
        )
        desired_carriers = max(2, min(car_cap, round(need * 0.75)))
    else:
        desired_carriers = min(car_cap, max(2, (n_miner * 2 + 1) // 3) if total >= 12 else max(1, (n_miner + 1) // 2))
    if n_carrier < desired_carriers and turns_left > 35:
        return "CARRIER"

    std_cap = 14 if (turns_left <= 75 and len(state.enemies) < 10) else 18
    desired_stds = min(std_cap, max(3, int(total * std_ratio)))
    if enemy_combat_pressure and n_std < desired_stds and (n_std < 8 or n_miner >= 6):
        return "STANDARD"

    desired_miners = min(15, max(5, int(total * (0.40 if enemy_combat_pressure else 0.45))))
    if n_miner < desired_miners and turns_left > 35:
        return "MINER"

    if n_std < desired_stds and turns_left > 45:
        return "STANDARD"

    if turns_left <= 65 and n_std >= 12 and n_miner >= 10:
        return None

    return "MINER" if (turns_left > 45 and n_miner < 15) else ("STANDARD" if (turns_left > 55 and n_std < 15) else None)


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

    # Filter home-defense alerts so a single enemy Scout doesn't pull every Standard off the map
    serious_home_enemies = [
        e
        for e in state.enemies
        if state.manhattan_idx(e.idx, state.home_idx) <= 7
        and (e.cls == "STANDARD" or state.manhattan_idx(e.idx, state.home_idx) <= 4)
    ]
    enemies_near_home = serious_home_enemies
    home_scout_threats = [
        e
        for e in state.enemies
        if e.cls != "STANDARD" and 4 < state.manhattan_idx(e.idx, state.home_idx) <= 7
    ]
    scout_interceptor_id: Optional[int] = None
    if not enemies_near_home and home_scout_threats:
        stds_cur = [r for r in state.my_rovers if r.cls == "STANDARD"]
        if stds_cur:
            t_sc = home_scout_threats[0]
            closest_std = min(stds_cur, key=lambda r: (state.manhattan_idx(r.idx, t_sc.idx), r.id))
            if state.manhattan_idx(closest_std.idx, t_sc.idx) <= 6:
                scout_interceptor_id = closest_std.id

    # Income and corridor-jam detection
    if strat.prev_bank is not None:
        income = start_bank - strat.prev_bank + strat.prev_spend
        strat.income_ema = 0.8 * strat.income_ema + 0.2 * max(0, income)
    strat.stall_turns = strat.stall_turns + 1 if (state.turn > 60 and strat.income_ema < 8.0) else 0
    for r in state.my_rovers:
        key = (r.idx, r.cargo)
        strat.idle_turns[r.id] = strat.idle_turns.get(r.id, 0) + 1 if strat.last_key.get(r.id) == key else 0
        strat.last_key[r.id] = key
    idle_n = sum(1 for r in state.my_rovers if strat.idle_turns.get(r.id, 0) >= 10)
    jam = strat.stall_turns >= 16 or (len(state.my_rovers) >= 12 and idle_n >= max(8, len(state.my_rovers) * 60 // 100))

    # ------------------------------------------------------------------ 1. Upgrade planning (Step 1)
    # Upgrades resolve BEFORE combat, movement, mining, transfers, deposits, and spawns.
    effective_levels: Dict[str, int] = dict(state.players[state.me].levels)
    team_cmds: List[str] = []
    up_to_buy, hold_for_upgrade = _pick_upgrade(
        state, start_bank, n_std, n_miner, n_carrier, len(enemies_near_home)
    )
    if jam and up_to_buy in ("DRILL", "CARGO", "SENSOR"):
        up_to_buy = None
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

    # Threat map built from SURVIVING enemies only:
    # - danger_cells: Manhattan <= 1
    # - danger_cells_2: Manhattan <= 2 (so stationary workers flee BEFORE taking free Step-2 hits)
    danger_cells: Set[int] = set()
    danger_cells_2: Set[int] = set()
    surviving_enemies = [e for e in state.enemies if enemy_rem_hp[e.id] > 0]
    for e in surviving_enemies:
        e_dmg = state.attack_dmg(e.cls, e.owner)
        if e.cls == "STANDARD" or e_dmg >= 15:
            danger_cells.add(e.idx)
            danger_cells_2.add(e.idx)
            for _, nb in state.neighbors[e.idx]:
                danger_cells.add(nb)
                danger_cells_2.add(nb)
                for _, nb2 in state.neighbors[nb]:
                    danger_cells_2.add(nb2)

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
            (0 if r.cls == "STANDARD" else 1) if (r.cargo == 0 and (jam or state.enemies)) else 0,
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

    # Precompute enemy vault distance map for contested-ore prioritization
    alive_enemy_vaults = [
        xy for p, xy in state.vaults.items() if p != state.me and state.players[p].alive
    ]
    enemy_home_dist: Optional[List[int]] = (
        compute_vault_dist_map(
            state,
            min(alive_enemy_vaults, key=lambda xy: abs(xy[0] - state.home_xy[0]) + abs(xy[1] - state.home_xy[1])),
            radius=1,
        )
        if alive_enemy_vaults
        else None
    )

    # Precompute nearby focus-fire combat outcome (6-turn simultaneous simulation using real HP, attack, & turrets)
    skirmish_cache: Dict[Tuple[int, int], Tuple[float, float]] = {}

    def sim_skirmish(idx: int, radius: int = 4) -> Tuple[float, float]:
        ck = (idx, radius)
        cached = skirmish_cache.get(ck)
        if cached is not None:
            return cached
        allies_in = [
            rv
            for rv in state.my_rovers
            if state.manhattan_idx(rv.idx, idx) <= radius and (rv.cls == "STANDARD" or eff_hp[rv.id] >= 60)
        ]
        enemies_in = [
            e for e in surviving_enemies if state.manhattan_idx(e.idx, idx) <= radius + 1
        ]
        if not enemies_in:
            res = (10.0, 0.0)
            skirmish_cache[ck] = res
            return res
        if not allies_in:
            res = (0.0, -100.0)
            skirmish_cache[ck] = res
            return res
        a_sim = sorted(
            ([eff_hp[rv.id], eff_attack_dmg(rv.cls), state.class_cost(rv.cls), rv.idx] for rv in allies_in),
            key=lambda x: x[0],
        )
        e_sim = sorted(
            ([e.hp, state.attack_dmg(e.cls, e.owner), state.class_cost(e.cls) * bounty_pct / 100.0 + e.cargo, e.idx] for e in enemies_in),
            key=lambda x: x[0],
        )
        init_a_cost = sum(x[2] for x in a_sim)
        turret_r = state.cfg.get("turret_range", 2)
        for _ in range(6):
            if not a_sim or not e_sim:
                break
            a_tot_dmg = sum(x[1] for x in a_sim)
            e_tot_dmg = sum(x[1] for x in e_sim)
            rem = a_tot_dmg
            for t in e_sim:
                if rem <= 0:
                    break
                hit = min(t[0], rem)
                t[0] -= hit
                rem -= hit
            rem = e_tot_dmg
            for t in a_sim:
                if rem <= 0:
                    break
                hit = min(t[0], rem)
                t[0] -= hit
                rem -= hit
            for t in e_sim:
                if state.manhattan_idx(t[3], state.home_idx) <= turret_r:
                    t[0] -= turret_dmg
            for t in a_sim:
                if state.turret_danger[t[3]]:
                    t[0] -= turret_dmg
            a_sim = [x for x in a_sim if x[0] > 0]
            e_sim = [x for x in e_sim if x[0] > 0]

        ally_surv_hp = sum(x[0] for x in a_sim)
        enemy_surv_hp = sum(x[0] for x in e_sim)
        ally_init_hp = max(1, sum(eff_hp[rv.id] for rv in allies_in))
        enemy_init_hp = max(1, sum(e.hp for e in enemies_in))
        ratio = (ally_surv_hp / ally_init_hp) / max(0.05, enemy_surv_hp / enemy_init_hp)
        alive_e_cost = sum(x[2] for x in e_sim)
        init_e_val = sum(state.class_cost(e.cls) * bounty_pct / 100.0 + e.cargo for e in enemies_in)
        lost_a_cost = init_a_cost - sum(x[2] for x in a_sim)
        net_val = (init_e_val - alive_e_cost) - lost_a_cost
        res = (ratio, net_val)
        skirmish_cache[ck] = res
        return res

    def local_power_ratio(idx: int, radius: int = 4) -> float:
        return sim_skirmish(idx, radius)[0]

    std_rovers = [rv for rv in state.my_rovers if rv.cls == "STANDARD"]
    std_anchor = (
        max(
            std_rovers,
            key=lambda a: (
                sum(1 for b in std_rovers if state.manhattan_idx(a.idx, b.idx) <= 4),
                -home_dist[a.idx],
                -a.id,
            ),
        )
        if len(std_rovers) >= 2
        else None
    )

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

        # Emergency retreat if non-combat rover is within 2 tiles of an enemy fighter without stronger friendly cover
        if r.cls != "STANDARD" and r.idx in danger_cells_2:
            need_flee = (r.idx in danger_cells and r.cargo > 0) or (
                not any(rv.cls == "STANDARD" and state.manhattan_idx(rv.idx, r.idx) <= 3 for rv in state.my_rovers)
                or local_power_ratio(r.idx, radius=3) < 0.95
            )
            if need_flee:
                res = coord.move_along_goal(
                    r,
                    lambda i: i not in danger_cells_2 and home_dist[i] <= h_dist + 1,
                    avoid_turrets=True,
                    max_cost=4,
                )
                if res is not None and res[0] > 0:
                    continue
                if r.idx in danger_cells:
                    res = coord.move_along_goal(
                        r,
                        lambda i: i not in danger_cells and home_dist[i] <= h_dist + 1,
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

            # Hand off significant cargo to an adjacent non-moving Carrier so Standard stays on the front
            if r.cargo >= 20 and not enemies_near_home:
                for c_id, c_rem in carrier_room.items():
                    if c_rem < r.cargo or c_id in coord.planned_moves:
                        continue
                    c_rov = state.rover_by_id.get(c_id)
                    if c_rov is None or state.manhattan_idx(c_rov.idx, r.idx) > transfer_r:
                        continue
                    if coord.commands.get(c_id, "").startswith(("X ", "T ", "A ", "R ")):
                        continue
                    coord.anchor_rover(c_rov, allow_yield=False)
                    given = min(r.cargo, c_rem)
                    carrier_room[c_id] -= given
                    relay_room[c_id] = max(0, relay_room.get(c_id, 0) - given)
                    coord.anchor_rover(r, f"T {r.id} {c_id} {given}", allow_yield=False)
                    committed_transfers.append((r.id, c_id, given))
                    break
                if r.id in coord.commands:
                    continue

            # 1. Defend home vault if serious enemies approach (or intercept lone home Scout with 1 Standard)
            if enemies_near_home:
                target_e = min(
                    enemies_near_home,
                    key=lambda e: (state.manhattan_idx(r.idx, e.idx), e.hp),
                )
                if state.manhattan_idx(r.idx, target_e.idx) <= 12:
                    cost = coord.move_to_target(r, target_e.idx, avoid_turrets=True)
                    if cost is not None:
                        continue
            elif scout_interceptor_id == r.id and home_scout_threats:
                cost = coord.move_to_target(r, home_scout_threats[0].idx, avoid_turrets=True)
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

            # 3. Engage visible enemies (no short distance cap when we hold mid/late Standard mass)
            if surviving_enemies and room > 10:
                best_enemy = None
                best_e_score = -1e9
                hunt_cap = 32 if (n_std >= 6 and r.cargo < cap // 2) else 18
                for e in surviving_enemies:
                    d_est = state.manhattan_idx(r.idx, e.idx)
                    if d_est > hunt_cap:
                        continue
                    if state.turret_danger[e.idx] and r_hp <= turret_dmg * 4:
                        continue
                    pwr_ratio = local_power_ratio(e.idx, radius=4)
                    e_dmg = state.attack_dmg(e.cls, e.owner)
                    if e.cls == "STANDARD" and pwr_ratio < 0.90 and (r_hp * eff_attack_dmg("STANDARD") < e.hp * e_dmg * 1.1) and not jam:
                        continue
                    sc = (enemy_value(e) + (35.0 if pwr_ratio >= 1.1 else -25.0)) / (d_est + 1.5)
                    if sc > best_e_score:
                        best_e_score = sc
                        best_enemy = e
                if best_enemy is not None:
                    cost = coord.move_to_target(r, best_enemy.idx, avoid_turrets=True)
                    if cost is not None:
                        continue
                nearby_strong_e = any(
                    state.manhattan_idx(r.idx, e.idx) <= 7 and e.cls == "STANDARD"
                    for e in surviving_enemies
                )
                if nearby_strong_e and local_power_ratio(r.idx, radius=4) < 0.92:
                    if std_anchor is not None and std_anchor.id != r.id and state.manhattan_idx(std_anchor.idx, r.idx) >= 2:
                        if coord.move_to_target(r, std_anchor.idx, avoid_turrets=True) is not None:
                            continue
                    if h_dist > 3 and coord.move_along_home_dist(r, home_dist, avoid_turrets=True) is not None:
                        continue

            # 4. Enemy vault pressure / raiding when Standards have mass and healthy HP
            all_enemy_vaults = [
                (p, state.idx(*xy), state.players[p].bank)
                for p, xy in state.vaults.items()
                if p != state.me and state.players[p].alive
            ]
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
                elif (ev_dist <= 12 or n_std >= 7) and defenders <= 2 and (r_hp > turret_dmg * 4 + 20):
                    cost = coord.move_to_target(r, ev_idx, avoid_turrets=(ev_dist > 3))
                    if cost is not None:
                        continue
            elif all_enemy_vaults and n_std >= 7 and r.cargo < cap // 2 and r_hp >= eff_max_hp("STANDARD") * 0.7 and not state.ore[r.idx]:
                # No visible enemies or rich home ore: advance in formation toward enemy side to cut off Miners
                if std_anchor is not None and std_anchor.id != r.id and state.manhattan_idx(r.idx, std_anchor.idx) >= 5:
                    if coord.move_to_target(r, std_anchor.idx, avoid_turrets=True) is not None:
                        continue
                else:
                    _, ev_idx, _ = max(all_enemy_vaults, key=lambda x: x[2])
                    if coord.move_to_target(r, ev_idx, avoid_turrets=True) is not None:
                        continue

            # If currently inside enemy turret danger with low HP, get out!
            if state.turret_danger[r.idx] and r_hp <= turret_dmg * 4:
                res = coord.move_along_goal(
                    r, lambda i: not state.turret_danger[i], avoid_turrets=False, max_cost=5
                )
                if res is not None:
                    continue

            # Scheduled 1st early mine scan on the main corridor/cluster route (25 ore, protects Miners)
            scan_r2 = scan_radius * scan_radius + scan_radius
            if (
                eff_level("SENSOR") == 0
                and len(state.scanned_centers) == 0
                and 6 <= state.turn <= 28
                and (bank_after_upgrade - scan_spend) >= scan_cost + 125
                and not state.enemies
                and state.manhattan_idx(r.idx, state.home_idx) >= 4
                and state.ore[r.idx] == 0
            ):
                coord.anchor_rover(r, f"R {r.id}")
                scan_spend += scan_cost
                state.last_scan_turn = state.turn
                state.scanned_centers.append((r.x, r.y))
                continue

            # 5. Mine rich ore (front-load contested mid-map ore, save safe home ore for later)
            if room > 0 and state.ore[r.idx] > 0:
                coord.anchor_rover(r, f"X {r.id}")
                continue

            if room > 0:
                def _std_ore_score(i: int, c: int) -> Optional[float]:
                    if state.ore[i] <= 0 or i in claimed_targets or i in coord.blocked_for(r):
                        return None
                    contest_mult = 1.0
                    if enemy_home_dist is not None and home_dist[i] < 10**8 and enemy_home_dist[i] < 10**8:
                        diff = enemy_home_dist[i] - home_dist[i]
                        if diff <= 3:
                            contest_mult = 1.35
                        elif diff <= 8:
                            contest_mult = 1.15
                    elif state.manhattan_idx(i, state.center_idx) <= 6:
                        contest_mult = 1.2
                    return (min(state.ore[i], room) * contest_mult) / (c + 3.0)

                res = coord.move_along_scored_goal(
                    r,
                    _std_ore_score,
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

            # 2. If full (or can't mine meaningfully), wait briefly for Carrier or return home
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

            # 5. Move to highest-ROI ore vein (front-load contested ore, back-load safe home ore)
            m_rate = max(1, miner_rate)
            def _miner_ore_score(i: int, c: int) -> Optional[float]:
                if state.ore[i] <= 0 or i in claimed_targets or i in coord.blocked_for(r):
                    return None
                contest_mult = 1.2 if state.ore[i] >= 60 else 1.0
                if enemy_home_dist is not None and home_dist[i] < 10**8 and enemy_home_dist[i] < 10**8:
                    diff = enemy_home_dist[i] - home_dist[i]
                    if -2 <= diff <= 3:
                        contest_mult *= 1.30
                    elif diff <= 8:
                        contest_mult *= 1.12
                return (min(state.ore[i], cap) * contest_mult) / (
                    c + min(state.ore[i], cap) / m_rate + (1.5 if state.tile[i] == "~" else 0.0)
                )

            res = coord.move_along_scored_goal(
                r,
                _miner_ore_score,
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

            # Strategic mine scan ONLY before SENSOR 1 is researched, capped to avoid ore drain
            # Use engine's exact squared Euclidean in_radius check (dx*dx + dy*dy <= r*r + r)
            scan_r2 = scan_radius * scan_radius + scan_radius
            if (
                eff_level("SENSOR") == 0
                and len(state.scanned_centers) < (4 if any(t == "H" for t in state.tile) else 1)
                and state.turn - state.last_scan_turn >= 18
                and (bank_after_upgrade - scan_spend) >= scan_cost + 180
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
                m
                for m in state.my_rovers
                if (m.cls == "MINER" and (m.cargo > 0 or state.ore[m.idx] > 0))
                or (m.cls == "STANDARD" and m.cargo >= 25 and not enemies_near_home)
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

    # Re-evaluate holding for an upgrade against bank_after_deposits so Step 10 doesn't spend away
    # ore that would let Step 1 afford a desired upgrade on the very next turn.
    if not hold_for_upgrade and up_to_buy is None and not enemies_near_home and turns_left > 45:
        _, hold_after_dep = _pick_upgrade(
            state, bank_after_deposits, n_std, n_miner, n_carrier, len(enemies_near_home)
        )
        if hold_after_dep or _pick_upgrade(
            state, bank_after_deposits, n_std, n_miner, n_carrier, len(enemies_near_home)
        )[0] is not None:
            hold_for_upgrade = True

    spawn_spend = 0
    if vault_clear and not hold_for_upgrade:
        want = _pick_spawn_class(
            state, bank_after_deposits, n_std, n_miner, n_carrier, n_scout, len(enemies_near_home), home_dist, jam=jam
        )
        if want is not None:
            w_cost = state.class_cost(want)
            if bank_after_deposits >= w_cost:
                team_cmds.append(f"S {want}")
                spawn_spend = w_cost
                strat.spawned_count += 1

    strat.prev_bank = start_bank
    strat.prev_spend = up_cost + scan_spend + spawn_spend

    if os.environ.get("CQ_DEBUG") and state.turn % 5 == 0:
        occ_dbg = set(state.my_at) | set(state.enemy_at)
        for r in state.my_rovers:
            if r.id not in coord.commands:
                free = sum(1 for _, nb in state.neighbors[r.idx] if state.tile[nb] != "#" and nb not in occ_dbg)
                print(
                    f"[t{state.turn}] idle {r.cls[:3]}#{r.id} {state.xy(r.idx)} cargo={r.cargo} free_nbrs={free} jam={jam}",
                    file=sys.stderr,
                )

    return team_cmds + move_and_action_cmds
