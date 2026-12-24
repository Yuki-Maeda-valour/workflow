/*
 * R4J(#498)の比較専用の道具。製品には入れない。Linux と Mac で動く。
 *
 * 1 つの実行物が、置かれた名前で 3 つの役を兼ねる(名前は実行物のパスの最後の部品で決める)。
 *
 * - 起動の道具(r4j_probe launch [設定…] -- <実行物> <引数…>):
 *   比較器が support_native.run_command で起動する。標準入出力の向き・fd 3・資源の上限・信号の扱いと mask を
 *   決めた状態にしてから、試す処理を execve する(PATH は探さない。環境は受け継いだもの + --setenv)。
 *   設定:
 *     --pid-file <パス>      自分の pid(exec の後も同じ。群の番号でもある)を書く(O_EXCL)
 *     --stdin|--stdout|--stderr <向き>
 *                            keep(既定)・devnull・devfull・broken(読む側を閉じたパイプ)・dir:<パス>・
 *                            file:<パス>(作り直して書く)・stdout(--stderr だけ。2>&1)
 *     --fd3                  /dev/null を fd 3 に開いたまま渡す(close-on-exec にしない)
 *     --rlimit-fsize <数>    RLIMIT_FSIZE の柔らかい上限(固い上限は受け継いだまま。記録の道具が、記録を書く前に
 *                            自分の柔らかい上限を固い上限まで上げられるように)
 *     --signal <番号>=default|ignore
 *     --block <番号>         信号の mask に足す(ほかは外す)
 *     --setenv <名前>=<値>   exec の直前に環境へ足す(共有ライブラリの差し込みの変数を、この道具に効かせないため)
 *     --rmdir-cwd            exec の直前に、今の作業ディレクトリを消す(作業ディレクトリが消えた状態で起動する。
 *                            空のフォルダだけを消せる)
 *     --rawenv <項目>        exec に渡す環境の末尾に、項目をそのまま足す(同じ名前の重複・`=` で始まる項目・
 *                            `=` の無い項目を作るため。setenv は通さない)
 *   準備に失敗したら、元の標準エラーへ `R4J_PROBE_ERROR: ` で始まる 1 行を書いて終了 125。
 *
 * - 記録の道具(gh・git・ssh の名前で置く): 呼ばれた子の状態を記録してから、偽物の本体を execve する。
 *   自分の置き場所を <ケース>/bin/<名前> とみなし、<ケース>/fake/<名前>.argv(NUL で区切った偽物の本体の
 *   argv の頭)と <ケース>/records/ を使う。記録は records/call-<番号>.json(O_EXCL で番号を取る)。
 *   記録の欄: pid・pgid・名前・argv・作業ディレクトリ・環境の各項目(並びのまま)・開いた fd(種類・読み書き・
 *   close-on-exec・文字の装置の番号)・信号の mask・無視する信号・umask・RLIMIT_FSIZE・標準入力。
 *   バイト列は 16 進で書く。標準入力がパイプか通常のファイルなら全部読んで記録し、同じ中身のファイルを
 *   records/call-<番号>.stdin に作って fd 0 にしてから偽物を起動する。偽物の本体には、共有ライブラリの差し込みの
 *   変数(LD_PRELOAD・DYLD_INSERT_LIBRARIES・R4U_SHIM_LOG・R4U_SHIM_RULES)を渡さない(記録には残す)。
 *
 * - 検査対象の写し(名前が fixture- で始まる。比較器の自己検査だけが使う): <自分のパス>.argv(NUL で区切った
 *   argv の頭)に、受けた引数の 2 つ目から後(--issue-body-fixture の後)を足して execve する。
 *
 * R4J_PARENT_SHIM を定義して共有ライブラリとして作ると、試す処理(親)の中だけで効く書込みの故障の差し込みになる
 * (比較器の r4j_parent_shim.so・.dylib)。R4U の差し込み(r4u_write_shim.c)は、旧版の Python が子を起動する
 * vfork の子の中の書込み(起動の失敗を親へ知らせる errpipe)でも動き、記録の fd が閉じられた子の中で止まるので、
 * 旧版だけ SubprocessError に変わる。この差し込みは、write のたびに getpid() を見て、起動の道具が書いた pid の
 * ファイル(R4J_SHIM_PID_FILE)の pid と違えば、何もせずに本物の write へ渡す(記録もしない。共有の状態を
 * 書かないので vfork の子でも安全)。
 *   R4J_SHIM_RULES  fd=<番号>,prefix=<16 進>,errno=<番号>: その fd への、その字で始まる最初の書込みだけを失敗させる
 *   R4J_SHIM_LOG    試す処理の書込みごとに "w"、失敗させた書込みに "f" の 1 行を足す
 */
