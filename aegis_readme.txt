Intro
Overview
Write one program that commands a fleet of rovers: mine ore, haul it home, fight over the rich ground and raid enemy vaults. The team with the most ore in its bank when the dust settles wins.




T200
A real 1v1 game on a 24×24 map: Forge (blue) runs miners and carriers, Raiders (orange) hunt them. Replayed on a loop.
The game in one minute
Each team starts with 2 rovers and 100 ore next to its vault.
Every turn your program reads what its rovers can see and answers with one command per rover: move, mine, attack, hand over cargo or scan for mines.
Ore you carry home goes into your bank. The bank is both your score and your money: you spend it on new rovers and upgrades.
Games last up to 300 turns. Prelim games are 1v1.
What's in the game
Four rover classes: Standard, Miner, Carrier and Scout, each with different stats.
Transfers: rovers can hand cargo to each other.
Special tiles: oil costs an extra turn, portals link two tiles, and mines are hidden until sensed or scanned.
Combat: destroying a rover pays a bounty and drops its cargo as coins. Vaults have turrets and can be raided.
Next steps
New here? Follow the Quickstart to run your first game locally.
Read the rules page by page, starting with The map.
Writing a bot? The Bot API describes exactly what your program reads and writes.

Intro
Quickstart
From zero to a running game in five minutes.

1. Get the engine
The engine is a single C++17 program. Download the starter kit, unzip it, and build the engine from its Engine/ folder:

cd Engine
make
2. Pick a starter bot
Engine/starter_bots/ has two bots to copy:

python/ uses every mechanic: rover classes, transfers, scans and coin pickups.
cpp/ is a minimal all-Standard bot that mines, fights and grabs coins.
Build the C++ one first with make -C starter_bots/cpp.

A bot is a folder with a bot.cmd file: one line, the command that starts your program.

python3 bot.py
3. Play a game
./conquest mybot starter_bots/cpp
./conquest -s 42 mybot starter_bots/cpp          # a different map
The engine prints the result and writes replay.json. Your bot's stderr goes to logs/.

Note: The same seed with the same bots always produces the same game.
4. Watch the replay
Open the Viewer and drop replay.json onto it. You can scrub turns, follow any team's fog of war and hover tiles to inspect them.

5. Go further
Speed up your loop with the cq command-line tool or the VS Code extension.
When you're happy with your bot, follow Submitting your bot.

Game rules
The map
Every team plays on the same terrain: maps are mirrored so nobody gets a better start.

Size and symmetry
Maps are 32×32 by default (the engine supports 16 to 96 tiles a side).
Tournament maps vary in size, from 24×40 up to 48×32 (see Format and scoring).
Maps are rotated by 180°, so both teams' surroundings are identical.
Each team's vault sits near a corner, with a guaranteed corridor to the centre.
Tiles
Tile	What it does
Ground	Open terrain.
Rock	Impassable. A move into rock is refused.
Ore	Crystals you can mine. Clusters all over, a rich contested field in the centre and a small field next to each vault.
Oil	A rover that drives onto oil can't move on its next turn.
Portal	Linked pairs: step in, come out of the other one.
Mine	Hidden. 60 damage to the rover that steps on it, then gone.
Dropped coins	Cargo from destroyed rovers. Stop on it to pick it up.
Vault	Your base. Rovers spawn here, cargo is deposited here, and it has a turret.
Note: You only see tiles near your rovers and vault. See Vision.
Previous
Quickstart
Game rules
Rovers
Every rover runs the same program, yours, but comes in four classes with different strengths.




T4
SCOUT (70): vision 7, senses mines, fragile.
Spawning
Spawn at your vault with S <CLASS> (just S means STANDARD).
One spawn per turn, and only if your vault tile is empty.
At most 40 rovers per team.
Classes
Class	Cost	HP	Cargo	Mines	Attack	Vision	Special
Standard	100	100	60	10	20	4	The fighter.
Miner	115	80	84	20	10	4	Mines twice as fast.
Carrier	75	120	180	can't	10	4	Pairs with miners through transfers.
Scout	70	60	30	5	10	7	Senses mines within 2 tiles.
Upgrades scale with the class: a Carrier gets 3× the Cargo upgrade, a Miner 2× the Drill upgrade.

