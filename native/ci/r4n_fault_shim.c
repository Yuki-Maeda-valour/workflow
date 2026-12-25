// R4N(#546)の比較器が旧版の Python にだけ差し込む、故障の共有ライブラリ。比較器が cc で作る。
// Linux は LD_PRELOAD、Mac は `cc -dynamiclib` と DYLD_INSERT_LIBRARIES(__interpose の表)。Rust の側の同じ規則は、検査入口が
// 読む R4N_FAULT と publish_guard の包み(cli の publish_guard/fault.rs)が当てる。
//
// 環境変数(どれも旧版の Python が environ を読む前に、この共有ライブラリが environ から消す):
//   R4N_SHIM_EXE=<旧版を動かす Python の本体の realpath>  自分の実行物(Linux は /proc/self/exe、Mac は
//     _NSGetExecutablePath)の realpath がこれと同じときだけ働く。違うとき(Mac の framework 版の起動用のプログラムなど)は
//     何もせず、環境変数も残す(起動し直した本体が受け取るため)。
//   R4N_SHIM_RULE=<規則>  Rust の R4N_FAULT と同じ形。`<対象>:<方式>:<数>` を `,` で区切る(対象ごとに 1 つまで)。
//     write1・write2(fd 1・2 の write): budget:N(合計 N バイトを通した後は ENOSPC。N を越える書込みは N までで切る)・
//       cut-first:K(最初の書込みだけ K バイトで切る)・short-fail:K(最初の書込みを K バイトで切り、その後はすべて ENOSPC)。
//     read(本文の read。open・openat で O_NOFOLLOW と O_NONBLOCK を付け、O_DIRECTORY なしに開いた fd。close・dup2・
//       dup3 で忘れる): eio:N(N 回目を EIO)・
//       change:N(N 回目の後に、そのファイルの末尾へ改行を 1 つ足す)・pause:N(N 回目の前に SIGSTOP で自分を止める)。
//     fstat(本文の fd の fstat。旧版が呼ぶのは 2 回): eio:N(N 回目を EIO)。
//   働いたときは、LD_PRELOAD・DYLD_INSERT_LIBRARIES・R4N_SHIM_EXE・R4N_SHIM_RULE を消す(旧版の子に渡さないため)。
//   規則を読めないときは、標準エラーへ 1 行を出して終了 97(比較器の誤り)。
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#ifdef __APPLE__
#include <mach-o/dyld.h>
#endif

#ifdef __APPLE__
#define HOOK(name) r4n_##name
#define INTERPOSE(name)                                                                              \
  __attribute__((used)) static struct {                                                              \
    const void *replacement;                                                                         \
    const void *replacee;                                                                            \
  } r4n_interpose_##name __attribute__((section("__DATA,__interpose"))) = {                         \
      (const void *)(unsigned long)&r4n_##name, (const void *)(unsigned long)&name}
#else
#define HOOK(name) name
#define INTERPOSE(name)
#endif

enum { WRITE1, WRITE2, READ, FSTAT, TARGETS };
enum { NONE, BUDGET, CUT_FIRST, SHORT_FAIL, EIO_RULE, CHANGE, PAUSE };

static int active = 0;
static int method[TARGETS];
static unsigned long long count[TARGETS], accepted[TARGETS], sequence[TARGETS];
static int failing[TARGETS];
static int body_fd = -1;

static ssize_t real_write(int fd, const void *data, size_t size) {
#ifdef __APPLE__
  return write(fd, data, size);
#else
  static ssize_t (*next)(int, const void *, size_t);
  if (!next) next = dlsym(RTLD_NEXT, "write");
  return next(fd, data, size);
#endif
}

static void die(const char *message) {
  real_write(2, message, strlen(message));
  _exit(97);
}

static int parse_rule(const char *item) {
  char target[16], name[16];
  char digits[32];
  if (sscanf(item, "%15[a-z0-9]:%15[a-z-]:%31[0-9]", target, name, digits) != 3) return -1;
  char check[96];
  snprintf(check, sizeof check, "%s:%s:%s", target, name, digits);
  if (strcmp(check, item) != 0) return -1;
  if (strlen(digits) > 1 && digits[0] == '0') return -1;
  int index;
  if (!strcmp(target, "write1")) index = WRITE1;
  else if (!strcmp(target, "write2")) index = WRITE2;
  else if (!strcmp(target, "read")) index = READ;
  else if (!strcmp(target, "fstat")) index = FSTAT;
  else return -1;
  int kind = NONE;
  if (index <= WRITE2) {
    if (!strcmp(name, "budget")) kind = BUDGET;
    else if (!strcmp(name, "cut-first")) kind = CUT_FIRST;
    else if (!strcmp(name, "short-fail")) kind = SHORT_FAIL;
  } else if (!strcmp(name, "eio")) {
    kind = EIO_RULE;
  } else if (index == READ && !strcmp(name, "change")) {
    kind = CHANGE;
  } else if (index == READ && !strcmp(name, "pause")) {
    kind = PAUSE;
  }
  if (kind == NONE || method[index] != NONE) return -1;
  errno = 0;
  unsigned long long value = strtoull(digits, NULL, 10);
  if (errno) return -1;
  if (kind != BUDGET && value == 0) return -1;
  method[index] = kind;
  count[index] = value;
  return 0;
}

