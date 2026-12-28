// git の代わり。書いてすぐ終わる(FIFO を開く bash が、子の終わりの知らせで割り込まれるかを見る)。
#include <unistd.h>
int main(void) { return write(1, "0123456789abc", 13) == 13 ? 0 : 3; }
