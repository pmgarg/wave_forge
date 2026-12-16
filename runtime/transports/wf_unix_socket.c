/* wf_transport_unix_socket: one SOCK_SEQPACKET connection per link, Linux only.
 *
 * The owner listens, the other end connects; both are non-blocking. Each frame
 * is one datagram-like record, so framing is preserved by the kernel. The
 * default address is in the abstract namespace ("\0wf.<endpoint>.<WF_RUN_ID>");
 * a wf_unix_socket_config with a directory selects a filesystem socket.
 * Intended for control and event links: the kernel socket buffer, not
 * queue_depth, bounds what is in flight. */
#define _GNU_SOURCE
#include <errno.h>
#include <poll.h>
#include <stdatomic.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#include "wf/wf.h"
#include "wf/wf_osal.h"
#include "wf_transport_util.h"

#define UDS_STATE_MAGIC 0x57465553u /* "WFUS" */
#define UDS_CONNECT_RETRY_US 1000u
#define UDS_EMPTY_AT_EOF 16u /* empty records skipped after the peer hung up before the stream is taken as ended */

typedef struct {
    uint32_t magic;
    bool owner, sender, abstract;
    int listen_fd;
    int fd;
    uint32_t max_frame_bytes;
    socklen_t addr_len;
    struct sockaddr_un addr;
    uint64_t last_try_us;
    bool had_peer;
    bool stopped;                 /* between stop() and the next start(): no connect, no accept */
    _Atomic uint64_t sent, received, full, malformed, unavailable, resets;
} uds_state;

_Static_assert(sizeof(uds_state) <= WF_TRANSPORT_STATE_MAX_BYTES, "unix_socket state size");
_Static_assert(_Alignof(uds_state) <= _Alignof(wf_transport_state), "unix_socket state alignment");

static void close_fd(int *fd)
{
    if (*fd >= 0) {
        (void)close(*fd);
        *fd = -1;
    }
}

static wf_status uds_init(void *state, const wf_transport_config *cfg)
{
    if (state == NULL || cfg == NULL || cfg->endpoint == NULL || cfg->max_frame_bytes < WF_FRAME_HEADER_BYTES) {
        return WF_INVALID;
    }
    uds_state *s = (uds_state *)state;
    memset(s, 0, sizeof(*s));
    s->listen_fd = -1;
    s->fd = -1;
    s->owner = cfg->owner;
    s->sender = cfg->sender;
    s->max_frame_bytes = cfg->max_frame_bytes;
    s->addr.sun_family = AF_UNIX;

    const wf_unix_socket_config *pc = (const wf_unix_socket_config *)cfg->plugin_config;
    char name[96];
    wf_status st = wf_transport_name_(name, sizeof(name), "wf.", cfg->endpoint);
    if (st != WF_OK) {
        return st;
    }
    size_t nlen = strlen(name);
    if (pc != NULL && pc->directory != NULL) {
        size_t dlen = strlen(pc->directory);
        if (dlen + 1u + nlen + 5u + 1u > sizeof(s->addr.sun_path)) {
            return WF_TOO_SMALL;
        }
        memcpy(s->addr.sun_path, pc->directory, dlen);
        s->addr.sun_path[dlen] = '/';
        memcpy(s->addr.sun_path + dlen + 1u, name, nlen);
        memcpy(s->addr.sun_path + dlen + 1u + nlen, ".sock", 6u);
        s->addr_len = (socklen_t)sizeof(s->addr);
        s->abstract = false;
    } else {
        s->addr.sun_path[0] = '\0';
        memcpy(s->addr.sun_path + 1, name, nlen);
        s->addr_len = (socklen_t)(offsetof(struct sockaddr_un, sun_path) + 1u + nlen);
        s->abstract = true;
    }
    s->magic = UDS_STATE_MAGIC;
    if (!s->owner) {
        return WF_OK;
    }
    int fd = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (fd < 0) {
        s->magic = 0u;
        return WF_IO;
    }
    if (!s->abstract) {
        (void)unlink(s->addr.sun_path);
    }
    if (bind(fd, (const struct sockaddr *)&s->addr, s->addr_len) != 0 || listen(fd, 1) != 0) {
        (void)close(fd);
        s->magic = 0u;
        return (errno == EADDRINUSE) ? WF_STATE : WF_IO;
    }
    s->listen_fd = fd;
    return WF_OK;
}

