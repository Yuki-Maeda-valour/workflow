/*
 * R4X-3 の偽のランナー(check_implement_agent_run.py が cc で組み、`codex` の名前で PATH に置く)。
 *
 * 起動の段(引数で分ける: help = `--help`・subhelp = `<命令> --help`・probe = `--sandbox read-only` を持つ・run = ほか)の
 * 台本 `<記録のフォルダ>/../act/<段>` を、上から 1 行ずつ行う。台本が無ければ、既定の動き(成功)をする。
 *
 * 起動のたびに、観測用の包み(observer.c)と同じ形の記録に、段・信号の扱い・グループ・セッション・始めの時刻を足して残す。
 * 印のファイルは、止め所のフォルダ(stopdir)に、`<自分の番号> <単調な時計のナノ秒>` の 1 行で書く。
 *   ready-<段>: 用意(信号の扱いと孫)が済んだ / term-<段>: 最初の TERM を受けた / bye-<段>: 終わる直前
 *   kids: 孫の `<形> <番号>`
 *
 * 台本の行(数はどれも 10 進。中身は 16 進):
 *   out <中身> / err <中身>          stdout・stderr へ 1 回の write で出す
 *   fill <fd> <回数> <中身>          決まった回数だけ繰り返して出す
 *   ignore <信号> / default <信号>   無視にする・既定に戻す
 *   onterm exit <値> / onterm stay   TERM を受けたら、その値で終わる・印だけ書いて走り続ける
 *   onterm die <信号>                TERM を受けたら、その信号で終わる
 *   onterm clean <ミリ秒>            TERM を受けたら、後始末の子(その時間で終わる)を 1 つ動かしてから、値 0 で終わる。子が
 *                                    TERM で止められたら `cleanup killed` を出し、killed-<段> の印に、子が生きた時間を書く
 *   onterm finish <ミリ秒>           上と同じだが、後始末の子は先に(別のグループで)作っておき、TERM を受けたら終わるように伝える
 *   grand <same|setpgid|setsid> <ignore|default> <秒>   孫を作る(用意が済むまで待つ)
 *   leave                            setsid する(グループの先頭なら失敗にする。道 1 のランナー用)
 *   sh <命令>                        /bin/sh で行う(ファイルを変える)
 *   ready                            用意の印を書く
 *   sleep <ミリ秒> / hold <秒>       待つ・待ち続ける(時間が来たら終了値 99。比較の後に残さないため)
 *   die <信号>                       その信号で終わる(既定の扱いに戻し、止めを外してから自分へ送る)
 *   exit <値>
 */
#define OBSERVER_LIBRARY
#include "../implement_agent_fixtures/observer.c"
#include <time.h>

static char stage[16];
static char term_path[PATH_MAX];
static volatile sig_atomic_t term_exit = -1;
static volatile sig_atomic_t term_seen = 0;
static long clean_ms = -1;
static pid_t worker = 0;      /* onterm finish: 先に作った後始末の子 */
static int worker_fd = -1;
static int term_die = 0;
static struct rlimit fsize_original;
static int fsize_known = 0;

static long long now_ns(void) {
    struct timespec at;
    clock_gettime(CLOCK_MONOTONIC, &at);
    return (long long)at.tv_sec * 1000000000LL + at.tv_nsec;
}

/* 印と記録を書く間だけ、RLIMIT_FSIZE の軟らかい上限を上げる。 */
static void raise_fsize(int raised) {
    if (!fsize_known) return;
    struct rlimit limit = fsize_original;
    if (raised) limit.rlim_cur = limit.rlim_max;
    setrlimit(RLIMIT_FSIZE, &limit);
}