#define _GNU_SOURCE
#include <dirent.h>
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
#ifdef R4J_PARENT_SHIM
#ifndef __APPLE__
#include <sys/syscall.h>
#endif

static pid_t shim_target = -1;
static int shim_fd = -1;
static unsigned char shim_prefix[256];
static size_t shim_prefix_length;
static int shim_errno = EIO;
static int shim_done;
static int shim_log = -1;

/* 本物の write(Linux はシステムコールを直接呼ぶ。Mac は差し替えの表で元の write になる)。 */
static ssize_t shim_real_write(int fd, const void *buf, size_t count) {
#ifdef __APPLE__
    return write(fd, buf, count);
#else
    return (ssize_t)syscall(SYS_write, fd, buf, count);
#endif
}

static int shim_hex(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    return -1;
}

static void shim_abort(void) { abort(); }

__attribute__((constructor)) static void shim_init(void) {
    const char *pid_file = getenv("R4J_SHIM_PID_FILE");
    const char *rules = getenv("R4J_SHIM_RULES");
    const char *log = getenv("R4J_SHIM_LOG");
    if (!pid_file || !rules || !log) return;
    int fd = open(pid_file, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return; /* 起動の道具が pid を書く前のプログラム(起動の道具そのものなど)は対象でない */
    char text[32] = {0};
    ssize_t n = read(fd, text, sizeof text - 1);
    close(fd);
    if (n <= 0) return;
    long pid = strtol(text, NULL, 10);
    if (pid != (long)getpid()) return; /* 試す処理でない(偽物の記録の道具など)。何もしない */
    char *copy = strdup(rules);
    if (!copy) shim_abort();
    for (char *item = strtok(copy, ","); item; item = strtok(NULL, ",")) {
        if (!strncmp(item, "fd=", 3)) {
            shim_fd = atoi(item + 3);
        } else if (!strncmp(item, "errno=", 6)) {
            shim_errno = atoi(item + 6);
        } else if (!strncmp(item, "prefix=", 7)) {
            const char *hex = item + 7;
            size_t length = strlen(hex);
            if (length % 2 || length / 2 > sizeof shim_prefix) shim_abort();
            for (size_t i = 0; i < length / 2; i++) {
                int high = shim_hex(hex[2 * i]), low = shim_hex(hex[2 * i + 1]);
                if (high < 0 || low < 0) shim_abort();
                shim_prefix[i] = (unsigned char)(high * 16 + low);
            }
            shim_prefix_length = length / 2;
        } else {
            shim_abort();
        }
    }
    free(copy);
    if (shim_fd < 0 || shim_prefix_length == 0) shim_abort();
    int opened = open(log, O_WRONLY | O_APPEND | O_CREAT | O_CLOEXEC, 0600);
    if (opened < 0) shim_abort();
    shim_log = fcntl(opened, F_DUPFD_CLOEXEC, 200);
    if (shim_log < 0) shim_abort();
    close(opened);
    shim_target = (pid_t)pid;
}

ssize_t r4j_parent_write(int fd, const void *buf, size_t count) {
    if (shim_target < 0 || getpid() != shim_target || fd == shim_log) return shim_real_write(fd, buf, count);
    int saved = errno;
    if (!shim_done && fd == shim_fd && count >= shim_prefix_length &&
        !memcmp(buf, shim_prefix, shim_prefix_length)) {
        shim_done = 1;
        shim_real_write(shim_log, "f\n", 2);
        errno = shim_errno;
        return -1;
    }
    shim_real_write(shim_log, "w\n", 2);
    errno = saved;
    return shim_real_write(fd, buf, count);
}

#ifdef __APPLE__
struct shim_interpose {
    const void *replacement;
    const void *original;
};
__attribute__((used, section("__DATA,__interpose"))) static const struct shim_interpose shim_interpose_write[] = {
    {(const void *)(uintptr_t)&r4j_parent_write, (const void *)(uintptr_t)&write},
};
#else
ssize_t write(int fd, const void *buf, size_t count) { return r4j_parent_write(fd, buf, count); }
#endif

#else /* R4J_PARENT_SHIM でない: 起動の道具・記録の道具・検査対象の写し */

#ifdef __APPLE__
#include <crt_externs.h>
#include <mach-o/dyld.h>
#define ENVIRON (*_NSGetEnviron())
#else
extern char **environ;
#define ENVIRON environ
#endif

#define MAX_SETENV 16
#define MAX_BLOCK 16
#define MAX_SIGNALS 16

static int diag_fd = 2;

static void fail(const char *what) {
    char buf[1024];
    int n = snprintf(buf, sizeof buf, "R4J_PROBE_ERROR: %s (errno %d)\n", what, errno);
    if (n > 0) {
        ssize_t ignored = write(diag_fd, buf, (size_t)n);
        (void)ignored;
    }
    _exit(125);
}

static void *must(void *p) {
    if (!p) fail("記憶域を取れない");
    return p;
}

/* ---------------------------------------------------------------- 自分の置き場所 */

static char *self_path(void) {
    char *buf = must(malloc(PATH_MAX + 1));
#ifdef __APPLE__
    uint32_t size = PATH_MAX;
    if (_NSGetExecutablePath(buf, &size) != 0) fail("自分のパスを得られない");
    char *real = realpath(buf, NULL);
    if (!real) fail("自分のパスを解けない");
    free(buf);
    return real;
#else
    ssize_t n = readlink("/proc/self/exe", buf, PATH_MAX);
    if (n <= 0) fail("自分のパスを得られない");
    buf[n] = '\0';
    return buf;
#endif
}

static const char *base_name(const char *path) {
    const char *slash = strrchr(path, '/');
    return slash ? slash + 1 : path;
}

static char *dir_name(const char *path) {
    char *copy = must(strdup(path));
    char *slash = strrchr(copy, '/');
    if (!slash) fail("パスに / が無い");
    if (slash == copy) slash[1] = '\0';
    else *slash = '\0';
    return copy;
}

static char *join(const char *a, const char *b) {
    size_t n = strlen(a) + strlen(b) + 2;
    char *out = must(malloc(n));
    snprintf(out, n, "%s/%s", a, b);
    return out;
}

/* NUL で区切ったファイルを読み、argv の頭にする(数を *count に入れる)。 */
static char **read_argv(const char *path, int *count) {
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) fail("argv の設定を開けない");
    size_t cap = 4096, len = 0;
    char *data = must(malloc(cap));
    for (;;) {
        if (len == cap) {
            cap *= 2;
            data = must(realloc(data, cap));
        }
        ssize_t n = read(fd, data + len, cap - len);
        if (n < 0) {
            if (errno == EINTR) continue;
            fail("argv の設定を読めない");
        }
        if (n == 0) break;
        len += (size_t)n;
    }
    close(fd);
    if (len == 0 || data[len - 1] != '\0') fail("argv の設定が NUL で終わらない");
    int n = 0;
    for (size_t i = 0; i < len; i++) n += data[i] == '\0';
    char **argv = must(calloc((size_t)n + 1, sizeof(char *)));
    size_t at = 0;
    for (int i = 0; i < n; i++) {
        argv[i] = data + at;
        at += strlen(data + at) + 1;
    }
    *count = n;
    return argv;
}

