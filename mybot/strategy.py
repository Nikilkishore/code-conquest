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
