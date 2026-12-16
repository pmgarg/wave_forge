/* Adversarial tests of wf_transport_shm_ring (transport level, no connection on top).
 *
 *   t_shm wrap                      indices preset to just below UINT32_MAX, 2,000,000 frames through the wrap
 *   t_shm volume <frames>           two processes, <frames> small frames, every one checked
 *   t_shm kill <who> <owner> <n>    who = producer|consumer is SIGKILLed and restarted n times; owner = producer|consumer
 *   t_shm two-producers             two peers attach as senders to one ring
 *   t_shm two-owners                a second owner initialises the same endpoint while the first is alive
 *   t_shm corrupt                   a third process overwrites every header field in turn during traffic
 *   t_shm epoch-race <iterations>   owner polls start()/try_send() while the peer attaches for the first time
 */
#include "rv.h"
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

#define MAXF 256u
#define DEPTH 16u

/* Mirror of the private header layout in runtime/transports/wf_shm_ring.c (layout ABI 1). */
typedef struct {
    _Atomic uint32_t magic; uint32_t layout_abi, runtime_abi, slot_bytes, slots, depth, max_frame_bytes, owner_sends;
    uint64_t epoch; _Atomic uint32_t owner_state, peer_state; _Atomic uint64_t peer_epoch, peer_generation;
    _Alignas(64) _Atomic uint32_t head; _Alignas(64) _Atomic uint32_t tail; _Alignas(64) unsigned char data[];
} hdr_t;

static char g_ep[64];
static const wf_transport_v1 *T = &wf_transport_shm_ring;

