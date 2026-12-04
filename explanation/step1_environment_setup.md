# Step 1: Environment Setup & Verification — Why Each Choice Was Made

## 1. Verifying `python3` and `g++` First
Before building anything, we checked `python3` (3.14.4) and `g++` (15.2.0). Even though our tournament bot runs purely in Python 3, the **Code Conquest game engine (`Engine/conquest`) and the C++ starter opponent (`Engine/starter_bots/cpp`) are written in C++17**, so a working C++ compiler is required to run matches and benchmarks locally.

## 2. Compiling Directly with `g++` Instead of `make`
`make` was not installed in the terminal environment. Rather than failing or installing system packages:
- We inspected `Engine/Makefile` and `Engine/starter_bots/cpp/Makefile`, which each run a single `g++` invocation.
- We compiled both binaries directly using the exact flags from their Makefiles (`g++ -O2 -Wall -Wextra -std=c++17 -o conquest engine/main.cpp` and `g++ -O2 -std=c++17 -o bot bot.cpp`).
- Why this matters: `cq bench --vs cpp` and `cq check` depend on `Engine/conquest` (and `starter_bots/cpp/bot`) existing and matching `-O2` performance so local turn-timing measurements and engine behavior match tournament conditions.

## 3. Extracting the `cq` Wheel into `.tools/`
`pip` was not installed as a Python module, and the sandbox restricts writes to `/home/nikil/.local` and `/home/nikil/.config`.
- Because a `.whl` file is a standard ZIP archive and `cq` uses only the Python standard library, we extracted `tools/code_conquest_cli-0.1.0-py3-none-any.whl` into `.tools/lib` inside the workspace and created an executable `.tools/cq` launcher.
- Why this matters:
  1. It requires zero elevated permissions or external packages.
  2. Keeping `.tools/` outside `mybot/` ensures `mybot/` remains 100% clean for final zip packaging.
  3. `cq doctor` automatically locates `Engine/` from the workspace root without needing `~/.config/cq`.

## 4. Baseline Verification (`cq new mybot` & `cq check mybot`)
Creating `mybot/` from the Python starter template and immediately running `cq check mybot` verified the end-to-end stdin/stdout protocol, timing harness, and log reporting before any custom code was written. Notice the baseline check already revealed an engine warning on turn 88 (`S: vault tile is occupied`)—something our Step 2 conflict/spawn awareness explicitly eliminates.
