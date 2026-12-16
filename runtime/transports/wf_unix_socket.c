/* wf_transport_unix_socket: one SOCK_SEQPACKET connection per link, Linux only.
 *
 * The owner listens, the other end connects; both are non-blocking. Each frame
 * is one datagram-like record, so framing is preserved by the kernel. The
 * default address is in the abstract namespace ("\0wf.<endpoint>.<WF_RUN_ID>");
 * a wf_unix_socket_config with a directory selects a filesystem socket.
 * Intended for control and event links: the kernel socket buffer, not
 * queue_depth, bounds what is in flight.
 *
 * R20 peer liveness (heartbeat()). Each end sends an 8-byte control record to the other,
 * at most every UDS_BEAT_INTERVAL_US and only while its previous records have been read
 * (so beats never pile up in the socket buffer). The sender's records travel with the
 * data and are skipped by try_recv; the receiver's travel the otherwise unused reverse
 * direction and are read by the sender's heartbeat(). A data frame also counts as a beat
 * of the sender. stop() and release() send a goodbye record first, so an orderly close
 * (CLOSED) is told apart from a hang-up: end of stream, ECONNRESET or EPIPE without a
 * goodbye, which heartbeat() reports at once as WF_IO (the watch: PEER_LOST). A peer that
 * is alive but hung sends no beats: the watch reports it lost after its timeout. A new
 * connection after a loss (the peer process restarted) resumes the beats (peer_back); the
 * sender's heartbeat() accepts or connects it even while no data is sent. heartbeat() runs
 * on another thread than the data path: every use of the fd is under `lock`. */
#define _GNU_SOURCE
#include <errno.h>
#include <poll.h>
#include <stdatomic.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#include "wf/wf.h"
#include "wf/wf_osal.h"
#include "wf_transport_util.h"

#define UDS_STATE_MAGIC 0x57465553u /* "WFUS" */
#define UDS_CONNECT_RETRY_US 1000u
#define UDS_EMPTY_AT_EOF 16u /* empty records skipped after the peer hung up before the stream is taken as ended */
/* R20 control records: 8 bytes (shorter than any frame header), a magic and its complement. */
#define UDS_CTRL_BYTES 8u
#define UDS_CTRL_BEAT 0x57464842u    /* "WFHB" */
#define UDS_CTRL_GOODBYE 0x57464259u /* "WFBY" */
#define UDS_BEAT_INTERVAL_US 20000u
#define UDS_REVERSE_MAX 64u          /* records the sender's heartbeat() reads per call */

typedef enum { UDS_END_NONE = 0, UDS_END_LOCAL, UDS_END_GOODBYE, UDS_END_HANGUP } uds_end;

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
    /* R20, all under lock: beats of the peer seen on this end (monotonic across connections),
     * a goodbye seen on the current connection; how the last connection ended and the beats
     * seen until then, kept until heartbeat() has reported it (the data path may already
     * have connected again by then). */
    uint64_t peer_beats;
    uint64_t last_beat_tx_us;
    bool goodbye_seen;
    uds_end end_report;
    uint64_t end_beats;
    wf_osal_lock lock;
    bool lock_ready;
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

static inline void uds_lock(uds_state *s) { wf_osal_lock_acquire(&s->lock); }
static inline void uds_unlock(uds_state *s) { wf_osal_lock_release(&s->lock); }

static void ctrl_record(uint8_t rec[UDS_CTRL_BYTES], uint32_t kind)
{
    wf_wr_u32le(rec, kind);
    wf_wr_u32le(rec + 4, ~kind);
}

/* UDS_CTRL_BEAT, UDS_CTRL_GOODBYE, or 0 for anything else. */
static uint32_t ctrl_kind(const uint8_t *rec, size_t len)
{
    if (len != UDS_CTRL_BYTES) {
        return 0u;
    }
    const uint32_t kind = wf_rd_u32le(rec);
    if (wf_rd_u32le(rec + 4) != ~kind || (kind != UDS_CTRL_BEAT && kind != UDS_CTRL_GOODBYE)) {
        return 0u;
    }
    return kind;
}

