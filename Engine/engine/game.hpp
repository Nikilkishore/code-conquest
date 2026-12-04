// game.hpp — the rules of Code Conquest: map generation, the bot protocol (frames out,
// commands in), turn resolution, ranking and replay recording.
// The participant-facing description lives on the website's Rules and Bot API pages; keep them in sync.
#pragma once
#include "config.hpp"
#include <algorithm>
#include <climits>
#include <cstdio>
#include <map>
#include <set>
#include <sstream>
#include <string>
#include <tuple>
#include <unordered_map>
#include <vector>

enum Up { CARGO, DRILL, ARMOR, WEAPON, SENSOR, NUP };
static const char* UP_NAMES[NUP] = {"CARGO", "DRILL", "ARMOR", "WEAPON", "SENSOR"};
enum Cls { STANDARD, MINER, CARRIER, SCOUT, NCLS };
static const char* CLS_NAMES[NCLS] = {"STANDARD", "MINER", "CARRIER", "SCOUT"};
static const int DX[4] = {0, 1, 0, -1};
static const int DY[4] = {-1, 0, 1, 0};
static const char DIRC[4] = {'N', 'E', 'S', 'W'};

static std::string jesc(const std::string& s) {
    std::string o;
    for(unsigned char c : s) {
        if(c == '"' || c == '\\') { o += '\\'; o += char(c); }
        else if(c < 0x20 || c >= 0x7f) { char b[8]; snprintf(b, sizeof b, "\\u%04x", c); o += b; }
        else o += char(c);
    }
    return o;
}
static std::string one_line(std::string s, size_t max_len = 120) {
    for(char& c : s) if(c == '\n' || c == '\r' || (unsigned char)c < 0x20) c = ' ';
    if(s.size() > max_len) s = s.substr(0, max_len) + "...";
    return s;
}

struct Rover { int id, owner, x, y, hp, cargo, cls, stuck; };

struct Player {
    std::string name;
    int bank = 0;
    int lvl[NUP] = {0, 0, 0, 0, 0};
    bool eliminated = false;
    int elim_turn = -1;
    std::string elim_reason;
    int strikes = 0, timeouts = 0;
    long long think_ms_total = 0; int think_ms_max = 0, answers = 0;   // response times
    std::vector<char> revealed;              // mines this player knows about (scanned)
    std::vector<char> portal_known;          // portal pairs this player has travelled through
    long long mined = 0, deposited = 0, raided = 0, raided_from = 0, picked = 0, transferred = 0;
    int kills = 0, lost = 0, spawned = 0, scans = 0;
    int spawned_cls[NCLS] = {0, 0, 0, 0};
    std::vector<std::string> warnings;       // delivered in the next frame
    void warn(const std::string& w) {
        if(warnings.size() < 20) warnings.push_back(one_line(w));
        else if(warnings.size() == 20) warnings.push_back("(further warnings this turn suppressed)");
    }
};

struct Action { char kind = 0; int dir = -1; int target = -1; int amount = -1; };
struct TurnInput {
    std::map<int, Action> acts;   // rover id -> action
    int spawn = -1;               // class to spawn, -1 = none
    int upgrade = -1;
};

struct ClassStats { int cost, hp, cargo, mine, attack, vision, sense; };

class Game {
public:
    Config cfg;
    int P, W, H;
    uint64_t seed;
    std::vector<char> rock, hazard, oil;
    std::vector<int> ore, coins;
    std::vector<int> portal_at;                     // cell -> pair index, or -1
    std::vector<std::pair<int, int>> portals;       // pair -> (cell a, cell b)
    std::vector<std::pair<int, int>> sites;         // vault sites (2 or 4); player p owns sites[p]
    std::vector<Rover> rovers;
    std::vector<Player> pl;
    int next_id = 0, turn = 0;

    // replay
    std::vector<std::string> events;
    std::string replay_turns;
    std::vector<int> ore_prev, coins_prev;
    std::string initial_ore_json, initial_hazards_json;

    Game(const Config& c, int players, uint64_t s) : cfg(c), P(players), W(c.width), H(c.height), seed(s) {
        if(P != 1 && P != 2 && P != 4) throw std::runtime_error("supported player counts: 1 (testing), 2, 4");
        pl.resize(P);
        generate();
        for(auto& p : pl) { p.bank = cfg.start_bank; p.revealed.assign(W * H, 0); p.portal_known.assign(portals.size(), 0); }
        static const int OFF[6][2] = {{0, 0}, {1, 0}, {0, 1}, {1, 1}, {-1, 0}, {0, -1}};
        for(int p = 0; p < P; ++p)
            for(int k = 0; k < cfg.start_rovers; ++k) {
                auto [x, y] = orbit(sites[0].first + OFF[k][0], sites[0].second + OFF[k][1])[p];
                rovers.push_back({next_id++, p, x, y, max_hp(p, STANDARD), 0, STANDARD, 0});
            }
        ore_prev = ore; coins_prev = coins;
        initial_hazards_json = "[";
        for(int i = 0, first = 1; i < W * H; ++i) if(hazard[i]) { initial_hazards_json += (first ? "" : ",") + std::to_string(i); first = 0; }
        initial_hazards_json += "]";
        record_turn();   // turn 0
    }

    // ------------------------------------------------------------------ helpers
    int idx(int x, int y) const { return y * W + x; }
    bool inb(int x, int y) const { return x >= 0 && y >= 0 && x < W && y < H; }
    static bool in_radius(int dx, int dy, int r) { return dx * dx + dy * dy <= r * r + r; }
    static int manhattan(int x1, int y1, int x2, int y2) { return std::abs(x1 - x2) + std::abs(y1 - y2); }