static int own_executable_matches(const char *expected) {
  char raw[PATH_MAX], resolved[PATH_MAX];
#ifdef __APPLE__
  uint32_t size = sizeof raw;
  if (_NSGetExecutablePath(raw, &size) != 0) return 0;
#else
  ssize_t length = readlink("/proc/self/exe", raw, sizeof raw - 1);
  if (length < 0) return 0;
  raw[length] = 0;
#endif
  if (!realpath(raw, resolved)) return 0;
  return strcmp(resolved, expected) == 0;
}

__attribute__((constructor)) static void setup(void) {
  int saved = errno;
  const char *exe = getenv("R4N_SHIM_EXE");
  if (!exe || !own_executable_matches(exe)) {
    errno = saved;
    return;
  }
  const char *rules = getenv("R4N_SHIM_RULE");
  if (rules && *rules) {
    char buffer[512];
    if (strlen(rules) >= sizeof buffer) die("r4n_fault_shim: R4N_SHIM_RULE が長すぎる\n");
    strcpy(buffer, rules);
    char *rest = buffer;
    for (;;) {
      char *comma = strchr(rest, ',');
      if (comma) *comma = 0;
      if (parse_rule(rest) != 0) die("r4n_fault_shim: R4N_SHIM_RULE を読めない\n");
      if (!comma) break;
      rest = comma + 1;
    }
  }
  unsetenv("LD_PRELOAD");
  unsetenv("DYLD_INSERT_LIBRARIES");
  unsetenv("R4N_SHIM_EXE");
  unsetenv("R4N_SHIM_RULE");
  active = 1;
  errno = saved;
}

ssize_t HOOK(write)(int fd, const void *data, size_t size) {
  int index = fd == 1 ? WRITE1 : fd == 2 ? WRITE2 : -1;
  if (!active || index < 0 || method[index] == NONE) return real_write(fd, data, size);
  sequence[index]++;
  if (method[index] == BUDGET) {
    unsigned long long remaining = count[index] > accepted[index] ? count[index] - accepted[index] : 0;
    if (remaining == 0) {
      errno = ENOSPC;
      return -1;
    }
    size_t part = size < remaining ? size : (size_t)remaining;
    ssize_t result = real_write(fd, data, part);
    if (result > 0) accepted[index] += (unsigned long long)result;
    return result;
  }
  if (method[index] == CUT_FIRST) {
    size_t part = (sequence[index] == 1 && size > count[index]) ? (size_t)count[index] : size;
    return real_write(fd, data, part);
  }
  if (failing[index]) {
    errno = ENOSPC;
    return -1;
  }
  if (sequence[index] == 1 && size > count[index]) {
    failing[index] = 1;
    return real_write(fd, data, (size_t)count[index]);
  }
  return real_write(fd, data, size);
}

// ---- 本文の読み込み(群 body と sigterm-body で使う。旧版に効くことは、比較器が先に確かめる)。
// 本文の fd は、開いたときに覚え、close か dup2・dup3 で上書きされたときに忘れる(同じ番号を後の別の fd が使っても、
// 本文の read と数えない)。
static int note_open(int fd, int flags) {
  if (active && fd >= 0 && (flags & O_NOFOLLOW) && (flags & O_NONBLOCK) && !(flags & O_DIRECTORY)) body_fd = fd;
  return fd;
}

static void forget(int fd) {
  if (fd >= 0 && fd == body_fd) body_fd = -1;
}

int HOOK(close)(int fd) {
#ifdef __APPLE__
  int result = close(fd);
#else
  static int (*next)(int);
  if (!next) next = dlsym(RTLD_NEXT, "close");
  int result = next(fd);
#endif
  forget(fd);
  return result;
}

int HOOK(dup2)(int old, int new) {
#ifdef __APPLE__
  int result = dup2(old, new);
#else
  static int (*next)(int, int);
  if (!next) next = dlsym(RTLD_NEXT, "dup2");
  int result = next(old, new);
#endif
  if (result >= 0 && old != new) forget(new);
  return result;
}

#ifndef __APPLE__
int dup3(int old, int new, int flags) {
  static int (*next)(int, int, int);
  if (!next) next = dlsym(RTLD_NEXT, "dup3");
  int result = next(old, new, flags);
  if (result >= 0) forget(new);
  return result;
}
#endif

