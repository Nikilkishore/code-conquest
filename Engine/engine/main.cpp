// main.cpp — Code Conquest match runner.
//
//   ./conquest [options] BOTDIR BOTDIR [BOTDIR BOTDIR]
//
// Each BOTDIR contains a file `bot.cmd` holding the command line that starts the bot,
// run with BOTDIR as the working directory (e.g. "python3 bot.py" or "./bot").
// Run ./conquest --help for the options.
#include "game.hpp"
#include "process.hpp"
#include <fstream>
#include <iostream>
#include <memory>
#include <sys/stat.h>

using std::string;
using std::vector;

struct BotSpec { string dir, name; vector<string> cmd; };

static vector<string> split_ws(const string& s) {
    std::istringstream in(s); vector<string> v; string w;
    while(in >> w) v.push_back(w);
    return v;
}

static BotSpec load_bot(const string& path) {
    char buf[PATH_MAX];
    if(!realpath(path.c_str(), buf)) throw std::runtime_error("bot directory not found: " + path);
    BotSpec b; b.dir = buf;
    b.name = b.dir.substr(b.dir.find_last_of('/') + 1);
    std::ifstream f(b.dir + "/bot.cmd");
    if(!f) throw std::runtime_error(b.dir + "/bot.cmd missing (one line: the command that starts your bot)");
    string line;
    while(std::getline(f, line)) {
        auto t = split_ws(line);
        if(!t.empty() && t[0][0] != '#') { b.cmd = t; break; }
    }
    if(b.cmd.empty()) throw std::runtime_error(b.dir + "/bot.cmd is empty");
    return b;
}

struct Options {
    uint64_t seed = 1;
    string replay = "replay.json", results, logs = "logs", sandbox = "none", docker_image = "codeconquest-runtime";
    vector<string> binds;
    vector<int> pin;
    long mem_mb = 512, nproc = 0;
    bool quiet = false, map_only = false;
};

static void usage() {
    std::cerr <<
R"(Code Conquest engine
usage: ./conquest [options] BOTDIR BOTDIR [BOTDIR BOTDIR]     (1, 2 or 4 bots)

  -s, --seed N          map seed (default 1); same seed + same bots = same game
  --width N, --height N, --turns N
  --set key=value       override any config value (see config.hpp / RULES.md), repeatable
  --replay FILE         replay output (default replay.json; "" to skip)
  --results FILE        machine-readable result JSON
  --logs DIR            bot stderr logs go to DIR/p<i>_<name>.stderr.log (default logs)
  --sandbox MODE        none | bwrap | docker      (default none — ONLY for trusted bots)
  --bind PATH           extra read-only path visible inside bwrap (e.g. /opt for node), repeatable
  --docker-image IMG    image for --sandbox docker (default codeconquest-runtime)
  --mem-mb N            memory limit per bot (default 512)
  --nproc N             extra processes/threads a bot may create (default 0; Java/Node need more)
  --pin-cpus a,b,...    pin bot i to CPU list[i] so bots can't steal each other's CPU
  --map-only            print the generated map and exit
  -q, --quiet           no per-match summary on stdout
)";
}

