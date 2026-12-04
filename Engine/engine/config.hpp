// config.hpp — every tunable number in the game lives here.
// All values are ints so they can be sent to bots verbatim (CONFIG block) and
// overridden from the CLI with  --set key=value.
#pragma once
#include <cstdint>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

struct Config {
    // ---- world ----
    int width = 32, height = 32;
    int max_turns = 300;
    int rock_pct = 45;           // initial rock probability before smoothing
    int hazard_pct = 4;          // chance an eligible open cell hides a hazard
    int ore_clusters = 7;        // clusters per symmetry slice
    int ore_peak = 140;          // ore at a cluster centre (before noise)
    int oil_pct = 3;             // chance an eligible cell seeds an oil patch (oil: a rover that enters needs an extra turn to leave)
    int portal_pairs = 1;        // portal pairs per symmetry slice (each player gets the same number)

    // ---- economy ----
    int start_bank = 100;
    int start_rovers = 2;        // max 6
    int spawn_cost = 100;        // STANDARD rover; the other classes have their own *_cost
    int max_rovers = 40;         // per player

    // ---- rover base stats (level 0) ----
    int base_hp = 100;
    int base_cargo = 60;
    int base_mine = 10;          // ore gathered per MINE action
    int base_attack = 20;        // damage per ATTACK action
    int base_vision = 4;         // vision radius (dx^2+dy^2 <= r^2+r)
    int base_sense = 0;          // hazard-detection radius (0 = only by stepping on one)
    int attack_range = 1;        // Manhattan distance
    int transfer_range = 1;      // Manhattan distance for T (cargo hand-off between your own rovers)

    // ---- rover classes: hp/cargo/mine/attack are % of a STANDARD rover's value; vision/sense are added ----
    // Tuned with Engine/tools/balance.py (round robin of the test_bots archetypes); re-run it after changing these.
    int miner_cost = 115,  miner_hp = 80,    miner_cargo = 140,   miner_mine = 200,   miner_attack = 50,   miner_vision = 0,   miner_sense = 0;
    int carrier_cost = 75, carrier_hp = 120, carrier_cargo = 300, carrier_mine = 0,   carrier_attack = 50, carrier_vision = 0, carrier_sense = 0;
    int scout_cost = 70,   scout_hp = 60,    scout_cargo = 50,    scout_mine = 50,    scout_attack = 50,   scout_vision = 3,   scout_sense = 2;

    // ---- upgrades: team-wide, levels 0..max_level ----
    int max_level = 3;
    int up_cost_1 = 150, up_cost_2 = 300, up_cost_3 = 600;
    int up_hp = 40, up_cargo = 30, up_mine = 5, up_attack = 10, up_vision = 1, up_sense = 1;

    // ---- hazards, vaults, raids ----
    int hazard_damage = 60;      // a mine detonates once, then the tile is safe
    int scan_cost = 25;          // R <id>: pay this to reveal every mine within scan_radius of that rover
    int scan_radius = 6;
    int turret_damage = 10;      // vault shoots every enemy rover in range each turn
    int turret_range = 2;        // Manhattan
    int salvage_pct = 0;         // a destroyed rover also drops this % of its build cost as coins (on top of its cargo)
    int bounty_pct = 60;         // killing a rover pays this % of its build cost straight into the killers' bank (split)
    int raid_rate = 25;          // max ore stolen per turn by a rover standing on an enemy vault
    int deposit_range = 1;       // Manhattan distance from own vault at which cargo auto-deposits

    // ---- timing / discipline (also sent to bots so they know their budget) ----
    int turn_ms = 250;
    int init_ms = 3000;
    int max_strikes = 3;         // timeouts tolerated; the next one eliminates the bot

    int upgrade_cost(int next_level) const {
        switch(next_level){ case 1: return up_cost_1; case 2: return up_cost_2; case 3: return up_cost_3; }
        return up_cost_3 * (1 << (next_level - 3));
    }