/* 印を 1 つの rename で現す(読み手が、途中の中身を見ない)。 */
static void mark_at(const char *kind, long long value) {
    char path[PATH_MAX], made[PATH_MAX], text[96];
    snprintf(path, sizeof path, "%s/%s-%s", conf_stopdir, kind, stage);
    snprintf(made, sizeof made, "%s.%ld", path, (long)getpid());
    raise_fsize(1);
    int fd = open(made, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
    if (fd < 0) fail("mark");
    int n = snprintf(text, sizeof text, "%ld %lld\n", (long)getpid(), value);
    put(fd, text, (size_t)n);
    close(fd);
    if (rename(made, path) != 0) fail("mark rename");
    raise_fsize(0);
}

static void mark(const char *kind) { mark_at(kind, now_ns()); }

/* 信号の中で使える呼出しだけで、最初の TERM の時刻を書く。 */
static void on_term(int number) {
    (void)number;
    int saved = errno;
    if (!term_seen) {
        term_seen = 1;
        char text[64];
        long long value = now_ns();
        int at = sizeof text;
        text[--at] = '\n';
        do {
            text[--at] = (char)('0' + value % 10);
            value /= 10;
        } while (value);
        text[--at] = ' ';
        long pid = (long)getpid();
        do {
            text[--at] = (char)('0' + pid % 10);
            pid /= 10;
        } while (pid);
        raise_fsize(1);
        int fd = open(term_path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
        if (fd >= 0) {
            ssize_t ignored = write(fd, text + at, sizeof text - (size_t)at);
            (void)ignored;
            close(fd);
        }
        raise_fsize(0);
    }
    errno = saved;
}

static void leave_with(int status) {
    mark("bye");
    _exit(status);
}

static void emit(int fd, const char *data, size_t n);

/* 後始末の子を先に作る。伝えられてから、その時間で終わる(ランナーが先に消えても、パイプが閉じて終わる)。 */
static void make_worker(long ms) {
    int gate[2];
    if (pipe(gate) != 0) fail("pipe");
    worker = fork();
    if (worker < 0) fail("fork");
    if (worker == 0) {
        close(gate[1]);
        setpgid(0, 0);
        signal(SIGTERM, SIG_DFL);
        char byte;
        while (read(gate[0], &byte, 1) < 0 && errno == EINTR) {
        }
        struct timespec part = {ms / 1000, ms % 1000 * 1000000L};
        nanosleep(&part, NULL);
        _exit(0);
    }
    setpgid(worker, worker);
    close(gate[0]);
    worker_fd = gate[1];
}

/* TERM の罠の中で短い外部の命令を動かすランナーの代わり。 */
static void clean_up(void) {
    long ms = clean_ms;
    clean_ms = -1;
    long long started = now_ns();
    pid_t pid = worker > 0 ? worker : fork();
    if (pid < 0) fail("fork");
    if (worker > 0) {
        close(worker_fd);
    } else if (pid == 0) {
        signal(SIGTERM, SIG_DFL);
        struct timespec part = {ms / 1000, ms % 1000 * 1000000L};
        nanosleep(&part, NULL);
        _exit(0);
    }
    int status = 0;
    while (waitpid(pid, &status, 0) < 0 && errno == EINTR) {
    }
    if (WIFSIGNALED(status)) {
        mark_at("killed", now_ns() - started);
        emit(1, "cleanup killed\n", 15);
    } else {
        emit(1, "cleanup done\n", 13);
    }
    leave_with(0);
}

/* 短い区切りで待つ(信号の印を見た直後に届いた TERM も、次の区切りで見る)。 */
static void die_by(int number) {
    mark("bye");
    signal(number, SIG_DFL);
    sigset_t set;
    sigemptyset(&set);
    sigaddset(&set, number);
    sigprocmask(SIG_UNBLOCK, &set, NULL);
    kill(getpid(), number);
    for (;;) pause();
}

static void wait_ms(long long ms) {
    long long until = now_ns() + ms * 1000000LL;
    for (;;) {
        if (term_seen && clean_ms >= 0) clean_up();
        if (term_seen && term_die > 0) die_by(term_die);
        if (term_seen && term_exit >= 0) leave_with(term_exit);
        long long left = until - now_ns();
        if (left <= 0) return;
        struct timespec part = {0, left < 20000000LL ? (long)left : 20000000L};
        nanosleep(&part, NULL);
    }
}

static int digit(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    errno = EINVAL;
    fail("hex");
    return 0;
}

static size_t unhex(const char *text, char *out) {
    size_t n = 0;
    for (; text[0] && text[1]; text += 2) out[n++] = (char)(digit(text[0]) << 4 | digit(text[1]));
    return n;
}

/* 1 回の write で出す(出し切れなければ続ける。書けなければ、そこでやめる)。 */
static void emit(int fd, const char *data, size_t n) {
    while (n) {
        ssize_t w = write(fd, data, n);
        if (w < 0 && errno == EINTR) continue;
        if (w <= 0) return;
        data += w;
        n -= (size_t)w;
    }
}

static void grand(const char *mode, int ignore, long seconds) {
    int gate[2];
    if (pipe(gate) != 0) fail("pipe");
    pid_t pid = fork();
    if (pid < 0) fail("fork");
    if (pid == 0) {
        close(gate[0]);
        if (strcmp(mode, "setpgid") == 0 && setpgid(0, 0) != 0) fail("setpgid");
        if (strcmp(mode, "setsid") == 0 && setsid() < 0) fail("setsid");
        signal(SIGTERM, ignore ? SIG_IGN : SIG_DFL);
        raise_fsize(1);
        char path[PATH_MAX], text[96];
        snprintf(path, sizeof path, "%s/kids", conf_stopdir);
        int fd = open(path, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0600);
        if (fd < 0) fail("kids");
        int n = snprintf(text, sizeof text, "%s %ld\n", mode, (long)getpid());
        put(fd, text, (size_t)n);
        close(fd);
        put(gate[1], "x", 1);
        close(gate[1]);
        long long until = now_ns() + seconds * 1000000000LL;
        while (now_ns() < until) {
            struct timespec part = {0, 50000000L};
            nanosleep(&part, NULL);
        }
        _exit(0);
    }
    close(gate[1]);
    char byte;
    while (read(gate[0], &byte, 1) < 0 && errno == EINTR) {
    }
    close(gate[0]);
}

static void act(char *line) {
    char *rest = strchr(line, ' ');
    if (rest) *rest++ = '\0';
    else rest = line + strlen(line);
    if (strcmp(line, "out") == 0 || strcmp(line, "err") == 0) {
        char *data = malloc(strlen(rest) / 2 + 1);
        if (!data) fail("malloc");
        size_t n = unhex(rest, data);
        emit(line[0] == 'o' ? 1 : 2, data, n);
        free(data);
    } else if (strcmp(line, "fill") == 0) {
        int fd = (int)strtol(rest, &rest, 10);
        long count = strtol(rest, &rest, 10);
        while (*rest == ' ') rest++;
        char unit[4096];
        size_t n = unhex(rest, unit);
        char *data = malloc(n * (size_t)count + 1);
        if (!data) fail("malloc");
        for (long i = 0; i < count; i++) memcpy(data + (size_t)i * n, unit, n);
        emit(fd, data, n * (size_t)count);
        free(data);
    } else if (strcmp(line, "ignore") == 0) {
        signal(atoi(rest), SIG_IGN);
    } else if (strcmp(line, "default") == 0) {
        signal(atoi(rest), SIG_DFL);
    } else if (strcmp(line, "onterm") == 0) {
        term_exit = strncmp(rest, "exit ", 5) == 0 ? atoi(rest + 5) : -1;
        term_die = strncmp(rest, "die ", 4) == 0 ? atoi(rest + 4) : 0;
        clean_ms = strncmp(rest, "clean ", 6) == 0 ? atol(rest + 6) : -1;
        if (strncmp(rest, "finish ", 7) == 0) {
            clean_ms = 0;
            make_worker(atol(rest + 7));
        }
        struct sigaction action;
        memset(&action, 0, sizeof action);
        action.sa_handler = on_term;
        sigemptyset(&action.sa_mask);
        if (sigaction(SIGTERM, &action, NULL) != 0) fail("sigaction");
    } else if (strcmp(line, "grand") == 0) {
        char mode[16], how[16];
        long seconds = 0;
        if (sscanf(rest, "%15s %15s %ld", mode, how, &seconds) != 3) fail("grand");
        grand(mode, strcmp(how, "ignore") == 0, seconds);
    } else if (strcmp(line, "leave") == 0) {
        if (setsid() < 0) fail("setsid");
    } else if (strcmp(line, "sh") == 0) {
        setenv("PATH", "/usr/bin:/bin", 1);
        unsetenv("LC_ALL");
        if (system(rest) != 0) fail("sh");
    } else if (strcmp(line, "ready") == 0) {
        mark("ready");
    } else if (strcmp(line, "sleep") == 0) {
        wait_ms(atoll(rest));
    } else if (strcmp(line, "hold") == 0) {
        wait_ms(atoll(rest) * 1000);
        leave_with(99);
    } else if (strcmp(line, "die") == 0) {
        die_by(atoi(rest));
    } else if (strcmp(line, "exit") == 0) {
        leave_with(atoi(rest));
    } else {
        errno = EINVAL;
        fail(line);
    }
}

static const char *stage_of(int argc, char **argv) {
    if (argc == 2 && strcmp(argv[1], "--help") == 0) return "help";
    if (argc == 3 && strcmp(argv[2], "--help") == 0) return "subhelp";
    for (int i = 1; i + 1 < argc; i++)
        if (strcmp(argv[i], "--sandbox") == 0 && strcmp(argv[i + 1], "read-only") == 0) return "probe";
    return "run";
}

/* 信号の扱いを名前で残す(番号は OS で違う)。 */
static void record_signals(int fd) {
    static const struct {
        int number;
        const char *name;
    } names[] = {{SIGHUP, "HUP"},   {SIGINT, "INT"},   {SIGQUIT, "QUIT"}, {SIGPIPE, "PIPE"}, {SIGALRM, "ALRM"},
                 {SIGTERM, "TERM"}, {SIGUSR1, "USR1"}, {SIGUSR2, "USR2"}, {SIGCHLD, "CHLD"}, {SIGTSTP, "TSTP"},
                 {SIGTTIN, "TTIN"}, {SIGTTOU, "TTOU"}, {SIGXFSZ, "XFSZ"}, {SIGXCPU, "XCPU"}, {SIGCONT, "CONT"},
                 {SIGWINCH, "WINCH"}};
    char text[512] = "sigs";
    sigset_t mask;
    sigemptyset(&mask);
    sigprocmask(SIG_BLOCK, NULL, &mask);
    for (size_t i = 0; i < sizeof names / sizeof *names; i++) {
        struct sigaction old;
        if (sigaction(names[i].number, NULL, &old) != 0) continue;
        int blocked = sigismember(&mask, names[i].number) == 1;
        if (old.sa_handler != SIG_IGN && !blocked) continue;
        strcat(text, old.sa_handler == SIG_IGN ? " ignored:" : " blocked:");
        strcat(text, names[i].name);
    }
    strcat(text, "\n");
    put_str(fd, text);
}

int main(int argc, char **argv) {
    fsize_known = getrlimit(RLIMIT_FSIZE, &fsize_original) == 0;
    raise_fsize(1);
    read_conf("codex");
    int fd = -1;
    int count = open_record("codex", &fd);
    char path[PATH_MAX];
    snprintf(stage, sizeof stage, "%s", stage_of(argc, argv));
    snprintf(term_path, sizeof term_path, "%s/term-%s", conf_stopdir, stage);
    put_field(fd, "point", stage, strlen(stage));
    record_args_env(fd, argc, argv);
    record(fd);
    record_signals(fd);
    char text[128];
    int n = snprintf(text, sizeof text, "pgid %ld\nsid %ld\nat %lld\nindex %d\n", (long)getpgid(0), (long)getsid(0),
                     now_ns(), count);
    put(fd, text, (size_t)n);
    close(fd);
    snprintf(path, sizeof path, "%s/../act/%s", conf_log, stage);
    FILE *file = fopen(path, "re");
    raise_fsize(0);
    if (!file) {
        if (strcmp(stage, "help") == 0) emit(1, "usage --sandbox <workspace-write>\n", 34);
        else if (strcmp(stage, "subhelp") == 0) emit(1, "sub\n", 4);
        else if (strcmp(stage, "probe") == 0) {
            emit(1, "pong\n", 5);
            emit(2, "model: m-1\n", 11);
        } else {
            emit(1, "RAW\n", 4);
            emit(2, "ERRTXT\n", 7);
        }
        leave_with(0);
    }
    char *line = NULL;
    size_t capacity = 0;
    ssize_t length;
    while ((length = getline(&line, &capacity, file)) > 0) {
        if (line[length - 1] == '\n') line[length - 1] = '\0';
        act(line);
        if (term_seen && term_exit >= 0) leave_with(term_exit);
    }
    leave_with(0);
    return 0;
}
