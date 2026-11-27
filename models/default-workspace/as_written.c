#include <stddef.h>

#define LIST_N 4

typedef struct ListNode {
    double value[LIST_N];
} ListNode;

void handle(ListNode *n) {
    int i;
    /* 原样：i 没有步进、int 与 size_t 比较 */
    for (i = sizeof(double); i < sizeof(n->value); i)
        ;
}