    ClassStats cls(int c) const {
        switch(c) {
            case MINER:   return {cfg.miner_cost, cfg.miner_hp, cfg.miner_cargo, cfg.miner_mine, cfg.miner_attack, cfg.miner_vision, cfg.miner_sense};
            case CARRIER: return {cfg.carrier_cost, cfg.carrier_hp, cfg.carrier_cargo, cfg.carrier_mine, cfg.carrier_attack, cfg.carrier_vision, cfg.carrier_sense};
            case SCOUT:   return {cfg.scout_cost, cfg.scout_hp, cfg.scout_cargo, cfg.scout_mine, cfg.scout_attack, cfg.scout_vision, cfg.scout_sense};
        }
        return {cfg.spawn_cost, 100, 100, 100, 100, 0, 0};
    }
    int min_spawn_cost() const { int m = INT_MAX; for(int c = 0; c < NCLS; ++c) m = std::min(m, cls(c).cost); return m; }
    int max_hp(int p, int c) const { return std::max(1, (cfg.base_hp + cfg.up_hp * pl[p].lvl[ARMOR]) * cls(c).hp / 100); }
    int cargo_cap(int p, int c) const { return (cfg.base_cargo + cfg.up_cargo * pl[p].lvl[CARGO]) * cls(c).cargo / 100; }
    int mine_rate(int p, int c) const { return (cfg.base_mine + cfg.up_mine * pl[p].lvl[DRILL]) * cls(c).mine / 100; }
    int attack(int p, int c) const { return (cfg.base_attack + cfg.up_attack * pl[p].lvl[WEAPON]) * cls(c).attack / 100; }
    int vision(int p, int c) const { return cfg.base_vision + cfg.up_vision * pl[p].lvl[SENSOR] + cls(c).vision; }
    int sense(int p, int c) const { return cfg.base_sense + cfg.up_sense * pl[p].lvl[SENSOR] + cls(c).sense; }
    int alive_players() const { int n = 0; for(auto& p : pl) n += !p.eliminated; return n; }
    int rover_count(int p) const { int n = 0; for(auto& r : rovers) n += r.owner == p; return n; }
    int partner(int cell) const { auto [a, b] = portals[portal_at[cell]]; return cell == a ? b : a; }

    // Symmetry: 2 players -> 180° rotation; 4 players -> mirror on both axes.
    // orbit()[p] is where player p's copy of a feature lives.
    std::vector<std::pair<int, int>> orbit(int x, int y) const {
        if(P == 4) return {{x, y}, {W - 1 - x, y}, {W - 1 - x, H - 1 - y}, {x, H - 1 - y}};
        return {{x, y}, {W - 1 - x, H - 1 - y}};
    }

    // ------------------------------------------------------------------ map generation
    void generate() {
        Rng rng(seed);
        for(int attempt = 0; attempt < 50; ++attempt)
            if(try_generate(rng)) return;
        throw std::runtime_error("map generation failed for this seed/size");
    }

