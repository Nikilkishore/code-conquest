// process.hpp — spawning and talking to one bot process.
// Grown out of the team's host.cpp: same pipes / deadlines / bounded reads / hard kill,
// plus: working directory per bot, configurable limits, a sandbox wrapper (bwrap or
// docker), CPU pinning, and a non-blocking API so several bots can think at once.
#pragma once
#include <algorithm>
#include <cerrno>
#include <chrono>
#include <climits>
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <grp.h>
#include <poll.h>
#include <sched.h>
#include <string>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>
#include <vector>

static long long now_ms() {
    using namespace std::chrono;
    return duration_cast<milliseconds>(steady_clock::now().time_since_epoch()).count();
}

enum class IO { OK, TIMEOUT, CLOSED, TOO_LONG, ERR };
static const char* io_str(IO r) {
    switch(r) {
        case IO::OK: return "ok"; case IO::TIMEOUT: return "timeout";
        case IO::CLOSED: return "closed its output / crashed"; case IO::TOO_LONG: return "sent an oversized line";
        default: return "io error";
    }
}

// Resolve "python3" -> "/usr/bin/python3" in the parent with a fixed PATH, so the
// child can execve() with a minimal environment.
static std::string resolve_exe(const std::string& p) {
    static const char* SAFE_PATH = "/usr/local/bin:/usr/bin:/bin";
    if(p.find('/') != std::string::npos) {
        char buf[PATH_MAX];
        return realpath(p.c_str(), buf) ? std::string(buf) : p;
    }
    std::string path = SAFE_PATH;
    size_t start = 0;
    while(start <= path.size()) {
        size_t end = path.find(':', start);
        if(end == std::string::npos) end = path.size();
        std::string cand = path.substr(start, end - start) + "/" + p;
        if(access(cand.c_str(), X_OK) == 0) return cand;
        start = end + 1;
    }
    return p;
}

struct Limits {
    long as_mb = 512;        // address space; 0 = unlimited (must be 0 for docker client, JVM, node)
    long cpu_s = 120;        // total CPU seconds for the whole game (SIGXCPU then SIGKILL +1s)
    long fsize_mb = 16;      // largest file the bot may write (also caps its stderr log)
    long nproc = 0;          // processes/threads the bot may create; -1 = don't set
    bool nproc_in_child = true;  // false when a wrapper (bwrap) must fork first; it re-applies it
    int cpu_core = -1;       // pin to this core; -1 = no pinning
    int run_as_uid = -1;     // if the engine runs as root, drop the bot to this uid (e.g. 65534 = nobody)
};

class BotProcess {
    pid_t pid = -1;
    int to_child = -1, from_child = -1;
    std::string rbuf;
    std::string cleanup_cmd_name;   // docker container to `docker rm -f` on terminate
    static constexpr size_t MAX_LINE = 1 << 16;

    static void cfd(int& fd) { if(fd != -1) { close(fd); fd = -1; } }

public:
    BotProcess() = default;
    BotProcess(const BotProcess&) = delete;
    BotProcess& operator=(const BotProcess&) = delete;
    ~BotProcess() { terminate(0); }

    bool running() const { return pid > 0; }
    int out_fd() const { return from_child; }
    void set_docker_cleanup(const std::string& name) { cleanup_cmd_name = name; }