static wf_status uds_connect(uds_state *s)
{
    if (s->stopped) {
        return WF_UNAVAILABLE; /* stop() was called; start() opens the link again */
    }
    if (s->fd >= 0) {
        return WF_OK;
    }
    if (s->owner) {
        if (s->listen_fd < 0) {
            return WF_UNAVAILABLE; /* stopped */
        }
        int fd = accept4(s->listen_fd, NULL, NULL, SOCK_NONBLOCK | SOCK_CLOEXEC);
        if (fd < 0) {
            return (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR || errno == ECONNABORTED)
                       ? WF_UNAVAILABLE
                       : WF_IO;
        }
        s->fd = fd;
    } else {
        uint64_t now = wf_osal_now_us();
        if (s->last_try_us != 0u && now - s->last_try_us < UDS_CONNECT_RETRY_US) {
            return WF_UNAVAILABLE;
        }
        s->last_try_us = now;
        int fd = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
        if (fd < 0) {
            return WF_IO;
        }
        if (connect(fd, (const struct sockaddr *)&s->addr, s->addr_len) != 0) {
            (void)close(fd);
            return WF_UNAVAILABLE; /* nobody is listening yet */
        }
        s->fd = fd;
    }
    if (s->had_peer) {
        atomic_fetch_add_explicit(&s->resets, 1u, memory_order_relaxed);
    }
    s->had_peer = true;
    return WF_OK;
}

static wf_status uds_start(void *state)
{
    uds_state *s = (uds_state *)state;
    if (s == NULL || s->magic != UDS_STATE_MAGIC) {
        return WF_INVALID;
    }
    if (!s->owner) {
        s->last_try_us = 0u;
    }
    s->stopped = false;
    return uds_connect(s);
}

static wf_status uds_try_send(void *state, const uint8_t *frame, size_t len)
{
    uds_state *s = (uds_state *)state;
    if (s == NULL || s->magic != UDS_STATE_MAGIC || frame == NULL || !s->sender) {
        return WF_INVALID; /* one direction per link, as configured */
    }
    if (len > s->max_frame_bytes) {
        return WF_TOO_SMALL;
    }
    wf_status st = uds_connect(s);
    if (st != WF_OK) {
        atomic_fetch_add_explicit(&s->unavailable, 1u, memory_order_relaxed);
        return st;
    }
    ssize_t n;
    do {
        n = send(s->fd, frame, len, MSG_DONTWAIT | MSG_NOSIGNAL);
    } while (n < 0 && errno == EINTR);
    if (n == (ssize_t)len) {
        atomic_fetch_add_explicit(&s->sent, 1u, memory_order_relaxed);
        return WF_OK;
    }
    if (n >= 0) {
        return WF_IO;
    }
    if (errno == EAGAIN || errno == EWOULDBLOCK || errno == ENOBUFS) {
        atomic_fetch_add_explicit(&s->full, 1u, memory_order_relaxed);
        return WF_FULL;
    }
    if (errno == EPIPE || errno == ECONNRESET || errno == ENOTCONN) {
        close_fd(&s->fd); /* peer went away; reconnect on a later call */
        atomic_fetch_add_explicit(&s->unavailable, 1u, memory_order_relaxed);
        return WF_UNAVAILABLE;
    }
    return (errno == EMSGSIZE) ? WF_TOO_SMALL : WF_IO;
}

