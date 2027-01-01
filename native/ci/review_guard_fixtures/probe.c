/* R4V の比較の、`git` と `grep` の記録用の包み。`PATH` の先頭に `git`・`grep` の名前で置く。
   `bash` の名前で置くと、事前検査の代わりになる: 記録(渡った SIGCHLD の扱い)だけを残して、終了 0 で終わる。`--git-env` のときだけ、本物の bash へ進む。

   ビルド: cc -O1 -DREAL_GIT='"<絶対パス>"' -DREAL_GREP='"<絶対パス>"' -o probe probe.c
   - R4V_PROBE_LOG があれば、1 回の起動ごとに 1 つの記録を追記する。記録は、名前の付いた欄を
     `<欄><空白><長さ>\n<生のバイト>\n` で並べ、`end 0\n\n` で終える: tool・ppid・sigchld(ignore・default)・arg(引数ごと)・
     env(変数ごと)・stdin(標準入力の中身。`/dev/null` は stdin-null)。
   - R4V_PROBE_RULES があれば、親が R4V_PROBE_MAIN の番号の起動だけ、規則を当てる。1 行は、タブ区切りで
     `<道具> <回数> <引数に含まれる文字> <動作> <値>`。引数は空白 1 つでつないで照らす。規則ごとに、当たった回数を
     `<規則のファイル>.<行>` の大きさで数える。
     動作: exit(値の終了値で終わる)・out(値の 16 進を標準出力へ書いて終了 0)・sigint(親へ SIGINT を送ってから、3 秒待って終わる)・
     sleep(値の秒だけ待って終わる)・exec-exit(本物を流してから、値の終了値で終わる)。
   Mac でも組める(/proc も GNU の拡張も使わない)。 */
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;

static char *buffer;
static size_t used, room;

static void die(const char *text) {
    (void)!write(2, text, strlen(text));
    _exit(96);
}

static void put(const void *data, size_t size) {
    if (used + size > room) {
        room = (used + size) * 2 + 4096;
        buffer = realloc(buffer, room);
        if (!buffer) die("r4v_probe: memory\n");
    }
    memcpy(buffer + used, data, size);
    used += size;
}

static void field(const char *name, const void *data, size_t size) {
    char head[64];
    int n = snprintf(head, sizeof head, "%s %zu\n", name, size);
    put(head, (size_t)n);
    put(data, size);
    put("\n", 1);
}

static void all(int fd, const char *data, size_t size) {
    while (size) {
        ssize_t n = write(fd, data, size);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) die("r4v_probe: write\n");
        data += n;
        size -= (size_t)n;
    }
}

static void rules(const char *tool, int argc, char **argv) {
    const char *path = getenv("R4V_PROBE_RULES"), *main_pid = getenv("R4V_PROBE_MAIN");
    char line[65536], joined[65536] = "";
    int number = 0;
    if (!path) return;
    if (!main_pid) die("r4v_probe: R4V_PROBE_MAIN\n");
    if (atol(main_pid) != (long)getppid()) return;
    for (int i = 1; i < argc; i++) {
        if (strlen(joined) + strlen(argv[i]) + 2 > sizeof joined) die("r4v_probe: args\n");
        if (i > 1) strcat(joined, " ");
        strcat(joined, argv[i]);
    }
    FILE *file = fopen(path, "r");
    if (!file) die("r4v_probe: rules\n");
    while (fgets(line, sizeof line, file)) {
        char *part[5], *cursor = line;
        number++;
        line[strcspn(line, "\n")] = 0;
        for (int i = 0; i < 5; i++) {
            part[i] = strsep(&cursor, "\t");
            if (!part[i]) die("r4v_probe: rule\n");
        }
        if (strcmp(part[0], tool) || !strstr(joined, part[2])) continue;
        char counter[4096];
        struct stat info;
        snprintf(counter, sizeof counter, "%s.%d", path, number);
        int fd = open(counter, O_WRONLY | O_CREAT | O_APPEND, 0600);
        if (fd < 0) die("r4v_probe: counter\n");
        all(fd, ".", 1);
        if (fstat(fd, &info)) die("r4v_probe: counter\n");
        close(fd);
        if (info.st_size != atol(part[1])) continue;
        if (!strcmp(part[3], "exit")) _exit(atoi(part[4]));
        if (!strcmp(part[3], "sleep")) {
            sleep((unsigned)atoi(part[4]));
            _exit(0);
        }
        if (!strcmp(part[3], "sigint")) {
            kill(getppid(), SIGINT);
            sleep(3);
            _exit(0);
        }
        if (!strcmp(part[3], "out")) {
            size_t length = strlen(part[4]) / 2;
            for (size_t i = 0; i < length; i++) {
                unsigned byte;
                sscanf(part[4] + 2 * i, "%2x", &byte);
                char c = (char)byte;
                all(1, &c, 1);
            }
            _exit(0);
        }
        if (!strcmp(part[3], "exec-exit")) {
            pid_t child = fork();
            if (child < 0) die("r4v_probe: fork\n");
            if (child == 0) return;
            int status;
            while (waitpid(child, &status, 0) < 0 && errno == EINTR) {}
            _exit(atoi(part[4]));
        }
        die("r4v_probe: action\n");
    }
    fclose(file);
}