    bool try_generate(Rng& rng) {
        rock.assign(W * H, 0); hazard.assign(W * H, 0); oil.assign(W * H, 0);
        ore.assign(W * H, 0); coins.assign(W * H, 0); portal_at.assign(W * H, -1); portals.clear();
        auto canonical = [&](int x, int y) {
            int me = idx(x, y);
            for(auto [a, b] : orbit(x, y)) if(idx(a, b) < me) return false;
            return true;
        };
        auto set_orbit = [&](std::vector<char>& g, int x, int y, char v) {
            for(auto [a, b] : orbit(x, y)) if(inb(a, b)) g[idx(a, b)] = v;
        };

        // 1. noise + cellular-automaton smoothing -> rock blobs
        for(int y = 0; y < H; ++y) for(int x = 0; x < W; ++x)
            if(canonical(x, y)) set_orbit(rock, x, y, rng.pct() < cfg.rock_pct);
        for(int it = 0; it < 3; ++it) {
            std::vector<char> nxt = rock;
            for(int y = 0; y < H; ++y) for(int x = 0; x < W; ++x) {
                int c = 0;
                for(int dy = -1; dy <= 1; ++dy) for(int dx = -1; dx <= 1; ++dx)
                    if((dx || dy) && inb(x + dx, y + dy)) c += rock[idx(x + dx, y + dy)];
                if(c >= 5) nxt[idx(x, y)] = 1; else if(c <= 3) nxt[idx(x, y)] = 0;
            }
            rock = nxt;
        }

        // 2. vault sites near the corners
        int vx = W / 6 + rng.range(0, std::max(0, W / 12));
        int vy = H / 6 + rng.range(0, std::max(0, H / 12));
        sites = orbit(vx, vy);
        int cx = W / 2, cy = H / 2;
        auto clear_disc = [&](int x0, int y0, int r2) {
            for(int dy = -3; dy <= 3; ++dy) for(int dx = -3; dx <= 3; ++dx)
                if(dx * dx + dy * dy <= r2 && inb(x0 + dx, y0 + dy)) set_orbit(rock, x0 + dx, y0 + dy, 0);
        };
        clear_disc(vx, vy, 5);
        clear_disc(cx, cy, 5);

        // 3. guaranteed 2-wide corridor vault -> centre (mirrored for everyone)
        for(int x = vx, y = vy; x != cx || y != cy;) {
            int rx = std::abs(cx - x), ry = std::abs(cy - y);
            if(rng.range(1, rx + ry) <= rx) x += (cx > x) ? 1 : -1; else y += (cy > y) ? 1 : -1;
            set_orbit(rock, x, y, 0);
            if(inb(x + 1, y)) set_orbit(rock, x + 1, y, 0);
            if(inb(x, y + 1)) set_orbit(rock, x, y + 1, 0);
        }

        // 4. fill pockets unreachable from vault 0; every vault must be reachable
        std::vector<char> seen(W * H, 0);
        std::vector<int> q{idx(vx, vy)}; seen[q[0]] = 1;
        for(size_t h = 0; h < q.size(); ++h) {
            int x = q[h] % W, y = q[h] / W;
            for(int d = 0; d < 4; ++d) {
                int nx = x + DX[d], ny = y + DY[d];
                if(inb(nx, ny) && !rock[idx(nx, ny)] && !seen[idx(nx, ny)]) { seen[idx(nx, ny)] = 1; q.push_back(idx(nx, ny)); }
            }
        }
        for(auto [sx, sy] : sites) if(!seen[idx(sx, sy)]) return false;
        for(int i = 0; i < W * H; ++i) if(!rock[i] && !seen[i]) rock[i] = 1;

        auto near_vault = [&](int x, int y, int r2) {
            for(auto [sx, sy] : sites) if((x - sx) * (x - sx) + (y - sy) * (y - sy) <= r2) return true;
            return false;
        };

        // 5. ore: clusters (integer maths -> identical on every platform)
        std::vector<long long> acc(W * H, 0);
        auto add_cluster = [&](int x0, int y0, int r, int peak) {
            int R2 = (r + 1) * (r + 1);
            for(auto [ox, oy] : orbit(x0, y0))
                for(int dy = -r; dy <= r; ++dy) for(int dx = -r; dx <= r; ++dx) {
                    int d2 = dx * dx + dy * dy, x = ox + dx, y = oy + dy;
                    if(d2 <= r * r + r && inb(x, y)) acc[idx(x, y)] += (long long)peak * (R2 - d2) / R2;
                }
        };
        for(int k = 0; k < cfg.ore_clusters; ++k) {
            for(int tries = 0; tries < 60; ++tries) {
                int x = rng.range(0, W - 1), y = rng.range(0, H - 1);
                if(rock[idx(x, y)] || near_vault(x, y, 25)) continue;
                add_cluster(x, y, rng.range(2, 4), cfg.ore_peak * rng.range(60, 100) / 100);
                break;
            }
        }
        add_cluster(cx, cy, 4, cfg.ore_peak * 13 / 10);                          // rich, contested centre
        add_cluster(vx + rng.range(3, 5), vy + rng.range(2, 4), 2, cfg.ore_peak / 2);   // a small home field each
        for(int y = 0; y < H; ++y) for(int x = 0; x < W; ++x) {
            if(!canonical(x, y)) continue;
            int noise = rng.range(70, 100), sprinkle = (rng.pct() < 4) ? rng.range(10, 40) : 0;
            for(auto [a, b] : orbit(x, y)) {
                int i = idx(a, b);
                ore[i] = rock[i] ? 0 : int(std::min<long long>(400, acc[i] * noise / 100 + sprinkle));
            }
        }
        for(auto [sx, sy] : sites) ore[idx(sx, sy)] = 0;

        // 6. oil patches (often on ore: rich ground can be slow ground). Never next to a vault.
        for(int y = 0; y < H; ++y) for(int x = 0; x < W; ++x) {
            if(!canonical(x, y) || rock[idx(x, y)] || near_vault(x, y, 20) || rng.pct() >= cfg.oil_pct) continue;
            set_orbit(oil, x, y, 1);
            for(int d = 0; d < 4; ++d) {
                int nx = x + DX[d], ny = y + DY[d];
                if(rng.pct() < 55 && inb(nx, ny) && !rock[idx(nx, ny)] && !near_vault(nx, ny, 20)) set_orbit(oil, nx, ny, 1);
            }
        }
        for(int i = 0; i < W * H; ++i) if(rock[i]) oil[i] = 0;

        // 7. portal pairs: one end in "your" half, the other far away; every player gets a mirrored copy
        for(int k = 0; k < cfg.portal_pairs; ++k) {
            for(int tries = 0; tries < 400; ++tries) {
                int ax = rng.range(0, W - 1), ay = rng.range(0, H - 1), bx = rng.range(0, W - 1), by = rng.range(0, H - 1);
                if(manhattan(ax, ay, bx, by) < (W + H) / 3) continue;
                auto oa = orbit(ax, ay), ob = orbit(bx, by);
                std::set<int> cells;
                bool ok = true;
                for(auto& pt : oa) cells.insert(idx(pt.first, pt.second));
                for(auto& pt : ob) cells.insert(idx(pt.first, pt.second));
                if(cells.size() != oa.size() + ob.size()) continue;      // a fixed point of the symmetry, or a and b overlap
                for(int c1 : cells) for(int c2 : cells)                  // keep portals spread out (no clumps in the centre)
                    if(c1 < c2 && manhattan(c1 % W, c1 / W, c2 % W, c2 / W) < 4) ok = false;
                for(int c : cells) {
                    int x = c % W, y = c / W;
                    if(rock[c] || oil[c] || portal_at[c] >= 0 || near_vault(x, y, 36)) { ok = false; break; }
                    for(auto& [pa, pb] : portals) for(int o : {pa, pb}) if(manhattan(x, y, o % W, o / W) < 4) ok = false;
                }
                if(!ok) continue;
                for(size_t p = 0; p < oa.size(); ++p) {
                    int a = idx(oa[p].first, oa[p].second), b = idx(ob[p].first, ob[p].second);
                    portal_at[a] = portal_at[b] = (int)portals.size();
                    portals.push_back({a, b});
                    ore[a] = ore[b] = 0;
                }
                break;
            }
        }

        // 8. concealed mines (never right next to a vault, never on oil or a portal)
        for(int y = 0; y < H; ++y) for(int x = 0; x < W; ++x)
            if(canonical(x, y) && !rock[idx(x, y)] && !near_vault(x, y, 16) && rng.pct() < cfg.hazard_pct) {
                bool clear = true;
                for(auto [a, b] : orbit(x, y)) if(oil[idx(a, b)] || portal_at[idx(a, b)] >= 0) clear = false;
                if(clear) set_orbit(hazard, x, y, 1);
            }
        return true;
    }

