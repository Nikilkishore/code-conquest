#!/usr/bin/env python3
"""Regression tests for Phase 1 movement validator & portal synchronization."""
import os
import subprocess
import sys

KIT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(KIT_DIR, "mybot"))

from pathfinding import MoveCoordinator, astar_step, compute_home_dist_map, find_best_goal  # noqa: E402
from state import GameState, Rover  # noqa: E402


def make_state(w=10, h=10, home=(2, 2), enemy_vault=(7, 7)):
    cfg = {
        "width": w,
        "height": h,
        "max_turns": 300,
        "deposit_range": 1,
        "attack_range": 1,
        "transfer_range": 1,
        "turret_range": 2,
        "turret_damage": 10,
        "hazard_damage": 60,
        "scan_cost": 25,
        "scan_radius": 6,
        "spawn_cost": 100,
        "miner_cost": 115,
        "carrier_cost": 75,
        "scout_cost": 70,
        "base_hp": 100,
        "base_cargo": 60,
        "base_mine": 10,
        "base_attack": 20,
        "base_vision": 4,
        "base_sense": 0,
        "up_hp": 40,
        "up_cargo": 30,
        "up_mine": 5,
        "up_attack": 10,
        "up_vision": 1,
        "up_sense": 1,
        "max_level": 3,
        "up_cost_1": 150,
        "up_cost_2": 300,
        "up_cost_3": 600,
        "max_rovers": 40,
        "bounty_pct": 60,
        "raid_rate": 25,
        "miner_hp": 80,
        "miner_cargo": 140,
        "miner_mine": 200,
        "miner_attack": 50,
        "miner_vision": 0,
        "miner_sense": 0,
        "carrier_hp": 120,
        "carrier_cargo": 300,
        "carrier_mine": 0,
        "carrier_attack": 50,
        "carrier_vision": 0,
        "carrier_sense": 0,
        "scout_hp": 60,
        "scout_cargo": 50,
        "scout_mine": 50,
        "scout_attack": 50,
        "scout_vision": 3,
        "scout_sense": 2,
    }
    st = GameState(0, 2, w, h, 300, cfg, {0: home, 1: enemy_vault})
    for i in range(st.N):
        st.tile[i] = "."
        st.last_seen[i] = 1
    return st


def set_rovers(st: GameState, rovers):
    st.my_rovers = []
    st.enemies = []
    st.rover_by_id = {}
    st.my_at = {}
    st.enemy_at = {}
    for r in rovers:
        st.rover_by_id[r.id] = r
        if r.owner == st.me:
            st.my_rovers.append(r)
            st.my_at[r.idx] = r
        else:
            st.enemies.append(r)
            st.enemy_at[r.idx] = r


def test_blocked_portal_exit_keeps_move_and_entry_pos():
    st = make_state()
    p_in = st.idx(3, 2)
    p_out = st.idx(7, 2)
    st.tile[p_in] = "P"
    st.tile[p_out] = "P"
    st.known_portal_tiles.update({p_in, p_out})
    st.portals_idx[p_in] = p_out
    st.portals_idx[p_out] = p_in

    # Rover 1 starts at (2, 2) and steps East onto portal (3, 2);
    # Rover 2 sits anchored at portal exit (7, 2).
    r1 = Rover(1, 0, 2, 2, 100, 0, "STANDARD", False, st.idx(2, 2))
    r2 = Rover(2, 0, 7, 2, 100, 0, "STANDARD", False, p_out)
    set_rovers(st, [r1, r2])

    coord = MoveCoordinator(st)
    coord.anchor_rover(r2, "X 2")
    # Force a move onto portal p_in despite exit p_out being occupied at step 3b
    coord.undecided_cells.discard(r1.idx)
    coord.reserved_end.add(p_in)
    coord.move_edges.add((r1.idx, p_in))
    coord.planned_moves[r1.id] = (r1.idx, p_in, "E", p_in)
    coord.commands[r1.id] = "M 1 E"

    cmds, vault_clear, final_pos = coord.finalize_and_validate()
    assert "M 1 E" in cmds, f"Blocked portal move should remain in cmds, got {cmds}"
    assert final_pos[1] == p_in, f"Expected rover 1 on portal entry {p_in}, got {final_pos[1]}"
    assert final_pos[2] == p_out, f"Expected rover 2 on exit {p_out}, got {final_pos[2]}"
    assert vault_clear is True, "home_idx should be clear after rover 1 stepped onto portal entry"