int main(int argc, char **argv) {
    const char *slash = strrchr(argv[0], '/');
    const char *tool = slash ? slash + 1 : argv[0];
    const char *real = !strcmp(tool, "git") ? REAL_GIT : !strcmp(tool, "grep") ? REAL_GREP : NULL;
    int stands_in = !strcmp(tool, "bash");
    const char *log = getenv("R4V_PROBE_LOG");
    if (!real && !stands_in) die("r4v_probe: name\n");
    /* git に渡す組を作る呼出しは、事前検査ではない。記録せず、本物の bash で動かす。 */
    for (int i = 1; stands_in && i < argc; i++) if (!strcmp(argv[i], "--git-env")) {
        execv(REAL_BASH, argv);
        die("r4v_probe: bash\n");
    }
    if (log) {
        char number[32];
        struct stat in, null;
        struct sigaction action;
        field("tool", tool, strlen(tool));
        snprintf(number, sizeof number, "%ld", (long)getppid());
        field("ppid", number, strlen(number));
        sigaction(SIGCHLD, NULL, &action);
        const char *how = action.sa_handler == SIG_IGN ? "ignore" : "default";
        field("sigchld", how, strlen(how));
        for (int i = 0; i < argc; i++) field("arg", argv[i], strlen(argv[i]));
        for (char **item = environ; *item; item++) field("env", *item, strlen(*item));
        int wants = !strcmp(tool, "grep");
        for (int i = 1; i < argc; i++) if (!strcmp(argv[i], "--stdin")) wants = 1;
        if (fstat(0, &in)) {
            field("stdin-closed", "", 0);
        } else if (!stat("/dev/null", &null) && S_ISCHR(in.st_mode) && in.st_rdev == null.st_rdev) {
            field("stdin-null", "", 0);
        } else if (wants) {
            char name[] = "/tmp/r4v-probe-XXXXXX", block[65536];
            size_t start, size = 0;
            char *data = NULL;
            ssize_t n;
            int fd = mkstemp(name);
            if (fd < 0) die("r4v_probe: mkstemp\n");
            unlink(name);
            while ((n = read(0, block, sizeof block)) != 0) {
                if (n < 0) {
                    if (errno == EINTR) continue;
                    die("r4v_probe: read\n");
                }
                all(fd, block, (size_t)n);
                data = realloc(data, size + (size_t)n);
                if (!data) die("r4v_probe: memory\n");
                memcpy(data + size, block, (size_t)n);
                size += (size_t)n;
            }
            (void)start;
            field("stdin", data ? data : "", size);
            free(data);
            if (lseek(fd, 0, SEEK_SET) || dup2(fd, 0) != 0) die("r4v_probe: seek\n");
            close(fd);
        } else {
            field("stdin-other", "", 0);
        }
        field("end", "", 0);
        int fd = open(log, O_WRONLY | O_CREAT | O_APPEND, 0600);
        if (fd < 0) die("r4v_probe: log\n");
        all(fd, buffer, used);
        close(fd);
    }
    if (stands_in) _exit(0);
    rules(tool, argc, argv);
    execv(real, argv);
    die("r4v_probe: exec\n");
}
