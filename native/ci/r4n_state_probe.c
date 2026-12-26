// R4N(#546)の比較器と単体検査が cc で作る、起動された時の状態の記録係。Linux と Mac が同じ経路で記録する
// (/proc を読まない)。
//
// 記録するのは、自分(exec された直後のプロセス)の状態だけ:
//   - 1〜NSIG-1 の信号の扱い(sigaction の SIG_IGN・SIG_DFL・関数)。
//   - pthread_sigmask で読んだ mask(止めている信号の番号の並び)。
//   - 0〜getdtablesize()-1 のうち開いている fd と、その FD_CLOEXEC と fstat の種類。
//
// 使い方は 2 つ。
//   r4n_state_probe -
//       状態の JSON を標準出力へ書いて終了 0(単体検査の調べ方)。
//   #!<この実行ファイル> <設定のファイル>   (偽の道具の先頭の行。カーネルが <設定> <スクリプト> <引数…> を渡す)
//       設定(1 行目: 道具の名前〈英小文字と - だけ〉、2 行目: 記録のファイル、3 行目: 環境の控えのファイルの頭、
//       4 行目: 替わる先の実行ファイル、5 行目以降: 替わる先へ渡す前の引数を 1 行に 1 つ。@PID@ は自分の pid に替える)を
//       読み、記録のファイルへ 1 行の JSON(name・pid・argv0・args・env・cwd・state)を足し、環境の控え
//       (<頭>.<pid>。1 行に 1 項目の 16 進)を書いてから、替わる先へ execve で替わる。替わる先へは
//       <前の引数…> <スクリプト> <引数…> を渡す。環境は受け取ったまま渡す。
//   失敗したときは、自分のパス(argv[0]。#! の行に書いた絶対パス)に .failed を足したファイルへ理由を 1 行足し、
//   標準エラーへ 1 行を出して終了 125。比較器はそのファイルを見つけたら不合格にする(記録の無い呼出しを
//   偽の道具の失敗と見分けるため)。
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

extern char **environ;

#ifndef NSIG
#define NSIG 65
#endif

static const char *self_path;

static void fail(const char *message) {
  if (self_path) {
    char marker[PATH_MAX];
    int length = snprintf(marker, sizeof marker, "%s.failed", self_path);
    if (length > 0 && (size_t)length < sizeof marker) {
      int fd = open(marker, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644);
      if (fd >= 0) {
        ssize_t written = write(fd, message, strlen(message));
        written = write(fd, "\n", 1);
        (void)written;
        close(fd);
      }
    }
  }
  fputs("r4n_state_probe: ", stderr);
  fputs(message, stderr);
  fputc('\n', stderr);
  exit(125);
}

static void hex(FILE *out, const char *text) {
  for (const unsigned char *at = (const unsigned char *)text; *at; at++) fprintf(out, "%02x", *at);
}

static const char *kind_of(mode_t mode) {
  if (S_ISFIFO(mode)) return "fifo";
  if (S_ISCHR(mode)) return "chr";
  if (S_ISDIR(mode)) return "dir";
  if (S_ISREG(mode)) return "reg";
  if (S_ISSOCK(mode)) return "sock";
  if (S_ISBLK(mode)) return "blk";
  if (S_ISLNK(mode)) return "lnk";
  return "other";
}

// 状態の JSON(信号の扱い・mask・fd)。記録の前に開いた物(skip_a・skip_b)は fd の並びから外す。
static void state(FILE *out, int skip_a, int skip_b) {
  fputs("{\"signals\":[", out);
  for (int signal = 1; signal < NSIG; signal++) {
    struct sigaction action;
    const char *kind = "error";
    if (sigaction(signal, NULL, &action) == 0) {
      if (action.sa_handler == SIG_IGN) kind = "ign";
      else if (action.sa_handler == SIG_DFL) kind = "dfl";
      else kind = "fn";
    }
    fprintf(out, "%s\"%s\"", signal > 1 ? "," : "", kind);
  }
  fputs("],\"mask\":[", out);
  sigset_t mask;
  sigemptyset(&mask);
  pthread_sigmask(SIG_BLOCK, NULL, &mask);
  int first = 1;
  for (int signal = 1; signal < NSIG; signal++) {
    if (sigismember(&mask, signal) == 1) {
      fprintf(out, "%s%d", first ? "" : ",", signal);
      first = 0;
    }
  }
  fputs("],\"fds\":[", out);
  first = 1;
  int limit = getdtablesize();
  for (int fd = 0; fd < limit; fd++) {
    if (fd == skip_a || fd == skip_b) continue;
    int flags = fcntl(fd, F_GETFD);
    if (flags < 0) continue;
    struct stat info;
    const char *kind = fstat(fd, &info) == 0 ? kind_of(info.st_mode) : "unknown";
    fprintf(out, "%s[%d,%d,\"%s\"]", first ? "" : ",", fd, (flags & FD_CLOEXEC) ? 1 : 0, kind);
    first = 0;
  }
  fputs("]}", out);
}

