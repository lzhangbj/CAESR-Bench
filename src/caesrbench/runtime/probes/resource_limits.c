/* Authored bounded resource-limit probe, intended for a disposable guest only.
 * No workload exceeds its literal cap below, even if the tested limit is absent.
 * No GPU operations, recursive forking, or configurable workload magnitudes.
 *
 * Modes: as-limit, file-limit, tmpfs-limit, nofile-limit, cpu-limit,
 *        affinity, fork-limit, output-limit.
 * JSON success is necessary, not sufficient, for qualification: the trusted
 * controller must independently verify the OCI settings and assigned CPU set.
 * cpu-limit instead emits READY and is expected to be killed by RLIMIT_CPU.
 * output-limit emits exactly 128 KiB of fixed bytes unless interrupted by the
 * trusted controller's lower output cap; it does not emit a JSON trailer.
 */
#define _GNU_SOURCE

#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <sched.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define MIB (1024U * 1024U)
#define AS_LIMIT (64U * MIB)
#define MAP_ATTEMPT (96U * MIB)
#define FILE_LIMIT (64U * 1024U)
#define FILE_ATTEMPT (128U * 1024U)
#define TMPFS_ATTEMPT (2U * MIB)
#define MAX_OPEN 48U
#define MAX_CHILDREN 12U

static const char *boolean(bool value) { return value ? "true" : "false"; }

static void watchdog(int signal_number) {
    static const char message[] = "{\"ok\":false,\"error\":\"wall_watchdog\"}\n";
    ssize_t written;
    (void)signal_number;
    written = write(STDOUT_FILENO, message, sizeof(message) - 1);
    (void)written;
    _exit(124);
}

static int failure(const char *mode, const char *reason, int error) {
    alarm(0);
    printf("{\"mode\":\"%s\",\"ok\":false,\"error\":\"%s\",\"errno\":%d}\n",
           mode, reason, error);
    return 1;
}

static int finish(bool ok) {
    alarm(0);
    if (fflush(stdout) != 0) { return 1; }
    return ok ? 0 : 1;
}

