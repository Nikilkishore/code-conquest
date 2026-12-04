# Step 3: Macro Economy, Fleet Composition & Tactical Micro — Why Each Choice Was Made

## 1. Symmetric Map Inference (`state.py`)
- In `Engine/engine/game.hpp`, every map is 180°-rotated for 2 players (and 4-way mirrored for 4 players) via `orbit(x, y)`.
- When `mybot` discovers static terrain (`#`, `~`, `P`, `.`) or initial ore on an unseen cell, it populates the unseen symmetric counterpart's terrain (`tile[sym_i]`) and estimated ore (`sym_ore[sym_i]`) while keeping `ore[sym_i]` strictly ground-truth until actually observed (`last_seen[sym_i] >= 0`).
- **Why**: Rovers avoid rock walls and oil patches on the opponent's half *before* crossing mid-map, and Miners/Standards know where far-side ore clusters lie once local clusters deplete.

## 2. Turn-0 Scout & `SENSOR 1` Mine Immunity
- **Turn-0 `SCOUT` (70 ore)**: With `start_bank = 100`, spawning a `SCOUT` on Turn 0 gives immediate radius-7 vision and radius-2 passive mine detection without delaying Miner production significantly.
- **`SENSOR 1` (150 ore) at 9+ rovers**: Per `game.hpp`, `SENSOR 1` increases every rover's `sense` radius to `1`, which satisfies `dx^2 + dy^2 <= 2` (all 8 orthogonal and diagonal neighbors). Once `SENSOR 1` is bought, every Miner, Carrier, Standard, and Scout detects mines before stepping on them, eliminating blind mine hits and replacing repeated 25-ore `R` scans.

## 3. Fleet-Gated, ROI-Driven Upgrades & Endgame Cutoff (`_pick_upgrade`, `_pick_spawn_class`)
- Early benchmarks (e.g., seeds 3 and 12) revealed two major pitfalls:
  1. Buying too many `150`-ore upgrades at 5–6 rovers starves early expansion.
  2. Buying `300`/`600`-ore tier-2/3 `CARGO`/`ARMOR`/`WEAPON` upgrades late in the game drains bank below what those upgrades can ever repay by `max_turns`.
- **Why our upgrade evaluator gates by fleet size, combat activity, remaining turns, and remaining ore**:
  - `DRILL 1` triggers early (`>= 4` rovers, `>= 2` Miners) because `+10` ore/turn per Miner pays back 150 in ~4–6 turns.
  - `SENSOR 1` triggers at `>= 9` rovers; `CARGO`, `WEAPON`, `ARMOR` scale only when enough rovers and remaining turns guarantee positive net return.
  - **Endgame cutoff**: Spawning halts when `turns_left <= 24` (or `<= 32` at `>= 20` rovers) unless defending an active vault raid, and all cargo-carrying rovers return home with a 4-turn traffic margin (`home_dist >= turns_left - 4`) so unbanked cargo isn't stranded at turn 300.

## 4. Miner–Carrier Logistics & Deposit Relay
- Miners only `T` to an adjacent Carrier when nearly full (`room < mine_rate`), standing on a depleted vein, or carrying a large chunk (`>= 2 * mine_rate`) that fills the Carrier to `>= 75%`, instead of wasting every second turn transferring 20 ore.
- **Deposit relay (`try_deposit_relay`)**: Because transfers resolve at Step 7 and deposits resolve at Step 9 in `game.hpp`, handing cargo to an anchored ally already inside `deposit_range` banks the ore on that exact same turn without needing to enter the vault tile itself.

## 5. Focus-Fire Combat & Opportunistic Vault Raiding
- Attacks resolve *before* movement (`game.hpp` Step 2). `strategy.py` tracks `enemy_rem_hp` across adjacent allies so focus-fire prioritizes guaranteed kills (sorted by `bounty + cargo`) without wasting overkill damage on already-lethal targets.
- Non-combat rovers (`MINER`, `CARRIER`, `SCOUT`) fight only to secure a kill or when `stuck` in oil; otherwise they evade `danger_cells` around enemy `STANDARD`s.
- Healthy `STANDARD`s near an undefended, high-bank enemy vault (`>= 60` ore, `<= 1` nearby defender) execute calculated raids (`25` ore/turn) and retreat once HP reaches a safe turret-exit threshold (`turret_damage * 3 + 10`).