static char *line(FILE *in) {
  static char buffer[PATH_MAX * 2];
  if (!fgets(buffer, sizeof buffer, in)) return NULL;
  buffer[strcspn(buffer, "\n")] = 0;
  return strdup(buffer);
}

int main(int argc, char **argv) {
  self_path = argc > 0 ? argv[0] : NULL;
  if (argc == 2 && strcmp(argv[1], "-") == 0) {
    state(stdout, -1, -1);
    fputc('\n', stdout);
    return 0;
  }
  if (argc < 3) fail("引数が足りない");
  // 状態は、何も開かないうちに読む(設定と記録のファイルを開く前)。
  char *recorded = NULL;
  size_t size = 0;
  FILE *memory = open_memstream(&recorded, &size);
  if (!memory) fail("記録を作れない");
  state(memory, -1, -1);
  fclose(memory);
  FILE *config = fopen(argv[1], "r");
  if (!config) fail("設定を読めない");
  char *name = line(config), *log = line(config), *keep = line(config), *target = line(config);
  if (!name || !log || !keep || !target) fail("設定の形が違う");
  for (const char *at = name; *at; at++)
    if (!((*at >= 'a' && *at <= 'z') || *at == '-')) fail("道具の名前の形が違う");
  char *before[16];
  int count = 0;
  char *item;
  while (count < 16 && (item = line(config))) before[count++] = item;
  fclose(config);
  char cwd[PATH_MAX];
  if (!getcwd(cwd, sizeof cwd)) fail("作業ディレクトリを読めない");
  FILE *out = fopen(log, "a");
  if (!out) fail("記録のファイルを開けない");
  fprintf(out, "{\"name\":\"%s\",\"pid\":%d,\"argv0\":\"", name, (int)getpid());
  hex(out, argv[2]);
  fputs("\",\"args\":[", out);
  for (int index = 3; index < argc; index++) {
    fputs(index > 3 ? ",\"" : "\"", out);
    hex(out, argv[index]);
    fputc('"', out);
  }
  fputs("],\"env\":[", out);
  for (char **entry = environ; *entry; entry++) {
    fputs(entry == environ ? "\"" : ",\"", out);
    hex(out, *entry);
    fputc('"', out);
  }
  fputs("],\"cwd\":\"", out);
  hex(out, cwd);
  fprintf(out, "\",\"state\":%s}\n", recorded);
  fclose(out);
  // 環境の控え(偽の道具の本体が、本物の道具へ替わるときに、受け取ったままの環境を渡すため)。
  char keep_path[PATH_MAX];
  snprintf(keep_path, sizeof keep_path, "%s.%d", keep, (int)getpid());
  FILE *saved = fopen(keep_path, "w");
  if (!saved) fail("環境の控えを書けない");
  for (char **entry = environ; *entry; entry++) {
    hex(saved, *entry);
    fputc('\n', saved);
  }
  fclose(saved);
  char pid_text[32];
  snprintf(pid_text, sizeof pid_text, "%d", (int)getpid());
  char **next = calloc((size_t)(count + argc + 2), sizeof *next);
  if (!next) fail("確保できない");
  int at = 0;
  next[at++] = target;
  for (int index = 0; index < count; index++) next[at++] = strcmp(before[index], "@PID@") ? before[index] : pid_text;
  for (int index = 2; index < argc; index++) next[at++] = argv[index];
  next[at] = NULL;
  execve(target, next, environ);
  fail("替わる先へ execve できない");
  return 125;
}
