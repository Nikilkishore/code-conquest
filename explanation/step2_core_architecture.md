# Step 2: Core Architecture & State Tracking — Why Each Choice Was Made

## 1. Modular 4-File Split (`bot.py`, `state.py`, `pathfinding.py`, `strategy.py`)
- **Why split instead of one monolithic `bot.py`?**
  - **Protocol isolation (`bot.py`)**: Keeps stdin/stdout framing, error recovery, and turn timing telemetry separate from game logic so a strategy edit can never corrupt protocol framing or accidentally print to `stdout`.
  - **Pure state (`state.py`)**: Centralizes all `CONFIG` lookups, stat formulas, and persistent fog-of-war arrays in one place, preventing formula drift between pathfinding and strategy.
  - **Reusable navigation (`pathfinding.py`)**: Abstracts grid costs, oil penalties, portal warps, and multi-rover collision resolution behind clean primitives so Step 3's strategy can focus purely on economy and combat.
  - **Swappable brain (`strategy.py`)**: Makes iterating on macro/micro heuristics in Steps 3 and 4 clean without touching I/O or pathfinding.

## 2. Dynamic `CONFIG` Parsing & Exact Engine Formulas
- **Why never hardcode constants?** Tournament rounds or custom `--set` runs can alter map size (`16..96`), class costs, upgrade costs/scaling, `deposit_range`, `turret_range`, `hazard_damage`, or `scan_cost`.
- Reading every key from `CONFIG` and implementing the exact integer division formulas from `Engine/engine/game.hpp` (e.g., `(base_cargo + up_cargo * lvl["CARGO"]) * cls_pct // 100`, `upgrade_cost(lv + 1)`) guarantees our bot's internal calculations (remaining cargo room, lethal attack counts, mine survivability, upgrade affordability) match the engine byte-for-byte.

## 3. Flat `W * H` Fog-of-War Grid Memory
- **Why flat lists indexed by `y * W + x` instead of `(x, y)` dictionary lookups?**
  - In Python, indexing a preallocated `list` of size `W * H` (at most `96 * 96 = 9216`) by an integer `idx = y * W + x` is significantly faster and uses less memory than hashing `(x, y)` tuples inside tight BFS/Dijkstra loops.
  - Remembering terrain (`#`, `~`, `P`, `H`), last-seen `ore`, `coins`, and `last_seen_turn` lets rovers plan routes across the whole map rather than wandering blindly outside current vision.
  - Updating `tile[idx]` on every visible cell automatically clears `'H'` back to `'.'` once a mine detonates, and updates `ore`/`coins` when tiles are revisited.

## 4. Turn-Optimal Pathfinding (Dijkstra + Oil Penalty + Portal Shortcuts)
- **Why weighted Dijkstra (and a per-turn reverse Dijkstra from `home`) instead of unweighted BFS?**
  - **Oil (`~`)**: In `game.hpp`, stepping onto an oil tile sets `stuck = 1`, forbidding movement on the next turn. Unweighted BFS treats oil as free and routes rovers through oil slicks unnecessarily. Assigning an entry cost of `2` turns for `'~'` versus `1` turn for `'.'`/`'?'`/`'P'` models exact turn time to traverse the map.
  - **Mines (`H`) and Rocks (`#`)**: Treating `'#'` and `'H'` as impassable by default prevents rovers from taking `hazard_damage` (60 HP). An optional `allow_mines` mode with a steep turn penalty allows high-HP rovers (`hp > hazard_damage`) to cross a mine only when explicitly permitted for urgent tactical reasons.
  - **Portals (`P`)**: Per `game.hpp`, stepping onto a portal teleports the rover *that same turn* to its partner `Q` if `Q` is unoccupied. Modeling `u -> adj -> partner(adj)` as a single 1-turn edge (when `partner(adj)` is known and unblocked) allows pathfinding to exploit cross-map shortcuts automatically.
  - **Per-turn `home` distance map**: Running one reverse Dijkstra from the `deposit_range` around our vault gives every tile on the map its exact minimum turn distance back home in `< 0.5 ms`, avoiding repeated searches when checking return thresholds or retreat safety.

## 5. Local Multi-Rover Conflict Resolution & Pre-Emission Validator
- **Why a two-stage reservation + engine-mirror validator?**
  - In `game.hpp`, movement is simultaneous: if two rovers try to enter the same tile, both bounce; if two rovers try to swap tiles, both bounce; if a rover enters a stationary rover's tile, it bounces; if a rover enters a portal whose exit is occupied, it stays on the portal and logs a warning; and if our vault tile stays occupied, `S` fails with a warning.
  - Maintaining a `ReservationTable` (`start_occ`, `reserved_end`, `planned_moves`) lets rovers step into tiles vacated by allies in the same turn (convoy chains!) while forbidding double-claims, swaps, and blocked portal exits.
  - Running a fast validator over all planned commands before printing guarantees **zero** invalid-movement or vault-occupied spawn warnings.