    std::string ascii_map() const {
        std::string s;
        for(int y = 0; y < H; ++y) {
            for(int x = 0; x < W; ++x) {
                int i = idx(x, y);
                char c = rock[i] ? '#' : portal_at[i] >= 0 ? '@' : hazard[i] ? 'x' : oil[i] ? '~'
                       : ore[i] >= 100 ? 'O' : ore[i] >= 40 ? 'o' : ore[i] > 0 ? ',' : '.';
                for(int p = 0; p < (int)sites.size(); ++p) if(sites[p] == std::make_pair(x, y)) c = char('A' + p);
                s += c; s += ' ';
            }
            s += '\n';
        }
        long long tot = 0; for(int v : ore) tot += v;
        s += "total ore " + std::to_string(tot) + "   (A,B.. vaults  # rock  x mine  ~ oil  @ portal  O/o/, ore)\n";
        return s;
    }

    // ------------------------------------------------------------------ fog of war
    std::vector<char> disc_mask(int p, bool use_sense) const {
        std::vector<char> v(W * H, 0);
        auto mark = [&](int x0, int y0, int r) {
            for(int dy = -r; dy <= r; ++dy) for(int dx = -r; dx <= r; ++dx)
                if(in_radius(dx, dy, r) && inb(x0 + dx, y0 + dy)) v[idx(x0 + dx, y0 + dy)] = 1;
        };
        mark(sites[p].first, sites[p].second, use_sense ? sense(p, STANDARD) : vision(p, STANDARD));
        for(auto& r : rovers) if(r.owner == p) mark(r.x, r.y, use_sense ? sense(p, r.cls) : vision(p, r.cls));
        return v;
    }
    std::vector<char> visible(int p) const { return disc_mask(p, false); }
    std::vector<char> sensed(int p) const { return disc_mask(p, true); }

    // ------------------------------------------------------------------ protocol: engine -> bot
    std::string init_text(int p) {
        std::ostringstream o;
        o << "INIT " << p << ' ' << P << ' ' << W << ' ' << H << ' ' << cfg.max_turns << '\n';
        auto f = cfg.fields();
        o << "CONFIG " << f.size() << '\n';
        for(auto& [k, v] : f) o << k << ' ' << *v << '\n';
        o << "VAULTS " << P << '\n';
        for(int q = 0; q < P; ++q) o << q << ' ' << sites[q].first << ' ' << sites[q].second << '\n';
        o << "END\n";
        return o.str();
    }

    std::string frame(int p) {
        std::ostringstream o;
        o << "TURN " << turn << '\n';
        o << "PLAYERS " << P << '\n';
        for(int q = 0; q < P; ++q) {
            o << q << ' ' << pl[q].bank << ' ' << (pl[q].eliminated ? 0 : 1);
            for(int u = 0; u < NUP; ++u) o << ' ' << pl[q].lvl[u];
            o << '\n';
        }
        auto vis = visible(p), sen = sensed(p);
        std::vector<const Rover*> shown;
        for(auto& r : rovers) if(r.owner == p || vis[idx(r.x, r.y)]) shown.push_back(&r);
        o << "ROVERS " << shown.size() << '\n';
        for(auto* r : shown)
            o << r->id << ' ' << r->owner << ' ' << r->x << ' ' << r->y << ' ' << r->hp << ' ' << r->cargo << ' '
              << CLS_NAMES[r->cls] << ' ' << r->stuck << '\n';
        int m = 0; for(char c : vis) m += c;
        o << "CELLS " << m << '\n';
        for(int y = 0; y < H; ++y) for(int x = 0; x < W; ++x) {
            int i = idx(x, y);
            if(!vis[i]) continue;
            char t = rock[i] ? '#' : portal_at[i] >= 0 ? 'P' : (hazard[i] && (sen[i] || pl[p].revealed[i])) ? 'H' : oil[i] ? '~' : '.';
            o << x << ' ' << y << ' ' << t << ' ' << ore[i] << ' ' << coins[i] << '\n';
        }
        int kp = 0; for(char c : pl[p].portal_known) kp += c;
        o << "PORTALS " << kp << '\n';
        for(size_t k = 0; k < portals.size(); ++k)
            if(pl[p].portal_known[k]) {
                auto [a, b] = portals[k];
                o << a % W << ' ' << a / W << ' ' << b % W << ' ' << b / W << '\n';
            }
        o << "WARNINGS " << pl[p].warnings.size() << '\n';
        for(auto& w : pl[p].warnings) o << w << '\n';
        pl[p].warnings.clear();
        o << "END\n";
        return o.str();
    }

