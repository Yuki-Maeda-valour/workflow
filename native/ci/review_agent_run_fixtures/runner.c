/*
 * R4X-5 の偽のランナー(check_review_agent_run.py が cc で組み、`codex`・`gemini`・`cursor-agent`・表に無い名前で PATH に置く)。
 *
 * 台本・印・記録の部品は、implement_agent_run_fixtures/runner.c をそのまま使う(main だけを替える)。記録の名前は、どのランナーでも
 * `codex` にそろえる。違うのは次の 2 つ。
 * - 段の見分け: `--help` だけなら help、`<命令> --help` なら subhelp、引数のどれかがプローブの本文を含めば probe、ほかは run。
 * - 台本が無いときの出力: ヘルプは 3 つの既定ランナーの読み取り専用のフラグ、プローブは pong、本実行は指摘の JSON。
 */
#define main implement_runner_main
#include "../implement_agent_run_fixtures/runner.c"
#undef main

#define PING "ping と 1 語だけ返答してください。"
#define HELP_TEXT "usage --sandbox <read-only> --approval-mode <plan> --mode <ask>\n"
#define ANSWER                                                                                                          \
    "```json\n{\"verdict\":\"CHANGES_REQUESTED\",\"issues\":[{\"file\":\"a.ts\",\"line\":3,\"category\":\"規約\","     \
    "\"severity\":\"minor\",\"description\":\"名前\",\"suggestion\":\"直す\"}]}\n```\n"

static const char *review_stage(int argc, char **argv) {
    if (argc == 2 && strcmp(argv[1], "--help") == 0) return "help";
    if (argc == 3 && strcmp(argv[2], "--help") == 0) return "subhelp";
    for (int i = 1; i < argc; i++)
        if (strstr(argv[i], PING)) return "probe";
    return "run";
}

static void say(int fd, const char *text) { emit(fd, text, strlen(text)); }

int main(int argc, char **argv) {
    fsize_known = getrlimit(RLIMIT_FSIZE, &fsize_original) == 0;
    raise_fsize(1);
    read_conf("codex");
    int fd = -1;
    int count = open_record("codex", &fd);
    char path[PATH_MAX];
    snprintf(stage, sizeof stage, "%s", review_stage(argc, argv));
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
        if (strcmp(stage, "help") == 0) say(1, HELP_TEXT);
        else if (strcmp(stage, "subhelp") == 0) say(1, "sub\n");
        else if (strcmp(stage, "probe") == 0) {
            say(1, "pong\n");
            say(2, "model: m-1\n");
        } else {
            say(1, ANSWER);
            say(2, "ERRTXT\n");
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
