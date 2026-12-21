/* Trusted, bounded CPU startup diagnostic. No GPU, network, or file writes. */
#include <stdio.h>
int main(void) {
    puts("CAESRBENCH_GVISOR_CPU_OK");
    return 0;
}