/* The other end has closed (or the poll failed): a zero-length read is the end of the stream. */
static bool fd_hung_up(int fd)
{
    struct pollfd pfd = { .fd = fd, .events = POLLIN | POLLRDHUP, .revents = 0 };
    int rc;
    do {
        rc = poll(&pfd, 1, 0);
    } while (rc < 0 && errno == EINTR);
    return rc < 0 || (pfd.revents & (POLLHUP | POLLRDHUP | POLLERR | POLLNVAL)) != 0;
}

/* Under lock: the current connection is over; `why` is kept for heartbeat(). */
static void end_connection(uds_state *s, uds_end why)
{
    close_fd(&s->fd);
    s->end_report = why;
    s->end_beats = s->peer_beats;
}

/* Under lock: one control record to the other end. A beat only once the interval has passed
 * and everything sent before has been read (so beats never fill the socket buffer); a
 * goodbye always. Failures are left to the data path and the next heartbeat. */
static void send_ctrl(uds_state *s, uint32_t kind, uint64_t now_us)
{
    if (s->fd < 0) {
        return;
    }
    if (kind == UDS_CTRL_BEAT) {
        int queued = 0;
        if ((s->last_beat_tx_us != 0u && now_us - s->last_beat_tx_us < UDS_BEAT_INTERVAL_US) ||
            ioctl(s->fd, TIOCOUTQ, &queued) != 0 || queued > 0) {
            return;
        }
        s->last_beat_tx_us = now_us;
    }
    uint8_t rec[UDS_CTRL_BYTES];
    ctrl_record(rec, kind);
    ssize_t n;
    do {
        n = send(s->fd, rec, sizeof(rec), MSG_DONTWAIT | MSG_NOSIGNAL);
    } while (n < 0 && errno == EINTR);
}

/* Sender side, under lock: reads the receiver's control records (the reverse direction
 * carries nothing else). True when the connection has ended: the end of the stream, or an
 * error once the queued records are read. */
static bool read_reverse(uds_state *s)
{
    uint8_t rec[16];
    bool reset = false;
    for (uint32_t i = 0u; i < UDS_REVERSE_MAX; i++) {
        ssize_t n;
        do {
            n = recv(s->fd, rec, sizeof(rec), MSG_DONTWAIT | MSG_TRUNC);
        } while (n < 0 && errno == EINTR);
        if (n > 0) {
            const uint32_t kind = ((size_t)n <= sizeof(rec)) ? ctrl_kind(rec, (size_t)n) : 0u;
            if (kind == UDS_CTRL_BEAT) {
                s->peer_beats++;
            } else if (kind == UDS_CTRL_GOODBYE) {
                s->goodbye_seen = true;
            } else {
                atomic_fetch_add_explicit(&s->malformed, 1u, memory_order_relaxed);
            }
            continue;
        }
        if (n < 0) {
            if (errno == EAGAIN || errno == EWOULDBLOCK) {
                return false;
            }
            if (errno == ECONNRESET && !reset) {
                reset = true; /* reported once, ahead of the records still queued */
                continue;
            }
            return true;
        }
        if (fd_hung_up(s->fd)) {
            return true; /* the end of the stream */
        }
        atomic_fetch_add_explicit(&s->malformed, 1u, memory_order_relaxed); /* an empty record */
    }
    return false;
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
    if (wf_osal_lock_init(&s->lock) != WF_OK) {
        return WF_IO;
    }
    s->lock_ready = true;
    s->magic = UDS_STATE_MAGIC;
    if (!s->owner) {
        return WF_OK;
    }
    int fd = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (fd < 0) {
        s->magic = 0u;
        s->lock_ready = false;
        wf_osal_lock_destroy(&s->lock);
        return WF_IO;
    }
    if (!s->abstract) {
        (void)unlink(s->addr.sun_path);
    }
    if (bind(fd, (const struct sockaddr *)&s->addr, s->addr_len) != 0 || listen(fd, 1) != 0) {
        const int err = errno;
        (void)close(fd);
        s->magic = 0u;
        s->lock_ready = false;
        wf_osal_lock_destroy(&s->lock);
        return (err == EADDRINUSE) ? WF_STATE : WF_IO;
    }
    s->listen_fd = fd;
    return WF_OK;
}