static wf_status uds_try_recv(void *state, uint8_t *frame, size_t cap, size_t *len)
{
    uds_state *s = (uds_state *)state;
    if (s == NULL || s->magic != UDS_STATE_MAGIC || frame == NULL || len == NULL || s->sender) {
        return WF_INVALID; /* one direction per link, as configured */
    }
    *len = 0u;
    wf_status st = uds_connect(s);
    if (st != WF_OK) {
        atomic_fetch_add_explicit(&s->unavailable, 1u, memory_order_relaxed);
        return st;
    }
    /* recv() returns 0 both for an empty record and at the end of the stream. A peer
     * that is still connected can only have sent an empty record: it is counted and
     * skipped. After the peer hung up the two cannot be told apart, so a bounded number
     * of zero-length reads is skipped to reach records that are still queued. */
    for (uint32_t empties = 0u;;) {
        ssize_t n;
        do {
            n = recv(s->fd, frame, cap, MSG_DONTWAIT | MSG_TRUNC);
        } while (n < 0 && errno == EINTR);
        if (n > 0) {
            if ((size_t)n > cap) {
                atomic_fetch_add_explicit(&s->malformed, 1u, memory_order_relaxed);
                return WF_TOO_SMALL; /* record was longer than the buffer and is discarded */
            }
            *len = (size_t)n;
            atomic_fetch_add_explicit(&s->malformed, empties, memory_order_relaxed);
            atomic_fetch_add_explicit(&s->received, 1u, memory_order_relaxed);
            return WF_OK;
        }
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
            return WF_EMPTY;
        }
        if (n < 0) {
            break; /* connection error */
        }
        struct pollfd pfd = { .fd = s->fd, .events = POLLIN | POLLRDHUP, .revents = 0 };
        int rc;
        do {
            rc = poll(&pfd, 1, 0);
        } while (rc < 0 && errno == EINTR);
        if (rc >= 0 && (pfd.revents & (POLLHUP | POLLRDHUP | POLLERR | POLLNVAL)) == 0) {
            atomic_fetch_add_explicit(&s->malformed, 1u, memory_order_relaxed);
            return WF_INVALID; /* an empty record; the connection stays */
        }
        if (++empties > UDS_EMPTY_AT_EOF) {
            break; /* the end of the stream */
        }
    }
    close_fd(&s->fd);
    atomic_fetch_add_explicit(&s->unavailable, 1u, memory_order_relaxed);
    return WF_UNAVAILABLE;
}

static wf_status uds_stop(void *state)
{
    uds_state *s = (uds_state *)state;
    if (s == NULL || s->magic != UDS_STATE_MAGIC) {
        return WF_INVALID;
    }
    close_fd(&s->fd);
    s->stopped = true; /* a stopped end neither connects nor accepts until start() */
    return WF_OK;
}

static wf_status uds_release(void *state)
{
    uds_state *s = (uds_state *)state;
    if (s == NULL || s->magic != UDS_STATE_MAGIC) {
        return WF_INVALID;
    }
    close_fd(&s->fd);
    close_fd(&s->listen_fd);
    if (s->owner && !s->abstract) {
        (void)unlink(s->addr.sun_path);
    }
    s->magic = 0u;
    return WF_OK;
}

static wf_status uds_stats(const void *state, wf_transport_stats *out)
{
    if (state == NULL || out == NULL) {
        return WF_INVALID;
    }
    uds_state *s = (uds_state *)(uintptr_t)state; /* atomics are loaded, not modified */
    memset(out, 0, sizeof(*out));
    out->sent = atomic_load_explicit(&s->sent, memory_order_relaxed);
    out->received = atomic_load_explicit(&s->received, memory_order_relaxed);
    out->full = atomic_load_explicit(&s->full, memory_order_relaxed);
    out->malformed = atomic_load_explicit(&s->malformed, memory_order_relaxed);
    out->unavailable = atomic_load_explicit(&s->unavailable, memory_order_relaxed);
    out->resets = atomic_load_explicit(&s->resets, memory_order_relaxed);
    return WF_OK;
}

const wf_transport_v1 wf_transport_unix_socket = {
    .abi_version = WF_RUNTIME_ABI,
    .name = "unix_socket",
    .state_bytes = sizeof(uds_state),
    .init = uds_init,
    .start = uds_start,
    .try_send = uds_try_send,
    .try_recv = uds_try_recv,
    .stop = uds_stop,
    .release = uds_release,
    .stats = uds_stats,
};
