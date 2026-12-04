# Architecture & Design Explanations

This folder documents **why** each engineering decision, workaround, data structure, and heuristic was chosen across the four steps of building the `mybot/` Code Conquest bot.

- [Step 1: Environment Setup & Verification](step1_environment_setup.md) — Toolchain verification, direct `g++` compilation, workspace-local `cq` installation, and baseline validation.
- [Step 2: Core Architecture & State Tracking](step2_core_architecture.md) — Module separation, dynamic `CONFIG` parsing, fog-of-war map memory, turn-optimal Dijkstra/A* (oil & portals), and collision-free movement resolution.
- [Step 3: Macro Economy, Fleet Composition & Tactical Micro](step3_macro_and_tactics.md) — Symmetric map inference, `SENSOR 1` mine immunity, fleet-gated upgrade ROI, Miner–Carrier relay logistics, focus-fire combat, and opportunistic vault raiding.
- [Step 4: Iterative Benchmarking, Optimization & Packaging](step4_benchmarking_and_optimization.md) — Root-cause fixes from replay analysis (anchored transfers, corridor deadlocks, bucket-brigade relays, endgame ROI cutoffs, flat-array speedup), 160-game benchmark results, and clean `mybot.zip` packaging.