/* Under lock. */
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
    s->goodbye_seen = false; /* R20: a new connection, a new peer */
    s->last_beat_tx_us = 0u;
    return WF_OK;
}

static wf_status uds_start(void *state)
{
    uds_state *s = (uds_state *)state;
    if (s == NULL || s->magic != UDS_STATE_MAGIC) {
        return WF_INVALID;
    }
    uds_lock(s);
    if (!s->owner) {
        s->last_try_us = 0u;
    }
    s->stopped = false;
    const wf_status st = uds_connect(s);
    uds_unlock(s);
    return st;
}

static wf_status send_locked(uds_state *s, const uint8_t *frame, size_t len)
{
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
        /* peer went away; reconnect on a later call. Its goodbye, if it sent one, is still
         * queued in the reverse direction: read it to tell a close from a hang-up (R20). */
        (void)read_reverse(s);
        end_connection(s, s->goodbye_seen ? UDS_END_GOODBYE : UDS_END_HANGUP);
        atomic_fetch_add_explicit(&s->unavailable, 1u, memory_order_relaxed);
        return WF_UNAVAILABLE;
    }
    return (errno == EMSGSIZE) ? WF_TOO_SMALL : WF_IO;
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
    if (ctrl_kind(frame, len) != 0u) {
        return WF_INVALID; /* would read as a control record (no frame is this short) */
    }
    uds_lock(s);
    const wf_status st = send_locked(s, frame, len);
    uds_unlock(s);
    return st;
}

static wf_status recv_locked(uds_state *s, uint8_t *frame, size_t cap, size_t *len)
{
    wf_status st = uds_connect(s);
    if (st != WF_OK) {
        atomic_fetch_add_explicit(&s->unavailable, 1u, memory_order_relaxed);
        return st;
    }
    /* recv() returns 0 both for an empty record and at the end of the stream. A peer
     * that is still connected can only have sent an empty record: it is counted and
     * skipped. After the peer hung up the two cannot be told apart, so a bounded number
     * of zero-length reads is skipped to reach records that are still queued.
     * R20: the sender's control records are counted (a beat, a goodbye) and skipped; a data
     * frame counts as a beat too. */
    bool reset = false;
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
            const uint32_t kind = ctrl_kind(frame, (size_t)n);
            if (kind != 0u) {
                if (kind == UDS_CTRL_BEAT) {
                    s->peer_beats++;
                } else {
                    s->goodbye_seen = true;
                }
                continue;
            }
            *len = (size_t)n;
            s->peer_beats++;
            atomic_fetch_add_explicit(&s->malformed, empties, memory_order_relaxed);
            atomic_fetch_add_explicit(&s->received, 1u, memory_order_relaxed);
            return WF_OK;
        }
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
            return WF_EMPTY;
        }
        if (n < 0 && errno == ECONNRESET && !reset) {
            reset = true; /* the peer closed with records of ours unread: reported once, ahead of its own */
            continue;
        }
        if (n < 0) {
            break; /* connection error */
        }
        if (!fd_hung_up(s->fd)) {
            atomic_fetch_add_explicit(&s->malformed, 1u, memory_order_relaxed);
            return WF_INVALID; /* an empty record; the connection stays */
        }
        if (++empties > UDS_EMPTY_AT_EOF) {
            break; /* the end of the stream */
        }
    }
    end_connection(s, s->goodbye_seen ? UDS_END_GOODBYE : UDS_END_HANGUP);
    atomic_fetch_add_explicit(&s->unavailable, 1u, memory_order_relaxed);
    return WF_UNAVAILABLE;
}

