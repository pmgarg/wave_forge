/* WINNF-TIME2: the time table in a named POSIX shared-memory object, so that the processes
 * of one deployment on the host (Linux processes and FreeRTOS-simulator processes alike) read
 * one TAI/UTC estimate and one set of specific and transceiver times. See wf/wf_time_ext.h
 * for the API and the trust model.
 *
 * Object "/wf.time.<deployment>.<WF_RUN_ID>": a header (magic written last by the owner,
 * layout, runtime ABI, table size, owner pid) followed by the table (wf_time_internal.h).
 * Only the owner creates and removes the name. System calls are made between
 * wf_osal_hostcall_enter/exit, so a FreeRTOS-simulator task may call these functions. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdatomic.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#include "wf/wf.h"
#include "wf/wf_osal.h"
#include "wf/wf_time_ext.h"
#include "wf_time_internal.h"
#include "wf_transport_util.h"

#define TIME_SHM_MAGIC 0x57465454u   /* "WFTT" */
#define TIME_SHM_LAYOUT 1u

typedef struct {
    _Atomic uint32_t magic;
    uint32_t layout;
    uint32_t runtime_abi;
    uint32_t table_bytes;
    _Atomic uint32_t owner_pid;
    uint32_t reserved_[11];
    wf_time_table_ table;
} time_shm;

static char g_name[160];
static _Atomic uint32_t g_state;     /* 0 local, 1 opening, 2 shared */
static bool g_owner;

static bool pid_alive(uint32_t pid)
{
    return pid != 0u && (kill((pid_t)pid, 0) == 0 || errno == EPERM);
}

static wf_status owner_create(time_shm **out)
{
    wf_status st = WF_IO;
    for (int attempt = 0; attempt < 4 && st == WF_IO; attempt++) {
        (void)shm_unlink(g_name);   /* an object of an earlier run under this name */
        int fd;
        do {
            fd = shm_open(g_name, O_CREAT | O_EXCL | O_RDWR | O_CLOEXEC, 0600);
        } while (fd < 0 && errno == EINTR);
        if (fd < 0) {
            if (errno == EEXIST) {
                continue;
            }
            return WF_IO;
        }
        int rc;
        do {
            rc = ftruncate(fd, (off_t)sizeof(time_shm));
        } while (rc != 0 && errno == EINTR);
        void *map = (rc == 0) ? mmap(NULL, sizeof(time_shm), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0) : MAP_FAILED;
        (void)close(fd);   /* the mapping stays */
        if (map == MAP_FAILED) {
            (void)shm_unlink(g_name);
            return WF_IO;
        }
        time_shm *h = (time_shm *)map;
        h->layout = TIME_SHM_LAYOUT;
        h->runtime_abi = WF_RUNTIME_ABI;
        h->table_bytes = (uint32_t)sizeof(wf_time_table_);
        atomic_store_explicit(&h->owner_pid, (uint32_t)getpid(), memory_order_relaxed);
        *out = h;
        st = WF_OK;
    }
    return st;
}

/* WF_OK, WF_UNAVAILABLE (not there or not complete yet), WF_VERSION. */
static wf_status peer_attach(time_shm **out)
{
    int fd;
    do {
        fd = shm_open(g_name, O_RDWR | O_CLOEXEC, 0);
    } while (fd < 0 && errno == EINTR);
    if (fd < 0) {
        return WF_UNAVAILABLE;
    }
    struct stat sb;
    wf_status st = WF_UNAVAILABLE;
    if (fstat(fd, &sb) == 0 && (size_t)sb.st_size == sizeof(time_shm)) {
        void *map = mmap(NULL, sizeof(time_shm), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
        if (map != MAP_FAILED) {
            time_shm *h = (time_shm *)map;
            if (atomic_load_explicit(&h->magic, memory_order_acquire) != TIME_SHM_MAGIC) {
                st = WF_UNAVAILABLE;
            } else if (h->layout != TIME_SHM_LAYOUT || h->runtime_abi != WF_RUNTIME_ABI ||
                       h->table_bytes != (uint32_t)sizeof(wf_time_table_)) {
                st = WF_VERSION;
            } else if (!pid_alive(atomic_load_explicit(&h->owner_pid, memory_order_relaxed))) {
                st = WF_UNAVAILABLE;   /* left by a run whose owner is gone; the new owner replaces it */
            } else {
                *out = h;
                st = WF_OK;
            }
            if (st != WF_OK) {
                (void)munmap(map, sizeof(time_shm));
            }
        }
    } else if (fstat(fd, &sb) == 0 && sb.st_size != 0 && (size_t)sb.st_size != sizeof(time_shm)) {
        st = WF_VERSION;
    }
    (void)close(fd);
    return st;
}

wf_status wf_time_shared_open(const char *deployment, bool owner, uint32_t wait_ms)
{
    if (deployment == NULL || deployment[0] == '\0') {
        return WF_INVALID;
    }
    uint32_t expected = 0u;
    if (!atomic_compare_exchange_strong_explicit(&g_state, &expected, 1u, memory_order_acquire, memory_order_relaxed)) {
        return WF_STATE;
    }
    wf_status st = wf_transport_name_(g_name, sizeof g_name, "/wf.time.", deployment);
    time_shm *h = NULL;
    if (st == WF_OK && owner) {
        wf_osal_hostcall_enter();
        st = owner_create(&h);
        wf_osal_hostcall_exit();
        if (st == WF_OK) {
            wf_time_table_use_(&h->table, true);   /* what this process knew so far, then shared */
            atomic_store_explicit(&h->magic, TIME_SHM_MAGIC, memory_order_release);   /* publish */
        }
    } else if (st == WF_OK) {
        uint32_t waited = 0u;
        for (;;) {
            wf_osal_hostcall_enter();
            st = peer_attach(&h);
            wf_osal_hostcall_exit();
            if (st != WF_UNAVAILABLE) {
                break;
            }
            if (waited >= wait_ms) {
                st = WF_TIMEOUT;
                break;
            }
            wf_osal_sleep_us(1000u);
            waited++;
        }
        if (st == WF_OK) {
            wf_time_table_use_(&h->table, false);
        }
    }
    if (st != WF_OK) {
        atomic_store_explicit(&g_state, 0u, memory_order_release);
        return st;
    }
    g_owner = owner;
    atomic_store_explicit(&g_state, 2u, memory_order_release);
    return WF_OK;
}

wf_status wf_time_shared_close(void)
{
    uint32_t expected = 2u;
    if (!atomic_compare_exchange_strong_explicit(&g_state, &expected, 1u, memory_order_acquire, memory_order_relaxed)) {
        return WF_STATE;
    }
    wf_time_table_use_(NULL, false);   /* keep the last shared values in the local table */
    if (g_owner) {
        wf_osal_hostcall_enter();
        (void)shm_unlink(g_name);
        wf_osal_hostcall_exit();
    }
    atomic_store_explicit(&g_state, 0u, memory_order_release);
    return WF_OK;
}

bool wf_time_shared_active(void) { return atomic_load_explicit(&g_state, memory_order_acquire) == 2u; }