Previous
The map
Next
MovementMovement
M <id> N|E|S|W moves a rover one tile. Everyone moves at the same time.




T4
One steps aside and both get through.
Rules
Moves into rock or off the map are refused.
Moving onto a tile where another rover stays put is refused.
If two rovers try to enter the same tile, neither moves.
If two rovers try to swap places, neither moves.
Moving into a tile another rover is leaving is fine.
A rover that entered oil last turn can't move this turn.
Stepping onto a portal moves you to its partner.
Note: These collision rules apply to your own rovers too.
Previous
Rovers
Next
Mining and depositingMining and depositing
Ore only counts once it's in your bank.




T6
The Miner already has 60 and heads home.
Mining
X <id> mines the tile the rover stands on.
A Standard mines 10 per turn, a Miner 20, a Scout 5; Carriers can't mine. The Drill upgrade adds more.
Mining stops when the tile is empty or the rover's cargo is full.
Depositing
Cargo is deposited automatically when a rover ends its turn within 1 tile of your vault.
Deposited ore goes into your bank: your score and your money.
Cargo still on a rover when the game ends doesn't count.
Previous
Movement
Next
TransfersTransfers
T <id> <target> [amount] hands cargo to one of your own rovers within 1 tile.




T3
T: the Miner hands its cargo over and keeps working.
Rules
The target must be your own rover, within 1 tile (Manhattan distance).
Without an amount, the rover gives as much as the target can hold.
Transfers happen after movement and mining, so a carrier can drive up and receive cargo in the same turn.
Transfers resolve in increasing rover id, so ore can be passed along a chain in one turn.
Giving is the rover's action for the turn; receiving is free.
Previous
Mining and depositing
Next
OilOil
Oil slicks slow down anything that drives into them.




T9
Oil can cover ore tiles too.
Rules
A rover that moves onto oil is stuck on its next turn: move commands are refused.
Stuck rovers can still mine, attack, transfer or scan.
Standing still on oil doesn't re-stick you; only entering it does.
Bots see oil as ~ and a stuck flag on each rover.
Previous
Transfers
Next
PortalsPortals
Portals come in linked pairs. Step in, come out somewhere else.




T6
The rover mines on the far side of the wall.
Rules
A rover that moves onto a portal comes out of its partner on the same turn.
If the exit tile is occupied, the rover stays on the entrance and your bot gets a warning.
Standing on a portal doesn't trigger it; you have to step onto it.
Each team gets the same number of portal pairs, mirrored like the rest of the map.
You don't know where a portal leads until one of your rovers has used it. After that, the pair appears in your PORTALS list every turn.
Previous
Oil
Next
Mines and scanningMines and scanning
Concealed mines are scattered around the map. You can't see them until you look.

Blue's view



T5
The revealed mine now shows on Blue's map.
Mines
A mine deals 60 damage to the rover that moves onto it, then it's gone for everyone.
A Standard (100 hp) or a Miner (80 hp) survives one mine; a Scout (60 hp) doesn't.
Mines are never within 4 tiles of a vault, on oil or on a portal.
Finding them
Sense: Scouts sense mines within 2 tiles, and the Sensor upgrade adds 1 to every rover's sensing range.
Scan: R <id> costs 25 ore and reveals every mine within 6 tiles of that rover for the rest of the game.
Known mines appear as H in your tile list.
Previous
Portals
Next
CombatCombat
Rovers can attack enemies next to them. Kills pay.