// Build the real argv for a bot, wrapped in the requested sandbox.
static vector<string> wrap_command(const Options& o, const BotSpec& b, int p, Limits& lim, BotProcess& proc) {
    if(o.sandbox == "none") return b.cmd;
    if(o.sandbox == "bwrap") {
        char self[PATH_MAX];
        ssize_t n = readlink("/proc/self/exe", self, sizeof self - 1);
        if(n <= 0) throw std::runtime_error("cannot locate engine binary");
        self[n] = 0;
        vector<string> a = {"bwrap", "--die-with-parent", "--new-session", "--unshare-all", "--cap-drop", "ALL",
                            "--hostname", "sandbox", "--ro-bind", "/usr", "/usr"};
        for(const char* d : {"/bin", "/sbin", "/lib", "/lib64", "/lib32", "/etc/alternatives", "/etc/ld.so.cache",
                             "/etc/localtime", "/etc/ssl/certs"})
            a.insert(a.end(), {"--ro-bind-try", d, d});
        for(auto& d : o.binds) a.insert(a.end(), {"--ro-bind", d, d});
        a.insert(a.end(), {"--proc", "/proc", "--dev", "/dev", "--size", "33554432", "--tmpfs", "/tmp",
                           "--ro-bind", b.dir, "/bot", "--ro-bind", self, "/.engine", "--chdir", "/bot",
                           "--", "/.engine", "--jail-exec", std::to_string(lim.nproc), "--"});
        a.insert(a.end(), b.cmd.begin(), b.cmd.end());
        lim.nproc_in_child = false;   // bwrap itself must fork; the jail helper applies it inside
        if(geteuid() == 0) lim.run_as_uid = 65534;   // root is exempt from RLIMIT_NPROC: run bots as nobody
        return a;
    }
    if(o.sandbox == "docker") {
        string name = "cc_" + std::to_string(getpid()) + "_" + std::to_string(p);
        vector<string> a = {"docker", "run", "-i", "--rm", "--name", name, "--network", "none", "--read-only",
                            "--tmpfs", "/tmp:rw,size=32m", "--pids-limit", std::to_string(std::max(0L, lim.nproc) + 8),
                            "--memory", std::to_string(o.mem_mb) + "m", "--memory-swap", std::to_string(o.mem_mb) + "m",
                            "--cpus", "1", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                            "--user", "65534:65534", "-v", b.dir + ":/bot:ro", "-w", "/bot",
                            "-e", "PYTHONUNBUFFERED=1", "-e", "HOME=/tmp"};
        if(lim.cpu_core >= 0) a.insert(a.end(), {"--cpuset-cpus", std::to_string(lim.cpu_core)});
        a.push_back(o.docker_image);
        a.insert(a.end(), b.cmd.begin(), b.cmd.end());
        // the limits are enforced by docker; the docker CLI itself (Go) needs threads and address space
        lim.as_mb = 0; lim.nproc = -1; lim.cpu_s = 0; lim.cpu_core = -1;
        proc.set_docker_cleanup(name);
        return a;
    }
    throw std::runtime_error("unknown sandbox mode '" + o.sandbox + "'");
}