/* ---------------------------------------------------------------- 書出し(16 進の JSON) */

struct out {
    char *data;
    size_t len, cap;
};

static void put(struct out *o, const char *text, size_t n) {
    if (o->len + n + 1 > o->cap) {
        while (o->len + n + 1 > o->cap) o->cap = o->cap ? o->cap * 2 : 4096;
        o->data = must(realloc(o->data, o->cap));
    }
    memcpy(o->data + o->len, text, n);
    o->len += n;
    o->data[o->len] = '\0';
}

static void puts_(struct out *o, const char *text) { put(o, text, strlen(text)); }

static void put_num(struct out *o, long long value) {
    char buf[32];
    int n = snprintf(buf, sizeof buf, "%lld", value);
    put(o, buf, (size_t)n);
}

static void put_hex(struct out *o, const unsigned char *data, size_t n) {
    static const char digits[] = "0123456789abcdef";
    puts_(o, "\"");
    for (size_t i = 0; i < n; i++) {
        char pair[2] = {digits[data[i] >> 4], digits[data[i] & 15]};
        put(o, pair, 2);
    }
    puts_(o, "\"");
}

static void put_hex_str(struct out *o, const char *text) { put_hex(o, (const unsigned char *)text, strlen(text)); }

static const char *kind_of(mode_t mode) {
    switch (mode & S_IFMT) {
    case S_IFREG: return "reg";
    case S_IFDIR: return "dir";
    case S_IFCHR: return "chr";
    case S_IFBLK: return "blk";
    case S_IFIFO: return "fifo";
    case S_IFSOCK: return "sock";
    case S_IFLNK: return "lnk";
    default: return "other";
    }
}