    // ------------------------------------------------------------------ protocol: bot -> engine
    // body = everything after "<turn>;" ; commands separated by ';'
    TurnInput parse_commands(int p, const std::string& body) {
        TurnInput in;
        std::unordered_map<int, const Rover*> mine;
        for(auto& r : rovers) if(r.owner == p) mine[r.id] = &r;
        std::stringstream all(body);
        std::string cmd;
        while(std::getline(all, cmd, ';')) {
            std::istringstream t(cmd);
            std::string op; t >> op;
            if(op.empty()) continue;
            auto bad = [&](const std::string& why) { pl[p].warn("'" + one_line(cmd, 40) + "': " + why); };
            if(op == "S") {
                std::string name; t >> name;
                int c = name.empty() ? STANDARD : -1;
                for(int k = 0; k < NCLS; ++k) if(name == CLS_NAMES[k]) c = k;
                if(c < 0) bad("unknown rover class (STANDARD, MINER, CARRIER or SCOUT)");
                else if(in.spawn >= 0) bad("only one spawn per turn");
                else in.spawn = c;
            } else if(op == "U") {
                std::string name; t >> name;
                int u = -1; for(int k = 0; k < NUP; ++k) if(name == UP_NAMES[k]) u = k;
                if(u < 0) bad("unknown upgrade");
                else if(in.upgrade >= 0) bad("only one upgrade per turn");
                else in.upgrade = u;
            } else if(op == "M" || op == "X" || op == "A" || op == "T" || op == "R") {
                int id;
                if(!(t >> id)) { bad("missing rover id"); continue; }
                if(!mine.count(id)) { bad("no such rover of yours"); continue; }
                if(in.acts.count(id)) { bad("rover already has an action this turn"); continue; }
                Action a; a.kind = op[0];
                if(op == "M") {
                    std::string d; t >> d;
                    for(int k = 0; k < 4; ++k) if(d.size() == 1 && d[0] == DIRC[k]) a.dir = k;
                    if(a.dir < 0) { bad("direction must be N, E, S or W"); continue; }
                } else if(op == "A") {
                    if(!(t >> a.target)) { bad("missing target id"); continue; }
                } else if(op == "T") {
                    if(!(t >> a.target)) { bad("missing target id"); continue; }
                    if(!(t >> a.amount)) a.amount = -1;   // everything that fits
                    else if(a.amount <= 0) { bad("amount must be positive"); continue; }
                }
                in.acts[id] = a;
            } else bad("unknown command");
        }
        return in;
    }

    // ------------------------------------------------------------------ turn resolution
    void kill_dead(const char* cause) {
        std::vector<Rover> keep;
        for(auto& r : rovers) {
            if(r.hp > 0) { keep.push_back(r); continue; }
            coins[idx(r.x, r.y)] += r.cargo + cls(r.cls).cost * cfg.salvage_pct / 100;   // wreck: cargo + salvage, as coins
            pl[r.owner].lost++;
            events.push_back("[\"die\"," + std::to_string(r.id) + ",\"" + cause + "\"]");
        }
        rovers.swap(keep);
    }