T4
Attacks land at the same time; 2 attackers deal 40.
Attacking
A <id> <target> attacks an enemy rover within 1 tile (Manhattan distance).
Damage is the attacker's attack value: 20 for a Standard, 10 for the other classes, plus Weapon upgrades.
All attacks land at the same time, from where rovers stood at the start of the turn. Moving away doesn't dodge an attack that turn.
Several attackers on one target add up.
When a rover is destroyed
Its whole cargo drops on its tile as coins. Any rover that ends its turn there picks up as much as fits, no action needed.
The team that hit it gets the kill and a bounty of 60% of its build cost, paid straight into the bank. Rovers destroyed by mines or turrets pay no bounty.
Previous
Mines and scanning
Next
Vaults and raidsVaults and raids
Your vault is where rovers spawn and cargo is banked. Enemy vaults can be raided.




T3
Within 2 tiles of a vault, its turret fires: 10 damage a turn.
Turrets
Every vault shoots every enemy rover within 2 tiles for 10 damage per turn.
Raids
An enemy rover standing on your vault steals up to 25 ore per turn from your bank, up to its free cargo.
Stolen ore counts for the raider once it's deposited at its own vault.
Previous
Combat
Next
VisionVision
You only see what's near your rovers and your vault. Everything else you have to remember.

Blue's view



T5
Only tiles in vision are shown each turn.
Rules
Each rover and your vault see a circle of radius 4 (tiles with dx² + dy² ≤ r² + r).
Scouts see 7; the Sensor upgrade adds 1 per level.
Each turn you get every visible tile (terrain, ore, coins) and every visible rover.
Tiles outside vision aren't sent; you only receive what is in vision this turn.
Hidden mines need sensing or scanning, not just vision.
Previous
Vaults and raids
Next
UpgradesUpgrades
Team-wide upgrades bought with U <NAME>, one per turn. They last the whole game.

Costs
Each upgrade has 3 levels. Levels 1, 2 and 3 cost 150, 300 and 600 ore.

Effects (per level)
Upgrade	Effect
CARGO	+30 cargo
DRILL	+5 ore mined per turn
ARMOR	+40 max HP; existing rovers are healed by the same amount
WEAPON	+10 attack
SENSOR	+1 vision and +1 mine-sensing range
Bonuses scale with each class's percentages (see Config): a Carrier gets 3× the Cargo bonus and no Drill bonus, a Miner 2× the Drill bonus, and Miners, Carriers and Scouts all get half the Weapon bonus.

Previous
Vision
Next
The cq command-line toolThe cq command-line tool
Run matches, check and benchmark your bot, and watch replays, all from the terminal.

Install
cq is in the tools/ folder of the starter kit. It needs Python 3.8+ and a C++ compiler (g++ or clang++) to build the engine. It has no other dependencies.

Note: cq and the engine run on Linux and macOS. On Windows, use WSL and do everything inside it.
pip install tools/code_conquest_cli-0.1.0-py3-none-any.whl
cq setup Engine          # once: remember the engine folder and build it
cq doctor                # checks python, compiler, engine and viewer
Your first match
cq new mybot             # copy the Python starter bot (or: cq new mybot --lang cpp)
cq run mybot --open      # play it against the Python starter bot and open the replay
A bot is a folder with a bot.cmd file: one line, the command that starts your program, run inside the folder. python and cpp stand for the two starter bots. If your bot folder has a Makefile, cq runs make before every match.

