// FIFO の終わり(EOF)が読み手に届かないことの小さい再現。使い方: fifo_eof <方式> <秒> <作業フォルダ> [dd のパス]
// 方式: read(素の read)・select(待ってから read)・poll・pipe(pipe(2) を素の read)・dd(本物の dd を子で起動)
// 1 回: 書き手が 13 バイト書き、短い時間だけ空回りして閉じる。読み手は 終わりまで read し、もう 1 回 read する。
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/select.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
static char path[1024];
static const char *mode, *dd = "/bin/dd";
static atomic_long turn, done, step, rescued, delay;
static atomic_int stop, pipe_w = -1, child;
static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec / 1e9; }
static void die(const char *what) { perror(what); exit(9); }
static int is(const char *name) { return strcmp(mode, name) == 0; }
static void *writer(void *unused) {
    unsigned seed = (unsigned)getpid();
    long seen = 0;
    while (!stop) {
        while (turn == seen) if (stop) return NULL;
        seen = turn;
        int fd = is("pipe") ? pipe_w : open(path, O_WRONLY | O_CLOEXEC);
        if (fd < 0) die("open w");
        // dd は起動の時間がばらつくので、はじめの read で待ちに入った後に書く。閉じる時点は、2 回目の read に入る前後へずらす。
        if (is("dd")) usleep(2500 + rand_r(&seed) % 2500);
        if (write(fd, "0123456789abc", 13) != 13) die("write");
        delay = rand_r(&seed) % (is("dd") ? 100000 : 30000);
        double until = now() + delay / 1e9;
        while (now() < until) {}
        close(fd);
        done = seen;
    }
    return NULL;
}
// 2 秒進まなければ止まったと数え、書き手を開いて閉じ直して起こす(書き手が閉じ終えたことを確かめてから)。
static void *watch(void *unused) {
    long last = -1; double since = now();
    while (!stop) {
        usleep(50000);
        long cur = turn;
        if (cur != last) { last = cur; since = now(); continue; }
        if (now() - since < 2 || done != cur || is("pipe")) continue;
        printf("  停止: %s の %ld 回目・read の %ld 回目・閉じるまで %ld ns\n", mode, cur, (long)step, (long)delay); fflush(stdout);
        if (rescued++ == 0 && child > 0) {      // はじめの 1 回だけ、どこで待っているかを出す
            char cmd[200]; snprintf(cmd, sizeof cmd, "ps -o pid,stat,etime,command -p %d; sample %d 1 -mayDie 2>/dev/null | grep -A12 'Call graph'", (int)child, (int)child);
            if (system(cmd)) {} fflush(stdout);
        }
        int fd = open(path, O_WRONLY | O_NONBLOCK);
        if (fd >= 0) close(fd);
        since = now();
    }
    return NULL;
}
static ssize_t take(int fd, char *buf, size_t n) {
    if (is("select")) { fd_set s; do { FD_ZERO(&s); FD_SET(fd, &s); } while (select(fd + 1, &s, NULL, NULL, NULL) < 0 && errno == EINTR); }
    if (is("poll")) { struct pollfd p = {fd, POLLIN, 0}; while (poll(&p, 1, -1) < 0 && errno == EINTR) {} }
    ssize_t r; do r = read(fd, buf, n); while (r < 0 && errno == EINTR);
    if (r < 0) die("read");
    return r;
}
int main(int argc, char **argv) {
    mode = argv[1]; double end = now() + atof(argv[2]);
    snprintf(path, sizeof path, "%s/fifo-%s-%d", argv[3], mode, getpid());
    if (argc > 4) dd = argv[4];
    if (mkfifo(path, 0600)) die("mkfifo");
    pthread_t a, b; pthread_create(&a, NULL, writer, NULL); pthread_create(&b, NULL, watch, NULL);
    long n = 0; char buf[65536];
    while (now() < end) {
        int fd, p[2];
        if (is("pipe")) { if (pipe(p)) die("pipe"); fd = p[0]; pipe_w = p[1]; turn++; }
        else { turn++; fd = open(path, O_RDONLY | O_CLOEXEC); }
        if (fd < 0) die("open r");
        if (is("dd")) {
            pid_t c = fork();
            if (c == 0) { dup2(fd, 0); int z = open("/dev/null", O_WRONLY); dup2(z, 1); dup2(z, 2); execl(dd, "dd", "bs=65536", "count=3200", (char *)NULL); _exit(8); }
            child = c;
            int st; waitpid(c, &st, 0); child = 0; if (st) die("dd");
        } else {
            ssize_t r, got = 0; step = 1;
            while ((r = take(fd, buf, sizeof buf)) > 0) { got += r; step++; }
            step = -1; r = read(fd, buf, 1);          // 終わりの後のもう 1 回(probe の形)
            if (r != 0 || got != 13) { printf("%s: 中身が違う got=%ld r=%ld\n", mode, (long)got, (long)r); exit(7); }
        }
        while (done != turn) {}
        close(fd); n++;
    }
    stop = 1; unlink(path);
    printf("%-7s %ld 回・停止 %ld 回%s%s\n", mode, n, (long)rescued, is("dd") ? " " : "", is("dd") ? dd : "");
    return 0;
}