    void step(std::vector<TurnInput>& in) {
        // 1. upgrades
        for(int p = 0; p < P; ++p) {
            int u = in[p].upgrade;
            if(u < 0) continue;
            int lv = pl[p].lvl[u];
            if(lv >= cfg.max_level) { pl[p].warn(std::string("U ") + UP_NAMES[u] + ": already max level"); continue; }
            int cost = cfg.upgrade_cost(lv + 1);
            if(pl[p].bank < cost) { pl[p].warn(std::string("U ") + UP_NAMES[u] + ": costs " + std::to_string(cost)); continue; }
            pl[p].bank -= cost; pl[p].lvl[u]++;
            if(u == ARMOR) for(auto& r : rovers) if(r.owner == p) r.hp += cfg.up_hp * cls(r.cls).hp / 100;
            events.push_back("[\"up\"," + std::to_string(p) + ",\"" + UP_NAMES[u] + "\"," + std::to_string(lv + 1) + "]");
        }

        std::unordered_map<int, int> at;   // rover id -> index
        auto reindex = [&] { at.clear(); for(int i = 0; i < (int)rovers.size(); ++i) at[rovers[i].id] = i; };
        auto act_of = [&](const Rover& r) -> const Action* {
            auto it = in[r.owner].acts.find(r.id);
            return it == in[r.owner].acts.end() ? nullptr : &it->second;
        };
        auto sid = [](int v) { return std::to_string(v); };

        // 2. attacks (simultaneous, from start-of-turn positions)
        reindex();
        {
            std::vector<int> dmg(rovers.size(), 0);
            std::vector<std::vector<int>> hitters(rovers.size());
            for(auto& r : rovers) {
                const Action* a = act_of(r);
                if(!a || a->kind != 'A') continue;
                auto it = at.find(a->target);
                if(it == at.end()) { pl[r.owner].warn("A " + sid(r.id) + ": target not found"); continue; }
                Rover& t = rovers[it->second];
                if(t.owner == r.owner) { pl[r.owner].warn("A " + sid(r.id) + ": can't attack own rover"); continue; }
                if(manhattan(r.x, r.y, t.x, t.y) > cfg.attack_range) { pl[r.owner].warn("A " + sid(r.id) + ": target out of range"); continue; }
                dmg[it->second] += attack(r.owner, r.cls);
                hitters[it->second].push_back(r.owner);
                events.push_back("[\"atk\"," + sid(r.id) + "," + sid(t.id) + "]");
            }
            for(size_t i = 0; i < rovers.size(); ++i) {
                bool was_alive = rovers[i].hp > 0;
                rovers[i].hp -= dmg[i];
                if(was_alive && rovers[i].hp <= 0) {
                    std::sort(hitters[i].begin(), hitters[i].end());
                    hitters[i].erase(std::unique(hitters[i].begin(), hitters[i].end()), hitters[i].end());
                    int bounty = cls(rovers[i].cls).cost * cfg.bounty_pct / 100 / (int)hitters[i].size();
                    for(int k : hitters[i]) { pl[k].kills++; pl[k].bank += bounty; }
                }
            }
            kill_dead("combat");
        }

        // 3. movement (simultaneous; conflicts bounce). A rover that entered oil last turn can't move this turn.
        reindex();
        int n = rovers.size();
        std::vector<int> tx(n), ty(n);
        std::vector<char> moving(n, 0);
        for(int i = 0; i < n; ++i) {
            Rover& r = rovers[i];
            tx[i] = r.x; ty[i] = r.y;
            int was_stuck = r.stuck; r.stuck = 0;
            const Action* a = act_of(r);
            if(!a || a->kind != 'M') continue;
            if(was_stuck) { pl[r.owner].warn("M " + sid(r.id) + ": stuck in oil this turn"); continue; }
            int nx = r.x + DX[a->dir], ny = r.y + DY[a->dir];
            if(!inb(nx, ny)) { pl[r.owner].warn("M " + sid(r.id) + ": off the map"); continue; }
            if(rock[idx(nx, ny)]) { pl[r.owner].warn("M " + sid(r.id) + ": blocked by rock"); continue; }
            tx[i] = nx; ty[i] = ny; moving[i] = 1;
        }
        std::vector<int> start_occ(W * H, -1);
        for(int i = 0; i < n; ++i) start_occ[idx(rovers[i].x, rovers[i].y)] = i;
        for(bool changed = true; changed;) {
            changed = false;
            std::vector<int> claims(W * H, 0);
            for(int i = 0; i < n; ++i) claims[idx(tx[i], ty[i])]++;
            for(int i = 0; i < n; ++i) {
                if(!moving[i]) continue;
                bool bounce = claims[idx(tx[i], ty[i])] > 1;
                int j = start_occ[idx(tx[i], ty[i])];   // head-on swap?
                if(!bounce && j >= 0 && j != i && moving[j] && tx[j] == rovers[i].x && ty[j] == rovers[i].y) bounce = true;
                if(bounce) { tx[i] = rovers[i].x; ty[i] = rovers[i].y; moving[i] = 0; changed = true; }
            }
        }
        for(int i = 0; i < n; ++i) { rovers[i].x = tx[i]; rovers[i].y = ty[i]; }

        // 3b. portals: a rover that just stepped onto a portal comes out of its partner, if the exit is free
        {
            std::vector<char> occ(W * H, 0);
            for(auto& r : rovers) occ[idx(r.x, r.y)] = 1;
            for(int i = 0; i < n; ++i) {
                Rover& r = rovers[i];
                int c = idx(r.x, r.y);
                if(!moving[i] || portal_at[c] < 0) continue;
                int d = partner(c);
                if(occ[d]) { pl[r.owner].warn("M " + sid(r.id) + ": portal exit is blocked"); continue; }
                occ[c] = 0; occ[d] = 1;
                r.x = d % W; r.y = d / W;
                pl[r.owner].portal_known[portal_at[c]] = 1;
                events.push_back("[\"warp\"," + sid(r.id) + "," + sid(c) + "," + sid(d) + "]");
            }
        }

        // 3c. oil: entering an oil tile costs the next turn's move
        for(int i = 0; i < n; ++i) if(moving[i] && oil[idx(rovers[i].x, rovers[i].y)]) rovers[i].stuck = 1;

        // 4. concealed mines detonate under rovers that just moved onto them, then are gone
        for(int i = 0; i < n; ++i) {
            if(!moving[i]) continue;
            Rover& r = rovers[i];
            int c = idx(r.x, r.y);
            if(!hazard[c]) continue;
            r.hp -= cfg.hazard_damage;
            hazard[c] = 0;
            events.push_back("[\"haz\"," + sid(r.id) + "," + sid(r.x) + "," + sid(r.y) + "]");
        }
        kill_dead("hazard");

        // 5. coins: any rover standing on dropped coins picks up what fits
        for(auto& r : rovers) {
            int c = idx(r.x, r.y), room = cargo_cap(r.owner, r.cls) - r.cargo, g = std::min(coins[c], room);
            if(g <= 0) continue;
            coins[c] -= g; r.cargo += g; pl[r.owner].picked += g;
            events.push_back("[\"pick\"," + sid(r.id) + "," + sid(g) + "]");
        }

        // 6. mining and scans
        for(auto& r : rovers) {
            const Action* a = act_of(r);
            if(!a) continue;
            if(a->kind == 'X') {
                int c = idx(r.x, r.y);
                int room = cargo_cap(r.owner, r.cls) - r.cargo, rate = mine_rate(r.owner, r.cls);
                int g = std::min({rate, ore[c], room});
                if(rate <= 0) { pl[r.owner].warn("X " + sid(r.id) + ": " + CLS_NAMES[r.cls] + " rovers can't mine"); continue; }
                if(g <= 0) { pl[r.owner].warn("X " + sid(r.id) + (room <= 0 ? ": cargo full" : ": no ore here")); continue; }
                r.cargo += g; ore[c] -= g; pl[r.owner].mined += g;
            } else if(a->kind == 'R') {
                auto& q = pl[r.owner];
                if(q.bank < cfg.scan_cost) { q.warn("R " + sid(r.id) + ": scan costs " + sid(cfg.scan_cost)); continue; }
                q.bank -= cfg.scan_cost; q.scans++;
                int s = cfg.scan_radius;
                for(int dy = -s; dy <= s; ++dy) for(int dx = -s; dx <= s; ++dx)
                    if(in_radius(dx, dy, s) && inb(r.x + dx, r.y + dy) && hazard[idx(r.x + dx, r.y + dy)]) q.revealed[idx(r.x + dx, r.y + dy)] = 1;
                events.push_back("[\"scan\"," + sid(r.id) + "," + sid(r.owner) + "]");
            }
        }

        // 7. transfers between your own rovers (after moving and mining), in increasing giver id
        reindex();
        {
            std::vector<int> order;
            for(int i = 0; i < (int)rovers.size(); ++i) { const Action* a = act_of(rovers[i]); if(a && a->kind == 'T') order.push_back(i); }
            std::sort(order.begin(), order.end(), [&](int a, int b) { return rovers[a].id < rovers[b].id; });
            for(int i : order) {
                Rover& r = rovers[i];
                const Action* a = act_of(r);
                auto it = at.find(a->target);
                if(it == at.end() || rovers[it->second].owner != r.owner || a->target == r.id) { pl[r.owner].warn("T " + sid(r.id) + ": target must be another of your rovers"); continue; }
                Rover& t = rovers[it->second];
                if(manhattan(r.x, r.y, t.x, t.y) > cfg.transfer_range) { pl[r.owner].warn("T " + sid(r.id) + ": target out of range"); continue; }
                int want = a->amount < 0 ? r.cargo : std::min(a->amount, r.cargo);
                int g = std::min(want, cargo_cap(t.owner, t.cls) - t.cargo);
                if(g <= 0) { pl[r.owner].warn("T " + sid(r.id) + (r.cargo <= 0 ? ": nothing to give" : ": target is full")); continue; }
                r.cargo -= g; t.cargo += g; pl[r.owner].transferred += g;
                events.push_back("[\"xfer\"," + sid(r.id) + "," + sid(t.id) + "," + sid(g) + "]");
            }
        }

        // 8. vault turrets (inactive once the owner is eliminated)
        for(int q = 0; q < P; ++q) {
            if(pl[q].eliminated) continue;
            for(auto& r : rovers)
                if(r.owner != q && manhattan(r.x, r.y, sites[q].first, sites[q].second) <= cfg.turret_range) {
                    r.hp -= cfg.turret_damage;
                    events.push_back("[\"turret\"," + std::to_string(q) + "," + sid(r.id) + "]");
                }
        }
        kill_dead("turret");

        // 9. deposits, then raids
        for(auto& r : rovers) {
            auto [vx, vy] = sites[r.owner];
            if(r.cargo > 0 && manhattan(r.x, r.y, vx, vy) <= cfg.deposit_range) {
                pl[r.owner].bank += r.cargo; pl[r.owner].deposited += r.cargo;
                events.push_back("[\"dep\"," + sid(r.id) + "," + sid(r.cargo) + "]");
                r.cargo = 0;
            }
        }
        for(auto& r : rovers)
            for(int q = 0; q < P; ++q) {
                if(q == r.owner || sites[q] != std::make_pair(r.x, r.y)) continue;
                int take = std::min({cfg.raid_rate, pl[q].bank, cargo_cap(r.owner, r.cls) - r.cargo});
                if(take <= 0) continue;
                pl[q].bank -= take; pl[q].raided_from += take;
                r.cargo += take; pl[r.owner].raided += take;
                events.push_back("[\"raid\"," + sid(r.id) + "," + std::to_string(q) + "," + sid(take) + "]");
            }

        // 10. spawns
        for(int p = 0; p < P; ++p) {
            int c = in[p].spawn;
            if(c < 0) continue;
            auto [vx, vy] = sites[p];
            bool occupied = false;
            for(auto& r : rovers) if(r.x == vx && r.y == vy) occupied = true;
            if(occupied) { pl[p].warn("S: vault tile is occupied"); continue; }
            if(rover_count(p) >= cfg.max_rovers) { pl[p].warn("S: rover limit reached"); continue; }
            if(pl[p].bank < cls(c).cost) { pl[p].warn(std::string("S ") + CLS_NAMES[c] + ": costs " + sid(cls(c).cost)); continue; }
            pl[p].bank -= cls(c).cost; pl[p].spawned++; pl[p].spawned_cls[c]++;
            rovers.push_back({next_id++, p, vx, vy, max_hp(p, c), 0, c, 0});
            events.push_back("[\"spawn\"," + sid(next_id - 1) + "," + std::to_string(p) + ",\"" + CLS_NAMES[c] + "\"]");
        }

        // 11. wiped out: no rovers left and not enough ore to build one
        if(P >= 2)
            for(int p = 0; p < P; ++p)
                if(!pl[p].eliminated && rover_count(p) == 0 && pl[p].bank < min_spawn_cost())
                    eliminate(p, "wiped out: no rovers and can't afford a new one");
    }

