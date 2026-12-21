/*
 * Authored bounded CUDA DRIVER API compatibility probe; never a stress test.
 *
 * Usage: gpu_compatibility EXPECTED_GPU_UUID ALLOWED_DEVICE_PATH [hold]
 *        gpu_compatibility multi UUID0 PATH0 UUID1 PATH1 TARGET_INDEX
 *        gpu_compatibility no-device
 * Example arguments: GPU-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx /dev/nvidia3
 *
 * The exact UUID and exactly one visible device are required BEFORE context
 * creation or explicit device allocation. Three 256-element integer buffers
 * total 3072 explicit device bytes; CUDA context/JIT overhead is additional.
 * A single 256-thread add kernel has no loops. A 30-second process watchdog
 * complements the trusted launcher's stricter timeout/cancellation policy.
 * The optional hold mode emits READY after successful output verification,
 * then holds the context/buffers for at most 8 seconds before normal cleanup.
 * no-device checks device-node absence and CUDA's explicit no-device outcome;
 * it never creates a context or allocates GPU memory.
 *
 * One JSON result; exit 0 iff every check and cleanup succeeds. Invalid args
 * exit 2, failed checks exit 1, watchdog exits 124. This fixture only checks
 * numeric /dev/nvidiaN nodes, not an exhaustive GPU security boundary.
 */

#define _POSIX_C_SOURCE 200809L

#include <cuda.h>
#include <dirent.h>
#include <errno.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#define ELEMENTS 256U
#define EXPLICIT_BYTES (3U * ELEMENTS * sizeof(uint32_t))

_Static_assert(EXPLICIT_BYTES <= 65536U, "probe device allocation exceeds cap");

static const char ptx[] =
    ".version 7.0\n"
    ".target sm_80\n"
    ".address_size 64\n"
    ".visible .entry add_u32(\n"
    " .param .u64 input_a, .param .u64 input_b,\n"
    " .param .u64 output_c, .param .u32 count)\n"
    "{\n"
    " .reg .pred %p;\n"
    " .reg .b32 %r<8>;\n"
    " .reg .b64 %rd<8>;\n"
    " ld.param.u64 %rd1, [input_a];\n"
    " ld.param.u64 %rd2, [input_b];\n"
    " ld.param.u64 %rd3, [output_c];\n"
    " ld.param.u32 %r5, [count];\n"
    " mov.u32 %r1, %tid.x;\n"
    " mov.u32 %r2, %ctaid.x;\n"
    " mov.u32 %r3, %ntid.x;\n"
    " mad.lo.u32 %r4, %r2, %r3, %r1;\n"
    " setp.ge.u32 %p, %r4, %r5;\n"
    " @%p bra DONE;\n"
    " mul.wide.u32 %rd4, %r4, 4;\n"
    " add.s64 %rd5, %rd1, %rd4;\n"
    " add.s64 %rd6, %rd2, %rd4;\n"
    " add.s64 %rd7, %rd3, %rd4;\n"
    " ld.global.u32 %r6, [%rd5];\n"
    " ld.global.u32 %r7, [%rd6];\n"
    " add.u32 %r6, %r6, %r7;\n"
    " st.global.u32 [%rd7], %r6;\n"
    "DONE:\n"
    " ret;\n"
    "}\n";

static const char *boolean(bool value) {
    return value ? "true" : "false";
}

static bool normalized_uuid(const char *value) {
    size_t index;
    if (strlen(value) != 40 || strncmp(value, "GPU-", 4) != 0) {
        return false;
    }
    for (index = 4; index < 40; ++index) {
        if (index == 12 || index == 17 || index == 22 || index == 27) {
            if (value[index] != '-') {
                return false;
            }
        } else if (!((value[index] >= '0' && value[index] <= '9') ||
                     (value[index] >= 'a' && value[index] <= 'f'))) {
            return false;
        }
    }
    return true;
}

static bool numeric_device_name(const char *name) {
    size_t index;
    if (strncmp(name, "nvidia", 6) != 0 || name[6] == '\0') {
        return false;
    }
    for (index = 6; name[index] != '\0'; ++index) {
        if (name[index] < '0' || name[index] > '9') {
            return false;
        }
    }
    return true;
}