Commands
Command	What it does
`cq new mybot [--lang python\	cpp]`	copy a starter bot into mybot/
cq run mybot	one match against the Python starter bot
cq run mybot --vs cpp	pick the opponent (python, cpp or a bot folder)
cq run mybot otherbot	two bots head to head (give 1, 2 or 4 bots)
cq run mybot -s 7 --size 40x24 --turns 150	choose the seed, map size and number of turns
cq run mybot --set start_bank=200	override any config value (repeatable)
cq run mybot --open	open the replay in your browser afterwards
cq bench mybot --vs python --vs cpp -n 20	20 seeds from both seats per opponent: wins, losses, draws, win rate, scores, timeouts and which seeds you lost
cq check mybot	sanity-check before you submit: bot.cmd exists and runs, make works, two short games, crashes, timeouts, slow turns, engine warnings. Exits with code 1 on problems
cq view [replay.json] [-t TURN]	open a replay in the viewer (default: your last match); works offline
cq logs [-p 0] [-n 50] [-w]	your bot's stderr from the last match (-w: only engine warnings)
cq matches	list recent matches in this folder
cq map -s 7 --size 40x24	print the map for a seed
Where things go
Every match is saved under .cq/matches/<time>_<bots>_s<seed>/ in the folder you ran cq from: replay.json, results.json and logs/. Add .cq/ to your .gitignore. Set NO_COLOR=1 to turn colours off. cq run --json prints a machine-readable result.

cq finds the engine from --engine DIR, then $CQ_ENGINE, then the folder saved by cq setup, then the current folder and its parents.

Practising on the tournament maps
The starter kit includes the 20 tournament maps. From the kit's Engine/ folder:

python3 play_map.py --list                                  # the maps
python3 play_map.py m06 mybot starter_bots/cpp              # play map m06
The same map with the same bots always gives the same game.

Tips
Run cq bench before every submission: one lucky seed tells you little.
cq check is the quickest way to catch a bot that crashes or times out.
Read cq logs when a game goes wrong; print to stderr in your bot, never to stdout (stdout is the protocol).
Previous
Upgrades
Next
VS Code extensionVS Code extension
Run matches, check and benchmark your bot, and watch replays without leaving the editor.

Install
The extension is tools/code-conquest-0.1.0.vsix in the starter kit.

code --install-extension tools/code-conquest-0.1.0.vsix
Or in VS Code: Extensions → ⋯ → Install from VSIX…. It carries its own copy of cq, so you only need python3 (3.8+) and g++ on your PATH. Works on Linux, macOS and WSL (on Windows, open your folder with the WSL extension).

Set up
Open your bot's folder (or the starter kit) in VS Code.
Run Code Conquest: Set Engine Folder… and pick the Engine folder. You can skip this if the engine is inside your workspace, or if you already ran cq setup.
Run Code Conquest: Doctor to check everything.
What you get
Code Conquest sidebar in the activity bar:
- Bots lists every folder with a bot.cmd, with ▶ Run, ✓ Check and 📈 Benchmark buttons. - Matches lists recent matches with their score, and a warning icon if a bot timed out or was eliminated. Click one to watch it.

Run a match with ▶ in the editor title while a bot file is open, the status-bar button, or Code Conquest: Run Match… (pick your bot, the opponent and a seed). Run Last Match Again repeats it. The replay opens automatically and a notification offers Replay and Logs.
Replay viewer in a tab: the same viewer as the website. It opens .cq/matches/**/replay.json files directly; for any other replay use Open With… → Code Conquest Replay. It follows your light or dark theme and reloads when the file changes.
Check Bot and Benchmark Bot run cq check and cq bench in a terminal.
New Bot from Starter… copies the Python or C++ starter bot.
Settings
Setting	Default	
codeConquest.enginePath	empty	engine folder; empty means the one from cq setup or found in the workspace
codeConquest.defaultOpponent	python	python, cpp, or a bot folder in the workspace
codeConquest.seed	1	default seed
codeConquest.benchSeeds	10	seeds per opponent for Benchmark
codeConquest.openReplayAfterRun	true	open the replay when a match ends
codeConquest.extraArgs	[]	extra cq run arguments, e.g. ["--turns","150"]
codeConquest.python	python3	interpreter for the bundled CLI
codeConquest.cliPath	empty	use an installed cq instead of the bundled one
Matches are saved in .cq/ in your workspace. Add it to .gitignore.

Previous
The cq command-line tool
Next
Submitting your botSubmitting your bot
How to upload your bot, and what we do with it.