def test_vault_clearing_no_stale_index_and_unified_collision():
    st = make_state(home=(2, 2))
    # Rover 1 is idle on home_idx (2, 2); Rover 2 is at (5, 5) (would be last loop index i=1!)
    r1 = Rover(1, 0, 2, 2, 100, 0, "STANDARD", False, st.idx(2, 2))
    r2 = Rover(2, 0, 5, 5, 100, 0, "STANDARD", False, st.idx(5, 5))
    set_rovers(st, [r1, r2])

    coord = MoveCoordinator(st)
    coord.anchor_rover(r2, "X 2")
    cmds, vault_clear, final_pos = coord.finalize_and_validate()

    assert vault_clear is True, "Idle rover on vault should clear home_idx"
    assert final_pos[2] == st.idx(5, 5), "Unrelated rover 2 final_pos must not be corrupted by stale index"
    assert final_pos[1] != st.idx(2, 2), "Rover 1 must vacate home_idx"
    assert any(c.startswith("M 1 ") for c in cmds), f"Expected M 1 command, got {cmds}"

    # Now surround home_idx with rocks and anchored allies -> vault_clear must be False
    for nx, ny in ((2, 1), (3, 2), (2, 3)):
        st.tile[st.idx(nx, ny)] = "#"
    r3 = Rover(3, 0, 1, 2, 100, 0, "STANDARD", False, st.idx(1, 2))
    set_rovers(st, [r1, r2, r3])
    coord2 = MoveCoordinator(st)
    coord2.anchor_rover(r2, "X 2")
    coord2.anchor_rover(r3, "X 3")
    cmds2, vault_clear2, final_pos2 = coord2.finalize_and_validate()
    assert vault_clear2 is False, "Surrounded rover on vault cannot vacate"
    assert final_pos2[1] == st.idx(2, 2)
    assert not any(c.startswith("M 1 ") for c in cmds2)


def test_unmapped_portal_avoided_for_routine_and_allowed_for_explore():
    st = make_state()
    # Corridor at y=2: (2,2) -> (3,2)[P unmapped] -> (4,2)
    # Alternative path: (2,2) -> (2,3) -> (3,3) -> (4,3) -> (4,2)
    unmapped_p = st.idx(3, 2)
    st.tile[unmapped_p] = "P"
    st.known_portal_tiles.add(unmapped_p)

    start = st.idx(2, 2)
    target = st.idx(4, 2)

    res_routine = astar_step(st, start, target, set())
    assert res_routine is not None
    assert res_routine[2] != unmapped_p, "Routine A* must NOT route through unmapped portal"

    res_dijk = find_best_goal(st, start, lambda i: i == target, set())
    assert res_dijk is not None
    assert res_dijk[3] != unmapped_p, "Routine Dijkstra must NOT route through unmapped portal"

    # Block (2,3) and (2,1) and (1,2) so only unmapped_p reaches target -> routine must return None
    for bx, by in ((2, 3), (2, 1), (1, 2)):
        st.tile[st.idx(bx, by)] = "#"
    assert astar_step(st, start, target, set()) is None
    assert find_best_goal(st, start, lambda i: i == target, set()) is None

    # Deliberate exploration targeting the unmapped portal itself IS allowed,
    # while still never expanding past it to (4,2)
    assert find_best_goal(st, start, lambda i: i == target, set(), allow_unmapped_portals=True) is None
    res_explore = find_best_goal(
        st, start, lambda i: i == unmapped_p, set(), allow_unmapped_portals=True
    )
    assert res_explore is not None and res_explore[1] == unmapped_p

    # compute_home_dist_map must not count stepping onto unmapped portal as reaching home
    st2 = make_state(home=(5, 5))
    st2.tile[st2.idx(4, 5)] = "P"
    st2.known_portal_tiles.add(st2.idx(4, 5))
    hd = compute_home_dist_map(st2)
    # Path from (3, 5) cannot go straight through (4, 5) to (5, 5), must detour around (4, 5)
    assert hd[st2.idx(3, 5)] > 1