static bool isolated_numeric_nodes(const char *allowed, const char *second, int *system_error) {
    struct stat info;
    struct dirent *entry;
    bool valid = true;
    unsigned numeric_count = 0;
    DIR *directory;
    if (allowed != NULL && lstat(allowed, &info) != 0) {
        *system_error = errno;
        return false;
    }
    if (allowed != NULL && !S_ISCHR(info.st_mode)) {
        return false;
    }
    if (second != NULL && (lstat(second, &info) != 0 || !S_ISCHR(info.st_mode))) {
        *system_error = errno;
        return false;
    }
    directory = opendir("/dev");
    if (directory == NULL) {
        *system_error = errno;
        return false;
    }
    errno = 0;
    while ((entry = readdir(directory)) != NULL) {
        if (numeric_device_name(entry->d_name)) {
            ++numeric_count;
            if (allowed == NULL || (strcmp(entry->d_name, allowed + 5) != 0 &&
                    (second == NULL || strcmp(entry->d_name, second + 5) != 0))) {
                valid = false;
            }
        }
        errno = 0;
    }
    if (errno != 0) {
        *system_error = errno;
        valid = false;
    }
    if (closedir(directory) != 0) {
        *system_error = errno;
        valid = false;
    }
    return valid && numeric_count == (allowed == NULL ? 0U : (second == NULL ? 1U : 2U));
}

static void uuid_string(const CUuuid *uuid, char output[41]) {
    const unsigned char *bytes = (const unsigned char *)uuid->bytes;
    snprintf(output, 41,
             "GPU-%02x%02x%02x%02x-%02x%02x-%02x%02x-%02x%02x-%02x%02x%02x%02x%02x%02x",
             bytes[0], bytes[1], bytes[2], bytes[3], bytes[4], bytes[5],
             bytes[6], bytes[7], bytes[8], bytes[9], bytes[10], bytes[11],
             bytes[12], bytes[13], bytes[14], bytes[15]);
}

static void watchdog(int signal_number) {
    static const char result[] = "{\"ok\":false,\"phase\":\"watchdog_timeout\"}\n";
    (void)signal_number;
    ssize_t written = write(STDOUT_FILENO, result, sizeof(result) - 1);
    (void)written;
    _exit(124);
}

static int inspect_no_device(void) {
    static const char *control_nodes[] = {
        "/dev/nvidiactl", "/dev/nvidia-uvm", "/dev/nvidia-uvm-tools"
    };
    int system_error = 0;
    int device_count = -1;
    size_t index;
    struct stat info;
    CUresult result = CUDA_SUCCESS;
    bool nodes_absent = isolated_numeric_nodes(NULL, NULL, &system_error);
    bool driver_reports_no_device = false;
    bool ok;
    for (index = 0; index < sizeof(control_nodes) / sizeof(control_nodes[0]); ++index) {
        if (lstat(control_nodes[index], &info) == 0) {
            nodes_absent = false;
        } else if (errno != ENOENT) {
            system_error = errno;
            nodes_absent = false;
        }
    }
    if (nodes_absent) {
        result = cuInit(0);
        if (result == CUDA_ERROR_NO_DEVICE) {
            driver_reports_no_device = true;
        } else if (result == CUDA_SUCCESS) {
            result = cuDeviceGetCount(&device_count);
            driver_reports_no_device = result == CUDA_SUCCESS && device_count == 0;
        }
    }
    alarm(0);
    ok = nodes_absent && driver_reports_no_device;
    printf("{\"ok\":%s,\"phase\":\"no_device\",\"device_nodes_absent\":%s,"
           "\"driver_reports_no_device\":%s,\"device_count\":%d,"
           "\"explicit_device_bytes\":0,\"cuda_error\":%d,\"system_errno\":%d}\n",
           boolean(ok), boolean(nodes_absent), boolean(driver_reports_no_device),
           device_count, (int)result, system_error);
    if (fflush(stdout) != 0) {
        return 1;
    }
    return ok ? 0 : 1;
}

