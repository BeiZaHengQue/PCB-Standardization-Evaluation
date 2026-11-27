#include <stdio.h>
#include <stddef.h>

#define LIST_N 4

typedef struct ListNode {
    double value[LIST_N];
} ListNode;

int main(void) {
    ListNode n = {{1.5, 2.5, 3.5, 4.5}};
    size_t i;

    /* 方式一：字节偏移量做循环变量，步进 sizeof(double) */
    for (i = 0; i < sizeof n.value; i += sizeof(double)) {
        const double *p = (const double *)((const char *)n.value + i);
        printf("offset=%2zu  index=%zu  value=%.1f\n", i, i / sizeof(double), *p);
    }

    /* 方式二：直接指针走，最干净 */
    for (const double *p = n.value; p < n.value + LIST_N; ++p)
        printf("ptr: %.1f\n", *p);

    printf("sizeof(double)=%zu  sizeof n.value=%zu  sizeof(ListNode)=%zu\n",
           sizeof(double), sizeof n.value, sizeof(ListNode));
    return 0;
}
