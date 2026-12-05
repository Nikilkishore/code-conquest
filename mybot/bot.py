#!/usr/bin/env python3
"""Code Conquest bot entry point — handles stdin/stdout protocol and diagnostics."""
from __future__ import annotations

import sys
import time
import traceback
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


def _fallback_cmds(state: GameState) -> List[str]:
    """Minimal safe fallback if decide() raises: clear vault and spawn if affordable."""
    cmds: List[str] = []
    occupied = {r.idx for r in state.my_rovers} | {e.idx for e in state.enemies}
    vault_clear = state.home_idx not in occupied
    home_r = state.my_at.get(state.home_idx)
    if home_r is not None and not home_r.stuck:
        for d_char, adj in state.neighbors[state.home_idx]:
            if state.tile[adj] not in ("#", "H") and adj not in occupied:
                cmds.append(f"M {home_r.id} {d_char}")
                vault_clear = True
                break
    if vault_clear and len(state.my_rovers) < state.cfg["max_rovers"]:
        bank = state.players[state.me].bank
        for cls_name in ("STANDARD", "MINER"):
            if bank >= state.class_cost(cls_name):
                cmds.append(f"S {cls_name}")
                break
    return cmds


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
            log(f"[turn {state.turn}] exception: {exc!r}\n{traceback.format_exc()}")
            cmds = _fallback_cmds(state)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if elapsed_ms > max_ms:
            max_ms = elapsed_ms
        if elapsed_ms > 50.0:
            log(f"[turn {state.turn}] slow turn: {elapsed_ms:.1f} ms")
        print(f"{state.turn};" + ";".join(cmds), flush=True)


if __name__ == "__main__":
    main()
