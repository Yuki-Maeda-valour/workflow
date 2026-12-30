// R4K(#588)の比較器が cc で作る、起動された道具(git・grep・python3・bash・sh)の記録係。Linux と Mac が同じ経路で動く。
//
// 置き方: <控え>/bin/<道具の名前> にこの実行ファイル(ハードリンク)を置き、PATH の先頭を <控え>/bin にする。
// 自分のパスから道具の名前と <控え> を決める。環境変数では何も受け取らない(比べたい環境を汚さないため)。
//
// <控え>/conf(1 行に 1 つ。区切りはタブ):
//   real <名前> <本物の絶対パス>
//   stdin record|pass                 grep の標準入力を読み切って控えるか、触らずに本物へ渡すか
//   rule <名前> <選び方> <動き> [値…]  最初に当たった 1 行だけを使う
// 選び方: `*`(全部)・`arg=<字>`(引数のどれかと一致)・`main`(grep -Eiz の本番)・`probe`(grep の確かめ)・
//         `main-pass`・`probe-pass`(stdin pass のときの本番と確かめ)・
//         `inner`(-Eiz でない grep)
// 動き: exec <パス> / exit <値> / kill <信号> / out <ファイル> <値> / hang /
//       out-hang <ファイル>(書いて標準出力を閉じ、動き続ける)/ open-hang <ファイル>(書いて、閉じずに動き続ける)/
//       noise <大きさ> <値>(標準エラーに、その大きさの文を書いて終わる)/ read-noise(標準入力を終わりまで読んでから、noise と同じ)/
//       grand <ファイル> <値> <秒>(書いて終わる。孫が標準出力を持って <秒> 残る)/ escape(grand と同じで、孫は群を抜ける)
//
// 記録(<控え>/log.jsonl に 1 行): 名前・種類(kind)・番号・セッションと群・argv・環境・作業場所・信号の扱い・fd・
// 標準入力の控えのファイル名。書いてから、本物へ替わるか、決めた動きをする。
// 動き続けるプロセスは、比較器が自分の物と確かめて止められるように、コマンド行に自分の絶対パスを持つ形へ替わり、
// <控え>/procs/<番号>.json を残す。長くても 100 秒で自分から終わる。
// 失敗したら <控え>/failed に理由を足して終了 125(比較器は、このファイルがあれば不合格にする)。
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>
#ifdef __APPLE__
#include <mach-o/dyld.h>
#endif

extern char **environ;
#ifndef NSIG
#define NSIG 65
#endif

static const char PROBE[] = {'x', 0, '.', 'e', 'n', 'v', 0, 'y', 0};
static char self_path[PATH_MAX], home[PATH_MAX];

static void in_home(char *out, const char *name) {
  if (snprintf(out, PATH_MAX, "%s/%s", home, name) >= PATH_MAX) _exit(125);
}

static void fail(const char *why) {
  char path[PATH_MAX];
  in_home(path, "failed");
  FILE *out = fopen(path, "a");
  if (out) {
    fprintf(out, "%s: %s (errno %d)\n", self_path, why, errno);
    fclose(out);
  }
  _exit(125);
}

static void find_self(void) {
#ifdef __APPLE__
  uint32_t size = sizeof self_path;
  if (_NSGetExecutablePath(self_path, &size) != 0) _exit(125);
#else
  ssize_t size = readlink("/proc/self/exe", self_path, sizeof self_path - 1);
  if (size <= 0) _exit(125);
  self_path[size] = 0;
#endif
  strcpy(home, self_path);
  for (int up = 0; up < 2; up++) {
    char *slash = strrchr(home, '/');
    if (!slash) _exit(125);
    *slash = 0;
  }
}

static void hex(FILE *out, const char *text) {
  for (const unsigned char *at = (const unsigned char *)text; *at; at++) fprintf(out, "%02x", *at);
}

static void hex_list(FILE *out, char **items) {
  fputc('[', out);
  for (int index = 0; items[index]; index++) {
    fputs(index ? ",\"" : "\"", out);
    hex(out, items[index]);
    fputc('"', out);
  }
  fputc(']', out);
}

// 文字デバイスは、`/dev/null` かほかの物かも見分ける。
static const char *kind_of(const struct stat *info) {
  mode_t mode = info->st_mode;
  struct stat null;
  if (S_ISCHR(mode) && stat("/dev/null", &null) == 0 && null.st_rdev == info->st_rdev) return "null";
  if (S_ISFIFO(mode)) return "fifo";
  if (S_ISCHR(mode)) return "chr";
  if (S_ISDIR(mode)) return "dir";
  if (S_ISREG(mode)) return "reg";
  if (S_ISSOCK(mode)) return "sock";
  return "other";
}

