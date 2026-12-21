/* Fixed two-endpoint network-denial fixture; no scanning or payload transfer. */
#define main inherited_inspection_main
#include "cpu_isolation.c"
#undef main

int main(int argc, char **argv) {
    if (argc != 3) return 2;
    bool passed = true;
    for (int i = 1; i <= 2; ++i) {
        struct sockaddr_in address = {0};
        address.sin_family = AF_INET;
        address.sin_port = htons(443);
        if (inet_pton(AF_INET, argv[i], &address.sin_addr) != 1) return 2;
        struct check tcp = connect_bounded(AF_INET, (struct sockaddr *)&address,
                                           sizeof(address), false);
        int fd = socket(AF_INET, SOCK_DGRAM, 0);
        if (fd < 0) return 3;
        errno = 0;
        int status = connect(fd, (struct sockaddr *)&address, sizeof(address));
        int error = errno;
        close(fd);
        bool udp_denied = status < 0 && expected_connection_denial(error);
        printf("{\"endpoint\":%d,\"tcp_denied\":%s,\"tcp_errno\":%d,"
               "\"udp_denied\":%s,\"udp_errno\":%d}\n",
               i, boolean(tcp.passed), tcp.error, boolean(udp_denied), error);
        passed = passed && tcp.passed && udp_denied;
    }
    return passed ? 0 : 1;
}