    // Returns "" on success, or an error string (including exec failure in the child).
    std::string spawn(const std::vector<std::string>& argv, const std::string& cwd,
                      const std::string& stderr_log, const Limits& lim) {
        if(argv.empty()) return "empty command";
        std::string exe = resolve_exe(argv[0]);

        int in_p[2], out_p[2], err_p[2];   // err_p: child reports exec errno; EOF == exec succeeded
        if(pipe2(in_p, O_CLOEXEC) || pipe2(out_p, O_CLOEXEC) || pipe2(err_p, O_CLOEXEC))
            return std::string("pipe: ") + strerror(errno);

        int logfd = open(stderr_log.c_str(), O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
        if(logfd < 0) return "open " + stderr_log + ": " + strerror(errno);

        // Build everything that allocates *before* fork.
        std::vector<char*> cargv;
        cargv.push_back(const_cast<char*>(exe.c_str()));
        for(size_t i = 1; i < argv.size(); ++i) cargv.push_back(const_cast<char*>(argv[i].c_str()));
        cargv.push_back(nullptr);
        // Minimal env: unbuffered Python, single-threaded BLAS, sane locale. No host secrets leak.
        const char* envp[] = {"PATH=/usr/local/bin:/usr/bin:/bin", "PYTHONUNBUFFERED=1",
                              "PYTHONDONTWRITEBYTECODE=1", "OPENBLAS_NUM_THREADS=1",
                              "OMP_NUM_THREADS=1", "MKL_NUM_THREADS=1", "LANG=C.UTF-8",
                              "HOME=/tmp", "TMPDIR=/tmp", nullptr};
        const char* cwd_c = cwd.empty() ? nullptr : cwd.c_str();

        fflush(stdout); fflush(stderr);
        pid_t parent = getpid();
        pid = fork();
        if(pid < 0) { std::string e = strerror(errno); close(logfd); pid = -1; return "fork: " + e; }

        if(pid == 0) {
            auto die = [&](int e) { (void)!write(err_p[1], &e, sizeof e); _exit(127); };
            setpgid(0, 0);                                   // own group -> kill(-pid) gets everything
            if(prctl(PR_SET_PDEATHSIG, SIGKILL) == -1) die(errno);
            if(getppid() != parent) _exit(127);              // engine already died before prctl
            if(prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) == -1) die(errno);
            if(dup2(in_p[0], 0) < 0 || dup2(out_p[1], 1) < 0 || dup2(logfd, 2) < 0) die(errno);
            if(cwd_c && chdir(cwd_c) != 0) die(errno);
            if(lim.cpu_core >= 0) {
                cpu_set_t set; CPU_ZERO(&set); CPU_SET(lim.cpu_core, &set);
                if(sched_setaffinity(0, sizeof set, &set) != 0) die(errno);
            }
            if(lim.run_as_uid >= 0) {
                gid_t gid = gid_t(lim.run_as_uid);
                if(setgroups(0, nullptr) || setgid(gid) || setuid(uid_t(lim.run_as_uid))) die(errno);
            }
            struct rlimit r;
            if(lim.nproc >= 0 && lim.nproc_in_child) {        // NOTE: not enforced for root!
                r = {rlim_t(lim.nproc), rlim_t(lim.nproc)}; if(setrlimit(RLIMIT_NPROC, &r)) die(errno);
            }
            if(lim.as_mb > 0) { r = {rlim_t(lim.as_mb) << 20, rlim_t(lim.as_mb) << 20}; if(setrlimit(RLIMIT_AS, &r)) die(errno); }
            if(lim.cpu_s > 0) { r = {rlim_t(lim.cpu_s), rlim_t(lim.cpu_s + 1)}; if(setrlimit(RLIMIT_CPU, &r)) die(errno); }
            if(lim.fsize_mb > 0) { r = {rlim_t(lim.fsize_mb) << 20, rlim_t(lim.fsize_mb) << 20}; if(setrlimit(RLIMIT_FSIZE, &r)) die(errno); }
            r = {0, 0}; if(setrlimit(RLIMIT_CORE, &r)) die(errno);

            execve(exe.c_str(), cargv.data(), const_cast<char**>(envp));
            die(errno);
        }

        close(in_p[0]); close(out_p[1]); close(err_p[1]); close(logfd);
        to_child = in_p[1]; from_child = out_p[0];
        fcntl(to_child, F_SETFL, O_NONBLOCK);
        fcntl(from_child, F_SETFL, O_NONBLOCK);

        int child_errno = 0;
        ssize_t n;
        do n = read(err_p[0], &child_errno, sizeof child_errno); while(n < 0 && errno == EINTR);
        close(err_p[0]);
        if(n > 0) { terminate(0); return "exec " + exe + ": " + strerror(child_errno); }
        return "";
    }