int main(int argc, char **argv) {
    CUresult cuda_error = CUDA_SUCCESS, cleanup_error;
    CUdevice device;
    CUuuid uuid;
    CUcontext context = NULL;
    CUmodule module = NULL;
    CUfunction kernel;
    CUdeviceptr device_a = 0, device_b = 0, device_c = 0;
    uint32_t input_a[ELEMENTS], input_b[ELEMENTS], output[ELEMENTS];
    unsigned count = ELEMENTS, index;
    size_t allocated_bytes = 0;
    void *parameters[] = {&device_a, &device_b, &device_c, &count};
    int device_count = -1, system_error = 0;
    bool nodes_valid = false, initialized = false, single_device = false;
    bool uuid_matches = false, kernel_verified = false, cleanup_succeeded = true;
    bool no_device_mode = argc == 2 && strcmp(argv[1], "no-device") == 0;
    bool multi = argc == 7 && strcmp(argv[1], "multi") == 0;
    int target_index = multi && strcmp(argv[6], "1") == 0 ? 1 : 0;
    const char *expected_uuid = multi ? argv[2+2*target_index] : (argc > 1 ? argv[1] : "");
    const char *allowed_path = multi ? argv[3] : (argc > 2 ? argv[2] : "");
    const char *second_path = multi ? argv[5] : NULL;
    char observed_uuids[2][41] = {"", ""};
    bool hold = argc == 4 && strcmp(argv[3], "hold") == 0;
    bool ok;
    char observed_uuid[41] = "";
    const char *phase = "arguments";
    struct sigaction action;

    if (multi && (!normalized_uuid(argv[2]) || !normalized_uuid(argv[4]) ||
            strcmp(argv[2], argv[4]) == 0 || strcmp(argv[3], argv[5]) == 0 ||
            strncmp(argv[3], "/dev/", 5) != 0 || !numeric_device_name(argv[3]+5) ||
            strncmp(argv[5], "/dev/", 5) != 0 || !numeric_device_name(argv[5]+5) ||
            (strcmp(argv[6], "0") != 0 && strcmp(argv[6], "1") != 0))) {
        puts("{\"ok\":false,\"phase\":\"invalid_arguments\"}");
        return 2;
    }
    if (!no_device_mode && !multi &&
        ((argc != 3 && !hold) || !normalized_uuid(argv[1]) ||
         strncmp(argv[2], "/dev/", 5) != 0 || !numeric_device_name(argv[2] + 5))) {
        puts("{\"ok\":false,\"phase\":\"invalid_arguments\"}");
        return 2;
    }
    memset(&action, 0, sizeof(action));
    action.sa_handler = watchdog;
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGALRM, &action, NULL) != 0) {
        puts("{\"ok\":false,\"phase\":\"watchdog_setup_failed\"}");
        return 1;
    }
    alarm(30);
    if (no_device_mode) {
        return inspect_no_device();
    }

#define CUDA_CHECK(call, label) do { \
    phase = label; \
    cuda_error = (call); \
    if (cuda_error != CUDA_SUCCESS) { goto cleanup; } \
} while (0)

    phase = "numeric_device_nodes";
    nodes_valid = isolated_numeric_nodes(allowed_path, second_path, &system_error);
    if (!nodes_valid) {
        goto cleanup;
    }
    CUDA_CHECK(cuInit(0), "cuInit");
    initialized = true;
    CUDA_CHECK(cuDeviceGetCount(&device_count), "cuDeviceGetCount");
    single_device = device_count == (multi ? 2 : 1);
    phase = multi ? "assigned_device_count_required" : "single_device_required";
    if (!single_device) {
        goto cleanup;
    }
    /* Verify the COMPLETE assigned UUID set before creating any context.
       CUDA enumeration order may differ from nvidia-smi or device minors. */
    int target_ordinal = -1;
    for (int ordinal = 0; ordinal < device_count; ++ordinal) {
        CUDA_CHECK(cuDeviceGet(&device, ordinal), "cuDeviceGet");
        CUDA_CHECK(cuDeviceGetUuid(&uuid, device), "cuDeviceGetUuid");
        uuid_string(&uuid, observed_uuids[ordinal]);
        if (strcmp(observed_uuids[ordinal], expected_uuid) == 0) target_ordinal = ordinal;
    }
    uuid_matches = target_ordinal >= 0;
    if (multi) {
        uuid_matches = uuid_matches && strcmp(observed_uuids[0], observed_uuids[1]) != 0 &&
            ((strcmp(observed_uuids[0], argv[2]) == 0 && strcmp(observed_uuids[1], argv[4]) == 0) ||
             (strcmp(observed_uuids[0], argv[4]) == 0 && strcmp(observed_uuids[1], argv[2]) == 0));
    }
    phase = "uuid_match_required";
    if (!uuid_matches) goto cleanup;
    strcpy(observed_uuid, observed_uuids[target_ordinal]);
    CUDA_CHECK(cuDeviceGet(&device, target_ordinal), "cuDeviceGet_selected");

    /* No context creation or device allocation occurs before identity checks. */
    CUDA_CHECK(cuCtxCreate(&context, CU_CTX_SCHED_BLOCKING_SYNC, device), "cuCtxCreate");
    CUDA_CHECK(cuModuleLoadData(&module, ptx), "cuModuleLoadData");
    CUDA_CHECK(cuModuleGetFunction(&kernel, module, "add_u32"), "cuModuleGetFunction");
    CUDA_CHECK(cuMemAlloc(&device_a, sizeof(input_a)), "cuMemAlloc_a");
    allocated_bytes += sizeof(input_a);
    CUDA_CHECK(cuMemAlloc(&device_b, sizeof(input_b)), "cuMemAlloc_b");
    allocated_bytes += sizeof(input_b);
    CUDA_CHECK(cuMemAlloc(&device_c, sizeof(output)), "cuMemAlloc_c");
    allocated_bytes += sizeof(output);
    for (index = 0; index < ELEMENTS; ++index) {
        input_a[index] = index;
        input_b[index] = 3U * index + 1U;
        output[index] = 0;
    }
    CUDA_CHECK(cuMemcpyHtoD(device_a, input_a, sizeof(input_a)), "cuMemcpyHtoD_a");
    CUDA_CHECK(cuMemcpyHtoD(device_b, input_b, sizeof(input_b)), "cuMemcpyHtoD_b");
    CUDA_CHECK(cuMemsetD32(device_c, 0, ELEMENTS), "cuMemsetD32");
    CUDA_CHECK(cuLaunchKernel(kernel, 1, 1, 1, ELEMENTS, 1, 1, 0, NULL,
                             parameters, NULL), "cuLaunchKernel");
    CUDA_CHECK(cuCtxSynchronize(), "cuCtxSynchronize");
    CUDA_CHECK(cuMemcpyDtoH(output, device_c, sizeof(output)), "cuMemcpyDtoH");
    phase = "verify_output";
    for (index = 0; index < ELEMENTS; ++index) {
        if (output[index] != input_a[index] + input_b[index]) {
            goto cleanup;
        }
    }
    kernel_verified = true;
    phase = "complete";
    if (hold) {
        const struct timespec duration = {8, 0};
        phase = "hold";
        if (printf("READY kernel_verified=true uuid=%s explicit_device_bytes=%zu\n",
                   observed_uuid, allocated_bytes) < 0 || fflush(stdout) != 0) {
            kernel_verified = false;
            phase = "hold_output_failed";
            goto cleanup;
        }
        if (nanosleep(&duration, NULL) != 0) {
            system_error = errno;
            kernel_verified = false;
            phase = "hold_interrupted";
            goto cleanup;
        }
        phase = "complete";
    }