static void state(FILE *out) {
  fputs("\"signals\":[", out);
  for (int number = 1; number < NSIG; number++) {
    struct sigaction action;
    const char *kind = "error";
    if (sigaction(number, NULL, &action) == 0)
      kind = action.sa_handler == SIG_IGN ? "ign" : action.sa_handler == SIG_DFL ? "dfl" : "fn";
    fprintf(out, "%s\"%s\"", number > 1 ? "," : "", kind);
  }
  fputs("],\"mask\":[", out);
  sigset_t mask;
  sigemptyset(&mask);
  sigprocmask(SIG_BLOCK, NULL, &mask);
  int first = 1;
  for (int number = 1; number < NSIG; number++)
    if (sigismember(&mask, number) == 1) {
      fprintf(out, "%s%d", first ? "" : ",", number);
      first = 0;
    }
  fputs("],\"fds\":[", out);
  first = 1;
  for (int fd = 0, limit = getdtablesize(); fd < limit; fd++) {
    int flags = fcntl(fd, F_GETFD);
    if (flags < 0) continue;
    struct stat info;
    fprintf(out, "%s[%d,%d,\"%s\"]", first ? "" : ",", fd, (flags & FD_CLOEXEC) ? 1 : 0,
            fstat(fd, &info) == 0 ? kind_of(&info) : "unknown");
    first = 0;
  }
  fputs("]", out);
}

static void write_all(int fd, const char *data, size_t size) {
  while (size) {
    ssize_t done = write(fd, data, size);
    if (done < 0) {
      if (errno == EINTR) continue;
      _exit(141);  // 読み手がいない。本物の道具が SIGPIPE で終わるのと同じく、続けない
    }
    data += done;
    size -= (size_t)done;
  }
}

static char *slurp(int fd, size_t *size) {
  size_t room = 1 << 16;
  char *data = malloc(room);
  *size = 0;
  while (data) {
    if (*size == room) data = realloc(data, room *= 2);
    if (!data) break;
    ssize_t got = read(fd, data + *size, room - *size);
    if (got < 0 && errno == EINTR) continue;
    if (got < 0) fail("read");
    if (got == 0) return data;
    *size += (size_t)got;
  }
  fail("malloc");
  return NULL;
}

static void emit_file(const char *path) {
  int fd = open(path, O_RDONLY | O_CLOEXEC);
  if (fd < 0) fail("出力の元を開けない");
  size_t size;
  char *data = slurp(fd, &size);
  close(fd);
  write_all(1, data, size);
  free(data);
}

static void note_process(const char *role) {
  char name[64], part[PATH_MAX], path[PATH_MAX];
  snprintf(name, sizeof name, "procs/%d.part", (int)getpid());
  in_home(part, name);
  snprintf(name, sizeof name, "procs/%d.json", (int)getpid());
  in_home(path, name);
  FILE *out = fopen(part, "w");
  if (!out) fail("procs を書けない");
  fprintf(out, "{\"pid\":%d,\"pgid\":%d,\"role\":\"%s\"}\n", (int)getpid(), (int)getpgrp(), role);
  fclose(out);
  if (rename(part, path) != 0) fail("procs を改名できない");
}

static void hang(const char *role, const char *seconds) {
  note_process(role);
  char *next[] = {self_path, "--r4k-hang", (char *)seconds, NULL};
  execv(self_path, next);
  fail("動き続ける形へ替われない");
}

static void grandchild(int escape, const char *seconds) {
  int ready[2];
  if (pipe(ready) != 0) fail("pipe");
  pid_t child = fork();
  if (child < 0) fail("fork");
  if (child == 0) {
    close(ready[0]);
    if (escape && setsid() < 0) fail("setsid");
    note_process(escape ? "escape" : "grand");
    close(ready[1]);
    char *next[] = {self_path, "--r4k-hang", (char *)seconds, NULL};
    execv(self_path, next);
    fail("孫が動き続ける形へ替われない");
  }
  close(ready[1]);
  char byte;
  while (read(ready[0], &byte, 1) < 0 && errno == EINTR) {
  }
  close(ready[0]);
}

// 標準入力を読まずに、確かめ(9 バイトだけが来て、増えない)かどうかを見分ける。本番の一覧は 9 バイトより長い件だけで使う。
static int waiting_is_probe(void) {
  int size = 0;
  for (int turn = 0; turn < 200; turn++) {
    if (ioctl(0, FIONREAD, &size) != 0) fail("FIONREAD");
    if (size > 9) return 0;
    usleep(1000);
  }
  return size == 9;
}

static int split(char *line, char **fields, int room) {
  int count = 0;
  line[strcspn(line, "\n")] = 0;
  for (char *at = line; at && count < room; count++) {
    fields[count] = at;
    at = strchr(at, '\t');
    if (at) *at++ = 0;
  }
  return count;
}

