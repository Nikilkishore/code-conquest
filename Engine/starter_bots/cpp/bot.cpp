// Code Conquest — C++ starter bot.
//
// Build:  g++ -O2 -std=c++17 -o bot bot.cpp      (or just `make` in this folder)
//
// Protocol (all text, one item per line):
//   engine -> bot   INIT ... END          once, answer with any single line within init_ms
//   engine -> bot   TURN ... END          every turn
//   bot -> engine   "<turn>;cmd;cmd;..."  one line, within turn_ms
//
// Rover commands (one per rover per turn):
//   M <id> N|E|S|W     move              X <id>               mine
//   A <id> <target>    attack            T <id> <target> [n]  give cargo to your adjacent rover
//   R <id>             scan for mines (costs scan_cost)
// Team commands (at most one each per turn):
//   S [STANDARD|MINER|CARRIER|SCOUT]     spawn a rover at your vault
//   U CARGO|DRILL|ARMOR|WEAPON|SENSOR    team-wide upgrade
//
// This bot is deliberately simple: all STANDARD rovers that mine, fight and grab dropped coins.
// The Python starter shows classes, transfers and scans.
// RULE #1: stdout is for commands only. Debug output goes to std::cerr.
#include <bits/stdc++.h>
using namespace std;

struct Rover { int id, owner, x, y, hp, cargo, stuck; string cls; };
struct PlayerInfo { int bank, alive, lvl[5]; };   // lvl: CARGO DRILL ARMOR WEAPON SENSOR
enum { CARGO, DRILL, ARMOR, WEAPON, SENSOR };

static const int DX[4] = {0, 1, 0, -1}, DY[4] = {-1, 0, 1, 0};
static const char DIRC[4] = {'N', 'E', 'S', 'W'};

struct Bot {
    int me, P, W, H, max_turns, turn = 0;
    map<string, int> cfg;
    vector<pair<int, int>> vaults;
    // memory that persists across turns
    vector<char> tile;   // '?' unknown, '#' rock, '.' open, 'H' known mine, '~' oil, 'P' portal
    vector<int> ore, coins;
    // this turn
    vector<PlayerInfo> players;
    vector<Rover> mine, enemies;

    int idx(int x, int y) const { return y * W + x; }
    bool inb(int x, int y) const { return x >= 0 && y >= 0 && x < W && y < H; }

    static string next_line() {
        string s;
        if(!getline(cin, s)) exit(0);   // engine closed stdin: game over
        if(!s.empty() && s.back() == '\r') s.pop_back();
        return s;
    }
    static int header_count(const string& s) { return stoi(s.substr(s.find(' ') + 1)); }

    void read_init() {
        { istringstream in(next_line()); string kw; in >> kw >> me >> P >> W >> H >> max_turns; }
        int n = header_count(next_line());
        for(int i = 0; i < n; ++i) { istringstream in(next_line()); string k; int v; in >> k >> v; cfg[k] = v; }
        n = header_count(next_line());
        vaults.resize(n);
        for(int i = 0; i < n; ++i) { istringstream in(next_line()); int p, x, y; in >> p >> x >> y; vaults[p] = {x, y}; }
        while(next_line() != "END") {}
        tile.assign(W * H, '?');
        ore.assign(W * H, 0);
        coins.assign(W * H, 0);
    }

    void read_turn() {
        turn = header_count(next_line());
        int n = header_count(next_line());
        players.assign(n, {});
        for(int i = 0; i < n; ++i) {
            istringstream in(next_line()); int q; in >> q;
            auto& p = players[q]; in >> p.bank >> p.alive;
            for(int& l : p.lvl) in >> l;
        }
        mine.clear(); enemies.clear();
        n = header_count(next_line());
        for(int i = 0; i < n; ++i) {
            istringstream in(next_line()); Rover r;
            in >> r.id >> r.owner >> r.x >> r.y >> r.hp >> r.cargo >> r.cls >> r.stuck;
            (r.owner == me ? mine : enemies).push_back(r);
        }
        n = header_count(next_line());
        for(int i = 0; i < n; ++i) {
            istringstream in(next_line()); int x, y, o, c; char t;
            in >> x >> y >> t >> o >> c;
            tile[idx(x, y)] = t; ore[idx(x, y)] = o; coins[idx(x, y)] = c;
        }
        n = header_count(next_line());   // PORTALS you've been through: ax ay bx by
        for(int i = 0; i < n; ++i) next_line();
        n = header_count(next_line());
        for(int i = 0; i < n; ++i) cerr << "[turn " << turn << "] engine warning: " << next_line() << "\n";
        while(next_line() != "END") {}
    }