Before you submit
Run cq check mybot (see the cq tool) or play a few games with ./conquest. Make sure the bot doesn't crash or time out.
Make sure your bot builds and runs from bot.cmd alone. We run it the same way you do: the command in bot.cmd, inside your bot's folder. C++ bots need their Makefile and sources; we build them with make.
Read Limits for the time and memory your bot gets. Memory is measured before zipping.
Make the zip
Zip your bot folder. bot.cmd must be at the top of the zip, or inside a single folder at the top.

cd mybot
zip -r ../mybot.zip .
or zip the folder itself: zip -r mybot.zip mybot/.

Rule	Limit
File type	one .zip per upload
Zip size	1 MB
Unzipped size	2 MB
Files	50
Required	bot.cmd (top level or inside one folder)
Not allowed	encrypted zips, symlinks, paths with ..
Don't include build outputs, .cq/ match folders, replays or node_modules. Keep it small.

Upload
Log in and open the Submit page.
Drop your .zip, choose Python or C++, add an optional note for your team, and press Upload submission.
Your first upload becomes active automatically. After that, uploads are saved but don't replace your active bot until you press Make active on the one you want.
Limits and history
6 uploads per team per hour.
We keep your newest 20 uploads; older ones are deleted. Your active submission is never deleted.
Anyone on the team can upload and choose the active bot.
Uploads open when prelims start. Until then the page shows that submissions are locked.
What happens next
We run each team's active submission against the others in ranked 1v1 matches and update the leaderboard by hand after each round, so it doesn't change the moment you upload. During the first days of prelims we also email you the replays of your matches. See Format for how pairing and scoring work.

Tip: Submit early and often. You can always switch back to an older submission with Make active.
Previous
VS Code extension
Next
Format and scoringFormat and scoring
How games are won, and how the competition is structured.

Winning a game
A game lasts up to 300 turns, or until one team is eliminated.
If one team is eliminated, the other wins. Otherwise the higher bank wins.
Ties go to total ore deposited over the game, then rovers alive.
Elimination
A team is eliminated when:

it's wiped out: no rovers left and not enough ore for the cheapest rover;
its bot crashes or stops reading input;
it times out more than 3 times (see Limits).
Once a team is eliminated the game ends and the other team wins.

The competition
Prelim games are 1v1. Pairing is Elo based. The finals are a free-for-all among the top teams.
A match is a series of games on different maps. The team that wins the most games wins the match.
Games are played on a fixed set of 20 tournament maps, square and rectangular (from 24×40 up to 48×32). They are listed in the starter kit (Engine/maps/maps.json) so you can practise on every one. Every map is symmetric, so both sides get the same layout.
Prelims run Dec 4–10. The finals are on Jan 4; details will be announced later.
Previous
Submitting your bot
Next
ConductConduct
Play fair, and help keep the game fun for everyone.

One account per person and one team per person.
No attempts to break, slow down or escape the game engine sandbox.
Organisers may disqualify bots that exploit engine bugs. Report bugs instead.
Be respectful to other participants and organisers.
Previous
Format and scoring
Next
Turn orderTurn order
All teams submit their commands, then the turn resolves in this exact order.

Upgrades are bought.
Attacks land, from start-of-turn positions. Destroyed rovers drop their cargo as coins; bounties are paid.
Movement: collisions and swaps cancel; then portals teleport; then rovers that entered oil become stuck.
Mines detonate under rovers that just moved onto them.
Coins are picked up by rovers standing on them.
Mining and scans.
Transfers, in increasing giver id.
Vault turrets fire.
Deposits, then raids.
Spawns.
Teams with no rovers that can't afford one are eliminated.
Note: Attacks resolve before movement, so moving away doesn't avoid an attack made that turn.
Previous
Conduct
Next
Bot APIBot API
Your program talks to the engine over stdin and stdout, one item per line.