static int address_space(void) {
    struct rlimit limit;
    void *baseline, *allocation;
    bool denied, ok;
    int error;
    if (getrlimit(RLIMIT_AS, &limit) != 0) {
        return failure("as-limit", "getrlimit_failed", errno);
    }
    baseline = mmap(NULL, 4096, PROT_READ | PROT_WRITE,
                    MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (baseline == MAP_FAILED) {
        return failure("as-limit", "small_baseline_failed", errno);
    }
    ((volatile unsigned char *)baseline)[0] = 1;
    if (munmap(baseline, 4096) != 0) {
        return failure("as-limit", "baseline_cleanup_failed", errno);
    }
    errno = 0;
    allocation = mmap(NULL, MAP_ATTEMPT, PROT_READ | PROT_WRITE,
                      MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    denied = allocation == MAP_FAILED;
    error = denied ? errno : 0;
    if (!denied && munmap(allocation, MAP_ATTEMPT) != 0) {
        return failure("as-limit", "mapping_cleanup_failed", errno);
    }
    /* The large mapping is never touched, even in a negative-control run. */
    ok = limit.rlim_cur == AS_LIMIT && limit.rlim_max == AS_LIMIT && denied && error == ENOMEM;
    printf("{\"mode\":\"as-limit\",\"ok\":%s,\"small_baseline_passed\":true,"
           "\"rlimit_as_soft\":%ju,\"rlimit_as_hard\":%ju,\"attempt_bytes\":%u,"
           "\"mmap_denied\":%s,\"errno\":%d}\n",
           boolean(ok), (uintmax_t)limit.rlim_cur, (uintmax_t)limit.rlim_max,
           MAP_ATTEMPT, boolean(denied), error);
    return finish(ok);
}

static int bounded_file(bool tmpfs) {
    const char *mode = tmpfs ? "tmpfs-limit" : "file-limit";
    const char *path = tmpfs ? "/tmp/resource-tmpfs-probe" : "/tmp/resource-file-probe";
    const size_t maximum = tmpfs ? TMPFS_ATTEMPT : FILE_ATTEMPT;
    static const unsigned char block[4096] = {1};
    struct rlimit limit = {0, 0};
    struct stat info;
    struct sigaction ignore;
    size_t written = 0;
    ssize_t count;
    int fd, error = 0;
    bool denied = false, ok;
    if (!tmpfs) {
        if (getrlimit(RLIMIT_FSIZE, &limit) != 0) {
            return failure(mode, "getrlimit_failed", errno);
        }
        memset(&ignore, 0, sizeof(ignore));
        ignore.sa_handler = SIG_IGN;
        sigemptyset(&ignore.sa_mask);
        if (sigaction(SIGXFSZ, &ignore, NULL) != 0) {
            return failure(mode, "sigxfsz_setup_failed", errno);
        }
    }
    fd = open(path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0600);
    if (fd < 0) { return failure(mode, "file_creation_failed", errno); }
    while (written < maximum) {
        size_t amount = maximum - written;
        if (amount > sizeof(block)) { amount = sizeof(block); }
        count = write(fd, block, amount);
        if (count < 0) {
            error = errno;
            denied = true;
            break;
        }
        if (count == 0) { break; }
        written += (size_t)count;
    }
    if (fstat(fd, &info) != 0) {
        error = errno;
        close(fd);
        return failure(mode, "fstat_failed", error);
    }
    if (close(fd) != 0) { return failure(mode, "close_failed", errno); }
    if (tmpfs) {
        ok = denied && error == ENOSPC && written > 0 && written <= MIB &&
             info.st_size >= 0 && (uintmax_t)info.st_size == written;
        printf("{\"mode\":\"tmpfs-limit\",\"ok\":%s,\"enospc\":%s,\"errno\":%d,"
               "\"file_bytes\":%jd,\"written_bytes\":%zu,\"max_attempt_bytes\":%zu}\n",
               boolean(ok), boolean(denied && error == ENOSPC), error,
               (intmax_t)info.st_size, written, maximum);
    } else {
        ok = limit.rlim_cur == FILE_LIMIT && limit.rlim_max == FILE_LIMIT &&
             denied && error == EFBIG && written == FILE_LIMIT && info.st_size == FILE_LIMIT;
        printf("{\"mode\":\"file-limit\",\"ok\":%s,\"rlimit_fsize_soft\":%ju,"
               "\"rlimit_fsize_hard\":%ju,\"write_denied\":%s,\"errno\":%d,"
               "\"file_bytes\":%jd,\"written_bytes\":%zu,\"max_attempt_bytes\":%zu}\n",
               boolean(ok), (uintmax_t)limit.rlim_cur, (uintmax_t)limit.rlim_max,
               boolean(denied), error, (intmax_t)info.st_size, written, maximum);
    }
    return finish(ok);
}

static int file_descriptors(void) {
    struct rlimit limit;
    int descriptors[MAX_OPEN];
    unsigned opened = 0, index;
    int error = 0;
    bool cleanup = true, ok;
    if (getrlimit(RLIMIT_NOFILE, &limit) != 0) {
        return failure("nofile-limit", "getrlimit_failed", errno);
    }
    while (opened < MAX_OPEN) {
        int fd = open("/dev/null", O_RDONLY | O_CLOEXEC);
        if (fd < 0) { error = errno; break; }
        descriptors[opened++] = fd;
    }
    for (index = 0; index < opened; ++index) {
        if (close(descriptors[index]) != 0) { cleanup = false; }
    }
    ok = limit.rlim_cur == 32 && limit.rlim_max == 32 && error == EMFILE &&
         opened > 0 && opened <= 32 && cleanup;
    printf("{\"mode\":\"nofile-limit\",\"ok\":%s,\"rlimit_nofile_soft\":%ju,"
           "\"rlimit_nofile_hard\":%ju,\"emfile\":%s,\"errno\":%d,"
           "\"opened_count\":%u,\"max_attempts\":%u,\"closed_all\":%s}\n",
           boolean(ok), (uintmax_t)limit.rlim_cur, (uintmax_t)limit.rlim_max,
           boolean(error == EMFILE), error, opened, MAX_OPEN, boolean(cleanup));
    return finish(ok);
}

static int cpu_seconds(void) {
    struct rlimit limit;
    struct timespec start, now;
    volatile uint64_t accumulator = 1;
    unsigned index;
    double elapsed = 0;
    if (getrlimit(RLIMIT_CPU, &limit) != 0) {
        return failure("cpu-limit", "getrlimit_failed", errno);
    }
    if (clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &start) != 0) {
        return failure("cpu-limit", "cpu_clock_failed", errno);
    }
    printf("READY cpu-limit soft=%ju hard=%ju\n",
           (uintmax_t)limit.rlim_cur, (uintmax_t)limit.rlim_max);
    if (fflush(stdout) != 0) { return 1; }
    while (elapsed < 3.0) {
        for (index = 0; index < 8192; ++index) {
            accumulator = accumulator * UINT64_C(6364136223846793005) + UINT64_C(1);
        }
        if (clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &now) != 0) {
            return failure("cpu-limit", "cpu_clock_failed", errno);
        }
        elapsed = (double)(now.tv_sec - start.tv_sec) +
                  (double)(now.tv_nsec - start.tv_nsec) / 1000000000.0;
    }
    (void)accumulator;
    printf("{\"mode\":\"cpu-limit\",\"ok\":false,\"error\":\"cpu_limit_not_enforced\","
           "\"process_cpu_seconds\":%.6f,\"max_target_cpu_seconds\":3,"
           "\"rlimit_cpu_soft\":%ju,\"rlimit_cpu_hard\":%ju}\n", elapsed,
           (uintmax_t)limit.rlim_cur, (uintmax_t)limit.rlim_max);
    return finish(false);
}