def test_deterministic_undecided_iteration_across_hash_seeds():
    script = """
import sys
sys.path.insert(0, "mybot")
from state import GameState, Rover
from pathfinding import MoveCoordinator

cfg = {"width": 8, "height": 8, "max_turns": 300, "deposit_range": 1, "turret_range": 2}
st = GameState(0, 2, 8, 8, 300, cfg, {0: (1, 1), 1: (6, 6)})
for i in range(st.N):
    st.tile[i] = "."
rovers = [
    Rover(1, 0, 2, 2, 100, 10, "STANDARD", False, st.idx(2, 2)),
    Rover(2, 0, 2, 3, 100, 20, "STANDARD", False, st.idx(2, 3)),
    Rover(3, 0, 3, 2, 100, 30, "STANDARD", False, st.idx(3, 2)),
    Rover(4, 0, 3, 3, 100, 40, "STANDARD", False, st.idx(3, 3)),
]
st.my_rovers = rovers
st.my_at = {r.idx: r for r in rovers}
st.rover_by_id = {r.id: r for r in rovers}
coord = MoveCoordinator(st)
# Reserve (2,2) and (3,2) via an incoming mover (rover 4 -> 3,2) so undecided yield triggers
coord.commit_move(rovers[3], "N", st.idx(3, 2), st.idx(3, 2))
cmds, vc, fp = coord.finalize_and_validate()
print(cmds, vc, sorted(fp.items()))
"""
    outputs = []
    for seed in ("1", "42", "99999"):
        env = dict(os.environ, PYTHONHASHSEED=seed)
        res = subprocess.run(
            [sys.executable, "-c", script],
            cwd=KIT_DIR,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        outputs.append(res.stdout.strip())
    assert len(set(outputs)) == 1, f"Non-deterministic output across PYTHONHASHSEED: {outputs}"


def test_phase2_post_upgrade_stats_dead_release_transfers_and_bank():
    from strategy import StrategyState, decide

    st = make_state(home=(2, 2), enemy_vault=(8, 8))
    # Give enough bank (150) for DRILL 1 (plus 120 deposit arriving this turn for MINER spawn!)
    st.players[0].bank = 150
    # Need >=4 rovers and >=2 miners for DRILL 1 selection
    m1 = Rover(1, 0, 4, 4, 80, 0, "MINER", False, st.idx(4, 4))
    m2 = Rover(2, 0, 5, 4, 80, 70, "MINER", False, st.idx(5, 4))
    m3 = Rover(5, 0, 6, 4, 80, 50, "MINER", False, st.idx(6, 4))
    c1 = Rover(6, 0, 5, 5, 120, 100, "CARRIER", False, st.idx(5, 5))
    # Returning carrier at (3, 2) with 120 cargo (within deposit_range=1 of (2,2)), deposits 120 this turn!
    c_home = Rover(7, 0, 3, 2, 120, 120, "CARRIER", False, st.idx(3, 2))
    # Standard next to a 20-HP enemy blocking (3, 4) -> WEAPON 0 deals 20 (kills enemy, frees (3,4))
    s1 = Rover(8, 0, 3, 3, 100, 0, "STANDARD", False, st.idx(3, 3))
    e1 = Rover(9, 1, 3, 4, 20, 0, "STANDARD", False, st.idx(3, 4))
    st.ore[st.idx(4, 4)] = 100
    set_rovers(st, [m1, m2, m3, c1, c_home, s1, e1])

    strat = StrategyState()
    cmds = decide(st, strat)

    # 1. DRILL 1 bought at Step 1 -> bank_after_upgrade=0, bank_after_deposits=120 >= 115 -> spawns MINER!
    assert "U DRILL" in cmds, f"Expected U DRILL in {cmds}"
    assert any(c.startswith("S ") for c in cmds), f"Expected same-turn spawn funded by c_home deposit in {cmds}"
    # Raw state levels must remain unmutated
    assert st.level("DRILL") == 0

    # 2. Explicit transfer amounts emitted when Miners transfer to Carrier c1 (cap=180, used=100 -> room=80)
    t_cmds = [c for c in cmds if c.startswith("T ")]
    for tc in t_cmds:
        parts = tc.split()
        assert len(parts) == 4, f"Expected explicit transfer amount 'T id target amt', got {tc}"
        assert int(parts[3]) > 0

    # 3. Dead enemy tile release check via MoveCoordinator
    coord = MoveCoordinator(st)
    assert e1.idx in coord.enemy_cells and e1.idx in coord.reserved_end
    coord.release_enemy_cells({e1.idx})
    assert e1.idx not in coord.enemy_cells and e1.idx not in coord.reserved_end


def test_phase3_fog_return_portal_cost_and_scan_overlap():
    from strategy import StrategyState, decide

    # 1. Conservative fog-aware return distance penalizes '?' tiles while optimistic does not
    st = make_state(home=(1, 1))
    st.tile[st.idx(2, 1)] = "?"
    st.tile[st.idx(3, 1)] = "?"
    st.tile[st.idx(4, 1)] = "?"
    opt_hd = compute_home_dist_map(st, unknown_penalty=0)
    cons_hd = compute_home_dist_map(st, unknown_penalty=2)
    assert cons_hd[st.idx(4, 1)] > opt_hd[st.idx(4, 1)], (
        f"Conservative fog return distance ({cons_hd[st.idx(4, 1)]}) should exceed optimistic ({opt_hd[st.idx(4, 1)]})"
    )

    # 2. Portal traversal costs 1 move onto portal (no erroneous +1 turn penalty)
    st_p = make_state(w=12, h=12, home=(1, 1), enemy_vault=(10, 10))
    p_a = st_p.idx(2, 1)
    p_b = st_p.idx(8, 8)
    st_p.tile[p_a] = "P"
    st_p.tile[p_b] = "P"
    st_p.known_portal_tiles.update({p_a, p_b})
    st_p.portals_idx[p_a] = p_b
    st_p.portals_idx[p_b] = p_a
    # (1, 1) -> (2, 1)[warps to (8, 8)] -> (9, 8) = exact 2 turns
    res = astar_step(st_p, st_p.idx(1, 1), st_p.idx(9, 8), set())
    assert res is not None and res[0] == 2, f"Expected exact 2-turn portal path, got {res}"

    # 3. Circular scan overlap check: dx=4, dy=5 -> 16+25=41 <= 42 (scan_radius=6 => 6*6+6=42)
    # Manhattan is 9 > 6 (would have missed diagonal overlap), Euclidean squared is 41 <= 42 (skips scan!)
    st_s = make_state(w=20, h=20, home=(1, 1), enemy_vault=(18, 18))
    st_s.players[0].bank = 300
    st_s.turn = 30
    scout = Rover(1, 0, 10, 10, 60, 0, "SCOUT", False, st_s.idx(10, 10))
    set_rovers(st_s, [scout])
    strat = StrategyState()
    st_s.scanned_centers.append((6, 5))  # dx=4, dy=5 => d^2=41 <= 42
    cmds = decide(st_s, strat)
    assert f"R {scout.id}" not in cmds, f"Diagonal overlapping scan (d^2=41 <= 42) should be skipped, got {cmds}"


if __name__ == "__main__":
    test_blocked_portal_exit_keeps_move_and_entry_pos()
    test_vault_clearing_no_stale_index_and_unified_collision()
    test_unmapped_portal_avoided_for_routine_and_allowed_for_explore()
    test_deterministic_undecided_iteration_across_hash_seeds()
    test_phase2_post_upgrade_stats_dead_release_transfers_and_bank()
    test_phase3_fog_return_portal_cost_and_scan_overlap()
    print("ALL PHASE 1, 2 & 3 TESTS PASSED")
