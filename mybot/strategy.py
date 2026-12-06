"""Macro economy, dynamic hauling, seat-symmetric expansion, combat micro, and raiding strategy (v6 iter4)."""
from __future__ import annotations

import os
import sys
from typing import Dict, List, Optional, Set, Tuple

from pathfinding import MoveCoordinator, compute_home_dist_map, compute_vault_dist_map
from state import GameState, Rover


class StrategyState:
    """Persistent strategy metadata across turns."""

    def __init__(self) -> None:
        self.spawned_count: int = 0
        self.scouts_spawned: int = 0
        self.last_upgrade_turn: int = -99
        self.wait_turns: Dict[int, int] = {}
        self.prev_bank: Optional[int] = None
        self.prev_spend: int = 0
        self.income_ema: float = 0.0
        self.stall_turns: int = 0
        self.idle_turns: Dict[int, int] = {}
        self.last_key: Dict[int, Tuple[int, int]] = {}
        self.prev_my_ids: Set[int] = set()
        self.total_losses: int = 0
        self.loss_ema: float = 0.0
        self.enemy_home_cache_key: Optional[Tuple[int, Tuple[Tuple[int, int], ...]]] = None
        self.enemy_home_dist_cache: Optional[List[int]] = None
        self.blocked_portal_until: Dict[int, int] = {}
        self.prev_attempted_portals: Dict[int, int] = {}
        self.prev_planned_step: Dict[int, Tuple[int, int]] = {}
        self.prev_my_positions: Set[int] = set()
        self.bounced_until: Dict[Tuple[int, int], int] = {}