static void shm_path(char *out, size_t cap) { snprintf(out, cap, "/wf.%s.%s", g_ep, getenv("WF_RUN_ID")); }
static hdr_t *map_hdr(size_t *bytes)
{
    char name[128]; shm_path(name, sizeof name);
    int fd = shm_open(name, O_RDWR, 0);
    if (fd < 0) return NULL;
    struct stat sb; fstat(fd, &sb);
    void *m = mmap(NULL, (size_t)sb.st_size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    if (bytes) *bytes = (size_t)sb.st_size;
    return m == MAP_FAILED ? NULL : m;
}
static bool shm_exists(void)
{
    char p[160], name[128]; shm_path(name, sizeof name); snprintf(p, sizeof p, "/dev/shm%s", name);
    return access(p, F_OK) == 0;
}

static uint32_t crc(const uint8_t *p, size_t n) { uint32_t h = 2166136261u; while (n--) h = (h ^ *p++) * 16777619u; return h; }
/* frame: u32 gen | u32 seq | u32 len | u32 crc(payload) | payload */
static size_t make_frame(uint8_t *f, uint32_t gen, uint32_t seq)
{
    uint32_t len = 16u + (seq * 2654435761u >> 24) % (MAXF - 16u + 1u - 16u);
    for (uint32_t i = 16; i < len; i++) f[i] = (uint8_t)(seq * 31u + i * 7u + gen);
    uint32_t c = crc(f + 16, len - 16);
    memcpy(f, &gen, 4); memcpy(f + 4, &seq, 4); memcpy(f + 8, &len, 4); memcpy(f + 12, &c, 4);
    return len;
}
typedef struct { uint64_t ok, torn, gaps, backwards, gen_changes; uint32_t gen, next; bool have; } rx_check;
static void check_frame(rx_check *r, const uint8_t *f, size_t n)
{
    uint32_t gen, seq, len, c;
    if (n < 16) { r->torn++; return; }
    memcpy(&gen, f, 4); memcpy(&seq, f + 4, 4); memcpy(&len, f + 8, 4); memcpy(&c, f + 12, 4);
    if (len != n || crc(f + 16, n - 16) != c) { r->torn++; return; }
    if (r->have && gen != r->gen) { r->gen_changes++; r->have = false; }
    if (r->have) { if (seq == r->next) {} else if ((int32_t)(seq - r->next) > 0) r->gaps += seq - r->next; else r->backwards++; }
    r->have = true; r->gen = gen; r->next = seq + 1; r->ok++;
}

static wf_transport_config cfg(bool sender, bool owner)
{
    wf_transport_config c = { .endpoint = g_ep, .max_frame_bytes = MAXF, .queue_depth = DEPTH, .sender = sender, .owner = owner };
    return c;
}
static void mkpipe(int p[2]) { if (pipe(p) != 0) abort(); fcntl(p[0], F_SETFL, O_NONBLOCK); }
static volatile sig_atomic_t g_quit;
static void on_usr1(int s) { (void)s; g_quit = 1; }

/* child: produce frames forever (or `limit`), generation = gen */
static void producer_main(bool owner, uint32_t gen, uint64_t limit, int report_fd)
{
    prctl(PR_SET_PDEATHSIG, SIGKILL); signal(SIGUSR1, on_usr1);
    static wf_transport_state st; static uint8_t f[MAXF];
    wf_transport_config c = cfg(true, owner);
    wf_status s0 = T->init(&st, &c);
    if (s0 != WF_OK) { dprintf(report_fd, "producer init=%s\n", wf_status_str(s0)); _exit(3); }
    uint64_t sent = 0, version = 0, other = 0, stuck_since = wf_now_us(), max_stall = 0;
    uint32_t seq = 0;
    while (!g_quit && (limit == 0 || sent < limit)) {
        size_t n = make_frame(f, gen, seq);
        wf_status s = T->try_send(&st, f, n);
        if (s == WF_OK) { sent++; seq++; uint64_t now = wf_now_us(); if (now - stuck_since > max_stall) max_stall = now - stuck_since; stuck_since = now; }
        else if (s == WF_FULL || s == WF_UNAVAILABLE) { sched_yield(); }
        else if (s == WF_VERSION) { version++; sched_yield(); }
        else { other++; sched_yield(); }
    }
    wf_transport_stats ts; T->stats(&st, &ts);
    dprintf(report_fd, "producer gen=%u sent=%llu version_errors=%llu other_errors=%llu resets=%llu max_stall_ms=%llu\n", gen,
            (unsigned long long)sent, (unsigned long long)version, (unsigned long long)other, (unsigned long long)ts.resets, (unsigned long long)(max_stall / 1000));
    T->stop(&st); T->release(&st);
    _exit(0);
}
static void consumer_main(bool owner, uint64_t limit, int report_fd)
{
    prctl(PR_SET_PDEATHSIG, SIGKILL); signal(SIGUSR1, on_usr1);
    static wf_transport_state st; static uint8_t f[MAXF];
    wf_transport_config c = cfg(false, owner);
    wf_status s0 = T->init(&st, &c);
    if (s0 != WF_OK) { dprintf(report_fd, "consumer init=%s\n", wf_status_str(s0)); _exit(3); }
    rx_check r = {0}; uint64_t invalid = 0, other = 0;
    while (!g_quit && (limit == 0 || r.ok < limit)) {
        size_t n = 0;
        wf_status s = T->try_recv(&st, f, sizeof f, &n);
        if (s == WF_OK) check_frame(&r, f, n);
        else if (s == WF_EMPTY || s == WF_UNAVAILABLE) sched_yield();
        else if (s == WF_INVALID || s == WF_TOO_SMALL) invalid++;
        else { other++; sched_yield(); }
    }
    wf_transport_stats ts; T->stats(&st, &ts);
    dprintf(report_fd, "consumer ok=%llu torn=%llu gaps=%llu backwards=%llu gen_changes=%llu transport_rejected=%llu other=%llu resets=%llu\n",
            (unsigned long long)r.ok, (unsigned long long)r.torn, (unsigned long long)r.gaps, (unsigned long long)r.backwards,
            (unsigned long long)r.gen_changes, (unsigned long long)invalid, (unsigned long long)other, (unsigned long long)ts.resets);
    T->stop(&st); T->release(&st);
    _exit(0);
}
static int reap(pid_t pid, int ms, const char *who)
{
    int status = 0;
    for (int i = 0; i < ms; i++) { if (waitpid(pid, &status, WNOHANG) == pid) goto done; usleep(1000); }
    kill(pid, SIGKILL); waitpid(pid, &status, 0);
    fprintf(stderr, "  %s did not exit within %d ms after SIGUSR1: HUNG, killed\n", who, ms);
    return -1;
done:
    if (WIFSIGNALED(status)) { fprintf(stderr, "  %s died with signal %d (%s)\n", who, WTERMSIG(status), strsignal(WTERMSIG(status))); return WTERMSIG(status); }
    return 0;
}

/* ---- wrap ------------------------------------------------------------------ */
static int t_wrap(void)
{
    static wf_transport_state tx, rx; static uint8_t f[MAXF], g[MAXF];
    wf_transport_config ct = cfg(true, true), cr = cfg(false, false);
    RV_CHECK(T->init(&tx, &ct) == WF_OK, "init tx"); RV_CHECK(T->init(&rx, &cr) == WF_OK, "init rx");
    RV_CHECK(T->start(&rx) == WF_OK, "start rx"); RV_CHECK(T->start(&tx) == WF_OK, "start tx");
    hdr_t *h = map_hdr(NULL);
    RV_CHECK(h != NULL, "map");
    atomic_store(&h->head, 0xFFFFFFF0u); atomic_store(&h->tail, 0xFFFFFFF0u);   /* empty ring, 16 frames before the wrap */
    rx_check r = {0}; uint32_t seq = 0; uint64_t full = 0;
    for (uint32_t round = 0; round < 200000; round++) {
        uint32_t burst = 1 + round % (DEPTH + 3);
        for (uint32_t i = 0; i < burst; i++) { size_t n = make_frame(f, 1, seq); wf_status s = T->try_send(&tx, f, n); if (s == WF_OK) seq++; else if (s == WF_FULL) full++; else RV_CHECK(0, "send %s", wf_status_str(s)); }
        for (;;) { size_t n = 0; wf_status s = T->try_recv(&rx, g, sizeof g, &n); if (s == WF_EMPTY) break; if (s != WF_OK) { RV_CHECK(0, "recv %s", wf_status_str(s)); break; } check_frame(&r, g, n); }
    }
    fprintf(stderr, "wrap: sent=%u received_ok=%llu torn=%llu gaps=%llu backwards=%llu full=%llu head=0x%08x tail=0x%08x\n", seq,
            (unsigned long long)r.ok, (unsigned long long)r.torn, (unsigned long long)r.gaps, (unsigned long long)r.backwards,
            (unsigned long long)full, atomic_load(&h->head), atomic_load(&h->tail));
    RV_CHECK(r.ok == seq && r.torn == 0 && r.gaps == 0 && r.backwards == 0, "frames lost or damaged across the 2^32 index wrap");
    RV_CHECK(atomic_load(&h->head) < 0xFFFFFFF0u, "indices did not wrap");
    T->release(&rx); T->release(&tx);
    RV_CHECK(!shm_exists(), "shm object left behind");
    return 0;
}

/* ---- volume ------------------------------------------------------------------ */
static int t_volume(uint64_t frames)
{
    int pp[2], pc[2]; mkpipe(pp); mkpipe(pc);
    pid_t prod = fork(); if (prod == 0) producer_main(true, 7, frames, pp[1]);
    pid_t cons = fork(); if (cons == 0) consumer_main(false, frames, pc[1]);
    int s1 = 0, s2 = 0; waitpid(prod, &s1, 0); waitpid(cons, &s2, 0);
    char buf[512]; ssize_t n = read(pp[0], buf, sizeof buf - 1); buf[n > 0 ? n : 0] = 0; fprintf(stderr, "  %s", buf);
    n = read(pc[0], buf, sizeof buf - 1); buf[n > 0 ? n : 0] = 0; fprintf(stderr, "  %s", buf);
    unsigned long long ok = 0, torn = 1, gaps = 1, back = 1; sscanf(buf, "consumer ok=%llu torn=%llu gaps=%llu backwards=%llu", &ok, &torn, &gaps, &back);
    RV_CHECK(ok == frames && torn == 0 && gaps == 0 && back == 0, "volume: ok=%llu of %llu torn=%llu gaps=%llu backwards=%llu", ok, (unsigned long long)frames, torn, gaps, back);
    RV_CHECK(!shm_exists(), "shm object left behind");
    return 0;
}

/* ---- kill / restart ------------------------------------------------------------ */
static int t_kill(const char *who, const char *owner, int rounds)
{
    bool kill_prod = strcmp(who, "producer") == 0, prod_owner = strcmp(owner, "producer") == 0;
    int pp[2], pc[2]; mkpipe(pp); mkpipe(pc);
    uint32_t gen = 1;
    pid_t prod, cons;
    /* the owner must exist first */
    if (prod_owner) { prod = fork(); if (prod == 0) producer_main(true, gen, 0, pp[1]); usleep(20000); cons = fork(); if (cons == 0) consumer_main(false, 0, pc[1]); }
    else { cons = fork(); if (cons == 0) consumer_main(true, 0, pc[1]); usleep(20000); prod = fork(); if (prod == 0) producer_main(false, gen, 0, pp[1]); }
    srand(12345);
    for (int i = 0; i < rounds; i++) {
        usleep(20000 + (useconds_t)(rand() % 30000));
        if (kill_prod) { kill(prod, SIGKILL); waitpid(prod, NULL, 0); usleep((useconds_t)(rand() % 5000)); gen++; prod = fork(); if (prod == 0) producer_main(prod_owner, gen, 0, pp[1]); }
        else { kill(cons, SIGKILL); waitpid(cons, NULL, 0); usleep((useconds_t)(rand() % 5000)); cons = fork(); if (cons == 0) consumer_main(!prod_owner, 0, pc[1]); }
    }
    /* after the last restart both sides must make progress again: let it run, then collect */
    usleep(1500000);
    kill(prod, SIGUSR1); int rp = reap(prod, 3000, "producer");
    usleep(300000);
    kill(cons, SIGUSR1); int rc = reap(cons, 3000, "consumer");
    char buf[1024]; ssize_t n = read(pp[0], buf, sizeof buf - 1); buf[n > 0 ? n : 0] = 0; fprintf(stderr, "  %s", buf);
    unsigned long long sent = 0, ver = 0, oth = 0, resets = 0, stall = 0; sscanf(buf, "producer gen=%*u sent=%llu version_errors=%llu other_errors=%llu resets=%llu max_stall_ms=%llu", &sent, &ver, &oth, &resets, &stall);
    n = read(pc[0], buf, sizeof buf - 1); buf[n > 0 ? n : 0] = 0; fprintf(stderr, "  %s", buf);
    unsigned long long ok = 0, torn = 1, gaps = 0, back = 0, genc = 0; sscanf(buf, "consumer ok=%llu torn=%llu gaps=%llu backwards=%llu gen_changes=%llu", &ok, &torn, &gaps, &back, &genc);
    fprintf(stderr, "kill %s x%d (owner=%s): last producer sent=%llu, last consumer ok=%llu torn=%llu gaps=%llu backwards=%llu\n", who, rounds, owner, sent, ok, torn, gaps, back);
    RV_CHECK(rp == 0 && rc == 0, "a process hung or crashed");
    RV_CHECK(torn == 0, "consumer read %llu torn frame(s)", torn);
    RV_CHECK(back == 0, "consumer saw %llu frame(s) go backwards (duplicate or stale data)", back);
    RV_CHECK(sent > 1000, "producer made no progress after the last restart (sent=%llu): link did not recover", sent);
    RV_CHECK(ok > 1000, "consumer made no progress after the last restart (ok=%llu): link did not recover", ok);
    RV_CHECK(ver == 0 && oth == 0, "producer got hard errors: version=%llu other=%llu", ver, oth);
    usleep(100000);
    RV_CHECK(!shm_exists(), "shm object left behind after clean exit of both ends");
    return 0;
}

/* ---- two producers ------------------------------------------------------------- */
static int t_two_producers(void)
{
    int pp[2], pc[2]; mkpipe(pp); mkpipe(pc);
    pid_t cons = fork(); if (cons == 0) consumer_main(true, 0, pc[1]);
    usleep(50000);
    pid_t p1 = fork(); if (p1 == 0) producer_main(false, 1, 300000, pp[1]);
    pid_t p2 = fork(); if (p2 == 0) producer_main(false, 2, 300000, pp[1]);
    int r1 = reap(p1, 15000, "producer1 (300000 frames to send)"), r2 = reap(p2, 1000, "producer2 (300000 frames to send)");
    usleep(200000); kill(cons, SIGUSR1); reap(cons, 3000, "consumer");
    char buf[1024]; ssize_t n = read(pp[0], buf, sizeof buf - 1); buf[n > 0 ? n : 0] = 0; fprintf(stderr, "%s", buf);
    n = read(pc[0], buf, sizeof buf - 1); buf[n > 0 ? n : 0] = 0; fprintf(stderr, "%s", buf);
    unsigned long long ok = 0, torn = 0, gaps = 0, back = 0, genc = 0; sscanf(buf, "consumer ok=%llu torn=%llu gaps=%llu backwards=%llu gen_changes=%llu", &ok, &torn, &gaps, &back, &genc);
    fprintf(stderr, "two-producers: both senders were accepted (start/try_send returned ok); each believes it sent 300000; receiver got ok=%llu torn=%llu\n", ok, torn);
    RV_CHECK(r1 == 0 && r2 == 0 && ok == 600000 && torn == 0 && back == 0,
             "a second producer on one SPSC ring is accepted without any error and corrupts the stream: producers finished=%s, receiver ok=%llu torn=%llu backwards(stale/duplicate)=%llu",
             (r1 == 0 && r2 == 0) ? "yes" : "NO (wedged: ring looks full forever)", ok, torn, back);
    return 0;
}

/* ---- two owners ------------------------------------------------------------------ */
static int t_two_owners(void)
{
    static wf_transport_state a, b, peer; static uint8_t f[MAXF];
    wf_transport_config c = cfg(true, true), cp = cfg(false, false);
    RV_CHECK(T->init(&a, &c) == WF_OK, "owner A init");
    wf_status sb = T->init(&b, &c);
    fprintf(stderr, "two-owners: second owner init on the same endpoint while the first is alive -> %s\n", wf_status_str(sb));
    RV_CHECK(T->init(&peer, &cp) == WF_OK && T->start(&peer) == WF_OK, "peer attach");
    (void)T->start(&a); (void)T->start(&b);
    size_t n = make_frame(f, 1, 0);
    wf_status sa = T->try_send(&a, f, n), sbb = T->try_send(&b, f, n);
    fprintf(stderr, "  owner A try_send -> %s (A's object was unlinked by B and has no peer), owner B try_send -> %s\n", wf_status_str(sa), wf_status_str(sbb));
    T->release(&a);
    bool alive = shm_exists();
    fprintf(stderr, "  after owner A released: B's live object %s in /dev/shm\n", alive ? "still exists" : "HAS BEEN UNLINKED by A");
    RV_CHECK(sb != WF_OK || alive, "a stale/duplicate owner unlinks the live owner's object on release (new peers can no longer attach, attached peers detach as stale)");
    T->release(&peer); T->release(&b);
    return 0;
}

/* ---- corrupt header ---------------------------------------------------------------- */
static int t_corrupt(void)
{
    static const struct { const char *name; size_t off; size_t size; } fields[] = {
        {"magic", 0, 4}, {"layout_abi", 4, 4}, {"runtime_abi", 8, 4}, {"slot_bytes", 12, 4}, {"slots", 16, 4}, {"depth", 20, 4},
        {"max_frame_bytes", 24, 4}, {"owner_sends", 28, 4}, {"epoch", 32, 8}, {"owner_state", 40, 4}, {"peer_state", 44, 4},
        {"peer_epoch", 48, 8}, {"peer_generation", 56, 8}, {"head", 64, 4}, {"tail", 128, 4}, {"slot0.len", 192, 4},
    };
    static const uint64_t values[] = {0u, 1u, 0x7FFFFFFFu, 0xFFFFFFFFFFFFFFFFull, 0x5A5A5A5AA5A5A5A5ull};
    int crashes = 0, hangs = 0;
    for (size_t fi = 0; fi < sizeof fields / sizeof fields[0]; fi++) {
        for (size_t vi = 0; vi < sizeof values / sizeof values[0]; vi++) {
            int pp[2], pc[2]; mkpipe(pp); mkpipe(pc);
            pid_t prod = fork(); if (prod == 0) producer_main(true, 1, 0, pp[1]);
            usleep(15000);
            pid_t cons = fork(); if (cons == 0) consumer_main(false, 0, pc[1]);
            usleep(40000);
            size_t bytes = 0; hdr_t *h = map_hdr(&bytes);
            if (h == NULL) { fprintf(stderr, "corrupt: cannot map\n"); kill(prod, SIGKILL); kill(cons, SIGKILL); waitpid(prod, 0, 0); waitpid(cons, 0, 0); continue; }
            for (int rep = 0; rep < 200; rep++) { memcpy((unsigned char *)h + fields[fi].off, &values[vi], fields[fi].size); usleep(250); }
            usleep(50000);
            munmap(h, bytes);
            kill(prod, SIGUSR1); int rp = reap(prod, 2000, "producer");
            kill(cons, SIGUSR1); int rc = reap(cons, 2000, "consumer");
            char b1[512] = "", b2[512] = ""; ssize_t n = read(pp[0], b1, sizeof b1 - 1); b1[n > 0 ? n : 0] = 0; n = read(pc[0], b2, sizeof b2 - 1); b2[n > 0 ? n : 0] = 0;
            close(pp[0]); close(pp[1]); close(pc[0]); close(pc[1]);
            unsigned long long ok = 0, torn = 0, gaps = 0, back = 0, genc = 0, rej = 0; sscanf(b2, "consumer ok=%llu torn=%llu gaps=%llu backwards=%llu gen_changes=%llu transport_rejected=%llu", &ok, &torn, &gaps, &back, &genc, &rej);
            unsigned long long sent = 0, ver = 0; sscanf(b1, "producer gen=%*u sent=%llu version_errors=%llu", &sent, &ver);
            fprintf(stderr, "corrupt %-16s = 0x%016llx: producer %s sent=%llu version_err=%llu | consumer %s ok=%llu torn=%llu gaps=%llu backwards=%llu rejected=%llu\n",
                    fields[fi].name, (unsigned long long)values[vi], rp > 0 ? "CRASHED" : rp < 0 ? "HUNG" : "alive", sent, ver,
                    rc > 0 ? "CRASHED" : rc < 0 ? "HUNG" : "alive", ok, torn, gaps, back, rej);
            if (rp > 0 || rc > 0) crashes++;
            if (rp < 0 || rc < 0) hangs++;
            char name[128]; shm_path(name, sizeof name); shm_unlink(name);
        }
    }
    RV_CHECK(crashes == 0, "%d crash(es) from a corrupted shared header", crashes);
    RV_CHECK(hangs == 0, "%d hang(s) from a corrupted shared header", hangs);
    return 0;
}

/* ---- first-attach race: owner sees WF_VERSION although nothing mismatches ------------ */
static wf_transport_state er_owner, er_peer;
static _Atomic int er_phase; static _Atomic uint64_t er_version, er_polls;
static void *er_owner_thread(void *arg)
{
    (void)arg;
    for (;;) {
        int ph = atomic_load(&er_phase);
        if (ph == 2) break;
        if (ph == 1) { wf_status s = T->start(&er_owner); atomic_fetch_add(&er_polls, 1); if (s == WF_VERSION) atomic_fetch_add(&er_version, 1); }
    }
    return NULL;
}
static int t_epoch_race(int iterations)
{
    pthread_t th; pthread_create(&th, NULL, er_owner_thread, NULL);
    wf_transport_config co = cfg(true, true), cp = cfg(false, false);
    int hits = 0;
    for (int i = 0; i < iterations; i++) {
        RV_CHECK(T->init(&er_owner, &co) == WF_OK, "owner init");
        RV_CHECK(T->init(&er_peer, &cp) == WF_OK, "peer init");
        uint64_t before = atomic_load(&er_version);
        atomic_store(&er_phase, 1);                 /* owner thread polls start() like wf_assembly_link_up does */
        for (volatile int spin = 0; spin < 200 + (i % 300); spin++) {}
        (void)T->start(&er_peer);                   /* first attach: writes peer_epoch, peer_generation, peer_state */
        for (volatile int spin = 0; spin < 2000; spin++) {}
        atomic_store(&er_phase, 0);
        while (atomic_load(&er_phase) != 0) {}
        usleep(50);                                 /* let the owner thread leave start() */
        if (atomic_load(&er_version) != before) hits++;
        T->release(&er_peer); T->release(&er_owner);
    }
    atomic_store(&er_phase, 2); pthread_join(th, NULL);
    fprintf(stderr, "epoch-race: %d first attaches, owner polled start() %llu times, got a spurious WF_VERSION in %d attach(es) (%llu calls)\n",
            iterations, (unsigned long long)er_polls, hits, (unsigned long long)er_version);
    RV_CHECK(hits == 0, "owner's start()/try_send() returned WF_VERSION during a matching peer's first attach in %d of %d attaches: "
             "wf_assembly_link_up treats that as a fatal link error and a REMOTE commit drops the message as an error", hits, iterations);
    return 0;
}

int wf_main(int argc, char **argv)
{
    if (argc < 2) { fprintf(stderr, "usage: see the head of t_shm.c\n"); return 2; }
    char rid[32]; snprintf(rid, sizeof rid, "rv%d", (int)getpid()); setenv("WF_RUN_ID", rid, 1);
    snprintf(g_ep, sizeof g_ep, "review02.%s", argv[1]);
    if (!strcmp(argv[1], "wrap")) t_wrap();
    else if (!strcmp(argv[1], "volume")) t_volume(argc > 2 ? strtoull(argv[2], 0, 0) : 30000000ull);
    else if (!strcmp(argv[1], "kill") && argc >= 5) t_kill(argv[2], argv[3], atoi(argv[4]));
    else if (!strcmp(argv[1], "two-producers")) t_two_producers();
    else if (!strcmp(argv[1], "two-owners")) t_two_owners();
    else if (!strcmp(argv[1], "corrupt")) t_corrupt();
    else if (!strcmp(argv[1], "epoch-race")) t_epoch_race(argc > 2 ? atoi(argv[2]) : 20000);
    else return 2;
    return rv_finish(argv[1]);
}
