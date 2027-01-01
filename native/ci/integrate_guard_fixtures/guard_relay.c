/* R4M-2 の比較の中継。記録用の包み(`probe.c`)が本物の `git` として起動する。`ssh` の名前で置くと、記録して決めた答えを返す。

   ビルド: cc -O1 -DREAL_GIT='"<絶対パス>"' -DREAL_GREP='""' -o relay guard_relay.c
   - 決めた動作が無い起動では、何も変えずに本物の `git` を exec する(fetch だけは、手元の origin を読めるように通信の種類を足す)。シェルは信号の扱いと環境を変えるので使わない。
   - R4M_RELAY は指定のファイル。1 行はタブ区切り:
     `url <fetch|push> <URL>`: `git … remote get-url [--push] --all origin` への答え(書いた順に全部)。
     `ssh <終了値> <出力の 16 進>`: `ssh` の答え。無ければ終了 255。
     `rule <回数> <引数に含まれる文字> <before|after> <exit|sleep|signal|index|config> <値>`: 本体(R4M_RELAY_MAIN の番号)が直に起動した git だけに
     当てる。`after` は本物の git を流し終えてから、`before` は流さずに行う。`signal` は本体へ送り、終了値 0 で終わる。
     SIGINT だけは、0.5 秒待ってから送り、本体がこの中継を止めるまで待つ。`index` は、ファイル <値> のとおりに index を変えてから、流していなければ本物の git へ進む。
     `config` は、`<名前>=<値>` を共有の設定に書いてから、同じように進む。
     `child <回数> <引数に含まれる文字> <値>`: 本体の子の中の git(本体が直に起動していない物)だけに当てる。0.5 秒待ち、親をたどって
     見つけた本体の直接の子だけへ信号 <値> を送り、1 秒待ってから本物の git へ進む。送る前に `<指定のファイル>.child` へ 1 行書く:
     行の番号・本体の番号・この起動のセッションの番号・送り先の親の番号・送り先の最後の引数。/proc を読むので Linux だけで使う。
   - 規則が当たるたびに、動作の前に `<指定のファイル>.fired` へ 1 行書く: 行の番号・MERGE_HEAD の有無・今のブランチの番号・
     本物の git の終了値(流していないか、受け取れなければ `-`)。比較器が、狙いの時点に届いたことを確かめる。
   ビルドに -DSHOW を付けると、受け取った信号の扱いと環境を出して終わる(中継を通しても変わらないことの確かめ用)。 */
#define main probe_main
#include "../review_guard_fixtures/probe.c"
#undef main

#ifdef SHOW
int main(void) {
    sigset_t blocked;
    sigprocmask(SIG_SETMASK, NULL, &blocked);
    for (int number = 1; number < 32; number++) {
        struct sigaction action;
        if (sigaction(number, NULL, &action)) continue;
        printf("%d %s %d\n", number, action.sa_handler == SIG_IGN ? "ignore" : action.sa_handler == SIG_DFL ? "default" : "other", sigismember(&blocked, number));
    }
    for (char **item = environ; *item; item++) printf("%s\n", *item);
    return 0;
}
#else

static void bad(void) { die("r4m_relay: line\n"); }

static void read_line(const char *path, char *into, size_t size) {
    FILE *file = fopen(path, "r");
    into[0] = 0;
    if (!file) return;
    if (!fgets(into, (int)size, file)) into[0] = 0;
    into[strcspn(into, "\n")] = 0;
    fclose(file);
}

/* 今の状態を 1 行書く。`argv` は `git -C <root> …`。 */
static void fired(const char *spec, int number, char **argv, const char *status) {
    char path[4096], head[4096], tip[4096], line[8192];
    if (!argv[1] || strcmp(argv[1], "-C") || !argv[2]) die("r4m_relay: root\n");
    snprintf(path, sizeof path, "%s/.git/HEAD", argv[2]);
    read_line(path, head, sizeof head);
    if (!strncmp(head, "ref: ", 5)) {
        snprintf(path, sizeof path, "%s/.git/%s", argv[2], head + 5);
        read_line(path, tip, sizeof tip);
    } else snprintf(tip, sizeof tip, "%s", head);
    snprintf(path, sizeof path, "%s/.git/MERGE_HEAD", argv[2]);
    int size = snprintf(line, sizeof line, "%d\t%d\t%s\t%s\n", number, access(path, F_OK) == 0, tip, status);
    snprintf(path, sizeof path, "%s.fired", spec);
    int fd = open(path, O_WRONLY | O_CREAT | O_APPEND, 0600);
    if (fd < 0) die("r4m_relay: fired\n");
    all(fd, line, (size_t)size);
    close(fd);
}