    // ------------------------------------------------------------------ helpers
    int cargo_cap() const { return cfg.at("base_cargo") + cfg.at("up_cargo") * players[me].lvl[CARGO]; }

    bool passable(int x, int y, const set<int>& blocked) const {
        return inb(x, y) && tile[idx(x, y)] != '#' && tile[idx(x, y)] != 'H' && !blocked.count(idx(x, y));
    }

    // First direction (0..3) on a shortest path to any cell satisfying goal; -1 if none.
    template<class F> int bfs_step(int sx, int sy, F goal, const set<int>& blocked) const {
        if(goal(sx, sy)) return -1;
        vector<int> first(W * H, -2);
        deque<int> q{idx(sx, sy)};
        first[idx(sx, sy)] = -1;
        while(!q.empty()) {
            int c = q.front(); q.pop_front();
            int x = c % W, y = c / W;
            for(int d = 0; d < 4; ++d) {
                int nx = x + DX[d], ny = y + DY[d];
                if(!passable(nx, ny, blocked) || first[idx(nx, ny)] != -2) continue;
                first[idx(nx, ny)] = first[c] == -1 ? d : first[c];
                if(goal(nx, ny)) return first[idx(nx, ny)];
                q.push_back(idx(nx, ny));
            }
        }
        return -1;
    }

    // ------------------------------------------------------------------ strategy
    vector<string> decide() {
        vector<string> cmds;
        int bank = players[me].bank;

        if(bank >= cfg["spawn_cost"] && (int)mine.size() < cfg["max_rovers"]) {
            cmds.push_back("S");
            bank -= cfg["spawn_cost"];
        }
        // TODO: upgrades, e.g. cmds.push_back("U DRILL");

        set<int> claimed;
        for(auto& r : mine) claimed.insert(idx(r.x, r.y));
        for(auto& r : enemies) claimed.insert(idx(r.x, r.y));
        auto [hx, hy] = vaults[me];

        for(auto& r : mine) {
            // 1. attack an adjacent enemy
            const Rover* target = nullptr;
            for(auto& e : enemies)
                if(abs(e.x - r.x) + abs(e.y - r.y) <= cfg["attack_range"]) { target = &e; break; }
            if(target) { cmds.push_back("A " + to_string(r.id) + " " + to_string(target->id)); continue; }

            int d;
            set<int> blocked = claimed; blocked.erase(idx(r.x, r.y));
            if(r.cargo >= cargo_cap()) {
                // 2. go home; cargo auto-deposits within deposit_range of the vault
                int dr = cfg["deposit_range"];
                d = bfs_step(r.x, r.y, [&](int x, int y) { return abs(x - hx) + abs(y - hy) <= dr; }, blocked);
            } else if(any_of(coins.begin(), coins.end(), [](int c) { return c > 0; }) &&
                      (d = bfs_step(r.x, r.y, [&](int x, int y) { return coins[idx(x, y)] > 0 && !claimed.count(idx(x, y)); }, blocked)) >= 0) {
                // 3. dropped coins: walk onto them to pick them up
            } else if(ore[idx(r.x, r.y)] > 0) {
                // 3. mine here
                cmds.push_back("X " + to_string(r.id));
                continue;
            } else {
                // 4. nearest known ore nobody stands on
                d = bfs_step(r.x, r.y, [&](int x, int y) { return ore[idx(x, y)] > 0 && !claimed.count(idx(x, y)); }, blocked);
            }
            if(d < 0 || r.stuck) continue;   // idle (or explore — TODO); stuck rovers can't move this turn
            claimed.erase(idx(r.x, r.y));
            claimed.insert(idx(r.x + DX[d], r.y + DY[d]));
            cmds.push_back(string("M ") + to_string(r.id) + " " + DIRC[d]);
        }
        return cmds;
    }
};

int main() {
    ios::sync_with_stdio(false);
    Bot bot;
    bot.read_init();
    cout << "READY" << endl;   // endl flushes — always flush after each answer
    cerr << "I am player " << bot.me << " of " << bot.P << ", map " << bot.W << "x" << bot.H << "\n";
    while(true) {
        bot.read_turn();
        vector<string> cmds;
        try { cmds = bot.decide(); }
        catch(exception& e) { cerr << "[turn " << bot.turn << "] error: " << e.what() << "\n"; }
        string out = to_string(bot.turn) + ";";
        for(size_t i = 0; i < cmds.size(); ++i) out += (i ? ";" : "") + cmds[i];
        cout << out << endl;
    }
}
