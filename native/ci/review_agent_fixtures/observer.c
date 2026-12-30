/*
 * R4X-4 の観測用の包み(check_review_agent.py が cc で組む。Linux と Mac)。
 *
 * PATH の先頭のフォルダに、旧版が使う道具の名前とランナーの名前(任意)で置く。起動されると、自分の実行ファイルの
 * フォルダの 1 つ上の conf(無ければ、その隣の obs/conf)を読み、起動の記録(地点・argv・environ・fd 0〜2 の種類・信号の
 * 扱いと止め・cwd・pid と ppid)を記録のフォルダに書く。
 *
 * - conf の行: `real.<名前>=<本物のパス>`・`log=<記録のフォルダ>`・`stop=<止める地点か none>`・`nth=<何回目>`・
 *   `stopdir=<印と FIFO のフォルダ>`・`prompt=<wc の標準入力の写し>`・`order.dirname=`・`order.basename=`(その道具の何番目の
 *   起動がどの地点か。`,` で区切る。最後の値は、後の起動にも使う)。
 * - 地点: 引数の無い cat(104 行)は schema-cat で、数えず、止めない。`<パス>` を渡された cat(817 行)は cat。
 *   cut(567 行)は bin-basename に数える(判定の区間の basename と、起動した順に 1 つの列で数える)。mkdir は argv の形で
 *   分ける(`-- <階層>` は pin-mkdir、`-p -- <置き場>` は outside-mkdir)。date は、記録の日時だけが date。dirname・basename は
 *   order の表。決まった形でなければ unknown。ほかは道具の名前。
 * - 止める地点(末尾の `-before` を外した名前で比べる。旧版の側は、どちらの地点でも本物を動かす前に止まる)の、決まった
 *   回数目なら、FIFO を O_RDWR で開いてから印(`stop-<地点>`)を書き、read(2) で 1 バイトの合図を待つ(合図を待つための
 *   子を作らない)。その後、本物を argv[0] のまま execve で起動する(環境は変えない)。Mac だけは、次の 2 つを替える
 *   (自己検査は OBSERVER_MAC を付けて組み、Linux でも確かめる)。
 *   - cut は LC_ALL=C にする。基準は GNU の cut(-c はバイトで切る)で、本物の Mac の cut は、UTF-8 では 60 字で切り、
 *     正しくないバイトで終了値 1 になるため(実測)。conf に `cut=real` があれば、替えない(差を測る口)。
 *   - 引数が `-d` だけの mktemp は、TMPDIR の下の雛形を渡す。Mac の mktemp は TMPDIR を見ずに /var/folders の下へ作る
 *     ため(実測)。替えないと、境界の旧版の一時フォルダが比較の根の外へ出て、確かめられない。
 * - wc: 標準入力を写しのファイルへ書き、同じバイト列を標準入力にして本物を起動する(組み立てた本文を比べるため)。
 * - conf に本物の無い名前は、ランナー(境界の後の最初の起動)。記録の名前は runner。印 `stop-boundary` を書いて待つ
 *   (比較器が旧版の bash と一緒に止める)。
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>
#ifdef __APPLE__
#include <mach-o/dyld.h>
#include <crt_externs.h>
#define environ (*_NSGetEnviron())
#else
extern char **environ;
#endif

static char conf_real[PATH_MAX];
static char conf_log[PATH_MAX];
static char conf_stop[64];
static char conf_stopdir[PATH_MAX];
static char conf_nth[16];
static char conf_order[512];
static char conf_prompt[PATH_MAX];
static char conf_cut[16];

#if defined(__APPLE__) && !defined(OBSERVER_MAC)
#define OBSERVER_MAC
#endif

static void fail(const char *what) {
    char text[512];
    int n = snprintf(text, sizeof text, "observer: %s: %s\n", what, strerror(errno));
    if (n > 0) {
        ssize_t ignored = write(2, text, (size_t)n);
        (void)ignored;
    }
    _exit(125);
}

static int exe_path(char *out, size_t size) {
#ifdef __APPLE__
    uint32_t length = (uint32_t)size;
    char raw[PATH_MAX];
    uint32_t raw_length = sizeof raw;
    if (_NSGetExecutablePath(raw, &raw_length) != 0) return -1;
    (void)length;
    if (strlen(raw) + 1 > size) return -1;
    strcpy(out, raw);
    return 0;
#else
    ssize_t n = readlink("/proc/self/exe", out, size - 1);
    if (n < 0) return -1;
    out[n] = '\0';
    return 0;
#endif
}

static void read_conf(const char *tool) {
    char exe[PATH_MAX];
    if (exe_path(exe, sizeof exe) != 0) fail("exe");
    char *slash = strrchr(exe, '/');
    if (!slash) fail("exe slash");
    *slash = '\0';
    slash = strrchr(exe, '/');
    if (!slash) fail("exe parent");
    *slash = '\0';
    char path[PATH_MAX];
    snprintf(path, sizeof path, "%s/conf", exe);
    FILE *conf = fopen(path, "r");
    if (!conf) {
        snprintf(path, sizeof path, "%s/obs/conf", exe);
        conf = fopen(path, "r");
    }
    if (!conf) fail("conf");
    char line[PATH_MAX + 64];
    char key[64], order[64];
    snprintf(key, sizeof key, "real.%s=", tool);
    snprintf(order, sizeof order, "order.%s=", tool);
    while (fgets(line, sizeof line, conf)) {
        size_t n = strlen(line);
        if (n && line[n - 1] == '\n') line[n - 1] = '\0';
        if (strncmp(line, key, strlen(key)) == 0) snprintf(conf_real, sizeof conf_real, "%s", line + strlen(key));
        else if (strncmp(line, "log=", 4) == 0) snprintf(conf_log, sizeof conf_log, "%s", line + 4);
        else if (strncmp(line, "stop=", 5) == 0) snprintf(conf_stop, sizeof conf_stop, "%s", line + 5);
        else if (strncmp(line, "stopdir=", 8) == 0) snprintf(conf_stopdir, sizeof conf_stopdir, "%s", line + 8);
        else if (strncmp(line, "prompt=", 7) == 0) snprintf(conf_prompt, sizeof conf_prompt, "%s", line + 7);
        else if (strncmp(line, "cut=", 4) == 0) snprintf(conf_cut, sizeof conf_cut, "%s", line + 4);
        else if (strncmp(line, "nth=", 4) == 0) snprintf(conf_nth, sizeof conf_nth, "%s", line + 4);
        else if (strncmp(line, order, strlen(order)) == 0)
            snprintf(conf_order, sizeof conf_order, "%s", line + strlen(order));
    }
    fclose(conf);
    if (!conf_log[0]) fail("conf log");
}

/* 記録のファイルを O_EXCL で作る(<log>/<tool>.<n>)。n を返す。 */
static int open_record(const char *tool, int *fd_out) {
    for (int n = 1; n < 1000; n++) {
        char path[PATH_MAX];
        snprintf(path, sizeof path, "%s/%s.%d", conf_log, tool, n);
        int fd = open(path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
        if (fd >= 0) {
            /* 起動の umask が所有者の権限を落とすケースでも、比較器が記録を読めるようにする。 */
            if (fchmod(fd, 0600) != 0) fail("record mode");
            *fd_out = fd;
            return n;
        }
        if (errno != EEXIST) fail("record");
    }
    errno = EEXIST;
    fail("record count");
    return 0;
}

static void put(int fd, const char *data, size_t n) {
    while (n) {
        ssize_t w = write(fd, data, n);
        if (w < 0) {
            if (errno == EINTR) continue;
            fail("write record");
        }
        data += w;
        n -= (size_t)w;
    }
}

static void put_field(int fd, const char *name, const char *value, size_t n) {
    char head[64];
    int h = snprintf(head, sizeof head, "%s %zu\n", name, n);
    put(fd, head, (size_t)h);
    put(fd, value, n);
    put(fd, "\n", 1);
}

static const char *fd_kind(int fd) {
    struct stat info;
    if (fstat(fd, &info) != 0) return "closed";
    if (S_ISREG(info.st_mode)) return "file";
    if (S_ISDIR(info.st_mode)) return "dir";
    if (S_ISCHR(info.st_mode)) return "char";
    if (S_ISBLK(info.st_mode)) return "block";
    if (S_ISFIFO(info.st_mode)) return "fifo";
    if (S_ISSOCK(info.st_mode)) return "socket";
    return "other";
}

static void record(int fd) {
    /* 信号の扱い(無視の集合)と止め。 */
    unsigned long long ignored = 0, blocked = 0;
    sigset_t mask;
    sigemptyset(&mask);
    sigprocmask(SIG_BLOCK, NULL, &mask);
    for (int s = 1; s < 32; s++) {
        struct sigaction old;
        if (s == SIGKILL || s == SIGSTOP) continue;
        if (sigaction(s, NULL, &old) == 0 && old.sa_handler == SIG_IGN) ignored |= 1ULL << s;
        if (sigismember(&mask, s) == 1) blocked |= 1ULL << s;
    }
    char text[256];
    int n = snprintf(text, sizeof text, "ignored %llu\nblocked %llu\n", ignored, blocked);
    put(fd, text, (size_t)n);
    for (int f = 0; f <= 2; f++) {
        n = snprintf(text, sizeof text, "fd%d %s\n", f, fd_kind(f));
        put(fd, text, (size_t)n);
    }
    char *cwd = getcwd(NULL, 0);   /* 4096 バイト以上の値も記録する */
    put_field(fd, "cwd", cwd ? cwd : "", cwd ? strlen(cwd) : 0);
    free(cwd);
    n = snprintf(text, sizeof text, "pid %ld\nppid %ld\n", (long)getpid(), (long)getppid());
    put(fd, text, (size_t)n);
}

static void record_args_env(int fd, int argc, char **argv) {
    char text[64];
    int n = snprintf(text, sizeof text, "argc %d\n", argc);
    put(fd, text, (size_t)n);
    for (int i = 0; i < argc; i++) put_field(fd, "arg", argv[i], strlen(argv[i]));
    int count = 0;
    for (char **e = environ; *e; e++) count++;
    n = snprintf(text, sizeof text, "envc %d\n", count);
    put(fd, text, (size_t)n);
    for (char **e = environ; *e; e++) put_field(fd, "env", *e, strlen(*e));
}

/* 止める: FIFO を O_RDWR で開き、印を書き、1 バイトの合図を待つ。 */
static void stop_here(const char *point) {
    char path[PATH_MAX];
    snprintf(path, sizeof path, "%s/fifo", conf_stopdir);
    int fifo = open(path, O_RDWR | O_CLOEXEC);
    if (fifo < 0) fail("fifo");
    char mark[PATH_MAX];
    snprintf(mark, sizeof mark, "%s/stop-%s", conf_stopdir, point);
    int fd = open(mark, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
    if (fd < 0) fail("mark");
    char text[64];
    int n = snprintf(text, sizeof text, "observer %ld\n", (long)getpid());
    put(fd, text, (size_t)n);
    close(fd);
    char byte;
    for (;;) {
        ssize_t r = read(fifo, &byte, 1);
        if (r == 1) break;
        if (r < 0 && errno == EINTR) continue;
        fail("fifo read");
    }
    close(fifo);
}

/* この起動の地点の名前(count は、この道具の何番目の起動か)。 */
static const char *point_of(const char *tool, int count, int argc, char **argv) {
    static char name[64];
    if (strcmp(tool, "runner") == 0) return "boundary";
    if (strcmp(tool, "cat") == 0) return argc == 1 ? "schema-cat" : argc == 2 ? "cat" : "unknown";
    if (strcmp(tool, "cut") == 0) return argc == 2 && strcmp(argv[1], "-c1-60") == 0 ? "bin-basename" : "unknown";
    if (strcmp(tool, "wc") == 0) return argc == 2 && strcmp(argv[1], "-c") == 0 ? "wc" : "unknown";
    if (strcmp(tool, "date") == 0) {
        if (argc == 2 && strcmp(argv[1], "+%Y-%m-%d %H:%M:%S") == 0) return "date";
        return argc == 2 && strcmp(argv[1], "+%s") == 0 ? "date-seconds" : "unknown";
    }
    if (strcmp(tool, "mkdir") == 0) {
        if (argc == 3 && strcmp(argv[1], "--") == 0) return "pin-mkdir";
        if (argc == 4 && strcmp(argv[1], "-p") == 0 && strcmp(argv[2], "--") == 0) return "outside-mkdir";
        return "unknown";
    }
    if (!conf_order[0]) return tool;
    const char *at = conf_order;
    for (int i = 1; i < count && strchr(at, ','); i++) at = strchr(at, ',') + 1;
    size_t n = strcspn(at, ",");
    if (n >= sizeof name) n = sizeof name - 1;
    memcpy(name, at, n);
    name[n] = '\0';
    return name;
}

/* その地点に来た回数(<log> の隣の points に O_EXCL で作る)。 */
static int count_point(const char *point) {
    for (int n = 1; n < 1000; n++) {
        char path[PATH_MAX];
        snprintf(path, sizeof path, "%s/../points/%s.%d", conf_log, point, n);
        int fd = open(path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
        if (fd >= 0) {
            close(fd);
            return n;
        }
        if (errno != EEXIST) fail("point");
    }
    return 0;
}

/* 止める地点の名前(末尾の -before を外したもの)がこの地点か。 */
static int stops_at(const char *point) {
    size_t n = strlen(conf_stop);
    const char *tail = "-before";
    size_t t = strlen(tail);
    if (n > t && strcmp(conf_stop + n - t, tail) == 0) n -= t;
    return strlen(point) == n && strncmp(conf_stop, point, n) == 0;
}

/* 標準入力を写しのファイルへ書き、同じバイト列を標準入力にする。 */
static void copy_input(void) {
    if (!conf_prompt[0]) return;
    int fd = open(conf_prompt, O_RDWR | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
    if (fd < 0) fail("prompt copy");
    if (fchmod(fd, 0600) != 0) fail("prompt mode");
    char buffer[65536];
    for (;;) {
        ssize_t n = read(0, buffer, sizeof buffer);
        if (n == 0) break;
        if (n < 0) {
            if (errno == EINTR) continue;
            fail("prompt read");
        }
        put(fd, buffer, (size_t)n);
    }
    if (lseek(fd, 0, SEEK_SET) != 0) fail("prompt seek");
    if (dup2(fd, 0) != 0) fail("prompt dup2");
}

int main(int argc, char **argv) {
    /* 記録を書く間だけ RLIMIT_FSIZE の軟らかい上限を上げ、本物を起動する前に戻す(bash が渡した上限のまま)。 */
    struct rlimit original;
    int have_limit = getrlimit(RLIMIT_FSIZE, &original) == 0;
    if (have_limit) {
        struct rlimit raised = original;
        raised.rlim_cur = original.rlim_max;
        setrlimit(RLIMIT_FSIZE, &raised);
    }
    char exe[PATH_MAX];
    if (exe_path(exe, sizeof exe) != 0) fail("exe");
    const char *tool = strrchr(exe, '/');
    tool = tool ? tool + 1 : exe;
    read_conf(tool);
    if (!conf_real[0]) tool = "runner";
    int fd = -1;
    int count = open_record(tool, &fd);
    const char *point = point_of(tool, count, argc, argv);
    int visit = count_point(point);
    put_field(fd, "point", point, strlen(point));
    record_args_env(fd, argc, argv);
    record(fd);
    close(fd);
    if (strcmp(tool, "runner") == 0) {
        stop_here("boundary");
        return 1;
    }
    if (stops_at(point) && visit == atoi(conf_nth)) stop_here(conf_stop);
    if (strcmp(tool, "wc") == 0) copy_input();
#ifdef OBSERVER_MAC
    if (strcmp(tool, "cut") == 0 && strcmp(conf_cut, "real") != 0 && setenv("LC_ALL", "C", 1) != 0) fail("setenv");
    char template[PATH_MAX];
    char *replaced[] = {argv[0], "-d", template, NULL};
    if (strcmp(tool, "mktemp") == 0 && argc == 2 && strcmp(argv[1], "-d") == 0) {
        const char *folder = getenv("TMPDIR");
        int n = snprintf(template, sizeof template, "%s/tmp.XXXXXXXXXX", folder && folder[0] ? folder : "/tmp");
        if (n < 0 || (size_t)n >= sizeof template) fail("mktemp template");
        argv = replaced;
    }
#endif
    if (have_limit) setrlimit(RLIMIT_FSIZE, &original);
    execve(conf_real, argv, environ);
    fail("execve");
    return 125;
}