The conversation
The engine starts your program once per game.
It sends an INIT block; answer with any single line (e.g. READY) within 3 seconds.
Every turn it sends a TURN block; answer with one line within 250 ms.
Warning: Only commands go to stdout. Print debugging to stderr; it is saved to logs/.
Start of the game
INIT <you> <players> <width> <height> <max_turns>
CONFIG <n>
<key> <value>                n lines: every number in the game
VAULTS <players>
<player> <x> <y>
END
Every turn
TURN <t>
PLAYERS <n>
<player> <bank> <alive> <CARGO> <DRILL> <ARMOR> <WEAPON> <SENSOR>
ROVERS <n>                   yours, plus enemies you can see
<id> <owner> <x> <y> <hp> <cargo> <CLASS> <stuck>
CELLS <n>                    every tile you can see this turn
<x> <y> <type> <ore> <coins>     type: . open  # rock  ~ oil  P portal  H known mine
PORTALS <n>                  portal pairs you've already been through
<ax> <ay> <bx> <by>
WARNINGS <n>                 why some of last turn's commands didn't work
<text>
END
Your answer
The turn number, then commands separated by ;:

12;S MINER;U DRILL;M 4 N;X 7;A 9 31;T 7 12;R 15
Commands
Command	What it does
M <id> <dir>	Move one tile; dir is N, E, S or W.
X <id>	Mine the tile you stand on.
A <id> <target>	Attack an enemy within 1 tile.
T <id> <target> [amount]	Give cargo to your rover within 1 tile.
R <id>	Scan for mines (25 ore).
S [CLASS]	Spawn at your vault. Team command, once per turn.
U <NAME>	Buy an upgrade. Team command, once per turn.
Each rover gets at most one action. Invalid commands are skipped and explained in the next turn's WARNINGS.

Previous
Turn order
Next
Limits and timeoutsLimits and timeouts
What your bot is allowed to use.

Limit	Value
Time to answer INIT	3 seconds
Time per turn	250 ms
Timeouts allowed	3 (the 4th eliminates your bot)
Memory	512 MB
CPU time for the whole game	83 seconds (init + 250 ms per turn + 5 s)
Network	none
Extra processes or threads	none
A late answer counts as a timeout and your rovers do nothing that turn. Answers for old turns are ignored.
Bots run in a sandbox. Trying to break, slow down or escape it gets you disqualified.
Any language works as long as it runs from bot.cmd in the runtime image. Python 3 and C++17 starters are provided.
Previous
Bot API
Next
Config referenceConfig reference
Every number in the game. Your bot receives all of them in the CONFIG block, so read them instead of hard-coding. The block also has the map-generation and per-level upgrade keys, which aren't listed here.

Economy
Key	Default	Meaning
start_bank	100	Ore each team starts with
start_rovers	2	Standard rovers each team starts with
spawn_cost	100	Cost of a Standard rover
max_rovers	40	Rovers per team
bounty_pct	60	% of a destroyed rover's cost paid to the killers
raid_rate	25	Ore stolen per turn on an enemy vault
deposit_range	1	Distance from your vault at which cargo is banked
Standard rover
Key	Default
base_hp	100
base_cargo	60
base_mine	10
base_attack	20
base_vision	4
base_sense	0
attack_range / transfer_range	1 / 1
Classes
<class>_cost is in ore; _hp, _cargo, _mine and _attack are % of the Standard value; _vision and _sense are added.

Class	cost	hp	cargo	mine	attack	vision	sense
miner	115	80	140	200	50	+0	+0
carrier	75	120	300	0	50	+0	+0
scout	70	60	50	50	50	+3	+2
Map, hazards and timing
Key	Default	Meaning
width / height	32	Map size
max_turns	300	Game length
hazard_damage	60	Mine damage
scan_cost / scan_radius	25 / 6	Scans
turret_damage / turret_range	10 / 2	Vault turrets
up_cost_1..3	150 / 300 / 600	Upgrade costs
turn_ms / init_ms	250 / 3000	Time limits
max_strikes	3	Timeouts tolerated
Previous
Limits and timeouts