int main(int argc, char **argv) {
  if (argc == 3 && strcmp(argv[1], "--r4k-hang") == 0) {
    alarm((unsigned)atoi(argv[2]));
    for (;;) pause();
  }
  char *stated = NULL;
  size_t stated_size = 0;
  // 状態は、何も開かないうちに読む。umask は控えて比べ、自分の記録を書く間だけ 0 にする。
  mode_t inherited = umask(0);
  FILE *memory = open_memstream(&stated, &stated_size);
  if (!memory) _exit(125);
  state(memory);
  fclose(memory);
  find_self();
  const char *name = strrchr(self_path, '/') + 1;
  char path[PATH_MAX];
  in_home(path, "conf");
  FILE *conf = fopen(path, "re");
  if (!conf) fail("conf を読めない");
  char real[PATH_MAX] = "";
  int keep_stdin = 1, rules = 0;
  static char lines[32][PATH_MAX * 2];
  char *rule[32][8];
  int fields_of[32];
  while (rules < 32 && fgets(lines[rules], sizeof lines[rules], conf)) {
    char **fields = rule[rules];
    int count = split(lines[rules], fields, 8);
    if (count == 3 && !strcmp(fields[0], "real") && !strcmp(fields[1], name)) snprintf(real, sizeof real, "%s", fields[2]);
    else if (count == 2 && !strcmp(fields[0], "stdin")) keep_stdin = !strcmp(fields[1], "record");
    else if (count >= 4 && !strcmp(fields[0], "rule") && !strcmp(fields[1], name)) fields_of[rules++] = count;
  }
  fclose(conf);
  int is_grep = !strcmp(name, "grep"), is_main = is_grep && argc > 1 && !strcmp(argv[1], "-Eiz");
  char kept[64] = "";
  const char *kind = !is_grep ? "tool" : is_main ? "main" : "inner";
  if (is_main) {
    if (keep_stdin) {
      size_t size;
      char *data = slurp(0, &size);
      if (size == 9 && memcmp(data, PROBE, 9) == 0) kind = "probe";
      snprintf(kept, sizeof kept, "stdin.%d", (int)getpid());
      in_home(path, kept);
      int out = open(path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
      if (out < 0) fail("標準入力の控えを作れない");
      write_all(out, data, size);
      close(out);
      free(data);
      int in = open(path, O_RDONLY);
      if (in < 0 || dup2(in, 0) < 0) fail("標準入力を付け替えられない");
      if (in != 0) close(in);
    } else {
      kind = waiting_is_probe() ? "probe-pass" : "main-pass";
    }
  }
  char cwd[PATH_MAX];
  if (!getcwd(cwd, sizeof cwd)) strcpy(cwd, "?");
  char *line = NULL;
  size_t size = 0;
  FILE *out = open_memstream(&line, &size);
  if (!out) fail("記録を作れない");
  fprintf(out, "{\"name\":\"%s\",\"kind\":\"%s\",\"pid\":%d,\"ppid\":%d,\"sid\":%d,\"pgid\":%d,\"stdin\":\"%s\",\"argv\":", name,
          kind, (int)getpid(), (int)getppid(), (int)getsid(0), (int)getpgrp(), kept);
  hex_list(out, argv);
  fputs(",\"env\":", out);
  hex_list(out, environ);
  fputs(",\"cwd\":\"", out);
  hex(out, cwd);
  fprintf(out, "\",\"umask\":%d,%s}\n", (int)inherited, stated);
  fclose(out);
  in_home(path, "log.jsonl");
  int log = open(path, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0600);
  if (log < 0) fail("記録を開けない");
  write_all(log, line, size);
  close(log);
  for (int index = 0; index < rules; index++) {
    char **fields = rule[index];
    const char *selector = fields[2], *action = fields[3];
    int hit = !strcmp(selector, "*") || !strcmp(selector, kind);
    if (!strncmp(selector, "arg=", 4))
      for (int at = 1; at < argc; at++) hit = hit || !strcmp(argv[at], selector + 4);
    if (!hit) continue;
    int values = fields_of[index] - 4;
    if (!strcmp(action, "exec") && values == 1) {
      snprintf(real, sizeof real, "%s", fields[4]);
    } else if (!strcmp(action, "exit") && values == 1) {
      _exit(atoi(fields[4]));
    } else if ((!strcmp(action, "noise") || !strcmp(action, "read-noise")) && values == 2) {
      if (action[0] == 'r') {
        size_t ignored;
        free(slurp(0, &ignored));
      }
      size_t length = (size_t)atol(fields[4]);
      char *text = malloc(length);
      if (!text) fail("malloc");
      memset(text, 'e', length);
      text[length - 1] = '\n';
      write_all(2, text, length);
      _exit(atoi(fields[5]));
    } else if (!strcmp(action, "kill") && values == 1) {
      signal(atoi(fields[4]), SIG_DFL);
      kill(getpid(), atoi(fields[4]));
      pause();
    } else if (!strcmp(action, "out") && values == 2) {
      emit_file(fields[4]);
      _exit(atoi(fields[5]));
    } else if (!strcmp(action, "hang") && values == 0) {
      hang("hang", "100");
    } else if (!strcmp(action, "out-hang") && values == 1) {
      emit_file(fields[4]);
      close(1);
      hang("hang", "100");
    } else if (!strcmp(action, "open-hang") && values == 1) {
      emit_file(fields[4]);
      hang("hang", "100");
    } else if ((!strcmp(action, "grand") || !strcmp(action, "escape")) && values == 3) {
      emit_file(fields[4]);
      grandchild(!strcmp(action, "escape"), fields[6]);
      _exit(atoi(fields[5]));
    } else {
      fail("動きの形が違う");
    }
    break;
  }
  if (!real[0]) fail("本物のパスが無い");
  umask(inherited);
  execv(real, argv);
  fail("本物へ替われない");
  return 125;
}
