/* R4D-2b(#541)の探り役。比較器 check_diagnostic_supervise.py が C コンパイラで組み、4 つの役で使う。
 *
 *   probe launch [--env <ファイル>] [--ignore <信号>] [--block <信号>] [--fsize <上限>] [--fd <番号>] -- <引数…>
 *       指定した環境(NUL 区切りの項目を、並びも重複も `=` の無い項目もそのまま)・信号の扱い・fd にして、
 *       残りの引数で execve する。比較の駆動役は、必ずこの役を通して起動する。
 *   probe child <動作> [<値>] …
 *       監督される子。動作を並びの順に行う(下の run_child)。
 *       `out-until-closed`・`err-until-closed` は、`out`・`err` と同じ中身を書き、読み口が閉じられていたら次の動作へ進む。
 *   probe -I -B <役> <stdout か stderr>
 *       書く役の代わり。旧版が起動する引数の並びと同じ形で受ける。
 *       <役> は `drain:<終了値>`(読み切ってから終わる)・`noread:<終了値>`(読まずに終わる)・
 *       `state`(読み切ってから、起動された時の状態を送出先へ書いて 0 で終わる)。
 *   <フォルダ>/grep <引数…>
 *       grep の代わり(この名前のコピーで起動されたとき)。状態を `<フォルダ>/grep.log` に 1 行足して答える。
 *
 * 失敗は、標準エラーに 1 行出して終了値 99 で終わる。
 */
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

extern char **environ;

static void die(const char *what) {
    fprintf(stderr, "r4d2b_probe: %s: %s\n", what, strerror(errno));
    _exit(99);
}

static long number(const char *text) {
    char *end;
    long value = strtol(text, &end, 10);
    if (*text == '\0' || *end != '\0') {
        errno = EINVAL;
        die(text);
    }
    return value;
}