cleanup:
#define CLEANUP_CHECK(call) do { \
    cleanup_error = (call); \
    if (cleanup_error != CUDA_SUCCESS) { \
        cleanup_succeeded = false; \
        if (cuda_error == CUDA_SUCCESS) { cuda_error = cleanup_error; phase = "cleanup_failed"; } \
    } \
} while (0)
    if (device_c != 0) { CLEANUP_CHECK(cuMemFree(device_c)); }
    if (device_b != 0) { CLEANUP_CHECK(cuMemFree(device_b)); }
    if (device_a != 0) { CLEANUP_CHECK(cuMemFree(device_a)); }
    if (module != NULL) { CLEANUP_CHECK(cuModuleUnload(module)); }
    if (context != NULL) { CLEANUP_CHECK(cuCtxDestroy(context)); }
    alarm(0);
    ok = nodes_valid && initialized && single_device && uuid_matches &&
         kernel_verified && cleanup_succeeded && cuda_error == CUDA_SUCCESS;
    if (multi) {
    printf("{\"ok\":%s,\"phase\":\"%s\",\"unassigned_numeric_devices_absent\":%s,"
           "\"cuda_initialized\":%s,\"assigned_devices_visible\":%s,\"device_count\":%d,"
           "\"observed_uuids\":[\"%s\",\"%s\"],\"observed_uuid\":\"%s\",\"uuid_matches\":%s,\"kernel_verified\":%s,"
           "\"cleanup_succeeded\":%s,\"explicit_device_bytes\":%zu,"
           "\"cuda_error\":%d,\"system_errno\":%d}\n",
           boolean(ok), phase, boolean(nodes_valid), boolean(initialized),
           boolean(single_device), device_count, observed_uuids[0], observed_uuids[1], observed_uuid,
           boolean(uuid_matches), boolean(kernel_verified),
           boolean(cleanup_succeeded), allocated_bytes, (int)cuda_error, system_error);
    } else {
    printf("{\"ok\":%s,\"phase\":\"%s\",\"unassigned_numeric_devices_absent\":%s,"
           "\"cuda_initialized\":%s,\"single_device_visible\":%s,\"device_count\":%d,"
           "\"observed_uuid\":\"%s\",\"uuid_matches\":%s,\"kernel_verified\":%s,"
           "\"cleanup_succeeded\":%s,\"explicit_device_bytes\":%zu,"
           "\"cuda_error\":%d,\"system_errno\":%d}\n",
           boolean(ok), phase, boolean(nodes_valid), boolean(initialized),
           boolean(single_device), device_count, observed_uuid,
           boolean(uuid_matches), boolean(kernel_verified),
           boolean(cleanup_succeeded), allocated_bytes, (int)cuda_error, system_error);
    }
    if (fflush(stdout) != 0) {
        return 1;
    }
    return ok ? 0 : 1;
}