/* ---------------------------------------------------------------- 記録の道具 */

static unsigned char *read_all_fd(int fd, size_t *length) {
    size_t cap = 65536, len = 0;
    unsigned char *data = must(malloc(cap));
    for (;;) {
        if (len == cap) {
            cap *= 2;
            data = must(realloc(data, cap));
        }
        ssize_t n = read(fd, data + len, cap - len);
        if (n < 0) {
            if (errno == EINTR) continue;
            fail("標準入力を読めない");
        }
        if (n == 0) break;
        len += (size_t)n;
    }
    *length = len;
    return data;
}

static int recorder(const char *self, const char *name, int argc, char **argv) {
    char *bin = dir_name(self);
    char *root = dir_name(bin);
    char *records = join(root, "records");
    char *fake = join(root, "fake");
    char conf_name[64];
    snprintf(conf_name, sizeof conf_name, "%s.argv", name);
    char *conf = join(fake, conf_name);

    /* 状態は、自分の fd を開く前に読む。 */
    struct out o = {0};
    puts_(&o, "{\"pid\":");
    put_num(&o, (long long)getpid());
    puts_(&o, ",\"pgid\":");
    put_num(&o, (long long)getpgrp());
    puts_(&o, ",\"name\":");
    put_hex_str(&o, name);
    puts_(&o, ",\"argv\":[");
    for (int i = 0; i < argc; i++) {
        if (i) puts_(&o, ",");
        put_hex_str(&o, argv[i]);
    }
    puts_(&o, "],\"cwd\":");
    char *cwd = getcwd(NULL, 0);
    if (cwd) put_hex_str(&o, cwd);
    else puts_(&o, "null");
    puts_(&o, ",\"env\":[");
    char **env = ENVIRON;
    for (int i = 0; env && env[i]; i++) {
        if (i) puts_(&o, ",");
        put_hex_str(&o, env[i]);
    }
    puts_(&o, "],\"fds\":[");
    int first = 1;
    for (int fd = 0; fd < 1024; fd++) {
        int fdflags = fcntl(fd, F_GETFD);
        if (fdflags < 0) continue;
        int flags = fcntl(fd, F_GETFL);
        struct stat st;
        int ok = fstat(fd, &st) == 0;
        if (!first) puts_(&o, ",");
        first = 0;
        puts_(&o, "{\"fd\":");
        put_num(&o, fd);
        puts_(&o, ",\"kind\":\"");
        puts_(&o, ok ? kind_of(st.st_mode) : "unknown");
        puts_(&o, "\",\"access\":");
        put_num(&o, flags < 0 ? -1 : (flags & O_ACCMODE));
        puts_(&o, ",\"cloexec\":");
        put_num(&o, (fdflags & FD_CLOEXEC) ? 1 : 0);
        puts_(&o, ",\"rdev\":");
        put_num(&o, ok && S_ISCHR(st.st_mode) ? (long long)st.st_rdev : -1);
        puts_(&o, "}");
    }
    puts_(&o, "],\"blocked\":[");
    sigset_t mask;
    sigprocmask(SIG_SETMASK, NULL, &mask);
    first = 1;
    for (int sig = 1; sig < NSIG; sig++) {
        if (sigismember(&mask, sig) == 1) {
            if (!first) puts_(&o, ",");
            first = 0;
            put_num(&o, sig);
        }
    }
    puts_(&o, "],\"ignored\":[");
    first = 1;
    for (int sig = 1; sig < NSIG; sig++) {
        struct sigaction act;
        if (sigaction(sig, NULL, &act) == 0 && act.sa_handler == SIG_IGN) {
            if (!first) puts_(&o, ",");
            first = 0;
            put_num(&o, sig);
        }
    }
    mode_t old = umask(022);
    umask(old);
    puts_(&o, "],\"umask\":");
    put_num(&o, (long long)old);
    struct rlimit limit;
    getrlimit(RLIMIT_FSIZE, &limit);
    puts_(&o, ",\"fsize\":[");
    put_num(&o, limit.rlim_cur == RLIM_INFINITY ? -1 : (long long)limit.rlim_cur);
    puts_(&o, ",");
    put_num(&o, limit.rlim_max == RLIM_INFINITY ? -1 : (long long)limit.rlim_max);
    /* 記録した後、記録と標準入力の写しを書けるよう、柔らかい上限を固い上限まで上げる(偽物の本体も上がったまま)。 */
    if (limit.rlim_cur != limit.rlim_max) {
        struct rlimit raised = {limit.rlim_max, limit.rlim_max};
        if (setrlimit(RLIMIT_FSIZE, &raised) < 0) fail("RLIMIT_FSIZE を戻せない");
    }
    puts_(&o, "],\"stdin\":{\"kind\":\"");
    struct stat in;
    int in_ok = fstat(0, &in) == 0;
    puts_(&o, in_ok ? kind_of(in.st_mode) : "closed");
    puts_(&o, "\"");
    unsigned char *input = NULL;
    size_t input_len = 0;
    if (in_ok && (S_ISFIFO(in.st_mode) || S_ISREG(in.st_mode))) {
        input = read_all_fd(0, &input_len);
        puts_(&o, ",\"data\":");
        put_hex(&o, input, input_len);
    }
    puts_(&o, "}}\n");

    /* 番号を O_EXCL で取って記録を書く。 */
    char *path = NULL;
    int fd = -1;
    int number = 0;
    for (number = 1; number < 100000; number++) {
        char leaf[64];
        snprintf(leaf, sizeof leaf, "call-%05d.json", number);
        free(path);
        path = join(records, leaf);
        fd = open(path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
        if (fd >= 0) break;
        if (errno != EEXIST) fail("記録を作れない");
    }
    if (fd < 0) fail("記録の番号が尽きた");
    for (size_t done = 0; done < o.len;) {
        ssize_t n = write(fd, o.data + done, o.len - done);
        if (n < 0) {
            if (errno == EINTR) continue;
            fail("記録を書けない");
        }
        done += (size_t)n;
    }
    close(fd);
    if (input) {
        char leaf[64];
        snprintf(leaf, sizeof leaf, "call-%05d.stdin", number);
        char *copy = join(records, leaf);
        int w = open(copy, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
        if (w < 0) fail("標準入力の写しを作れない");
        for (size_t done = 0; done < input_len;) {
            ssize_t n = write(w, input + done, input_len - done);
            if (n < 0) {
                if (errno == EINTR) continue;
                fail("標準入力の写しを書けない");
            }
            done += (size_t)n;
        }
        close(w);
        int r = open(copy, O_RDONLY);
        if (r < 0) fail("標準入力の写しを開けない");
        if (r != 0) {
            if (dup2(r, 0) < 0) fail("標準入力を差し替えられない");
            close(r);
        }
    }

    int head_count = 0;
    char **head = read_argv(conf, &head_count);
    char **next = must(calloc((size_t)head_count + (size_t)argc + 2, sizeof(char *)));
    int k = 0;
    for (int i = 0; i < head_count; i++) next[k++] = head[i];
    next[k++] = (char *)name;
    for (int i = 1; i < argc; i++) next[k++] = argv[i];
    next[k] = NULL;
    /* 偽物の本体には、共有ライブラリの差し込みの変数を渡さない(故障を試す処理だけに当てる。記録には残す)。 */
    int env_count = 0;
    for (char **e = ENVIRON; e && *e; e++) env_count++;
    char **clean = must(calloc((size_t)env_count + 1, sizeof(char *)));
    int c = 0;
    static const char *const drop[] = {"LD_PRELOAD=", "DYLD_INSERT_LIBRARIES=", "R4U_SHIM_LOG=", "R4U_SHIM_RULES="};
    for (char **e = ENVIRON; e && *e; e++) {
        int keep = 1;
        for (size_t d = 0; d < sizeof(drop) / sizeof(drop[0]); d++) {
            if (!strncmp(*e, drop[d], strlen(drop[d]))) keep = 0;
        }
        if (keep) clean[c++] = *e;
    }
    clean[c] = NULL;
    execve(next[0], next, clean);
    fail("偽物の本体を起動できない");
    return 125;
}

/* ---------------------------------------------------------------- 起動の道具 */

/* 10 進の整数を全体で読む(前後の空白・符号の後の空白・余りを許さない)。範囲の外か読めなければ fail。 */
static long long parse_number(const char *text, long long low, long long high, const char *what) {
    if (!text || !*text || (*text != '-' && (*text < '0' || *text > '9'))) fail(what);
    char *end = NULL;
    errno = 0;
    long long value = strtoll(text, &end, 10);
    if (errno != 0 || !end || *end != '\0' || end == text || value < low || value > high) fail(what);
    return value;
}

static int open_target(const char *spec, int which) {
    if (!strcmp(spec, "devnull")) return open("/dev/null", which == 0 ? O_RDONLY : O_WRONLY);
    if (!strcmp(spec, "devfull")) return open("/dev/full", O_WRONLY);
    if (!strcmp(spec, "broken")) {
        int p[2];
        if (pipe(p) < 0) return -1;
        close(p[0]);
        return p[1];
    }
    if (!strncmp(spec, "dir:", 4)) return open(spec + 4, O_RDONLY | O_DIRECTORY);
    if (!strncmp(spec, "file:", 5)) return open(spec + 5, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    errno = EINVAL;
    return -1;
}

static void place(const char *spec, int which) {
    if (!spec || !strcmp(spec, "keep")) return;
    if (which == 2 && !strcmp(spec, "stdout")) {
        if (dup2(1, 2) < 0) fail("2>&1 にできない");
        return;
    }
    int fd = open_target(spec, which);
    if (fd < 0) fail("標準入出力の向きを作れない");
    if (fd != which) {
        if (dup2(fd, which) < 0) fail("標準入出力を差し替えられない");
        close(fd);
    }
}

static int launcher(int argc, char **argv) {
    const char *pid_file = NULL;
    const char *specs[3] = {NULL, NULL, NULL};
    int fd3 = 0;
    int rmdir_cwd = 0;
    long long fsize = -2;
    const char *setenvs[MAX_SETENV];
    int setenv_count = 0;
    const char *rawenvs[MAX_SETENV];
    int rawenv_count = 0;
    int blocks[MAX_BLOCK];
    int block_count = 0;
    int signals[MAX_SIGNALS];
    int signal_ignore[MAX_SIGNALS];
    int signal_count = 0;
    int i = 2;
    for (; i < argc; i++) {
        const char *a = argv[i];
        if (!strcmp(a, "--")) {
            i++;
            break;
        }
        if (i + 1 >= argc && strcmp(a, "--fd3") != 0 && strcmp(a, "--rmdir-cwd") != 0) fail("設定の値が無い");
        if (!strcmp(a, "--pid-file")) pid_file = argv[++i];
        else if (!strcmp(a, "--stdin")) specs[0] = argv[++i];
        else if (!strcmp(a, "--stdout")) specs[1] = argv[++i];
        else if (!strcmp(a, "--stderr")) specs[2] = argv[++i];
        else if (!strcmp(a, "--fd3")) fd3 = 1;
        else if (!strcmp(a, "--rmdir-cwd")) rmdir_cwd = 1;
        else if (!strcmp(a, "--rlimit-fsize")) fsize = parse_number(argv[++i], -1, LLONG_MAX, "--rlimit-fsize の値が整数でない");
        else if (!strcmp(a, "--setenv")) {
            if (setenv_count >= MAX_SETENV) fail("--setenv が多すぎる");
            setenvs[setenv_count++] = argv[++i];
        } else if (!strcmp(a, "--rawenv")) {
            if (rawenv_count >= MAX_SETENV) fail("--rawenv が多すぎる");
            rawenvs[rawenv_count++] = argv[++i];
        } else if (!strcmp(a, "--block")) {
            if (block_count >= MAX_BLOCK) fail("--block が多すぎる");
            blocks[block_count++] = (int)parse_number(argv[++i], 1, NSIG - 1, "--block の値が信号の番号でない");
        } else if (!strcmp(a, "--signal")) {
            if (signal_count >= MAX_SIGNALS) fail("--signal が多すぎる");
            const char *v = argv[++i];
            const char *eq = strchr(v, '=');
            if (!eq) fail("--signal の形が違う");
            char number[32];
            size_t length = (size_t)(eq - v);
            if (length == 0 || length >= sizeof number) fail("--signal の番号が無い");
            memcpy(number, v, length);
            number[length] = '\0';
            signals[signal_count] = (int)parse_number(number, 1, NSIG - 1, "--signal の番号が信号の番号でない");
            if (!strcmp(eq + 1, "ignore")) signal_ignore[signal_count] = 1;
            else if (!strcmp(eq + 1, "default")) signal_ignore[signal_count] = 0;
            else fail("--signal の扱いが違う");
            signal_count++;
        } else fail("知らない設定");
    }
    if (i >= argc) fail("起動する実行物が無い");
    /* 診断は元の標準エラーへ(exec で閉じる)。 */
    int saved = fcntl(2, F_DUPFD_CLOEXEC, 10);
    if (saved >= 0) diag_fd = saved;
    if (pid_file) {
        int fd = open(pid_file, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
        if (fd < 0) fail("pid のファイルを作れない");
        char buf[32];
        int n = snprintf(buf, sizeof buf, "%ld\n", (long)getpid());
        if (write(fd, buf, (size_t)n) != n) fail("pid を書けない");
        close(fd);
    }
    /* 信号: SIGPIPE・SIGXFSZ・SIGINT は既定にしてから、設定のとおりにする。 */
    signal(SIGPIPE, SIG_DFL);
    signal(SIGXFSZ, SIG_DFL);
    signal(SIGINT, SIG_DFL);
    for (int k = 0; k < signal_count; k++) {
        if (signal(signals[k], signal_ignore[k] ? SIG_IGN : SIG_DFL) == SIG_ERR) fail("信号の扱いを変えられない");
    }
    sigset_t mask;
    sigemptyset(&mask);
    for (int k = 0; k < block_count; k++) {
        if (sigaddset(&mask, blocks[k]) != 0) fail("--block の信号を mask に足せない");
    }
    if (sigprocmask(SIG_SETMASK, &mask, NULL) < 0) fail("信号の mask を変えられない");
    /* 標準入出力(stderr を最後に。2>&1 は stdout を決めた後)。 */
    place(specs[0], 0);
    place(specs[1], 1);
    if (fd3) {
        int fd = open("/dev/null", O_RDONLY);
        if (fd < 0) fail("fd 3 を開けない");
        if (fd != 3) {
            if (dup2(fd, 3) < 0) fail("fd 3 にできない");
            close(fd);
        }
    }
    if (fsize != -2) {
        struct rlimit limit;
        if (getrlimit(RLIMIT_FSIZE, &limit) < 0) fail("RLIMIT_FSIZE を読めない");
        limit.rlim_cur = fsize < 0 ? limit.rlim_max : (rlim_t)fsize;
        if (setrlimit(RLIMIT_FSIZE, &limit) < 0) fail("RLIMIT_FSIZE を変えられない");
    }
    place(specs[2], 2);
    for (int k = 0; k < setenv_count; k++) {
        char *copy = must(strdup(setenvs[k]));
        char *eq = strchr(copy, '=');
        if (!eq) fail("--setenv の形が違う");
        *eq = '\0';
        if (setenv(copy, eq + 1, 1) < 0) fail("環境を足せない");
    }
    if (rmdir_cwd) {
        char cwd[PATH_MAX];
        if (!getcwd(cwd, sizeof cwd)) fail("作業ディレクトリを読めない");
        if (rmdir(cwd) < 0) fail("作業ディレクトリを消せない");
    }
    int env_count = 0;
    while (ENVIRON[env_count]) env_count++;
    char **envp = must(calloc((size_t)env_count + (size_t)rawenv_count + 1, sizeof(char *)));
    for (int k = 0; k < env_count; k++) envp[k] = ENVIRON[k];
    for (int k = 0; k < rawenv_count; k++) envp[env_count + k] = (char *)rawenvs[k];
    envp[env_count + rawenv_count] = NULL;
    execve(argv[i], argv + i, envp);
    fail("試す処理を起動できない");
    return 125;
}

static int fixture(const char *self, int argc, char **argv) {
    char conf_name[PATH_MAX];
    snprintf(conf_name, sizeof conf_name, "%s.argv", self);
    int head_count = 0;
    char **head = read_argv(conf_name, &head_count);
    char **next = must(calloc((size_t)head_count + (size_t)argc + 1, sizeof(char *)));
    int k = 0;
    for (int i = 0; i < head_count; i++) next[k++] = head[i];
    for (int i = 2; i < argc; i++) next[k++] = argv[i];
    next[k] = NULL;
    execve(next[0], next, ENVIRON);
    fail("検査対象の写しを起動できない");
    return 125;
}

int main(int argc, char **argv) {
    char *self = self_path();
    const char *name = base_name(self);
    if (!strcmp(name, "gh") || !strcmp(name, "git") || !strcmp(name, "ssh")) return recorder(self, name, argc, argv);
    if (!strncmp(name, "fixture-", 8)) return fixture(self, argc, argv);
    if (argc >= 2 && !strcmp(argv[1], "launch")) return launcher(argc, argv);
    errno = EINVAL;
    fail("使い方: r4j_probe launch [設定…] -- <実行物> <引数…>");
    return 125;
}

#endif /* R4J_PARENT_SHIM */