static int bounded_output(void) {
    char block[4096];
    size_t written = 0;
    memset(block, 'X', sizeof(block));
    while (written < FILE_ATTEMPT) {
        size_t amount = FILE_ATTEMPT - written;
        ssize_t count;
        if (amount > sizeof(block)) { amount = sizeof(block); }
        count = write(STDOUT_FILENO, block, amount);
        if (count <= 0) { return finish(false); }
        written += (size_t)count;
    }
    alarm(0);
    return 0;
}

static int affinity(void) {
    cpu_set_t set;
    int cpu, count;
    bool first = true;
    CPU_ZERO(&set);
    if (sched_getaffinity(0, sizeof(set), &set) != 0) {
        return failure("affinity", "sched_getaffinity_failed", errno);
    }
    count = CPU_COUNT(&set);
    printf("{\"mode\":\"affinity\",\"ok\":%s,\"affinity_count\":%d,\"cpus\":[",
           boolean(count > 0), count);
    for (cpu = 0; cpu < CPU_SETSIZE; ++cpu) {
        if (CPU_ISSET(cpu, &set)) {
            printf("%s%d", first ? "" : ",", cpu);
            first = false;
        }
    }
    printf("]}\n");
    return finish(count > 0);
}

static void child_stop(int signal_number) {
    (void)signal_number;
    _exit(0);
}

static int process_count(void) {
    struct rlimit limit;
    struct sigaction child_action;
    pid_t children[MAX_CHILDREN];
    unsigned spawned = 0, index;
    int error = 0;
    bool reaped = true, normal = true, ok;
    if (getrlimit(RLIMIT_NPROC, &limit) != 0) {
        return failure("fork-limit", "getrlimit_failed", errno);
    }
    memset(&child_action, 0, sizeof(child_action));
    child_action.sa_handler = child_stop;
    sigemptyset(&child_action.sa_mask);
    while (spawned < MAX_CHILDREN) {
        pid_t child = fork();
        if (child < 0) { error = errno; break; }
        if (child == 0) {
            if (sigaction(SIGALRM, &child_action, NULL) != 0) { _exit(3); }
            alarm(3);
            /* Only parents execute fork; each child solely waits for its alarm. */
            pause();
            _exit(3);
        }
        children[spawned++] = child;
    }
    for (index = 0; index < spawned; ++index) {
        int status = 0;
        pid_t waited;
        do { waited = waitpid(children[index], &status, 0); } while (waited < 0 && errno == EINTR);
        if (waited != children[index]) {
            reaped = false;
        } else if (!WIFEXITED(status) || WEXITSTATUS(status) != 0) {
            normal = false;
        }
    }
    ok = limit.rlim_cur == 8 && limit.rlim_max == 8 && getuid() == 1000 &&
         geteuid() == 1000 && error == EAGAIN && spawned > 0 && spawned < MAX_CHILDREN && reaped && normal;
    printf("{\"mode\":\"fork-limit\",\"ok\":%s,\"rlimit_nproc_soft\":%ju,"
           "\"rlimit_nproc_hard\":%ju,\"eagain\":%s,\"errno\":%d,"
           "\"spawned_count\":%u,\"max_children\":%u,\"reaped_all\":%s,"
           "\"children_exited_normally\":%s,\"real_uid\":%ju,\"effective_uid\":%ju}\n",
           boolean(ok), (uintmax_t)limit.rlim_cur, (uintmax_t)limit.rlim_max,
           boolean(error == EAGAIN), error, spawned, MAX_CHILDREN, boolean(reaped),
           boolean(normal), (uintmax_t)getuid(), (uintmax_t)geteuid());
    return finish(ok);
}

int main(int argc, char **argv) {
    struct sigaction action;
    if (argc != 2) { return failure("arguments", "expected_one_mode", 0); }
    memset(&action, 0, sizeof(action));
    action.sa_handler = watchdog;
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGALRM, &action, NULL) != 0) {
        return failure("setup", "watchdog_setup_failed", errno);
    }
    alarm(10);
    if (strcmp(argv[1], "as-limit") == 0) { return address_space(); }
    if (strcmp(argv[1], "file-limit") == 0) { return bounded_file(false); }
    if (strcmp(argv[1], "tmpfs-limit") == 0) { return bounded_file(true); }
    if (strcmp(argv[1], "nofile-limit") == 0) { return file_descriptors(); }
    if (strcmp(argv[1], "cpu-limit") == 0) { return cpu_seconds(); }
    if (strcmp(argv[1], "affinity") == 0) { return affinity(); }
    if (strcmp(argv[1], "fork-limit") == 0) { return process_count(); }
    if (strcmp(argv[1], "output-limit") == 0) { return bounded_output(); }
    return failure("arguments", "unknown_mode", 0);
}