static void append_newline(int fd) {
  char path[PATH_MAX];
#ifdef __APPLE__
  if (fcntl(fd, F_GETPATH, path) == -1) return;
#else
  char link[64];
  snprintf(link, sizeof link, "/proc/self/fd/%d", fd);
  ssize_t length = readlink(link, path, sizeof path - 1);
  if (length < 0) return;
  path[length] = 0;
#endif
  int out = open(path, O_WRONLY | O_APPEND | O_CLOEXEC);
  if (out < 0) return;
  real_write(out, "\n", 1);
  close(out);
}

ssize_t HOOK(read)(int fd, void *data, size_t size) {
#ifdef __APPLE__
#define REAL_READ read
#else
  static ssize_t (*REAL_READ)(int, void *, size_t);
  if (!REAL_READ) REAL_READ = dlsym(RTLD_NEXT, "read");
#endif
  if (!active || fd != body_fd || method[READ] == NONE) return REAL_READ(fd, data, size);
  unsigned long long index = ++sequence[READ];
  if (index == count[READ] && method[READ] == EIO_RULE) {
    errno = EIO;
    return -1;
  }
  if (index == count[READ] && method[READ] == PAUSE) raise(SIGSTOP);
  ssize_t result = REAL_READ(fd, data, size);
  if (index == count[READ] && method[READ] == CHANGE) {
    int saved = errno;
    append_newline(fd);
    errno = saved;
  }
  return result;
#undef REAL_READ
}

static int fstat_fault(int fd) {
  if (!active || fd != body_fd || method[FSTAT] == NONE) return 0;
  if (++sequence[FSTAT] == count[FSTAT]) {
    errno = EIO;
    return 1;
  }
  return 0;
}

#ifdef __APPLE__
int HOOK(fstat)(int fd, struct stat *buffer) {
  if (fstat_fault(fd)) return -1;
  return fstat(fd, buffer);
}
INTERPOSE(fstat);

int HOOK(openat)(int dirfd, const char *path, int flags, ...) {
  mode_t mode = 0;
  if (flags & O_CREAT) {
    va_list args;
    va_start(args, flags);
    mode = (mode_t)va_arg(args, int);
    va_end(args);
  }
  return note_open(openat(dirfd, path, flags, mode), flags);
}
INTERPOSE(openat);

int HOOK(open)(const char *path, int flags, ...) {
  mode_t mode = 0;
  if (flags & O_CREAT) {
    va_list args;
    va_start(args, flags);
    mode = (mode_t)va_arg(args, int);
    va_end(args);
  }
  return note_open(open(path, flags, mode), flags);
}
INTERPOSE(open);
#else
// glibc: 旧い glibc で作った Python は __fxstat64 を、新しいものは fstat・fstat64 を呼ぶ。どれも当てる。
#define FSTAT_HOOK(name, type)                                    \
  int name(int fd, type *buffer) {                                \
    static int (*next)(int, type *);                              \
    if (!next) next = dlsym(RTLD_NEXT, #name);                    \
    if (fstat_fault(fd)) return -1;                               \
    return next(fd, buffer);                                      \
  }
FSTAT_HOOK(fstat, struct stat)
FSTAT_HOOK(fstat64, struct stat64)
#define FXSTAT_HOOK(name, type)                                   \
  int name(int version, int fd, type *buffer) {                   \
    static int (*next)(int, int, type *);                         \
    if (!next) next = dlsym(RTLD_NEXT, #name);                    \
    if (fstat_fault(fd)) return -1;                               \
    return next(version, fd, buffer);                             \
  }
FXSTAT_HOOK(__fxstat, struct stat)
FXSTAT_HOOK(__fxstat64, struct stat64)

#define OPENAT_HOOK(name)                                         \
  int name(int dirfd, const char *path, int flags, ...) {         \
    static int (*next)(int, const char *, int, ...);              \
    if (!next) next = dlsym(RTLD_NEXT, #name);                    \
    mode_t mode = 0;                                              \
    if (flags & (O_CREAT | O_TMPFILE)) {                          \
      va_list args;                                               \
      va_start(args, flags);                                      \
      mode = (mode_t)va_arg(args, int);                           \
      va_end(args);                                               \
    }                                                             \
    return note_open(next(dirfd, path, flags, mode), flags);      \
  }
OPENAT_HOOK(openat)
OPENAT_HOOK(openat64)

#define OPEN_HOOK(name)                                           \
  int name(const char *path, int flags, ...) {                    \
    static int (*next)(const char *, int, ...);                   \
    if (!next) next = dlsym(RTLD_NEXT, #name);                    \
    mode_t mode = 0;                                              \
    if (flags & (O_CREAT | O_TMPFILE)) {                          \
      va_list args;                                               \
      va_start(args, flags);                                      \
      mode = (mode_t)va_arg(args, int);                           \
      va_end(args);                                               \
    }                                                             \
    return note_open(next(path, flags, mode), flags);             \
  }
OPEN_HOOK(open)
OPEN_HOOK(open64)
#endif

INTERPOSE(write);
INTERPOSE(read);
INTERPOSE(close);
INTERPOSE(dup2);
