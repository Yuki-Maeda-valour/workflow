/* R4D-5(#487)の検査用の Git。比較器 check_diagnostic_views.py が C コンパイラで組み、条件ごとに写して使う。
 *
 *   <フォルダ>/git <引数…>
 *       起動された時の状態(引数・環境・作業場所・開いている fd)と、終わりまで読んだ標準入力を、
 *       `<フォルダ>/git.log` に 1 行の JSON で足す。次に `<フォルダ>/git.plan` を読む。
 *
 * git.plan の 1 行目は、本物の Git の絶対パス。2 行目からは、`<語の 16 進> <回> <動作> <値 1> <値 2>` の形。
 * 引数のどれかが <語> と同じ呼び出しを、専用の管理領域(環境変数 GIT_DIR の親のフォルダ)ごとに数え、<回> 回目
 * (0 なら毎回)の呼び出しで動作を行う。行は上から見る。最初の 2 つの動作の後は次の行へ進み、当たる行が無くなれば、
 * 標準入力を渡し直して本物の Git になる。
 *   change <パスの 16 進> <やり方>  ファイルを変える。やり方は、`write:<16 進>`(書き直す。無ければ作る)・
 *                                `mode:<8 進>`・`remove:`・`rename:<16 進>`・`link:<16 進>`(リンクに替える)
 *   trap - -                     専用の管理領域の中に、中身のあるフォルダを作って 0500 にする(後始末を失敗させる)
 *   signal <信号> -              親に信号を送り、信号が来るまで終わらない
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
#include <sys/stat.h>
#include <unistd.h>

extern char **environ;

static void die(const char *what) {
    fprintf(stderr, "r4d5_git: %s: %s\n", what, strerror(errno));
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

/* 16 進を同じ場所で中身に直す。長さを返す(終わりに NUL を足す)。 */
static size_t unhex(char *text) {
    size_t size = 0;
    for (char *at = text; at[0] && at[1]; at += 2) {
        char pair[3] = {at[0], at[1], '\0'};
        text[size++] = (char)strtoul(pair, NULL, 16);
    }
    text[size] = '\0';
    return size;
}

static void write_file(const char *path, const char *data, size_t size) {
    int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd < 0) die(path);
    write_all(fd, data, size);
    close(fd);
}

/* 専用の管理領域(GIT_DIR の親のフォルダ)の中のパス。 */
static void inside(char *path, size_t room, const char *name) {
    const char *folder = getenv("GIT_DIR");
    if (!folder) {
        errno = EINVAL;
        die("GIT_DIR");
    }
    if (snprintf(path, room, "%s/../%s", folder, name) >= (int)room) {
        errno = ENAMETOOLONG;
        die(name);
    }
}

/* この行に当たった呼び出しの数(今の 1 回を含む)。 */
static long times(int row) {
    char name[64], path[4096];
    struct stat info;
    snprintf(name, sizeof name, "count-%d", row);
    inside(path, sizeof path, name);
    int fd = open(path, O_WRONLY | O_CREAT | O_APPEND, 0600);
    if (fd < 0) die(path);
    write_all(fd, "x", 1);
    if (fstat(fd, &info) != 0) die(path);
    close(fd);
    return (long)info.st_size;
}

static void change(char *path, char *how) {
    char *value = strchr(how, ':');
    int failed = 0;
    if (!value) {
        errno = EINVAL;
        die(how);
    }
    *value++ = '\0';
    unhex(path);
    if (!strcmp(how, "mode")) failed = chmod(path, (mode_t)strtol(value, NULL, 8));
    else if (!strcmp(how, "remove")) failed = unlink(path);
    else {
        size_t size = unhex(value);
        if (!strcmp(how, "write")) write_file(path, value, size);
        else if (!strcmp(how, "rename")) failed = rename(path, value);
        else if (!strcmp(how, "link")) failed = unlink(path) || symlink(value, path);
        else {
            errno = EINVAL;
            die(how);
        }
    }
    if (failed) die(path);
}

static void trap(void) {
    char folder[4096], file[4096 + 8];
    inside(folder, sizeof folder, "trap");
    if (mkdir(folder, 0700) != 0) die(folder);
    snprintf(file, sizeof file, "%s/file", folder);
    write_file(file, "x", 1);
    if (chmod(folder, 0500) != 0) die(folder);
}

/* 決めた動作。戻るのは、本物の Git へ進む動作だけ。 */
static void answer(char *action, char *first, char *second) {
    long value = strtol(first, NULL, 10);
    if (!strcmp(action, "change")) {
        change(first, second);
        return;
    }
    if (!strcmp(action, "trap")) {
        trap();
        return;
    }
    if (!strcmp(action, "signal")) {
        if (kill(getppid(), (int)value) != 0) die(action);
        for (;;) pause();
    }
    if (!strcmp(action, "reply")) {
        /* 1 回で書く。`-` は空。 */
        size_t size = unhex(second);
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
    int number = 0;
    for (char *row = strtok_r(NULL, "\n", &next); row; row = strtok_r(NULL, "\n", &next)) {
        char *rest, *word = strtok_r(row, " ", &rest), *turn = strtok_r(NULL, " ", &rest);
        char *action = strtok_r(NULL, " ", &rest), *first = strtok_r(NULL, " ", &rest);
        char *second = strtok_r(NULL, " ", &rest);
        int found = 0;
        if (!second) {
            errno = EINVAL;
            die("plan");
        }
        number++;
        unhex(word);
        for (int i = 1; i < argc; i++) found |= !strcmp(argv[i], word);
        if (!found) continue;
        long now = times(number), wanted = strtol(turn, NULL, 10);
        if (wanted == 0 || wanted == now) answer(action, first, second);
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
