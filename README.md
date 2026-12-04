# Code Conquest starter kit

```
Engine/                  the game engine (C++17) and two starter bots
  starter_bots/python/   uses every mechanic: rover classes, transfers, scans, coins
  starter_bots/cpp/      a minimal all-Standard bot
tools/
  code-conquest-*.vsix   VS Code extension
  code_conquest_cli-*.whl  the `cq` command-line tool
```

You need **Linux or macOS** (on Windows, use WSL), **g++** (or clang++) and **Python 3.8+**.

## Option A: VS Code (easiest)

1. Install the extension: `code --install-extension tools/code-conquest-0.1.0.vsix`
   (or Extensions panel → `···` → *Install from VSIX…*). Works in Cursor and VSCodium too.
2. Open this folder in VS Code and click the Code Conquest icon in the activity bar.
3. **Bots → +** creates your bot from a starter. Press **▶** on it to play a match; the replay opens in a tab.

**Check** (✓) runs short test games and reports crashes, timeouts and slow turns. **Benchmark** plays many seeds and shows your win rate.

## Option B: the `cq` command

```sh
pip install tools/code_conquest_cli-0.1.0-py3-none-any.whl
cq new mybot                 # or: cq new mybot --lang cpp
cq run mybot --open          # plays the Python starter bot, opens the replay in your browser
cq check mybot               # before you submit
cq bench mybot --vs cpp      # win rate over 10 seeds, both sides
cq --help
```

Run `cq` from this folder (it finds `Engine/` by itself), or run `cq setup path/to/Engine` once to use it anywhere.

## Option C: just the engine

```sh
cd Engine && make
./conquest starter_bots/python starter_bots/cpp     # writes replay.json, bot stderr in logs/
./conquest --help
```

## Tournament maps

Matches are played on a fixed set of 20 maps (square and rectangular, from 24x40 to 48x32). Every map is symmetric, so both sides get the same layout. They are listed in `Engine/maps/maps.json`.

```sh
cd Engine && make
python3 play_map.py --list                                       # the maps
python3 play_map.py m06 starter_bots/python starter_bots/cpp     # play map m06
```

A map is just a seed plus a size, so `./conquest -s 129 --width 40 --height 24 ...` is the same as `m06`. Practise on all of them: your bot should not depend on one layout.

## Rules of thumb

- A bot is a folder with `bot.cmd`: one line, the command that starts it (e.g. `python3 bot.py`).
- **stdout is for commands only.** Print debug output to stderr, and flush stdout after every answer.
- The same seed with the same bots always gives the same game.