/* 全部を書けたら 0。失敗したら -1(理由は errno)。 */
static int try_write_all(int fd, const unsigned char *data, size_t size) {
    while (size > 0) {
        ssize_t count = write(fd, data, size);
        if (count < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        data += count;
        size -= (size_t)count;
    }
    return 0;
}

static void write_all(int fd, const unsigned char *data, size_t size) {
    if (try_write_all(fd, data, size) != 0) die("write");
}

/* 比較器と駆動役と同じ並びの中身。until_closed が真なら、読み口が閉じられた(EPIPE)ときだけ、書くのをやめて戻る。 */
static void write_pattern(int fd, long size, int until_closed) {
    unsigned char block[251 * 16];
    for (size_t i = 0; i < sizeof block; i++) block[i] = (unsigned char)(i % 251);
    while (size > 0) {
        size_t part = size < (long)sizeof block ? (size_t)size : sizeof block;
        if (try_write_all(fd, block, part) != 0) {
            if (until_closed && errno == EPIPE) return;
            die("write");
        }
        size -= (long)part;
    }
}

/* 標準入力を終わりまで読む。copy が真なら標準出力へ写す。 */
static void drain(int copy) {
    static unsigned char buffer[65536];
    for (;;) {
        ssize_t count = read(0, buffer, sizeof buffer);
        if (count < 0) {
            if (errno == EINTR) continue;
            die("read");
        }
        if (count == 0) return;
        if (copy) write_all(1, buffer, (size_t)count);
    }
}

static void set_disposition(int sig, void (*handler)(int)) {
    struct sigaction action;
    memset(&action, 0, sizeof action);
    action.sa_handler = handler;
    if (sigaction(sig, &action, NULL) != 0) die("sigaction");
}

/* 読み口が閉じられていても SIGPIPE で終わらずに書く。SIGPIPE の扱いは、書く間だけ変える。 */
static void write_until_closed(int fd, long size) {
    struct sigaction before;
    if (sigaction(SIGPIPE, NULL, &before) != 0) die("sigaction");
    set_disposition(SIGPIPE, SIG_IGN);
    write_pattern(fd, size, 1);
    if (sigaction(SIGPIPE, &before, NULL) != 0) die("sigaction");
}

/* ---------------------------------------------------------------- launch */

static char **read_environment(const char *path) {
    FILE *stream = fopen(path, "rb");
    if (!stream) die(path);
    size_t size = 0, room = 65536;
    char *data = malloc(room + 1);
    if (!data) die("malloc");
    for (;;) {
        size_t count = fread(data + size, 1, room - size, stream);
        size += count;
        if (count == 0) break;
        if (size == room) {
            room *= 2;
            data = realloc(data, room + 1);
            if (!data) die("realloc");
        }
    }
    fclose(stream);
    size_t items = 0;
    for (size_t i = 0; i < size; i++) items += data[i] == '\0';
    char **list = calloc(items + 1, sizeof *list);
    if (!list) die("calloc");
    char *cursor = data;
    for (size_t i = 0; i < items; i++) {
        list[i] = cursor;
        cursor += strlen(cursor) + 1;
    }
    return list;
}

static int launch(int argc, char **argv) {
    char **env = environ;
    int i = 2;
    /* 呼出し側から受け継いだ扱いと mask(nohup の SIGHUP の無視など)に左右されないよう、既定から始める。
     * 変えられない信号(SIGKILL・SIGSTOP と、C のライブラリが使う番号)は EINVAL になるので飛ばす。 */
    struct sigaction action;
    memset(&action, 0, sizeof action);
    action.sa_handler = SIG_DFL;
    for (int sig = 1; sig < NSIG; sig++)
        if (sigaction(sig, &action, NULL) != 0 && errno != EINVAL) die("sigaction");
    sigset_t none;
    sigemptyset(&none);
    if (sigprocmask(SIG_SETMASK, &none, NULL) != 0) die("sigprocmask");
    for (; i + 1 < argc && strcmp(argv[i], "--") != 0; i += 2) {
        const char *value = argv[i + 1];
        if (!strcmp(argv[i], "--env")) {
            env = read_environment(value);
        } else if (!strcmp(argv[i], "--ignore")) {
            set_disposition((int)number(value), SIG_IGN);
        } else if (!strcmp(argv[i], "--block")) {
            sigset_t set;
            sigemptyset(&set);
            sigaddset(&set, (int)number(value));
            if (sigprocmask(SIG_BLOCK, &set, NULL) != 0) die("sigprocmask");
        } else if (!strcmp(argv[i], "--fsize")) {
            struct rlimit limit;
            if (getrlimit(RLIMIT_FSIZE, &limit) != 0) die("getrlimit");
            limit.rlim_cur = (rlim_t)number(value);
            if (setrlimit(RLIMIT_FSIZE, &limit) != 0) die("setrlimit");
        } else if (!strcmp(argv[i], "--fd")) {
            int fd = open("/dev/null", O_RDONLY), want = (int)number(value);
            if (fd < 0 || dup2(fd, want) < 0) die("dup2");
            if (fd != want) close(fd);
        } else {
            errno = EINVAL;
            die(argv[i]);
        }
    }
    if (i + 1 >= argc || strcmp(argv[i], "--") != 0) {
        errno = EINVAL;
        die("launch");
    }
    execve(argv[i + 1], argv + i + 1, env);
    die(argv[i + 1]);
    return 99;
}

/* ---------------------------------------------------------------- 状態 */

/* 状態を組み立てる先。fd を増やさずに調べるため、記憶域の上で 1 行を作ってから書く。 */
static FILE *out;

static void put_hex(const char *text) {
    fputc('"', out);
    for (; *text; text++) fprintf(out, "%02x", (unsigned char)*text);
    fputc('"', out);
}

static void put_list(const char *name, char **items) {
    fprintf(out, "\"%s\":[", name);
    for (int i = 0; items[i]; i++) {
        if (i) fputc(',', out);
        put_hex(items[i]);
    }
    fprintf(out, "],");
}

/* 起動された時の状態を 1 行の JSON にする。長さを *size に入れて返す。 */
static char *state_line(char **argv, size_t *size) {
    char *line = NULL;
    out = open_memstream(&line, size);
    if (!out) die("open_memstream");
    static char cwd[65536];
    struct stat info;
    sigset_t mask;
    int comma = 0;
    fprintf(out, "{");
    put_list("argv", argv);
    put_list("env", environ);
    fprintf(out, "\"cwd\":");
    if (getcwd(cwd, sizeof cwd)) put_hex(cwd);
    else fprintf(out, "null");
    fprintf(out, ",\"fds\":[");
    for (int fd = 0; fd < 1024; fd++) {
        if (fcntl(fd, F_GETFD) < 0) continue;
        fprintf(out, "%s%d", comma++ ? "," : "", fd);
    }
    fprintf(out, "],\"stdio\":[");
    for (int fd = 0; fd < 3; fd++) {
        const char *kind = "closed";
        if (fstat(fd, &info) == 0)
            kind = S_ISFIFO(info.st_mode) || S_ISSOCK(info.st_mode) ? "pipe" : "other";
        int flags = fcntl(fd, F_GETFL);
        fprintf(out, "%s\"%s:%d:%d\"", fd ? "," : "", kind, flags & O_ACCMODE, (flags & O_NONBLOCK) != 0);
    }
    fprintf(out, "],\"handlers\":[");
    for (int sig = 1; sig < NSIG; sig++) {
        struct sigaction action;
        const char *kind = "none";
        if (sigaction(sig, NULL, &action) == 0)
            kind = action.sa_handler == SIG_DFL ? "default" : action.sa_handler == SIG_IGN ? "ignore" : "handler";
        fprintf(out, "%s\"%s\"", sig > 1 ? "," : "", kind);
    }
    fprintf(out, "],\"mask\":[");
    comma = 0;
    if (sigprocmask(SIG_BLOCK, NULL, &mask) != 0) die("sigprocmask");
    for (int sig = 1; sig < NSIG; sig++)
        if (sigismember(&mask, sig) == 1) fprintf(out, "%s%d", comma++ ? "," : "", sig);
    fprintf(out, "],\"same_group\":%s", getpgrp() == getpgid(getppid()) ? "true" : "false");
    fprintf(out, ",\"same_session\":%s", getsid(0) == getsid(getppid()) ? "true" : "false");
    mode_t mode = umask(0);
    umask(mode);
    fprintf(out, ",\"umask\":%d}\n", (int)mode);
    if (fclose(out) != 0) die("state");
    return line;
}

static void put_state(int fd, char **argv) {
    size_t size;
    char *line = state_line(argv, &size);
    write_all(fd, (const unsigned char *)line, size);
}

/* grep の代わり。起動された時の状態を、自分の隣の `grep.log` に 1 行足してから、GNU の grep らしく答える。 */
static int run_grep(char **argv) {
    static const char version[] = "grep (GNU grep) 3.7\n";
    char path[4096];
    size_t size;
    char *line = state_line(argv, &size);
    if (snprintf(path, sizeof path, "%s.log", argv[0]) >= (int)sizeof path) die("path");
    int fd = open(path, O_CREAT | O_APPEND | O_WRONLY, 0600);
    if (fd < 0) die(path);
    write_all(fd, (const unsigned char *)line, size);
    close(fd);
    if (argv[1] && !strcmp(argv[1], "--version")) {
        write_all(1, (const unsigned char *)version, sizeof version - 1);
        return 0;
    }
    return 1;
}

/* ---------------------------------------------------------------- child */

static int run_child(int argc, char **argv) {
    for (int i = 2; i < argc; i++) {
        const char *action = argv[i];
        if (!strcmp(action, "state")) {
            put_state(1, argv);
            return 0;
        }
        if (!strcmp(action, "cat")) {
            drain(1);
            continue;
        }
        if (!strcmp(action, "drain")) {
            drain(0);
            continue;
        }
        if (!strcmp(action, "pause")) {
            for (;;) pause();
        }
        if (++i >= argc) {
            errno = EINVAL;
            die(action);
        }
        if (!strcmp(action, "out")) {
            write_pattern(1, number(argv[i]), 0);
        } else if (!strcmp(action, "err")) {
            write_pattern(2, number(argv[i]), 0);
        } else if (!strcmp(action, "out-until-closed")) {
            write_until_closed(1, number(argv[i]));
        } else if (!strcmp(action, "err-until-closed")) {
            write_until_closed(2, number(argv[i]));
        } else if (!strcmp(action, "close")) {
            close((int)number(argv[i]));
        } else if (!strcmp(action, "ignore")) {
            set_disposition((int)number(argv[i]), SIG_IGN);
        } else if (!strcmp(action, "sleep")) {
            long ms = number(argv[i]);
            struct timespec left = {ms / 1000, (ms % 1000) * 1000000};
            while (nanosleep(&left, &left) != 0 && errno == EINTR) {}
        } else if (!strcmp(action, "ready")) {
            int fd = open(argv[i], O_CREAT | O_WRONLY, 0600);
            if (fd < 0) die(argv[i]);
            close(fd);
        } else if (!strcmp(action, "kill")) {
            struct rlimit none = {0, 0};
            setrlimit(RLIMIT_CORE, &none);
            kill(getpid(), (int)number(argv[i]));
        } else if (!strcmp(action, "exit")) {
            _exit((int)number(argv[i]));
        } else {
            errno = EINVAL;
            die(action);
        }
    }
    return 0;
}

int main(int argc, char **argv) {
    const char *name = argc > 0 ? strrchr(argv[0], '/') : NULL;
    if (name && !strcmp(name, "/grep")) return run_grep(argv);
    if (argc > 2 && !strcmp(argv[1], "launch")) return launch(argc, argv);
    if (argc > 2 && !strcmp(argv[1], "child")) return run_child(argc, argv);
    if (argc == 5 && !strcmp(argv[1], "-I") && !strcmp(argv[2], "-B") &&
        (!strcmp(argv[4], "stdout") || !strcmp(argv[4], "stderr"))) {
        if (!strncmp(argv[3], "noread:", 7)) return (int)number(argv[3] + 7);
        if (!strncmp(argv[3], "drain:", 6)) {
            drain(0);
            return (int)number(argv[3] + 6);
        }
        if (!strcmp(argv[3], "state")) {
            drain(0);
            put_state(!strcmp(argv[4], "stderr") ? 2 : 1, argv);
            return 0;
        }
    }
    errno = EINVAL;
    die("使い方が違う");
    return 99;
}