int main(int argc, char** argv) {
    // Internal helper, runs *inside* the bwrap sandbox: apply RLIMIT_NPROC, then become the bot.
    if(argc >= 5 && string(argv[1]) == "--jail-exec" && string(argv[3]) == "--") {
        long n = atol(argv[2]);
        if(n >= 0) { struct rlimit r = {rlim_t(n), rlim_t(n)}; if(setrlimit(RLIMIT_NPROC, &r)) { perror("setrlimit"); _exit(127); } }
        execvp(argv[4], argv + 4);
        fprintf(stderr, "engine: cannot exec %s: %s\n", argv[4], strerror(errno));
        _exit(127);
    }
    signal(SIGPIPE, SIG_IGN);

    Options o;
    Config cfg;
    vector<string> bot_dirs;
    try {
        for(int i = 1; i < argc; ++i) {
            string a = argv[i];
            auto val = [&]() -> string { if(i + 1 >= argc) throw std::runtime_error(a + " needs a value"); return argv[++i]; };
            if(a == "-h" || a == "--help") { usage(); return 0; }
            else if(a == "-s" || a == "--seed") o.seed = std::stoull(val());
            else if(a == "--width") cfg.width = std::stoi(val());
            else if(a == "--height") cfg.height = std::stoi(val());
            else if(a == "--turns") cfg.max_turns = std::stoi(val());
            else if(a == "--set") cfg.set(val());
            else if(a == "--replay") o.replay = val();
            else if(a == "--results") o.results = val();
            else if(a == "--logs") o.logs = val();
            else if(a == "--sandbox") o.sandbox = val();
            else if(a == "--bind") o.binds.push_back(val());
            else if(a == "--docker-image") o.docker_image = val();
            else if(a == "--mem-mb") o.mem_mb = std::stol(val());
            else if(a == "--nproc") o.nproc = std::stol(val());
            else if(a == "--pin-cpus") { std::stringstream ss(val()); string t; while(std::getline(ss, t, ',')) o.pin.push_back(std::stoi(t)); }
            else if(a == "--map-only") o.map_only = true;
            else if(a == "-q" || a == "--quiet") o.quiet = true;
            else if(!a.empty() && a[0] == '-') throw std::runtime_error("unknown option " + a);
            else bot_dirs.push_back(a);
        }
        cfg.validate();
    } catch(std::exception& e) { std::cerr << "error: " << e.what() << "\n\n"; usage(); return 2; }

    int P = o.map_only ? std::max<int>(2, bot_dirs.size()) : (int)bot_dirs.size();
    if(P == 0) { usage(); return 2; }

    std::unique_ptr<Game> g;
    try { g = std::make_unique<Game>(cfg, P, o.seed); }
    catch(std::exception& e) { std::cerr << "error: " << e.what() << "\n"; return 2; }
    if(o.map_only) { std::cout << g->ascii_map(); return 0; }

    vector<BotSpec> specs;
    try { for(auto& d : bot_dirs) specs.push_back(load_bot(d)); }
    catch(std::exception& e) { std::cerr << "error: " << e.what() << "\n"; return 2; }
    for(int p = 0; p < P; ++p) g->pl[p].name = specs[p].name;

    if(geteuid() == 0 && o.sandbox == "none")
        std::cerr << "warning: running bots as root with no sandbox. Fine for your own bots, never for submissions.\n";
    if(geteuid() == 0 && o.sandbox == "bwrap")
        std::cerr << "note: engine is root, so bots are dropped to uid 65534 (nobody); bot dirs must be world-readable.\n";
    mkdir(o.logs.c_str(), 0755);

    // ---- spawn
    vector<std::unique_ptr<BotProcess>> bots;
    for(int p = 0; p < P; ++p) {
        bots.push_back(std::make_unique<BotProcess>());
        Limits lim;
        lim.as_mb = o.mem_mb;
        lim.nproc = o.nproc;
        lim.cpu_s = (cfg.init_ms + (long)cfg.max_turns * cfg.turn_ms) / 1000 + 5;   // whole-game CPU budget
        lim.cpu_core = p < (int)o.pin.size() ? o.pin[p] : -1;
        string log = o.logs + "/p" + std::to_string(p) + "_" + specs[p].name + ".stderr.log";
        string err;
        try {
            auto argvv = wrap_command(o, specs[p], p, lim, *bots[p]);
            err = bots[p]->spawn(argvv, specs[p].dir, log, lim);
        } catch(std::exception& e) { err = e.what(); }
        if(!err.empty()) g->eliminate(p, "failed to start: " + err);
    }

    // Wait for one answer line from every bot in `want`. Each bot's clock started when its
    // frame was written (start[p]), so a bot that stops reading can't eat into anyone else's time.
    auto collect = [&](vector<char>& want, const vector<long long>& start, int budget_ms, vector<string>& got, bool need_turn_tag) {
        auto drain = [&](int p) {
            string line;
            while(want[p] && bots[p]->pop_line(line)) {
                if(!need_turn_tag) { got[p] = line; want[p] = 0; break; }
                // expected "<turn>;cmd;cmd..." — skip stale answers from turns we already timed out
                size_t semi = line.find(';');
                string head = line.substr(0, semi);
                char* end = nullptr;
                long t = strtol(head.c_str(), &end, 10);
                bool numeric = !head.empty() && end && *end == 0;
                if(numeric && t == g->turn) {
                    got[p] = semi == string::npos ? "" : line.substr(semi + 1); want[p] = 0;
                    int ms = int(now_ms() - start[p]);
                    auto& q = g->pl[p]; q.answers++; q.think_ms_total += ms; q.think_ms_max = std::max(q.think_ms_max, ms);
                }
                else if(numeric && t < g->turn) { /* late answer to a turn that already timed out: drop */ }
                else g->pl[p].warn("ignored stdout line (print debug output to stderr!): " + one_line(line, 60));
            }
        };
        while(true) {
            vector<pollfd> fds; vector<int> who;
            long long left = LLONG_MAX, now = now_ms();
            for(int p = 0; p < P; ++p) {
                if(!want[p]) continue;
                drain(p);
                if(!want[p] || now >= start[p] + budget_ms) continue;   // answered, or out of time
                fds.push_back({bots[p]->out_fd(), POLLIN, 0}); who.push_back(p);
                left = std::min(left, start[p] + budget_ms - now);
            }
            if(fds.empty()) return;
            int pr = poll(fds.data(), fds.size(), int(std::max(1LL, left)));
            if(pr < 0 && errno != EINTR) return;
            for(size_t k = 0; k < fds.size(); ++k) {
                if(!fds[k].revents) continue;
                int p = who[k];
                IO r = bots[p]->fill();
                if(r == IO::OK) continue;
                if(r == IO::CLOSED) drain(p);   // it may have answered just before exiting
                g->eliminate(p, string("bot ") + io_str(r));
                bots[p]->terminate(0);
                want[p] = 0;
            }
        }
    };

    // ---- init handshake
    {
        vector<char> want(P, 0);
        vector<string> got(P);
        vector<long long> start(P, 0);
        for(int p = 0; p < P; ++p) {
            if(g->pl[p].eliminated) continue;
            start[p] = now_ms();
            if(bots[p]->send(g->init_text(p), cfg.init_ms) != IO::OK) { g->eliminate(p, "did not accept INIT"); bots[p]->terminate(0); continue; }
            want[p] = 1;
        }
        collect(want, start, cfg.init_ms, got, false);
        for(int p = 0; p < P; ++p)
            if(want[p]) { g->eliminate(p, "no READY within init_ms"); bots[p]->terminate(0); }
    }

    // ---- main loop
    auto game_over = [&] { return P >= 2 ? g->alive_players() <= 1 : g->alive_players() == 0; };
    while(g->turn < cfg.max_turns && !game_over()) {
        g->turn++;
        vector<char> want(P, 0);
        vector<string> got(P);
        vector<TurnInput> in(P);
        vector<long long> start(P, 0);
        for(int p = 0; p < P; ++p) {
            if(g->pl[p].eliminated) continue;
            string fr = g->frame(p);
            start[p] = now_ms();
            IO r = bots[p]->send(fr, cfg.turn_ms);
            if(r == IO::OK) { want[p] = 1; continue; }
            if(r == IO::TIMEOUT) { g->pl[p].timeouts++; if(++g->pl[p].strikes > cfg.max_strikes) { g->eliminate(p, "stopped reading input"); bots[p]->terminate(0); } }
            else { g->eliminate(p, string("bot ") + io_str(r)); bots[p]->terminate(0); }
        }
        collect(want, start, cfg.turn_ms, got, true);
        for(int p = 0; p < P; ++p) {
            if(g->pl[p].eliminated) continue;
            if(want[p]) {
                g->pl[p].timeouts++;
                if(++g->pl[p].strikes > cfg.max_strikes) { g->eliminate(p, "too many timeouts"); bots[p]->terminate(0); }
                else g->pl[p].warn("timed out on turn " + std::to_string(g->turn) + " (strike " + std::to_string(g->pl[p].strikes) +
                                   "/" + std::to_string(cfg.max_strikes) + "); your rovers idled");
                continue;
            }
            in[p] = g->parse_commands(p, got[p]);
        }
        g->step(in);
        g->record_turn();
    }

    for(auto& b : bots) b->terminate(200);

    // ---- outputs
    if(!o.replay.empty()) {
        std::ofstream f(o.replay);
        f << g->replay_json();
        if(!f) std::cerr << "warning: could not write replay " << o.replay << "\n";
    }
    if(!o.results.empty()) {
        std::ofstream f(o.results);
        f << g->result_json() << "\n";
    }
    if(!o.quiet) {
        auto rk = g->ranks();
        printf("Code Conquest  seed=%llu  %dx%d  turns=%d/%d\n", (unsigned long long)o.seed, g->W, g->H, g->turn, cfg.max_turns);
        vector<int> order(P); for(int p = 0; p < P; ++p) order[p] = p;
        std::sort(order.begin(), order.end(), [&](int a, int b) { return rk[a] < rk[b]; });
        for(int p : order) {
            auto& q = g->pl[p];
            printf("  #%d  p%d %-18s bank %6d  rovers %3d  mined %6lld  raided %5lld  kills %3d  lost %3d  timeouts %d  max %dms%s%s\n",
                   rk[p], p, q.name.c_str(), q.bank, g->rover_count(p), q.mined, q.raided, q.kills, q.lost, q.timeouts, q.think_ms_max,
                   q.eliminated ? "  ELIMINATED: " : "", q.eliminated ? q.elim_reason.c_str() : "");
        }
        if(!o.replay.empty()) printf("  replay: %s\n", o.replay.c_str());
    }
    return 0;
}
