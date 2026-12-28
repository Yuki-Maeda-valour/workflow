// git の代わり。dd がはじめの read で待ちに入った後に 13 バイト書き、0〜100 マイクロ秒の後に閉じて終わる。
#include <stdlib.h>
#include <time.h>
#include <unistd.h>
int main(void) {
    struct timespec a, b; clock_gettime(CLOCK_REALTIME, &a); srand((unsigned)a.tv_nsec ^ (unsigned)getpid());
    usleep(25000 + rand() % 15000);
    if (write(1, "0123456789abc", 13) != 13) return 3;
    long d = rand() % 100000; clock_gettime(CLOCK_MONOTONIC, &a);
    do clock_gettime(CLOCK_MONOTONIC, &b); while ((b.tv_sec - a.tv_sec) * 1000000000L + b.tv_nsec - a.tv_nsec < d);
    close(1); return 0;
}