/* 当たった回数を 1 つ増やして返す。 */
static long count(const char *spec, int number) {
    char path[4096];
    struct stat info;
    snprintf(path, sizeof path, "%s.%d", spec, number);
    int fd = open(path, O_WRONLY | O_CREAT | O_APPEND, 0600);
    if (fd < 0) die("r4m_relay: count\n");
    all(fd, ".", 1);
    if (fstat(fd, &info)) die("r4m_relay: count\n");
    close(fd);
    return (long)info.st_size;
}

/* `-C <フォルダ>` のリポジトリの index を、ファイルの中身のとおりに変える。 */
static void change_index(char **argv, const char *path) {
    int result;
    pid_t child = fork();
    if (child < 0) die("r4m_relay: fork\n");
    if (child == 0) {
        int fd = open(path, O_RDONLY);
        if (fd < 0 || dup2(fd, 0) < 0 || chdir(argv[2])) die("r4m_relay: index\n");
        execl(REAL_GIT, "git", "update-index", "--index-info", (char *)NULL);
        die("r4m_relay: exec\n");
    }
    if (waitpid(child, &result, 0) != child || result) die("r4m_relay: index\n");
}

/* `-C <フォルダ>` のリポジトリの設定に、`<名前>=<値>` を書く。 */
static void change_config(char **argv, char *pair) {
    int result;
    char *value = strchr(pair, '=');
    if (!value) bad();
    *value++ = 0;
    pid_t child = fork();
    if (child < 0) die("r4m_relay: fork\n");
    if (child == 0) {
        execl(REAL_GIT, "git", "-C", argv[2], "config", pair, value, (char *)NULL);
        die("r4m_relay: exec\n");
    }
    if (waitpid(child, &result, 0) != child || result) die("r4m_relay: config\n");
}

static void act(const char *what, const char *value) {
    if (!strcmp(what, "exit")) _exit(atoi(value));
    if (!strcmp(what, "sleep")) {
        sleep((unsigned)atoi(value));
        _exit(0);
    }
    if (strcmp(what, "signal")) bad();
    /* 本体がまだ子の起動の途中(旧版では `Popen` の中)なら、SIGINT を受けた本体は、子を止めずに終わる(両版とも)。
       この競り合いは比べない(管理担当の判断。2026-11-28・2026-12-27)ので、起動が済むのを待って送る。 */
    if (atoi(value) == SIGINT) usleep(500000);
    if (kill(getppid(), atoi(value))) die("r4m_relay: kill\n");
    if (atoi(value) == SIGINT) sleep(20);
    _exit(0);
}

/* /proc から読んだ、親の番号。 */
static long parent_of(long pid) {
    char path[64], text[4096];
    long parent;
    snprintf(path, sizeof path, "/proc/%ld/stat", pid);
    read_line(path, text, sizeof text);
    char *end = strrchr(text, ')');
    if (!end || sscanf(end + 1, " %*c %ld", &parent) != 1) die("r4m_relay: parent\n");
    return parent;
}

/* 本体 `main_pid` の直接の子へ、信号を送る。旧版では、git の親が本体の孫のことがあるので、親をたどって選ぶ。 */
static void signal_child(const char *spec, int number, long main_pid, int value) {
    char path[4096], line[8192], words[4096];
    long target = (long)getppid(), parent;
    while ((parent = parent_of(target)) != main_pid) {
        if (parent <= 1) die("r4m_relay: not below main\n");
        target = parent;
    }
    snprintf(path, sizeof path, "/proc/%ld/cmdline", target);
    int fd = open(path, O_RDONLY);
    ssize_t size = fd < 0 ? -1 : read(fd, words, sizeof words - 1);
    if (size < 1) die("r4m_relay: cmdline\n");
    close(fd);
    words[size] = 0;
    size_t last = (size_t)size - 1;
    while (last > 0 && words[last - 1]) last--;
    usleep(500000);
    int length = snprintf(line, sizeof line, "%d\t%ld\t%ld\t%ld\t%s\n", number, main_pid, (long)getsid(0), parent_of(target), words + last);
    snprintf(path, sizeof path, "%s.child", spec);
    if ((fd = open(path, O_WRONLY | O_CREAT | O_APPEND, 0600)) < 0) die("r4m_relay: child\n");
    all(fd, line, (size_t)length);
    close(fd);
    if (kill((pid_t)target, value)) die("r4m_relay: kill\n");
    sleep(1);
}

static void answer(const char *hex) {
    for (size_t i = 0; hex[i] && hex[i + 1]; i += 2) {
        unsigned byte;
        if (sscanf(hex + i, "%2x", &byte) != 1) bad();
        char c = (char)byte;
        all(1, &c, 1);
    }
}