static wf_status uds_try_recv(void *state, uint8_t *frame, size_t cap, size_t *len)
{
    uds_state *s = (uds_state *)state;
    if (s == NULL || s->magic != UDS_STATE_MAGIC || frame == NULL || len == NULL || s->sender) {
        return WF_INVALID; /* one direction per link, as configured */
    }
    *len = 0u;
    uds_lock(s);
    const wf_status st = recv_locked(s, frame, cap, len);
    uds_unlock(s);
    return st;
}

/* Under lock: an orderly close. The sender first reads what the receiver sent, so that the
 * receiver reaches the goodbye rather than an ECONNRESET. */
static void say_goodbye(uds_state *s)
{
    if (s->fd < 0) {
        return;
    }
    if (s->sender) {
        (void)read_reverse(s);
    }
    send_ctrl(s, UDS_CTRL_GOODBYE, 0u);
    end_connection(s, UDS_END_LOCAL);
}

static wf_status uds_stop(void *state)
{
    uds_state *s = (uds_state *)state;
    if (s == NULL || s->magic != UDS_STATE_MAGIC) {
        return WF_INVALID;
    }
    uds_lock(s);
    say_goodbye(s);
    s->stopped = true; /* a stopped end neither connects nor accepts until start() */
    uds_unlock(s);
    return WF_OK;
}

static wf_status uds_release(void *state)
{
    uds_state *s = (uds_state *)state;
    if (s == NULL || s->magic != UDS_STATE_MAGIC) {
        return WF_INVALID;
    }
    uds_lock(s);
    say_goodbye(s);
    close_fd(&s->listen_fd);
    if (s->owner && !s->abstract) {
        (void)unlink(s->addr.sun_path);
    }
    s->magic = 0u;
    uds_unlock(s);
    s->lock_ready = false;
    wf_osal_lock_destroy(&s->lock);
    return WF_OK;
}

/* R20: send this end's beat, read the peer's (see the top of the file). WF_OK: connected;
 * WF_UNAVAILABLE: no peer connected yet, a goodbye seen, or this end stopped; WF_IO: a
 * connection ended without a goodbye (the peer hung up); WF_FULL (receiver): records wait
 * in the socket for the data path, the latest beat may be among them. *peer_beat counts the
 * peer's beats and data frames seen on this end. How a connection ended is reported once,
 * with the beats seen until then, even when the data path has connected again since. */
static wf_status uds_heartbeat(void *state, uint64_t *peer_beat)
{
    uds_state *s = (uds_state *)state;
    if (s == NULL || peer_beat == NULL || s->magic != UDS_STATE_MAGIC || !s->lock_ready) {
        return WF_INVALID;
    }
    const uint64_t now = wf_osal_now_us();
    wf_status st = WF_OK;
    uds_lock(s);
    if (s->fd >= 0 && s->sender && read_reverse(s)) {
        end_connection(s, s->goodbye_seen ? UDS_END_GOODBYE : UDS_END_HANGUP);
    }
    if (s->end_report != UDS_END_NONE) {
        st = (s->end_report == UDS_END_HANGUP) ? WF_IO : WF_UNAVAILABLE;
        s->end_report = UDS_END_NONE;
        *peer_beat = s->end_beats;
        uds_unlock(s);
        return st;
    }
    if (s->fd < 0 && !s->stopped) {
        (void)uds_connect(s); /* a peer that came back is taken up even while no data moves */
    }
    if (s->fd < 0) {
        st = WF_UNAVAILABLE;
    } else if (s->goodbye_seen) {
        st = WF_UNAVAILABLE; /* the connection ends with the stream, orderly */
    } else {
        send_ctrl(s, UDS_CTRL_BEAT, now);
        int queued = 0;
        if (!s->sender && ioctl(s->fd, FIONREAD, &queued) == 0 && queued > 0) {
            st = WF_FULL;
        } else if (!s->sender && fd_hung_up(s->fd)) {
            st = WF_IO; /* ended without a goodbye and nothing is left to read */
        }
    }
    *peer_beat = s->peer_beats;
    uds_unlock(s);
    return st;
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
    .heartbeat = uds_heartbeat,
};