    void eliminate(int p, const std::string& reason) {
        if(pl[p].eliminated) return;
        pl[p].eliminated = true; pl[p].elim_turn = turn; pl[p].elim_reason = one_line(reason);
        events.push_back("[\"elim\"," + std::to_string(p) + ",\"" + jesc(pl[p].elim_reason) + "\"]");
    }

    // ------------------------------------------------------------------ ranking
    // Survivors beat eliminated players (later elimination ranks higher); then bank; then lifetime deposits; then rovers alive.
    std::vector<int> ranks() const {
        auto key = [&](int p) {
            return std::make_tuple(pl[p].eliminated ? 0 : 1, pl[p].eliminated ? pl[p].elim_turn : INT_MAX,
                                   pl[p].bank, pl[p].deposited, rover_count(p));
        };
        std::vector<int> rk(P, 1);
        for(int p = 0; p < P; ++p) for(int q = 0; q < P; ++q) if(key(q) > key(p)) rk[p]++;
        return rk;
    }

    // ------------------------------------------------------------------ replay
    static std::string diff_json(const std::vector<int>& now, std::vector<int>& prev) {
        std::string s = "[";
        bool first = true;
        for(size_t i = 0; i < now.size(); ++i)
            if(now[i] != prev[i]) { s += (first ? "[" : ",[") + std::to_string(i) + "," + std::to_string(now[i]) + "]"; first = false; }
        prev = now;
        return s + "]";
    }