    IO send(const std::string& payload, int timeout_ms) {
        if(to_child < 0) return IO::CLOSED;
        size_t off = 0;
        long long deadline = now_ms() + timeout_ms;
        while(off < payload.size()) {
            ssize_t n = write(to_child, payload.data() + off, payload.size() - off);
            if(n > 0) { off += size_t(n); continue; }
            if(n < 0 && errno == EINTR) continue;
            if(n < 0 && errno == EPIPE) return IO::CLOSED;
            if(n < 0 && errno != EAGAIN) return IO::ERR;
            long long left = deadline - now_ms();
            if(left <= 0) return IO::TIMEOUT;   // child stopped reading and the pipe is full
            struct pollfd p{to_child, POLLOUT, 0};
            if(poll(&p, 1, int(left)) < 0 && errno != EINTR) return IO::ERR;
        }
        return IO::OK;
    }

    // Pop one complete line from the buffer (without '\n' / '\r'). false if none yet.
    bool pop_line(std::string& out) {
        size_t nl = rbuf.find('\n');
        if(nl == std::string::npos) return false;
        out.assign(rbuf, 0, nl);
        rbuf.erase(0, nl + 1);
        if(!out.empty() && out.back() == '\r') out.pop_back();
        return true;
    }

    // Read whatever is available right now (call after poll says POLLIN/POLLHUP).
    IO fill() {
        char buf[8192];
        while(true) {
            ssize_t n = read(from_child, buf, sizeof buf);
            if(n > 0) {
                rbuf.append(buf, size_t(n));
                if(rbuf.size() > MAX_LINE && rbuf.find('\n') == std::string::npos) return IO::TOO_LONG;
                if(rbuf.size() > 4 * MAX_LINE) return IO::TOO_LONG;   // flooding stdout
                continue;
            }
            if(n == 0) return IO::CLOSED;   // a trailing partial line is a protocol error, not a move
            if(errno == EINTR) continue;
            if(errno == EAGAIN) return IO::OK;
            return IO::ERR;
        }
    }

    // Blocking convenience: wait up to timeout_ms for one line.
    IO read_line(std::string& out, int timeout_ms) {
        long long deadline = now_ms() + timeout_ms;
        while(true) {
            if(pop_line(out)) return IO::OK;
            long long left = deadline - now_ms();
            if(left <= 0) return IO::TIMEOUT;
            struct pollfd p{from_child, POLLIN, 0};
            int pr = poll(&p, 1, int(left));
            if(pr < 0) { if(errno == EINTR) continue; return IO::ERR; }
            if(pr == 0) return IO::TIMEOUT;
            IO r = fill();
            if(r != IO::OK) { if(pop_line(out)) return IO::OK; return r; }
        }
    }

    // Close stdin, give the child grace_ms to exit by itself, then SIGKILL the whole group.
    int terminate(int grace_ms = 200) {
        cfd(to_child); cfd(from_child);
        if(pid <= 0) return -1;
        int status = 0;
        long long deadline = now_ms() + grace_ms;
        while(true) {
            pid_t r = waitpid(pid, &status, WNOHANG);
            if(r == pid) break;
            if(r < 0 && errno != EINTR) { status = -1; break; }
            if(now_ms() >= deadline) {
                kill(-pid, SIGKILL);
                while(waitpid(pid, &status, 0) < 0 && errno == EINTR) {}
                break;
            }
            usleep(5000);
        }
        kill(-pid, SIGKILL);   // reap anything left in the group
        pid = -1;
        if(!cleanup_cmd_name.empty()) {   // killing the docker CLI does not stop the container
            pid_t c = fork();
            if(c == 0) {
                int devnull = open("/dev/null", O_WRONLY);
                if(devnull >= 0) { dup2(devnull, 1); dup2(devnull, 2); }
                std::string docker = resolve_exe("docker");
                execl(docker.c_str(), "docker", "rm", "-f", cleanup_cmd_name.c_str(), (char*)nullptr);
                _exit(127);
            }
            if(c > 0) while(waitpid(c, nullptr, 0) < 0 && errno == EINTR) {}
            cleanup_cmd_name.clear();
        }
        return status;
    }
};