def _pick_upgrade(
    state: GameState,
    strat: StrategyState,
    bank: int,
    n_std: int,
    n_miner: int,
    n_carrier: int,
    enemies_near_home: int,
    total_known_ore: int,
) -> Tuple[Optional[str], bool]:
    """Choose positive-ROI upgrades with reactive counter-tech and peaceful Tier-3 discipline."""
    turns_left = state.max_turns - state.turn
    total_rovers = len(state.my_rovers)
    max_level = state.cfg["max_level"]
    if turns_left < 36 or total_rovers < 4:
        return None, False

    enemy_max_wpn = max(
        (ps.levels["WEAPON"] for p, ps in state.players.items() if p != state.me and ps.alive),
        default=0,
    )
    enemy_max_arm = max(
        (ps.levels["ARMOR"] for p, ps in state.players.items() if p != state.me and ps.alive),
        default=0,
    )
    recent_enemy_stds = sum(1 for _, cls, _, _, _ in state.enemy_memory.values() if cls == "STANDARD")
    active_combat = (
        len(state.enemies) >= 2
        or enemies_near_home > 0
        or recent_enemy_stds >= 3
        or state.enemy_seen_count_max >= 3
        or enemy_max_wpn > 0
        or enemy_max_arm > 0
    )

    best_name: Optional[str] = None
    best_score = 0.0
    best_cost = 10**9

    # 1. DRILL: lv1 once 3-4+ Miners online; lv2/lv3 only after core fleet scales on rich maps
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
    #    (Tier 3 gated so peaceful 0-skirmish games save 600 ore directly into bank!)
    lv_weapon = state.level("WEAPON")
    if lv_weapon < max_level and turns_left >= 40:
        cost = state.upgrade_cost(lv_weapon + 1)
        behind_wpn = lv_weapon < enemy_max_wpn
        behind_arm = lv_weapon < enemy_max_arm
        lv3_justified = (
            enemy_max_wpn >= 2
            or enemy_max_arm >= 2
            or state.enemy_std_seen_max >= 4
            or strat.total_losses >= 5
        )
        ok = (
            (behind_wpn and (n_std >= 2 or enemies_near_home > 0 or total_rovers >= 7))
            or (behind_arm and n_std >= 3 and total_rovers >= 9)
            or (lv_weapon == 0 and total_rovers >= 10 and n_std >= 3 and active_combat)
            or (lv_weapon == 1 and total_rovers >= 15 and n_std >= 5 and active_combat and turns_left >= 58)
            or (lv_weapon == 2 and n_std >= 6 and lv3_justified and turns_left >= 64)
        )
        if ok:
            urgency = 5.5 if behind_wpn else (3.2 if behind_arm else 1.4)
            score = ((n_std * 55.0 + max(3, len(state.enemies), recent_enemy_stds) * 28.0) / max(1, cost) * 100.0) * urgency
            if behind_wpn:
                score = max(score, 3200.0)
            elif behind_arm:
                score = max(score, 2200.0)
            if score > best_score:
                best_score, best_name, best_cost = score, "WEAPON", cost

    # 3. ARMOR: instant team-wide heal + counter-tech against enemy WEAPON/ARMOR
    lv_armor = state.level("ARMOR")
    if lv_armor < max_level and turns_left >= 40:
        cost = state.upgrade_cost(lv_armor + 1)
        missing_hp = sum(max(0, state.max_hp(r.cls) - r.hp) for r in state.my_rovers)
        behind_arm = lv_armor < enemy_max_arm
        behind_wpn = lv_armor < enemy_max_wpn
        lv3_justified = (
            enemy_max_arm >= 2
            or enemy_max_wpn >= 2
            or state.enemy_std_seen_max >= 4
            or strat.total_losses >= 5
            or missing_hp >= 240
        )
        ok = (
            (behind_arm and (n_std >= 2 or enemies_near_home > 0 or total_rovers >= 8))
            or (behind_wpn and n_std >= 3 and total_rovers >= 10)
            or (lv_armor == 0 and total_rovers >= 11 and n_std >= 4 and (missing_hp >= 100 or active_combat))
            or (lv_armor == 1 and total_rovers >= 16 and n_std >= 5 and (missing_hp >= 160 or active_combat) and turns_left >= 58)
            or (lv_armor == 2 and n_std >= 6 and lv3_justified and turns_left >= 64)
        )
        if ok:
            heal_bonus = min(missing_hp, total_rovers * 35)
            urgency = 4.8 if (behind_arm or behind_wpn) else 1.25
            score = ((n_std * 42.0 + total_rovers * 8.0 + heal_bonus * 0.85) / max(1, cost) * 100.0) * urgency
            if behind_arm or behind_wpn:
                score = max(score, 2700.0)
            if score > best_score:
                best_score, best_name, best_cost = score, "ARMOR", cost

    # 4. SENSOR 1 (150): only buy AFTER CARGO 1 + DRILL 1 when mines are seen or inferred
    lv_sensor = state.level("SENSOR")
    has_mines_seen = state.has_seen_mine or state.inferred_mine_hits > 0
    if (
        lv_sensor == 0
        and max_level >= 1
        and total_rovers >= 13
        and turns_left >= 75
        and lv_drill >= 1
        and state.level("CARGO") >= 1
        and lv_weapon >= enemy_max_wpn
        and lv_armor >= enemy_max_arm
        and has_mines_seen
    ):
        cost = state.upgrade_cost(1)
        score = 190.0 if state.inferred_mine_hits > 0 else 115.0
        if score > best_score:
            best_score, best_name, best_cost = score, "SENSOR", cost

    # 5. CARGO: lv1 unblocked unless urgently behind in combat; lv2/lv3 scale with fleet & ore
    lv_cargo = state.level("CARGO")
    urgent_wpn_deficit = lv_weapon < enemy_max_wpn and (enemies_near_home > 0 or recent_enemy_stds >= 2)
    if lv_cargo < min(max_level, 3) and lv_drill >= 1 and not urgent_wpn_deficit:
        cost = state.upgrade_cost(lv_cargo + 1)
        ok = (
            (lv_cargo == 0 and n_carrier >= 3 and n_miner >= 4 and turns_left >= 65 and total_known_ore >= 1400)
            or (lv_cargo == 1 and n_carrier >= 5 and n_miner >= 6 and total_rovers >= 18 and turns_left >= 85 and total_known_ore >= 2800 and lv_weapon >= enemy_max_wpn and lv_armor >= enemy_max_arm)
            or (lv_cargo == 2 and n_carrier >= 6 and n_miner >= 7 and total_rovers >= 24 and turns_left >= 95 and total_known_ore >= 2800 and lv_weapon >= enemy_max_wpn and lv_armor >= enemy_max_arm)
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

    urgent_combat_tech = (
        (best_name == "WEAPON" and lv_weapon < enemy_max_wpn)
        or (best_name == "ARMOR" and (lv_armor < enemy_max_arm or lv_armor < enemy_max_wpn))
    )
    if (
        enemies_near_home == 0
        and turns_left > 48
        and (
            (urgent_combat_tech and n_std >= 2 and bank >= best_cost * 0.55)
            or (total_rovers >= 16 and bank >= best_cost * 0.72)
        )
    ):
        return None, True

    return None, False


def _pick_spawn_class(
    state: GameState,
    strat: StrategyState,
    bank: int,
    n_std: int,
    n_miner: int,
    n_carrier: int,
    n_scout: int,
    enemies_near_home: int,
    total_known_ore: int,
    home_dist: Optional[List[int]] = None,
    jam: bool = False,
) -> Optional[str]:
    """Select optimal rover class using physics-based Carrier demand, EV scouting, and positive-ROI cutoffs."""
    total = len(state.my_rovers)
    if total >= state.cfg["max_rovers"]:
        return None

    turns_left = state.max_turns - state.turn
    # Emergency vault defense
    if enemies_near_home > 0 and n_std < enemies_near_home + 2 and turns_left >= 8:
        return "STANDARD"

    if jam:
        return None

    # Endgame positive-ROI cutoff: stop dumping bank into rovers that cannot earn back build cost
    if turns_left <= 30:
        return None
    if total >= 22 and turns_left <= 38:
        return None

    enemy_max_wpn = max(
        (ps.levels["WEAPON"] for p, ps in state.players.items() if p != state.me and ps.alive),
        default=0,
    )
    enemy_max_arm = max(
        (ps.levels["ARMOR"] for p, ps in state.players.items() if p != state.me and ps.alive),
        default=0,
    )
    recent_enemy_stds = sum(1 for _, cls, _, _, _ in state.enemy_memory.values() if cls == "STANDARD")
    early_rush = recent_enemy_stds >= 3 or enemy_max_wpn > 0 or enemy_max_arm > 0

    # Early opening: keep first 10 rovers laser-focused on Miners + Carriers (plus rush defense if attacked!)
    large_map = state.N >= 1100
    if total < 10:
        if n_miner < 2:
            return "MINER"
        if early_rush and n_std < 3:
            return "STANDARD"
        if n_carrier < 1:
            return "CARRIER"
        if n_miner < 4:
            return "MINER"
        if n_carrier < 2:
            return "CARRIER"
        if (
            n_scout < 1
            and strat.scouts_spawned == 0
            and not early_rush
            and turns_left > 110
            and (large_map or len(state.known_portal_tiles) > len(state.portals_idx))
        ):
            return "SCOUT"
        if n_std < 3:
            return "STANDARD"
        return "CARRIER"

    # Controlled EV Scouting after core 10-rover economy is running (never infinitely re-spawn dead Scouts!)
    desired_scouts = (
        2
        if (state.N >= 1300 and strat.scouts_spawned < 2 and total >= 16 and turns_left > 130 and state.unexplored_frac >= 0.40)
        else (
            1
            if (
                strat.scouts_spawned == 0
                and turns_left > 120
                and enemies_near_home == 0
                and (large_map or len(state.known_portal_tiles) > len(state.portals_idx))
            )
            else 0
        )
    )
    if n_scout < desired_scouts:
        return "SCOUT"

    if turns_left <= 38 or (total_known_ore < 400 and state.turn > 75 and state.unexplored_frac < 0.25):
        if len(state.enemies) > 0 and n_std < 14 and turns_left >= 32:
            return "STANDARD"
        return None

    enemy_combat_pressure = (
        enemy_max_wpn > 0
        or enemy_max_arm > 0
        or recent_enemy_stds >= 3
        or len(state.enemies) >= 3
        or state.enemy_seen_count_max >= 5
        or strat.loss_ema >= 0.20
    )
    std_ratio = 0.50 if enemy_combat_pressure else 0.36

    # Physics-based Carrier demand: Miner round-trip production + waiting field cargo backlog
    car_cap = min(n_miner + 2, 11)
    if home_dist is not None and n_miner >= 3:
        m_rate_v = max(1, state.mine_rate("MINER"))
        c_cap_v = max(1, state.cargo_cap("CARRIER"))
        need = sum(
            m_rate_v * (2 * min(20, home_dist[m.idx]) + 2) / c_cap_v
            for m in state.my_rovers
            if m.cls == "MINER" and home_dist[m.idx] < 10**8
        )
        waiting_ore = sum(
            r.cargo for r in state.my_rovers if r.cls != "CARRIER" and r.cargo > 0 and 3 < home_dist[r.idx] < 10**8
        )
        desired_carriers = max(2, min(car_cap, round(need * 0.76 + (waiting_ore / c_cap_v) * 0.50)))
    else:
        desired_carriers = (
            min(car_cap, max(2, (n_miner * 2 + 1) // 3))
            if total >= 12
            else max(1, (n_miner + 1) // 2)
        )

    std_cap = 14 if (turns_left <= 75 and len(state.enemies) < 10 and recent_enemy_stds < 8) else (22 if enemy_combat_pressure else 18)
    desired_stds = min(std_cap, max(3, int(total * std_ratio)))

    # Under heavy enemy combat rush, ensure minimum Standard defense before building late Carriers
    if enemy_combat_pressure and n_std < min(desired_stds, max(4, recent_enemy_stds)) and n_miner >= 4 and n_carrier >= 2:
        return "STANDARD"

    if n_carrier < desired_carriers and turns_left > 38:
        return "CARRIER"

    if enemy_combat_pressure and n_std < desired_stds and (n_std < 8 or n_miner >= 6):
        return "STANDARD"

    miner_cap_target = 9 if enemy_combat_pressure else 15
    desired_miners = min(miner_cap_target, max(5, int(total * (0.30 if enemy_combat_pressure else 0.45))))
    if n_miner < desired_miners and turns_left > 38:
        return "MINER"

    if n_std < desired_stds and turns_left > 45:
        return "STANDARD"

    if turns_left <= 66 and n_std >= 12 and n_miner >= 9:
        return None

    return (
        "MINER"
        if (turns_left > 46 and n_miner < miner_cap_target and total_known_ore >= 1200)
        else ("STANDARD" if (turns_left > 55 and n_std < std_cap and (len(state.enemies) > 0 or state.enemy_seen_count_max > 0)) else None)
    )


def decide(state: GameState, strat: StrategyState) -> List[str]:
    """Compute all commands for the current turn, synchronized with engine turn resolution."""
    start_bank = state.players[state.me].bank

    for w in state.last_warnings:
        if "portal exit is blocked" in w and w.startswith("M "):
            parts = w.split(":", 1)[0].split()
            if len(parts) >= 2 and parts[1].isdigit():
                rid = int(parts[1])
                p_in = strat.prev_attempted_portals.get(rid)
                if p_in is not None:
                    strat.blocked_portal_until[p_in] = state.turn + 8
    blocked_portals = {
        p_in for p_in, until in strat.blocked_portal_until.items() if until > state.turn
    }
    strat.blocked_portal_until = {
        p_in: until for p_in, until in strat.blocked_portal_until.items() if until > state.turn
    }

    # Bounce-memory detouring: ONLY trigger when `p_adj` was NOT occupied by our own rover last turn
    # (i.e. genuine simultaneous collision with an enemy in a choke, never blocking Carriers behind allies!)
    for r in state.my_rovers:
        prev_mv = strat.prev_planned_step.get(r.id)
        if prev_mv is not None:
            p_src, p_adj = prev_mv
            if r.idx == p_src and p_adj not in state.portals_idx and p_adj not in strat.prev_my_positions:
                strat.bounced_until[(r.id, p_adj)] = state.turn + 2
    strat.bounced_until = {
        k: until for k, until in strat.bounced_until.items() if until > state.turn
    }
    bounced_avoid: Dict[int, Set[int]] = {}
    for (rid, bad_adj), _ in strat.bounced_until.items():
        bounced_avoid.setdefault(rid, set()).add(bad_adj)

    coord = MoveCoordinator(state, blocked_portals=blocked_portals, bounced_avoid=bounced_avoid)
    home_dist = compute_home_dist_map(state)

    turns_left = state.max_turns - state.turn
    conservative_home_dist = (
        compute_home_dist_map(state, unknown_penalty=2) if turns_left <= 90 else home_dist
    )

    deposit_r = state.cfg["deposit_range"]
    attack_r = state.cfg["attack_range"]
    transfer_r = state.cfg["transfer_range"]
    scan_cost = state.cfg["scan_cost"]
    scan_radius = state.cfg["scan_radius"]
    turret_dmg = state.cfg["turret_damage"]
    bounty_pct = state.cfg["bounty_pct"]
    raid_rate = state.cfg["raid_rate"]

    n_std = sum(1 for r in state.my_rovers if r.cls == "STANDARD")
    n_miner = sum(1 for r in state.my_rovers if r.cls == "MINER")
    n_carrier = sum(1 for r in state.my_rovers if r.cls == "CARRIER")
    n_scout = sum(1 for r in state.my_rovers if r.cls == "SCOUT")

    cur_ids = {r.id for r in state.my_rovers}
    if strat.prev_my_ids:
        lost_now = len(strat.prev_my_ids - cur_ids)
        strat.total_losses += lost_now
        strat.loss_ema = 0.8 * strat.loss_ema + 0.2 * lost_now
    strat.prev_my_ids = cur_ids

    enemies_near_home = [
        e
        for e in state.enemies
        if state.manhattan_idx(e.idx, state.home_idx) <= 7
        and (e.cls == "STANDARD" or state.manhattan_idx(e.idx, state.home_idx) <= 4)
    ]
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

    if strat.prev_bank is not None:
        income = start_bank - strat.prev_bank + strat.prev_spend
        strat.income_ema = 0.8 * strat.income_ema + 0.2 * max(0, income)
    strat.stall_turns = strat.stall_turns + 1 if (state.turn > 60 and strat.income_ema < 8.0) else 0
    for r in state.my_rovers:
        key = (r.idx, r.cargo)
        strat.idle_turns[r.id] = strat.idle_turns.get(r.id, 0) + 1 if strat.last_key.get(r.id) == key else 0
        strat.last_key[r.id] = key
    idle_n = sum(1 for r in state.my_rovers if strat.idle_turns.get(r.id, 0) >= 10)
    jam = strat.stall_turns >= 16 or (
        len(state.my_rovers) >= 12 and idle_n >= max(8, len(state.my_rovers) * 60 // 100)
    )

    total_known_ore = sum(state.ore[i] for i in state.known_ore_cells) + sum(
        state.sym_ore[i] for i in state.sym_ore_cells
    )

    # ------------------------------------------------------------------ 1. Upgrade planning (Step 1)
    effective_levels: Dict[str, int] = dict(state.players[state.me].levels)
    team_cmds: List[str] = []
    up_to_buy, hold_for_upgrade = _pick_upgrade(
        state, strat, start_bank, n_std, n_miner, n_carrier, len(enemies_near_home), total_known_ore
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

    armor_heal_by_cls: Dict[str, int] = {}
    if up_to_buy == "ARMOR":
        up_hp = state.cfg["up_hp"]
        for c_name in ("STANDARD", "MINER", "CARRIER", "SCOUT"):
            armor_heal_by_cls[c_name] = up_hp * state.class_stat(c_name, "hp") // 100
    eff_hp: Dict[int, int] = {
        r.id: r.hp + armor_heal_by_cls.get(r.cls, 0) for r in state.my_rovers
    }

    # ------------------------------------------------------------------ 2. Focus-fire combat (Step 2)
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
        return (
            state.class_cost(e.cls) * bounty_pct / 100.0
            + e.cargo
            + (35.0 if e.cls == "STANDARD" else (18.0 if e.cls == "MINER" else 10.0))
        )

    killable_candidates = sorted(
        (
            e
            for e in state.enemies
            if sum(eff_attack_dmg(a.cls) for a in adj_allies_of_enemy[e.id]) >= e.hp
        ),
        key=lambda e: (-enemy_value(e), e.hp, e.id),
    )

    predicted_kill_coins: Dict[int, int] = {}
    salvage_pct = state.cfg.get("salvage_pct", 0)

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
        if enemy_rem_hp[e.id] <= 0:
            drop = e.cargo + state.class_cost(e.cls) * salvage_pct // 100
            if drop > 0:
                predicted_kill_coins[e.idx] = predicted_kill_coins.get(e.idx, 0) + drop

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
            if enemy_rem_hp[target.id] <= 0:
                drop = target.cargo + state.class_cost(target.cls) * salvage_pct // 100
                if drop > 0:
                    predicted_kill_coins[target.idx] = predicted_kill_coins.get(target.idx, 0) + drop

    dead_enemy_idxs: Set[int] = {
        e.idx for e in state.enemies if enemy_rem_hp[e.id] <= 0
    }
    coord.release_enemy_cells(dead_enemy_idxs)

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

    def tile_expected_coins(idx: int) -> int:
        vis_c = state.coins[idx] if state.is_visible_now(idx) else 0
        return vis_c + predicted_kill_coins.get(idx, 0)

    for r in state.my_rovers:
        if r.id in coord.anchored or r.id in coord.commands or not r.stuck:
            continue
        room = eff_cargo_cap(r.cls) - r.cargo - tile_expected_coins(r.idx)
        if room > 0 and eff_mine_rate(r.cls) > 0 and state.ore[r.idx] > 0:
            coord.anchor_rover(r, f"X {r.id}")
        else:
            coord.anchor_rover(r)

    # ------------------------------------------------------------------ 4. Order remaining rovers
    cls_priority = {"STANDARD": 0, "MINER": 1, "SCOUT": 2, "CARRIER": 3}
    endgame_buffer = 6 if len(state.my_rovers) >= 22 else 5

    def is_returning_early(r: Rover) -> bool:
        if r.cargo <= 0:
            return False
        cap = eff_cargo_cap(r.cls)
        hd = home_dist[r.idx]
        c_hd = conservative_home_dist[r.idx]
        if c_hd < 10**8 and c_hd >= turns_left - endgame_buffer:
            return True
        if (
            r.cls == "CARRIER"
            and turns_left <= 18
            and r.cargo >= 45
            and c_hd < 10**8
            and c_hd >= turns_left - (endgame_buffer + 2)
        ):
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

    carrier_cap = eff_cargo_cap("CARRIER")
    miner_rate = eff_mine_rate("MINER")
    miner_cap = eff_cargo_cap("MINER")

    carrier_room: Dict[int, int] = {
        r.id: max(0, carrier_cap - r.cargo - tile_expected_coins(r.idx))
        for r in state.my_rovers
        if r.cls == "CARRIER"
    }
    relay_room: Dict[int, int] = {
        r.id: max(0, eff_cargo_cap(r.cls) - r.cargo - tile_expected_coins(r.idx))
        for r in state.my_rovers
    }
    committed_transfers: List[Tuple[int, int, int]] = []
    claimed_targets: Set[int] = set()
    assigned_miners_to_carriers: Set[int] = set()
    scan_spend = 0

    raidable_vaults = [
        (p, state.idx(*xy), state.players[p].bank)
        for p, xy in state.vaults.items()
        if p != state.me and state.players[p].alive and state.players[p].bank >= 60
    ]
    all_enemy_vaults = [
        (p, state.idx(*xy), state.players[p].bank)
        for p, xy in state.vaults.items()
        if p != state.me and state.players[p].alive
    ]
    raiders_sent: Dict[int, int] = {}

    alive_enemy_vaults = tuple(
        xy for p, xy in state.vaults.items() if p != state.me and state.players[p].alive
    )
    enemy_home_dist: Optional[List[int]] = None
    if alive_enemy_vaults:
        cache_key = (state.map_version, alive_enemy_vaults)
        if strat.enemy_home_cache_key != cache_key or strat.enemy_home_dist_cache is None:
            closest_ev = min(
                alive_enemy_vaults,
                key=lambda xy: abs(xy[0] - state.home_xy[0]) + abs(xy[1] - state.home_xy[1]),
            )
            strat.enemy_home_dist_cache = compute_vault_dist_map(state, closest_ev, radius=1)
            strat.enemy_home_cache_key = cache_key
        enemy_home_dist = strat.enemy_home_dist_cache

    skirmish_cache: Dict[Tuple[int, int], Tuple[float, float]] = {}

    def sim_skirmish(idx: int, radius: int = 4) -> Tuple[float, float]:
        if not surviving_enemies:
            return (10.0, 0.0)
        ck = (idx, radius)
        cached = skirmish_cache.get(ck)
        if cached is not None:
            return cached
        enemies_in = [
            e for e in surviving_enemies if state.manhattan_idx(e.idx, idx) <= radius + 1
        ]
        if not enemies_in:
            res = (10.0, 0.0)
            skirmish_cache[ck] = res
            return res
        allies_in = [
            rv
            for rv in state.my_rovers
            if state.manhattan_idx(rv.idx, idx) <= radius
            and (rv.cls == "STANDARD" or eff_hp[rv.id] >= 60)
        ]
        if not allies_in:
            res = (0.0, -100.0)
            skirmish_cache[ck] = res
            return res
        a_sim = sorted(
            ([eff_hp[rv.id], eff_attack_dmg(rv.cls), state.class_cost(rv.cls), rv.idx] for rv in allies_in),
            key=lambda x: x[0],
        )
        e_sim = sorted(
            (
                [
                    enemy_rem_hp[e.id],
                    state.attack_dmg(e.cls, e.owner),
                    state.class_cost(e.cls) * bounty_pct / 100.0 + e.cargo,
                    e.idx,
                ]
                for e in enemies_in
            ),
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
        enemy_init_hp = max(1, sum(enemy_rem_hp[e.id] for e in enemies_in))
        ratio = (ally_surv_hp / ally_init_hp) / max(0.05, enemy_surv_hp / enemy_init_hp)
        alive_e_cost = sum(x[2] for x in e_sim)
        init_e_val = sum(
            state.class_cost(e.cls) * bounty_pct / 100.0 + e.cargo for e in enemies_in
        )
        lost_a_cost = init_a_cost - sum(x[2] for x in a_sim)
        net_val = (init_e_val - alive_e_cost) - lost_a_cost
        res = (ratio, net_val)
        skirmish_cache[ck] = res
        return res

    def local_power_ratio(idx: int, radius: int = 4) -> float:
        return sim_skirmish(idx, radius)[0]

    std_rovers = [rv for rv in state.my_rovers if rv.cls == "STANDARD"]
    forward_stds = [rv for rv in std_rovers if 5 <= home_dist[rv.idx] < 10**8]
    anchor_pool = forward_stds if forward_stds else std_rovers
    std_anchor = (
        max(
            anchor_pool,
            key=lambda a: (
                sum(1 for b in anchor_pool if state.manhattan_idx(a.idx, b.idx) <= 4),
                min(24, home_dist[a.idx]),
                -a.id,
            ),
        )
        if len(anchor_pool) >= 2
        else None
    )

    has_unknown_tiles = state.unseen_count > 0
    has_portals = bool(state.portals_idx)
    max_known_coin = max((state.coins[i] for i in state.known_coin_cells), default=0)

    def has_coin_within(idx: int, min_val: int, max_dist: int) -> bool:
        if max_known_coin < min_val:
            return False
        if has_portals:
            return any(state.coins[i] >= min_val for i in state.known_coin_cells)
        return any(
            state.coins[i] >= min_val and state.manhattan_idx(idx, i) <= max_dist
            for i in state.known_coin_cells
        )

    def try_deposit_relay(r: Rover) -> bool:
        if r.cargo <= 0:
            return False
        min_chunk = 10 if turns_left <= 15 else 15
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
                if a_room >= min(r.cargo, min_chunk):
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
        eff_mine_room = room - tile_expected_coins(r.idx)
        r_hp = eff_hp[r.id]
        h_dist = home_dist[r.idx]
        use_danger = danger_cells if r.cls != "STANDARD" else None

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

        c_h_dist = conservative_home_dist[r.idx]
        if r.cargo > 0 and c_h_dist < 10**8 and (
            c_h_dist >= turns_left - endgame_buffer
            or (
                r.cls == "CARRIER"
                and turns_left <= 18
                and r.cargo >= 45
                and c_h_dist >= turns_left - (endgame_buffer + 2)
            )
        ):
            if state.manhattan_idx(r.idx, state.home_idx) <= deposit_r:
                coord.anchor_rover(r)
                continue
            if try_deposit_relay(r):
                continue
            if coord.move_along_home_dist(r, home_dist, avoid_turrets=True) is not None:
                continue

        if turns_left <= 14 and r.cargo == 0 and h_dist <= 1 and not enemies_near_home:
            res = coord.move_along_goal(
                r,
                lambda i: home_dist[i] >= 2 and i not in coord.blocked_for(r),
                avoid_turrets=True,
                max_cost=3,
            )
            if res is not None and res[0] > 0:
                continue

        # ---------------- STANDARD ----------------
        if r.cls == "STANDARD":
            if r.cargo > 0 and (room <= 0 or (r.cargo >= cap * 2 // 3 and h_dist <= 6)):
                if try_deposit_relay(r):
                    continue
                if coord.move_along_home_dist(r, home_dist, avoid_turrets=True) is not None:
                    continue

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

            if room >= 15 and has_coin_within(r.idx, 15, 8):
                res = coord.move_along_scored_goal(
                    r,
                    lambda i, c: (
                        min(state.coins[i], room) / (c + 1.0)
                        if state.coins[i] >= 15 and i not in claimed_targets
                        else None
                    ),
                    avoid_turrets=True,
                    max_cost=8,
                    candidates=state.known_coin_cells,
                )
                if res is not None:
                    claimed_targets.add(res[1])
                    continue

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
                    if (
                        e.cls == "STANDARD"
                        and pwr_ratio < 0.90
                        and (r_hp * eff_attack_dmg("STANDARD") < e.hp * e_dmg * 1.1)
                        and not jam
                    ):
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
                    if (
                        std_anchor is not None
                        and std_anchor.id != r.id
                        and state.manhattan_idx(std_anchor.idx, r.idx) >= 2
                    ):
                        if coord.move_to_target(r, std_anchor.idx, avoid_turrets=True) is not None:
                            continue
                    if h_dist > 3 and coord.move_along_home_dist(r, home_dist, avoid_turrets=True) is not None:
                        continue

            # Worker-aware raiding (counts only enemy combat fighters as vault defenders!)
            if raidable_vaults and r_hp >= turret_dmg * 3 + 15 and room >= raid_rate:
                _, ev_idx, ev_bank = max(raidable_vaults, key=lambda x: x[2])
                ev_dist = state.manhattan_idx(r.idx, ev_idx)
                combat_defenders = sum(
                    1
                    for e in surviving_enemies
                    if (e.cls == "STANDARD" or state.attack_dmg(e.cls, e.owner) >= 15)
                    and state.manhattan_idx(e.idx, ev_idx) <= 5
                )
                if ev_idx == r.idx:
                    adj_combat = any(
                        (e.cls == "STANDARD" or state.attack_dmg(e.cls, e.owner) >= 15)
                        and state.manhattan_idx(e.idx, r.idx) <= 2
                        for e in surviving_enemies
                    )
                    safe_stay_hp = turret_dmg * 3 + 10 if adj_combat else turret_dmg * 2 + 5
                    if (
                        r_hp > safe_stay_hp
                        and room >= raid_rate
                        and ev_bank >= raid_rate
                        and turns_left > home_dist[r.idx] + endgame_buffer + 1
                    ):
                        coord.anchor_rover(r)
                        continue
                    res = coord.move_along_goal(
                        r,
                        lambda i: not state.turret_danger[i],
                        avoid_turrets=False,
                        max_cost=5,
                    )
                    if res is not None:
                        continue
                elif (
                    raiders_sent.get(ev_idx, 0) < 3
                    and combat_defenders <= 2
                    and r_hp > turret_dmg * 4 + 20
                    and r.cargo <= cap // 2
                    and turns_left > ev_dist + 16
                    and (
                        ev_dist <= 14
                        or (n_std >= 7 and ev_bank >= 150)
                        or (ev_bank >= 300 and combat_defenders == 0)
                    )
                ):
                    cost = coord.move_to_target(r, ev_idx, avoid_turrets=(ev_dist > 3))
                    if cost is not None:
                        raiders_sent[ev_idx] = raiders_sent.get(ev_idx, 0) + 1
                        continue

            if (
                all_enemy_vaults
                and n_std >= 7
                and r.cargo < cap // 2
                and r_hp >= eff_max_hp("STANDARD") * 0.7
                and not state.ore[r.idx]
                and turns_left > 22
            ):
                if (
                    std_anchor is not None
                    and std_anchor.id != r.id
                    and home_dist[std_anchor.idx] >= 6
                    and home_dist[r.idx] + 3 < home_dist[std_anchor.idx]
                    and state.manhattan_idx(r.idx, std_anchor.idx) >= 5
                ):
                    if coord.move_to_target(r, std_anchor.idx, avoid_turrets=True) is not None:
                        continue
                else:
                    _, ev_idx, _ = max(all_enemy_vaults, key=lambda x: x[2])
                    if coord.move_to_target(r, ev_idx, avoid_turrets=True) is not None:
                        continue

            if state.turret_danger[r.idx] and r_hp <= turret_dmg * 4:
                res = coord.move_along_goal(
                    r, lambda i: not state.turret_danger[i], avoid_turrets=False, max_cost=5
                )
                if res is not None:
                    continue

            if (
                eff_level("SENSOR") == 0
                and state.cfg.get("hazard_pct", 0) > 0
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

            blocking_heavy_convoy = r.idx in coord.reserved_end and any(
                rv.cargo >= 120 and coord.planned_moves.get(rv.id, (-1, -1, "", -1))[3] == r.idx
                for rv in state.my_rovers
            )
            if eff_mine_room > 0 and state.ore[r.idx] > 0 and not blocking_heavy_convoy:
                coord.anchor_rover(r, f"X {r.id}")
                continue

            if room > 0 and state.known_ore_cells:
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
                    candidates=state.known_ore_cells,
                )
                if res is not None:
                    claimed_targets.add(res[1])
                    continue

            res = coord.move_along_goal(
                r,
                lambda i: (
                    (state.ore[i] > 0 or state.sym_ore[i] > 0) and i not in claimed_targets
                )
                or (has_unknown_tiles and any(state.tile[nb] == "?" for _, nb in state.neighbors[i])),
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

            if room < miner_rate and r.cargo > 0:
                if try_deposit_relay(r):
                    continue
                near_carrier = any(
                    c_rem >= r.cargo
                    and c_id not in coord.planned_moves
                    and state.manhattan_idx(state.rover_by_id[c_id].idx, r.idx) <= 2
                    for c_id, c_rem in carrier_room.items()
                    if c_id in state.rover_by_id and h_dist > 4
                )
                if near_carrier and state.ore[r.idx] > 0 and turns_left > 20:
                    coord.anchor_rover(r)
                    continue
                if coord.move_along_home_dist(
                    r, home_dist, avoid_turrets=True, danger_cells=use_danger
                ) is not None:
                    continue

            if room >= 20 and has_coin_within(r.idx, 20, 4):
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
                    candidates=state.known_coin_cells,
                )
                if res is not None:
                    claimed_targets.add(res[1])
                    continue

            blocking_heavy_convoy = r.idx in coord.reserved_end and any(
                rv.cargo >= 120 and coord.planned_moves.get(rv.id, (-1, -1, "", -1))[3] == r.idx
                for rv in state.my_rovers
            )
            if eff_mine_room > 0 and state.ore[r.idx] > 0 and not blocking_heavy_convoy:
                coord.anchor_rover(r, f"X {r.id}")
                continue

            if state.known_ore_cells:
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
                    candidates=state.known_ore_cells,
                )
                if res is not None:
                    claimed_targets.add(res[1])
                    continue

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
            if r.cargo >= 20 or (r.cargo > 0 and h_dist <= 3):
                if coord.move_along_home_dist(
                    r, home_dist, avoid_turrets=True, danger_cells=use_danger
                ) is not None:
                    continue

            scan_r2 = scan_radius * scan_radius + scan_radius
            if (
                eff_level("SENSOR") == 0
                and state.cfg.get("hazard_pct", 0) > 0
                and len(state.scanned_centers) < (4 if state.has_seen_mine else 1)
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

            if room >= 15 and has_coin_within(r.idx, 15, 6):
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
                    candidates=state.known_coin_cells,
                )
                if res is not None:
                    claimed_targets.add(res[1])
                    continue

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
                    max_cost=16,
                )
                if res is not None:
                    claimed_targets.add(res[1])
                    continue

            if has_unknown_tiles:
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

            blocking_heavy_convoy = r.idx in coord.reserved_end and any(
                rv.cargo >= 120 and coord.planned_moves.get(rv.id, (-1, -1, "", -1))[3] == r.idx
                for rv in state.my_rovers
            )
            if eff_mine_room > 0 and state.ore[r.idx] > 0 and not blocking_heavy_convoy:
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
                or (c_used >= 45 and turns_left <= 18 and h_dist >= turns_left - 8)
            )
            if should_return:
                if try_deposit_relay(r):
                    continue
                if coord.move_along_home_dist(
                    r, home_dist, avoid_turrets=True, danger_cells=use_danger
                ) is not None:
                    continue

            if c_room >= 25 and has_coin_within(r.idx, 25, 6):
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
                    candidates=state.known_coin_cells,
                )
                if res is not None:
                    claimed_targets.add(res[1])
                    continue

            if active_miners:
                best_m = None
                best_m_score = -1e9
                for m in active_miners:
                    if m.id in assigned_miners_to_carriers and len(active_miners) > 1:
                        continue
                    d_est = state.manhattan_idx(r.idx, m.idx)
                    est_cargo = m.cargo + (
                        min(state.ore[m.idx], miner_cap - m.cargo) if state.ore[m.idx] > 0 else 0
                    )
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

            if c_used > 0:
                if coord.move_along_home_dist(
                    r, home_dist, avoid_turrets=True, danger_cells=use_danger
                ) is not None:
                    continue
            if r.idx == state.home_idx or h_dist == 0:
                if coord.move_to_target(r, state.center_idx, avoid_turrets=True, danger_cells=use_danger) is not None:
                    continue
            coord.anchor_rover(r)
            continue

    move_and_action_cmds, vault_clear, final_pos = coord.finalize_and_validate(home_dist)
    strat.prev_my_positions = {r.idx for r in state.my_rovers}
    strat.prev_attempted_portals.clear()
    strat.prev_planned_step.clear()
    for rid, mv in coord.planned_moves.items():
        if rid in coord.commands and coord.commands[rid].startswith("M "):
            strat.prev_planned_step[rid] = (mv[0], mv[1])
            if mv[1] in state.portals_idx:
                strat.prev_attempted_portals[rid] = mv[1]

    proj_cargo: Dict[int, int] = {}
    for r in state.my_rovers:
        c = r.cargo
        cap_r = eff_cargo_cap(r.cls)
        pos = final_pos[r.id]
        coins_here = tile_expected_coins(pos)
        if coins_here > 0:
            c += min(coins_here, cap_r - c)
        if coord.commands.get(r.id, "").startswith("X "):
            rate_r = eff_mine_rate(r.cls)
            c += min(rate_r, state.ore[pos], cap_r - c)
        proj_cargo[r.id] = c

    for g_id, t_id, amt in sorted(committed_transfers, key=lambda x: x[0]):
        actual = min(
            amt,
            proj_cargo[g_id],
            eff_cargo_cap(state.rover_by_id[t_id].cls) - proj_cargo[t_id],
        )
        if actual > 0:
            proj_cargo[g_id] -= actual
            proj_cargo[t_id] += actual
            coord.commands[g_id] = f"T {g_id} {t_id} {actual}"
        else:
            coord.commands.pop(g_id, None)

    # Safe bucket-brigade relay: stationary receivers only (zero bounce warnings!) and no Carrier->Miner loops!
    extra_relays = False
    min_relay = 10 if turns_left <= 15 else 20
    for r in sorted(state.my_rovers, key=lambda rv: rv.id):
        if r.id in coord.commands or r.cargo <= 0:
            continue
        if not (
            is_returning_early(r)
            or (
                conservative_home_dist[r.idx] < 10**8
                and conservative_home_dist[r.idx] >= turns_left - (endgame_buffer + 2)
            )
        ):
            continue
        r_hd = home_dist[r.idx]
        best_a = None
        best_hd = r_hd
        for a in state.my_rovers:
            if a.id == r.id:
                continue
            a_cmd = coord.commands.get(a.id, "")
            if a_cmd:
                continue
            a_pos = a.idx
            if state.is_unmapped_portal(a_pos) or a_pos in state.portals_idx:
                continue
            if state.manhattan_idx(r.idx, a_pos) > transfer_r:
                continue
            in_dep = state.manhattan_idx(a_pos, state.home_idx) <= deposit_r
            if not in_dep and r.cls == "CARRIER" and a.cls != "CARRIER":
                continue
            a_hd = home_dist[a_pos]
            if a_hd >= best_hd:
                continue
            eff_room = eff_cargo_cap(a.cls) - proj_cargo[a.id]
            if eff_room >= min(r.cargo, min_relay):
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

    bank_after_scans = bank_after_upgrade - scan_spend
    expected_same_turn_deposits = 0
    for r in state.my_rovers:
        pos = final_pos[r.id]
        if proj_cargo[r.id] <= 0 or state.manhattan_idx(pos, state.home_idx) > deposit_r:
            continue
        if pos != r.idx and (pos in state.my_at or pos in coord.enemy_adj_cells):
            continue
        adj_enemy_dmg = sum(
            state.attack_dmg(e.cls, e.owner)
            for e in surviving_enemies
            if state.manhattan_idx(r.idx, e.idx) <= attack_r
        )
        turret_hit = turret_dmg if state.turret_danger[pos] else 0
        if eff_hp[r.id] > adj_enemy_dmg + turret_hit:
            expected_same_turn_deposits += proj_cargo[r.id]

    bank_after_deposits = bank_after_scans + expected_same_turn_deposits

    if not hold_for_upgrade and up_to_buy is None and not enemies_near_home and turns_left > 48:
        up_after, hold_after_dep = _pick_upgrade(
            state,
            strat,
            bank_after_deposits,
            n_std,
            n_miner,
            n_carrier,
            len(enemies_near_home),
            total_known_ore,
        )
        if hold_after_dep or up_after is not None:
            hold_for_upgrade = True

    spawn_spend = 0
    if vault_clear and not hold_for_upgrade:
        want = _pick_spawn_class(
            state,
            strat,
            bank_after_deposits,
            n_std,
            n_miner,
            n_carrier,
            n_scout,
            len(enemies_near_home),
            total_known_ore,
            home_dist,
            jam=jam,
        )
        if want is not None:
            w_cost = state.class_cost(want)
            if bank_after_deposits >= w_cost:
                team_cmds.append(f"S {want}")
                spawn_spend = w_cost
                strat.spawned_count += 1
                if want == "SCOUT":
                    strat.scouts_spawned += 1

    strat.prev_bank = start_bank
    strat.prev_spend = up_cost + scan_spend + spawn_spend
    return team_cmds + move_and_action_cmds