    void record_turn() {
        std::string s = "{\"t\":" + std::to_string(turn) + ",\"rovers\":[";
        for(size_t i = 0; i < rovers.size(); ++i) {
            auto& r = rovers[i];
            if(i) s += ',';
            s += "[" + std::to_string(r.id) + "," + std::to_string(r.owner) + "," + std::to_string(r.x) + "," +
                 std::to_string(r.y) + "," + std::to_string(r.hp) + "," + std::to_string(r.cargo) + "," +
                 std::to_string(r.cls) + "," + std::to_string(r.stuck) + "]";
        }
        s += "],\"banks\":[";
        for(int p = 0; p < P; ++p) s += (p ? "," : "") + std::to_string(pl[p].bank);
        s += "],\"levels\":[";
        for(int p = 0; p < P; ++p) {
            s += p ? ",[" : "[";
            for(int u = 0; u < NUP; ++u) s += (u ? "," : "") + std::to_string(pl[p].lvl[u]);
            s += "]";
        }
        s += "],\"alive\":[";
        for(int p = 0; p < P; ++p) s += (p ? "," : "") + std::string(pl[p].eliminated ? "0" : "1");
        s += "],\"ore\":" + diff_json(ore, ore_prev) + ",\"coins\":" + diff_json(coins, coins_prev) + ",\"events\":[";
        for(size_t i = 0; i < events.size(); ++i) s += (i ? "," : "") + events[i];
        events.clear();
        s += "]}";
        if(turn == 0) {
            initial_ore_json = "[";
            for(int i = 0; i < W * H; ++i) initial_ore_json += (i ? "," : "") + std::to_string(ore[i]);
            initial_ore_json += "]";
        }
        if(!replay_turns.empty()) replay_turns += ",\n";
        replay_turns += s;
    }

    std::string result_json() const {
        auto rk = ranks();
        int winner = -1, firsts = 0;
        for(int p = 0; p < P; ++p) if(rk[p] == 1) { winner = p; firsts++; }
        if(firsts != 1) winner = -1;
        std::string s = "{\"seed\":" + std::to_string(seed) + ",\"turns_played\":" + std::to_string(turn) +
                        ",\"winner\":" + std::to_string(winner) + ",\"players\":[";
        for(int p = 0; p < P; ++p) {
            auto& q = pl[p];
            s += std::string(p ? "," : "") + "{\"index\":" + std::to_string(p) + ",\"name\":\"" + jesc(q.name) +
                 "\",\"rank\":" + std::to_string(rk[p]) + ",\"score\":" + std::to_string(q.bank) +
                 ",\"eliminated\":" + (q.eliminated ? "true" : "false") + ",\"reason\":\"" + jesc(q.elim_reason) +
                 "\",\"timeouts\":" + std::to_string(q.timeouts) +
                 ",\"max_ms\":" + std::to_string(q.think_ms_max) +
                 ",\"avg_ms\":" + std::to_string(q.answers ? q.think_ms_total / q.answers : 0) + ",\"rovers\":" + std::to_string(rover_count(p)) +
                 ",\"mined\":" + std::to_string(q.mined) + ",\"deposited\":" + std::to_string(q.deposited) +
                 ",\"raided\":" + std::to_string(q.raided) + ",\"raided_from\":" + std::to_string(q.raided_from) +
                 ",\"picked\":" + std::to_string(q.picked) + ",\"transferred\":" + std::to_string(q.transferred) +
                 ",\"kills\":" + std::to_string(q.kills) + ",\"lost\":" + std::to_string(q.lost) +
                 ",\"spawned\":" + std::to_string(q.spawned) + ",\"scans\":" + std::to_string(q.scans) + ",\"spawned_by_class\":[";
            for(int c = 0; c < NCLS; ++c) s += (c ? "," : "") + std::to_string(q.spawned_cls[c]);
            s += "],\"levels\":[";
            for(int u = 0; u < NUP; ++u) s += (u ? "," : "") + std::to_string(q.lvl[u]);
            s += "]}";
        }
        return s + "]}";
    }

    std::string replay_json() {
        std::string s = "{\"format\":\"code-conquest-replay\",\"version\":2,\"seed\":" + std::to_string(seed) +
                        ",\"width\":" + std::to_string(W) + ",\"height\":" + std::to_string(H) +
                        ",\"num_players\":" + std::to_string(P) + ",\"players\":[";
        for(int p = 0; p < P; ++p) s += std::string(p ? "," : "") + "\"" + jesc(pl[p].name) + "\"";
        s += "],\"classes\":[";
        for(int c = 0; c < NCLS; ++c) s += std::string(c ? "," : "") + "\"" + CLS_NAMES[c] + "\"";
        s += "],\"config\":{";
        bool first = true;
        for(auto& [k, v] : cfg.fields()) { s += std::string(first ? "" : ",") + "\"" + k + "\":" + std::to_string(*v); first = false; }
        s += "},\"rock\":\"";
        for(char c : rock) s += c ? '1' : '0';
        s += "\",\"oil\":[";
        first = true;
        for(int i = 0; i < W * H; ++i) if(oil[i]) { s += (first ? "" : ",") + std::to_string(i); first = false; }
        s += "],\"portals\":[";
        for(size_t k = 0; k < portals.size(); ++k) s += std::string(k ? "," : "") + "[" + std::to_string(portals[k].first) + "," + std::to_string(portals[k].second) + "]";
        s += "],\"hazards\":" + initial_hazards_json + ",\"vaults\":[";
        for(int p = 0; p < P; ++p) s += std::string(p ? "," : "") + "[" + std::to_string(sites[p].first) + "," + std::to_string(sites[p].second) + "]";
        s += "],\"ore\":" + initial_ore_json + ",\"turns\":[\n" + replay_turns + "\n],\"result\":" + result_json() + "}\n";
        return s;
    }
};
