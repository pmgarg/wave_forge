/* unix_socket transport against a raw, misbehaving peer.
 *   t_uds
 * A: owner = receiver (wf transport), peer = raw SOCK_SEQPACKET client that sends short, oversize and empty records, then vanishes.
 * B: owner = sender (wf transport) whose peer disappears mid-stream and a new one connects.
 * C: who may connect: the abstract address has no access control (reported, not asserted). */
#include "rv.h"
#include <errno.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>
#include <stddef.h>
static const wf_transport_v1 *T = &wf_transport_unix_socket;
static int raw_connect(const char *endpoint)
{
    struct sockaddr_un a; memset(&a, 0, sizeof a); a.sun_family = AF_UNIX;
    int n = snprintf(a.sun_path + 1, sizeof a.sun_path - 1, "wf.%s.%s", endpoint, getenv("WF_RUN_ID"));
    int fd = socket(AF_UNIX, SOCK_SEQPACKET, 0);
    if (connect(fd, (struct sockaddr *)&a, (socklen_t)(offsetof(struct sockaddr_un, sun_path) + 1 + (size_t)n)) != 0) { close(fd); return -1; }
    return fd;
}
static wf_status recv_one(void *st, uint8_t *buf, size_t cap, size_t *len)
{
    wf_status s = WF_EMPTY;
    for (int i = 0; i < 200 && (s == WF_EMPTY || s == WF_UNAVAILABLE); i++) { s = T->try_recv(st, buf, cap, len); if (s == WF_EMPTY || s == WF_UNAVAILABLE) usleep(500); }
    return s;
}
int wf_main(int argc, char **argv)
{
    (void)argc; (void)argv;
    char rid[32]; snprintf(rid, sizeof rid, "rv%d", (int)getpid()); setenv("WF_RUN_ID", rid, 1);
    static wf_transport_state rx, tx; static uint8_t buf[128], big[4096]; size_t len = 0; wf_transport_stats ts;
    wf_transport_config cr = { .endpoint = "review02.udsA", .max_frame_bytes = 64, .queue_depth = 8, .sender = false, .owner = true };
    RV_CHECK(T->init(&rx, &cr) == WF_OK, "init A");
    int c = raw_connect("review02.udsA");
    RV_CHECK(c >= 0, "raw connect");
    memset(big, 0x55, sizeof big);
    send(c, big, 5, 0);
    wf_status s = recv_one(&rx, buf, 64, &len);  fprintf(stderr, "A1 5-byte record        -> %s len=%zu\n", wf_status_str(s), len);
    RV_CHECK(s == WF_OK && len == 5, "short record");
    send(c, big, 4000, 0);
    s = recv_one(&rx, buf, 64, &len);            fprintf(stderr, "A2 4000-byte record     -> %s len=%zu (buffer 64)\n", wf_status_str(s), len);
    RV_CHECK(s == WF_TOO_SMALL && len == 0, "oversize record must be rejected");
    send(c, big, 64, 0);
    s = recv_one(&rx, buf, 64, &len);            fprintf(stderr, "A3 64-byte record       -> %s len=%zu\n", wf_status_str(s), len);
    RV_CHECK(s == WF_OK && len == 64, "record after an oversize one");
    send(c, big, 0, 0);                          /* empty record */
    send(c, big, 30, 0);                         /* a valid record right behind it */
    usleep(2000);
    s = T->try_recv(&rx, buf, 64, &len);         fprintf(stderr, "A4 empty record         -> %s\n", wf_status_str(s));
    wf_status s2 = recv_one(&rx, buf, 64, &len); fprintf(stderr, "A5 30-byte record behind the empty one -> %s len=%zu\n", wf_status_str(s2), len);
    T->stats(&rx, &ts);
    RV_CHECK(s2 == WF_OK && len == 30, "an EMPTY record from the peer makes the receiver close the connection: the 30-byte record queued behind it is lost "
             "(try_recv -> %s, then %s); unavailable=%llu", wf_status_str(s), wf_status_str(s2), (unsigned long long)ts.unavailable);
    close(c);
    s = recv_one(&rx, buf, 64, &len);            fprintf(stderr, "A6 after the peer vanished -> %s\n", wf_status_str(s));
    c = raw_connect("review02.udsA"); send(c, big, 24, 0);
    s = recv_one(&rx, buf, 64, &len);            fprintf(stderr, "A7 new peer, 24-byte record -> %s len=%zu\n", wf_status_str(s), len);
    RV_CHECK(s == WF_OK && len == 24, "reconnect");
    /* direction is not enforced: this end was configured as the receiver */
    s = T->try_send(&rx, big, 24);               fprintf(stderr, "A8 try_send on the receiving end -> %s (shm_ring answers invalid here)\n", wf_status_str(s));
    T->stop(&rx);
    close(c); c = raw_connect("review02.udsA");
    send(c, big, 24, 0); usleep(2000);
    s = T->try_recv(&rx, buf, 64, &len);         fprintf(stderr, "A9 try_recv after stop() -> %s len=%zu  (stop() does not stop: the next call accepts a new peer)\n", wf_status_str(s), len);
    close(c); T->release(&rx);

    wf_transport_config ct = { .endpoint = "review02.udsB", .max_frame_bytes = 64, .queue_depth = 8, .sender = true, .owner = true };
    RV_CHECK(T->init(&tx, &ct) == WF_OK, "init B");
    s = T->try_send(&tx, big, 24);               fprintf(stderr, "B1 send without a peer  -> %s\n", wf_status_str(s));
    c = raw_connect("review02.udsB");
    int sent_ok = 0; for (int i = 0; i < 5; i++) if (T->try_send(&tx, big, 24) == WF_OK) sent_ok++;
    close(c);                                     /* peer disappears with 5 unread records */
    wf_status after[4]; for (int i = 0; i < 4; i++) { after[i] = T->try_send(&tx, big, 24); usleep(1000); }
    fprintf(stderr, "B2 %d sent, peer closed without reading; next sends -> %s %s %s %s\n", sent_ok, wf_status_str(after[0]), wf_status_str(after[1]), wf_status_str(after[2]), wf_status_str(after[3]));
    c = raw_connect("review02.udsB");
    s = WF_UNAVAILABLE; for (int i = 0; i < 100 && s != WF_OK; i++) { s = T->try_send(&tx, big, 24); usleep(500); }
    fprintf(stderr, "B3 new peer connected; send -> %s\n", wf_status_str(s));
    RV_CHECK(s == WF_OK, "sender did not recover after the peer was replaced");
    T->stats(&tx, &ts); fprintf(stderr, "   stats: sent=%llu unavailable=%llu resets=%llu (the 5 records the dead peer never read count as sent)\n",
                                (unsigned long long)ts.sent, (unsigned long long)ts.unavailable, (unsigned long long)ts.resets);
    close(c); T->release(&tx);
    return rv_finish("t_uds");
}
