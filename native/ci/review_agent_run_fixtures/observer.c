/*
 * R4X-5 の観測用の包み(check_review_agent_run.py が cc で組む)。
 *
 * 記録・止め所・待ちの印は、implement_agent_fixtures/observer.c の部品をそのまま使う(OBSERVER_LIBRARY を定義して取り込む)。
 * このファイルが持つのは、review-agent.sh の行に合わせた地点の分け方と、python3・jq の扱いだけ。
 *
 * - 地点(どれも、本物を動かす前に止まる):
 *   - cat: 引数なしは schema-cat(104 行。数えない)。読むファイルの名前と何回目かで分ける。
 *       raw.txt           1 回目 block-cat(ログの節)・2 回目 out-cat(どちらも無い道の最後の出力)
 *       normalized.json   1 回目 norm-cat(ログの節)・2 回目 out-cat(最後の出力)
 *       raw_verdict.txt   verdict-cat
 *       probe.txt・probe.err・raw.err・jq.err   log-cat(ほかのログの節)
 *       ほか              cat(817 行のプロンプト)
 *   - python3: `-I -B -` は normalize(978 行)・`-I -B -c` は norm-written(1176 行の形の確かめ)・`-I -S -c` は swap-check(166 行)。
 *     ほかの形(`-B` か `-I` の付け忘れを含む)は unknown になり、不合格になる。
 *   - jq: いつも jq(起動した順に数える)。`-e` の起動(1180 行)は、止める地点が norm-written でも止まる。
 *   - grep -qw は help-grep。timeout・gtimeout は、確かめの形なら timeout-check。cut は bin-basename に数える。
 *   - date は date(記録の日時)か date-seconds。tr は、853 行の形なら count-tr、1189 行の形なら verdict-tr、
 *     1095 行の形なら block-tr、1125 行の形なら names-tr。
 *   - mkdir・dirname・basename は、R4X-4 の包みと同じ。
 * - python3: 本物は、実体のパスを argv[0] にして起動する(本家の Python は、argv[0] から標準ライブラリを探すため)。
 *   conf に本物が無ければ、印 `stop/python3-launched` を残して、終了値 97 で終わる(Rust の側)。
 * - sleep: 待ちの印(`stop/waits`)を書いてから、本物に替わる。
 */
#define OBSERVER_LIBRARY
#include "../implement_agent_fixtures/observer.c"

static const char *leaf_of(int argc, char **argv) {
    const char *slash = argc > 1 ? strrchr(argv[argc - 1], '/') : NULL;
    return slash ? slash + 1 : argc > 1 ? argv[argc - 1] : "";
}

static int is(const char *a, const char *b) { return strcmp(a, b) == 0; }

/* この起動の地点の名前(count は、この道具の何番目の起動か)。 */
static const char *review_point(const char *tool, int count, int argc, char **argv) {
    if (is(tool, "cat")) {
        const char *leaf = leaf_of(argc, argv);
        if (argc == 1) return "schema-cat";
        if (argc != 2) return "unknown";
        if (is(leaf, "raw.txt")) return count_point("cat-raw") == 1 ? "block-cat" : "out-cat";
        if (is(leaf, "normalized.json")) return count_point("cat-norm") == 1 ? "norm-cat" : "out-cat";
        if (is(leaf, "raw_verdict.txt")) return "verdict-cat";
        if (is(leaf, "probe.txt") || is(leaf, "probe.err") || is(leaf, "raw.err") || is(leaf, "jq.err")) return "log-cat";
        return "cat";
    }
    if (is(tool, "python3")) {
        if (argc > 3 && is(argv[1], "-I") && is(argv[2], "-B")) {
            if (is(argv[3], "-")) return "normalize";
            if (is(argv[3], "-c")) return "norm-written";
        }
        return argc > 3 && is(argv[1], "-I") && is(argv[2], "-S") && is(argv[3], "-c") ? "swap-check" : "unknown";
    }
    if (is(tool, "tr")) {
        if (argc == 3 && is(argv[1], "-d")) return "count-tr";
        if (argc == 3 && is(argv[1], "\\000") && is(argv[2], "\\001")) return "block-tr";
        if (argc == 3 && is(argv[1], "\\000\\200-\\377") && is(argv[2], "?")) return "names-tr";
        return argc == 3 && is(argv[1], "[:lower:]") && is(argv[2], "[:upper:]") ? "verdict-tr" : "unknown";
    }
    if (is(tool, "cut")) return argc == 2 && is(argv[1], "-c1-60") ? "bin-basename" : "unknown";
    if (is(tool, "wc")) return argc == 2 && is(argv[1], "-c") ? "wc" : "unknown";
    if (is(tool, "date")) {
        if (argc == 2 && is(argv[1], "+%Y-%m-%d %H:%M:%S")) return "date";
        return argc == 2 && is(argv[1], "+%s") ? "date-seconds" : "unknown";
    }
    if (is(tool, "mktemp")) return argc == 2 && is(argv[1], "-d") ? "mktemp" : "unknown";
    if (is(tool, "rm")) return argc == 3 && is(argv[1], "-rf") ? "rm" : "unknown";
    return point_of(tool, count, argc, argv);
}

static int copies_onto_itself(int argc, char **argv) {
    struct stat from, to;
    return argc == 2 && stat(argv[1], &from) == 0 && fstat(1, &to) == 0 && S_ISREG(to.st_mode) && to.st_size > 0 &&
           from.st_dev == to.st_dev && from.st_ino == to.st_ino;
}

int main(int argc, char **argv) {
    /* 記録を書く間だけ RLIMIT_FSIZE の軟らかい上限を上げ、本物を起動する前に戻す。 */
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
    int fd = -1;
    int count = open_record(tool, &fd);
    const char *point = review_point(tool, count, argc, argv);
    int visit = count_point(point);
    put_field(fd, "point", point, strlen(point));
    record_args_env(fd, argc, argv);
    record(fd);
    if (is(tool, "cat") && copies_onto_itself(argc, argv)) put_str(fd, "itself 1\n");
    close(fd);
    if (stops_at(point) && visit == atoi(conf_nth)) stop_here(conf_stop);
    else if (is(tool, "jq") && argc > 1 && is(argv[1], "-e") && stops_at("norm-written")) stop_here(conf_stop);
    if (!conf_real[0]) {
        if (!is(tool, "python3")) {
            errno = ENOENT;
            fail("conf real");
        }
        char mark[PATH_MAX];
        snprintf(mark, sizeof mark, "%s/python3-launched", conf_stopdir);
        fd = open(mark, O_WRONLY | O_CREAT | O_CLOEXEC, 0600);
        if (fd >= 0) close(fd);
        return 97;
    }
    if (is(tool, "sleep") && argc > 1) mark_wait(argv[1]);
    if (is(tool, "python3")) argv[0] = conf_real;
    if (have_limit) setrlimit(RLIMIT_FSIZE, &original);
    execve(conf_real, argv, environ);
    fail("execve");
    return 125;
}
