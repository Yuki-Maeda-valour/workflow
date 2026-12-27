/* R4D-3b(#544)の検査用の Git。比較器 check_diagnostic_private.py が C コンパイラで組み、条件ごとに写して使う。
 *
 *   <フォルダ>/git <引数…>
 *       起動された時の状態(引数・環境・作業場所・開いている fd)と、終わりまで読んだ標準入力を、
 *       `<フォルダ>/git.log` に 1 行の JSON で足す。次に `<フォルダ>/git.plan` を読む。
 *
 * git.plan の 1 行目は、本物の Git の絶対パス。2 行目からは決めた答えで、`<語> <動作> <値 1> <値 2>` の形。
 * 引数のどれかが <語> と同じ最初の行の動作を行い、当たる行が無ければ、標準入力を渡し直して本物の Git になる。
 *   reply <終了値> <16 進か ->   中身を標準出力へ書いて終わる
 *   fill <終了値> <バイト数>     決めた長さの `x` を書いて終わる
 *   hold <バイト数> -            決めた長さの `x` を書き、信号が来るまで終わらない(子の終了値を -15 に決めるため)
 *   kill <信号> -                自分に信号を送って終わる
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
#include <unistd.h>

extern char **environ;

static void die(const char *what) {
    fprintf(stderr, "r4d3b_git: %s: %s\n", what, strerror(errno));
    _exit(99);
}

static void write_all(int fd, const void *raw, size_t size) {
    const unsigned char *data = raw;
    while (size > 0) {
        ssize_t count = write(fd, data, size);
        if (count < 0) {
            if (errno == EINTR) continue;
            die("write");
        }
        data += count;
        size -= (size_t)count;
    }
}

static void fill(long count) {
    static char block[65536];
    memset(block, 'x', sizeof block);
    while (count > 0) {
        size_t part = count < (long)sizeof block ? (size_t)count : sizeof block;
        write_all(1, block, part);
        count -= (long)part;
    }
}

/* fd を終わりまで読む。長さを *size に入れて返す(終わりに NUL を足す)。 */
static char *read_all(int fd, size_t *size) {
    size_t room = 65536;
    char *data = malloc(room + 1);
    *size = 0;
    while (data) {
        ssize_t count = read(fd, data + *size, room - *size);
        if (count < 0) {
            if (errno == EINTR) continue;
            die("read");
        }
        if (count == 0) {
            data[*size] = '\0';
            return data;
        }
        *size += (size_t)count;
        if (*size == room) data = realloc(data, (room *= 2) + 1);
    }
    die("malloc");
    return NULL;
}

static void put_hex(FILE *out, const char *data, size_t size) {
    fputc('"', out);
    for (size_t i = 0; i < size; i++) fprintf(out, "%02x", (unsigned char)data[i]);
    fputc('"', out);
}

static void put_list(FILE *out, const char *name, char **items) {
    fprintf(out, "\"%s\":[", name);
    for (int i = 0; items[i]; i++) {
        if (i) fputc(',', out);
        put_hex(out, items[i], strlen(items[i]));
    }
    fprintf(out, "],");
}

static void beside(char *path, size_t room, const char *own, const char *suffix) {
    if (snprintf(path, room, "%s%s", own, suffix) >= (int)room) {
        errno = ENAMETOOLONG;
        die(own);
    }
}

static void answer(char *action, char *first, char *second) {
    long value = strtol(first, NULL, 10);
    if (!strcmp(action, "reply")) {
        /* 16 進を同じ場所で中身に直し、1 回で書く。 */
        size_t size = 0;
        for (char *at = second; at[0] && at[1]; at += 2) {
            char pair[3] = {at[0], at[1], '\0'};
            second[size++] = (char)strtoul(pair, NULL, 16);
        }
        write_all(1, second, size);
        _exit((int)value);
    }
    if (!strcmp(action, "fill")) {
        fill(strtol(second, NULL, 10));
        _exit((int)value);
    }
    if (!strcmp(action, "hold")) {
        fill(value);
        for (;;) pause();
    }
    if (!strcmp(action, "kill")) {
        struct rlimit none = {0, 0};
        setrlimit(RLIMIT_CORE, &none);
        kill(getpid(), (int)value);
    }
    errno = EINVAL;
    die(action);
}

int main(int argc, char **argv) {
    char path[4096], cwd[4096], *line = NULL;
    size_t size, input_size, plan_size;
    int comma = 0;
    /* ほかの fd を開く前に、受け継いだ fd を調べる。 */
    FILE *out = open_memstream(&line, &size);
    if (!out) die("open_memstream");
    fprintf(out, "{");
    put_list(out, "argv", argv);
    put_list(out, "env", environ);
    if (!getcwd(cwd, sizeof cwd)) die("getcwd");
    fprintf(out, "\"cwd\":");
    put_hex(out, cwd, strlen(cwd));
    fprintf(out, ",\"fds\":[");
    for (int fd = 0; fd < 1024; fd++)
        if (fcntl(fd, F_GETFD) >= 0) fprintf(out, "%s%d", comma++ ? "," : "", fd);
    char *input = read_all(0, &input_size);
    fprintf(out, "],\"stdin\":");
    put_hex(out, input, input_size);
    fprintf(out, "}\n");
    if (fclose(out) != 0) die("state");
    beside(path, sizeof path, argv[0], ".log");
    int log = open(path, O_CREAT | O_APPEND | O_WRONLY, 0600);
    if (log < 0) die(path);
    write_all(log, line, size);
    close(log);

    beside(path, sizeof path, argv[0], ".plan");
    int plan = open(path, O_RDONLY);
    if (plan < 0) die(path);
    char *rows = read_all(plan, &plan_size), *next, *real = strtok_r(rows, "\n", &next);
    close(plan);
    for (char *row = strtok_r(NULL, "\n", &next); row; row = strtok_r(NULL, "\n", &next)) {
        char *rest, *word = strtok_r(row, " ", &rest), *action = strtok_r(NULL, " ", &rest);
        char *first = strtok_r(NULL, " ", &rest), *second = strtok_r(NULL, " ", &rest);
        if (!second) {
            errno = EINVAL;
            die("plan");
        }
        for (int i = 1; i < argc; i++)
            if (!strcmp(argv[i], word)) answer(action, first, second);
    }
    /* 読み切った標準入力を、名前を消したファイルで渡し直す。 */
    beside(path, sizeof path, argv[0], ".stdin");
    int again = open(path, O_CREAT | O_EXCL | O_RDWR, 0600);
    if (again < 0 || unlink(path) != 0) die(path);
    write_all(again, input, input_size);
    if (lseek(again, 0, SEEK_SET) != 0 || dup2(again, 0) != 0) die("stdin");
    if (again != 0) close(again);
    argv[0] = real;
    execv(real, argv);
    die(real);
    return 99;
}