int main(int argc, char **argv) {
    const char *slash = strrchr(argv[0], '/');
    int is_ssh = !strcmp(slash ? slash + 1 : argv[0], "ssh");
    const char *spec = getenv("R4M_RELAY"), *main_pid = getenv("R4M_RELAY_MAIN");
    if (is_ssh) {
        const char *log = getenv("R4V_PROBE_LOG");
        if (log) {
            char number[32];
            struct sigaction action;
            field("tool", "ssh", 3);
            snprintf(number, sizeof number, "%ld", (long)getppid());
            field("ppid", number, strlen(number));
            sigaction(SIGCHLD, NULL, &action);
            const char *how = action.sa_handler == SIG_IGN ? "ignore" : "default";
            field("sigchld", how, strlen(how));
            for (int i = 0; i < argc; i++) field("arg", argv[i], strlen(argv[i]));
            for (char **item = environ; *item; item++) field("env", *item, strlen(*item));
            field("end", "", 0);
            int fd = open(log, O_WRONLY | O_CREAT | O_APPEND, 0600);
            if (fd < 0) die("r4m_relay: log\n");
            all(fd, buffer, used);
            close(fd);
        }
    }
    static char line[1 << 17], joined[1 << 17];
    FILE *file = spec ? fopen(spec, "r") : NULL;
    if (spec && !file) die("r4m_relay: open\n");
    size_t length = 0;
    joined[0] = 0;
    for (int i = 1; i < argc; i++) {
        size_t size = strlen(argv[i]);
        if (length + size + 2 > sizeof joined) break;
        joined[length++] = ' ';
        memcpy(joined + length, argv[i], size + 1);
        length += size;
    }
    /* origin は手元のフォルダなので、通信の種類が決めた値のときだけ、fetch に手元の接続も許す。違う値なら、本物の git が拒んで見つかる。
       子の環境の記録は、手前の包みが終えている。 */
    const char *kinds = getenv("GIT_ALLOW_PROTOCOL");
    if (!is_ssh && strstr(joined, " fetch ") && kinds && !strcmp(kinds, "https:ssh") && setenv("GIT_ALLOW_PROTOCOL", "https:ssh:file", 1)) die("r4m_relay: protocol\n");
    const char *asked = strstr(joined, " remote get-url --push --all origin") ? "push" : strstr(joined, " remote get-url --all origin") ? "fetch" : NULL;
    int direct = main_pid && atol(main_pid) == (long)getppid(), number = 0, answered = 0;
    while (file && fgets(line, sizeof line, file)) {
        char *cursor = line, *kind;
        number++;
        line[strcspn(line, "\n")] = 0;
        if (!(kind = strsep(&cursor, "\t"))) bad();
        if (!strcmp(kind, "url")) {
            char *side = strsep(&cursor, "\t");
            if (!side || !cursor) bad();
            if (!is_ssh && asked && !strcmp(asked, side)) {
                all(1, cursor, strlen(cursor));
                all(1, "\n", 1);
                answered = 1;
            }
        } else if (!strcmp(kind, "ssh")) {
            char *code = strsep(&cursor, "\t");
            if (!code || !cursor) bad();
            if (is_ssh) {
                answer(cursor);
                _exit(atoi(code));
            }
        } else if (!strcmp(kind, "child")) {
            char *part[3];
            for (int i = 0; i < 3; i++) if (!(part[i] = strsep(&cursor, "\t"))) bad();
            if (is_ssh || direct || !main_pid || !strstr(joined, part[1]) || count(spec, number) != atol(part[0])) continue;
            signal_child(spec, number, atol(main_pid), atoi(part[2]));
        } else if (!strcmp(kind, "rule")) {
            char *part[5];
            for (int i = 0; i < 5; i++) if (!(part[i] = strsep(&cursor, "\t"))) bad();
            if (is_ssh || !direct || !strstr(joined, part[1]) || count(spec, number) != atol(part[0])) continue;
            char status[32] = "-";
            if (!strcmp(part[2], "after")) {
                int result;
                pid_t done, child = fork();
                if (child < 0) die("r4m_relay: fork\n");
                if (child == 0) {
                    execv(REAL_GIT, argv);
                    die("r4m_relay: exec\n");
                }
                while ((done = waitpid(child, &result, 0)) < 0 && errno == EINTR) {}
                /* SIGCHLD を無視した起動では、終わりを待った後に ECHILD が返る。 */
                if (done == child) snprintf(status, sizeof status, "%d", WIFEXITED(result) ? WEXITSTATUS(result) : -WTERMSIG(result));
                else if (errno != ECHILD) die("r4m_relay: wait\n");
            } else if (strcmp(part[2], "before")) bad();
            fired(spec, number, argv, status);
            int setting = !strcmp(part[3], "config");
            if (setting || !strcmp(part[3], "index")) {
                if (setting) change_config(argv, part[4]);
                else change_index(argv, part[4]);
                if (status[0] != '-') _exit(atoi(status));
                break;
            }
            act(part[3], part[4]);
        } else bad();
    }
    if (file) fclose(file);
    if (is_ssh) _exit(255);
    if (answered) _exit(0);
    execv(REAL_GIT, argv);
    die("r4m_relay: exec\n");
    return 1;
}
#endif
