# Step 4: Iterative Benchmarking, Optimization & Packaging — Why Each Change Was Made

## 1. Root-Cause Fixes Uncovered via Benchmarking & Replays

### A. Anchored-Carrier Bug (`T: target out of range`)
- **Symptom**: On seeds 3 and 7, Miners repeatedly issued `T <miner> <carrier>` and got `target out of range` warnings.
- **Cause**: `coord.anchor_rover(carrier)` added `carrier.idx` to `reserved_end`, without recording `carrier.id` in `commands` (since `cmd=None`). The `pending` loop only skipped `r.id in coord.commands`, so the Carrier still ran its own movement logic and walked away from the Miner. Also, `_try_yield` could move an anchored Carrier if another rover had reserved its tile.
- **Fix**: Added `coord.anchored: Set[int]` and `allow_yield: bool = True` to `anchor_rover` (passing `allow_yield=False` for transfer targets).

### B. Corridor Deadlocks & Convoy Bounces (Seeds 6 & 12)
- **Symptom**: On seed 6 (row 5) and seed 12 (2-wide vault exit choke), loaded rovers returning home and empty rovers heading out locked head-on, stranding up to 3,062 unbanked cargo until Turn 300.
- **Fixes**:
  1. **Swap prevention inside pathfinding (`forbidden_first`)**: Passing head-on swap edges (`incoming_to[r.idx]`) directly into Dijkstra/A* prevents a rover from selecting a swap move that `commit_move` would later reject.
  2. **Right-of-way ordering**: Returning rovers (`is_returning_early`) move first sorted by `home_dist` ascending (clearing the front of the convoy first), non-returning cargo carriers next, and empty rovers sorted by `home_dist` descending so empty rovers near the vault move last.
  3. **Yielding & lane-degree tie-breaking**: Idle rovers whose tiles were claimed by an incoming ally step aside (`_try_yield`, penalizing `home_idx`), and `move_along_home_dist` avoids dead-end 2-degree corners when open lanes exist.
  4. **Post-move bucket-brigade relay**: Using exact post-movement positions from `finalize_and_validate()`, any loaded returning rover that still failed to advance passes cargo forward via `T` to a non-mining, non-attacking ally strictly closer to `home`, turning jammed corridors into cargo pipelines.

### C. Upgrade ROI Gating & Endgame Cutoff (Seeds 3 & 12)
- **Symptom**: On seed 3, `mybot` mined 2,000+ more ore than `python` yet lost by 109 points because it spent 4,350 ore on tier-2/3 upgrades (`[3, 3, 3, 3, 1]`).
- **Fix**: Gated `DRILL 2/3`, `CARGO`, `WEAPON`, `ARMOR`, and `SENSOR 1` behind fleet size, remaining turns, remaining known ore, and actual combat activity, and halted non-defensive spawns in the final 24–32 turns.

### D. Turn Latency Optimization (`max_ms` 128 ms → 53–73 ms)
- Added `move_along_home_dist` (`O(4)` greedy lookup along the per-turn reverse Dijkstra distance map) so returning rovers avoid repeated full-grid Dijkstra calls, and replaced `dict` distance maps with flat `[INF] * N` lists in `find_best_goal` and `find_best_scored_goal`.

## 2. Final Verified Results
- **`cq check mybot`**: Passed (`looks good`, 0 warnings on seeds 1 and 2).
- **`cq bench mybot --vs python --vs cpp -n 20` (80 games)**:
  - `vs python`: **40W–0L–0D (100%)**, avg score **9,897 vs 199**, 0 timeouts, max turn **60 ms**.
  - `vs cpp`: **40W–0L–0D (100%)**, avg score **8,755 vs 313**, 0 timeouts, max turn **53 ms**.
- **All 20 Tournament Maps (`m01`–`m20` via `play_map.py`, 80 games)**:
  - `vs python`: **40W–0L–0D (100.0%)**, avg score **11,599 vs 703**, avg **17.2 ms**, max **73 ms**, 0 timeouts.
  - `vs cpp`: **40W–0L–0D (100.0%)**, avg score **10,167 vs 942**, avg **16.9 ms**, max **57 ms**, 0 timeouts.

## 3. Clean Submission Archive (`mybot.zip`)
Packaged `mybot.zip` containing solely `bot.cmd`, `bot.py`, `state.py`, `pathfinding.py`, and `strategy.py` (excluding `.cq/` and `__pycache__/`), well below the 1 MB archive limit.