    std::vector<std::pair<const char*, int*>> fields() {
        return {
            {"width", &width}, {"height", &height}, {"max_turns", &max_turns},
            {"rock_pct", &rock_pct}, {"hazard_pct", &hazard_pct},
            {"ore_clusters", &ore_clusters}, {"ore_peak", &ore_peak}, {"oil_pct", &oil_pct}, {"portal_pairs", &portal_pairs},
            {"start_bank", &start_bank}, {"start_rovers", &start_rovers},
            {"spawn_cost", &spawn_cost}, {"max_rovers", &max_rovers},
            {"base_hp", &base_hp}, {"base_cargo", &base_cargo}, {"base_mine", &base_mine},
            {"base_attack", &base_attack}, {"base_vision", &base_vision}, {"base_sense", &base_sense},
            {"attack_range", &attack_range}, {"transfer_range", &transfer_range},
            {"miner_cost", &miner_cost}, {"miner_hp", &miner_hp}, {"miner_cargo", &miner_cargo}, {"miner_mine", &miner_mine},
            {"miner_attack", &miner_attack}, {"miner_vision", &miner_vision}, {"miner_sense", &miner_sense},
            {"carrier_cost", &carrier_cost}, {"carrier_hp", &carrier_hp}, {"carrier_cargo", &carrier_cargo}, {"carrier_mine", &carrier_mine},
            {"carrier_attack", &carrier_attack}, {"carrier_vision", &carrier_vision}, {"carrier_sense", &carrier_sense},
            {"scout_cost", &scout_cost}, {"scout_hp", &scout_hp}, {"scout_cargo", &scout_cargo}, {"scout_mine", &scout_mine},
            {"scout_attack", &scout_attack}, {"scout_vision", &scout_vision}, {"scout_sense", &scout_sense},
            {"max_level", &max_level}, {"up_cost_1", &up_cost_1}, {"up_cost_2", &up_cost_2}, {"up_cost_3", &up_cost_3},
            {"up_hp", &up_hp}, {"up_cargo", &up_cargo}, {"up_mine", &up_mine},
            {"up_attack", &up_attack}, {"up_vision", &up_vision}, {"up_sense", &up_sense},
            {"hazard_damage", &hazard_damage}, {"scan_cost", &scan_cost}, {"scan_radius", &scan_radius}, {"turret_damage", &turret_damage},
            {"turret_range", &turret_range}, {"salvage_pct", &salvage_pct}, {"bounty_pct", &bounty_pct}, {"raid_rate", &raid_rate}, {"deposit_range", &deposit_range},
            {"turn_ms", &turn_ms}, {"init_ms", &init_ms}, {"max_strikes", &max_strikes},
        };
    }

    void set(const std::string& kv) {
        auto eq = kv.find('=');
        if(eq == std::string::npos) throw std::runtime_error("--set expects key=value, got '" + kv + "'");
        std::string k = kv.substr(0, eq), v = kv.substr(eq + 1);
        for(auto& [name, ptr] : fields()) if(k == name){ *ptr = std::stoi(v); return; }
        throw std::runtime_error("unknown config key '" + k + "'");
    }

    void validate() const {
        auto req = [](bool ok, const char* msg){ if(!ok) throw std::runtime_error(msg); };
        req(width >= 16 && width <= 96 && height >= 16 && height <= 96, "width/height must be in [16, 96]");
        req(max_turns >= 1 && max_turns <= 5000, "max_turns must be in [1, 5000]");
        req(start_rovers >= 0 && start_rovers <= 6, "start_rovers must be in [0, 6]");
        req(max_rovers >= 1 && max_rovers <= 500, "max_rovers must be in [1, 500]");
        req(turn_ms >= 1 && init_ms >= 1 && max_strikes >= 0, "bad timing config");
        req(max_level >= 0 && max_level <= 10, "max_level must be in [0, 10]");
        req(base_vision >= 1 && base_sense >= 0 && attack_range >= 1 && transfer_range >= 0 && scan_radius >= 0, "bad radii");
        req(spawn_cost >= 1 && miner_cost >= 1 && carrier_cost >= 1 && scout_cost >= 1, "class costs must be >= 1");
        req(miner_hp >= 1 && carrier_hp >= 1 && scout_hp >= 1, "class hp must be >= 1%");
        req(portal_pairs >= 0 && portal_pairs <= 4 && oil_pct >= 0 && oil_pct <= 30, "portal_pairs in [0, 4], oil_pct in [0, 30]");
    }
};

// SplitMix64: tiny, fast, and — unlike std::uniform_int_distribution — gives the
// same sequence on every compiler/OS, so a seed always produces the same map.
struct Rng {
    uint64_t s;
    explicit Rng(uint64_t seed) : s(seed * 0x2545F4914F6CDD1DULL + 0x9E3779B97F4A7C15ULL) {}
    uint64_t next() {
        uint64_t z = (s += 0x9E3779B97F4A7C15ULL);
        z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
        z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
        return z ^ (z >> 31);
    }
    int range(int lo, int hi) { return lo + int(next() % uint64_t(hi - lo + 1)); }   // inclusive
    int pct() { return range(0, 99); }
};
