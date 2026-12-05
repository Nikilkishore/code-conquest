# Code Conquest — Problem Statement, Key Decisions & Bot Logic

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
