/* WINNF-TIME2: the time table shared between processes, offset/rate estimation between two
 * timebases with a simulated drifting counter, and the nanosecond frame-stamp extension.
 * POSIX only (fork). */
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

#include "wf/wf_time_ext.h"
#include "wf_test.h"
#include "wf_time_internal.h"

#define NS_PER_S 1000000000LL
/* TAI - terminal time that the provider states; a reader in another process can check it. */
#define K_TAI (790000000LL * NS_PER_S)

static int64_t terminal_now(void)
{
    wf_time t;
    (void)wf_time_now(WF_TB_TERMINAL, &t);
    return t.ns;
}

static int64_t abs64(int64_t v) { return v < 0 ? -v : v; }

/* ---- shared table across two processes ------------------------------------------- */

/* Child: attach as peer, wait for TAI, check it against K_TAI within its uncertainty, then
 * provide a specific time for the parent. Exit status = number of failed checks. */
static int child_reader(const char *dep)
{
    int fails = 0;
    if (wf_time_shared_open(dep, false, 5000u) != WF_OK) {
        return 101;
    }
    wf_time tai;
    const int64_t give_up = terminal_now() + 10 * NS_PER_S;   /* the owner provides TAI after it opened */
    while (wf_time_now(WF_TB_TAI, &tai) != WF_OK && terminal_now() < give_up) {
        wf_sleep_us(1000u);
    }
    for (int i = 0; i < 100; i++) {   /* each read checked against the parent's statement */
        int64_t t0 = terminal_now();
        wf_status st = wf_time_now(WF_TB_TAI, &tai);
        int64_t t1 = terminal_now();
        if (st != WF_OK) {
            fails++;
            continue;
        }
        int64_t lo = K_TAI + t0 - (int64_t)tai.uncertainty_ns, hi = K_TAI + t1 + (int64_t)tai.uncertainty_ns;
        if (tai.ns < lo || tai.ns > hi || tai.uncertainty_ns < 2000u || tai.uncertainty_ns > 100000u) {
            fprintf(stderr, "child: TAI %lld outside [%lld, %lld], uncertainty %u\n", (long long)tai.ns,
                    (long long)lo, (long long)hi, (unsigned)tai.uncertainty_ns);
            fails++;
        }
    }
    uint16_t src = 0u;
    wf_time_ref last;
    if (wf_time_last_reference(WF_TB_TAI, &last, &src) != WF_OK || src != WF_TIME_SOURCE_SIMULATED) {
        fprintf(stderr, "child: last reference source %u\n", (unsigned)src);
        fails++;
    }
    /* UTC = TAI - 37 s (the offset the owner set before sharing), bracketed by terminal reads:
     * no assumption about how fast this machine is */
    wf_time utc;
    int64_t u0 = terminal_now();
    wf_status ust = wf_time_now(WF_TB_UTC, &utc);
    int64_t u1 = terminal_now();
    if (ust != WF_OK || utc.ns < K_TAI - 37 * NS_PER_S + u0 - (int64_t)utc.uncertainty_ns ||
        utc.ns > K_TAI - 37 * NS_PER_S + u1 + (int64_t)utc.uncertainty_ns) {
        fprintf(stderr, "child: UTC %lld (%s) outside [%lld, %lld]\n", (long long)utc.ns, wf_status_str(ust),
                (long long)(K_TAI - 37 * NS_PER_S + u0), (long long)(K_TAI - 37 * NS_PER_S + u1));
        fails++;
    }
    wf_time_ref ref = {.value = {.ns = 4242, .uncertainty_ns = 7u}, .stamp_terminal_ns = terminal_now()};
    if (wf_time_provide(WF_TB_SPECIFIC0 + 3u, &ref, WF_TIME_SOURCE_APP0) != WF_OK) {
        fprintf(stderr, "child: provide failed\n");
        fails++;
    }
    if (wf_time_shared_close() != WF_OK) {
        fprintf(stderr, "child: close failed\n");
        fails++;
    }
    return fails;
}

static void test_shared_two_processes(void)
{
    const char *dep = "test_time_shared.two";
    CHECK(!wf_time_shared_active());
    pid_t pid = fork();
    if (pid == 0) {
        _exit(child_reader(dep));
    }
    CHECK(pid > 0);
    /* a reference this process knew before the table was shared is carried into it */
    wf_time_ref ref = {.value = {.ns = 1000, .uncertainty_ns = 3u}, .stamp_terminal_ns = terminal_now()};
    CHECK_ST(wf_time_provide(WF_TB_SPECIFIC0 + 1u, &ref, WF_TIME_SOURCE_OPERATOR), WF_OK);
    CHECK_ST(wf_time_set_tai_utc_offset(37), WF_OK);
    CHECK_ST(wf_time_shared_open(dep, true, 0u), WF_OK);
    CHECK(wf_time_shared_active());
    CHECK_ST(wf_time_shared_open(dep, true, 0u), WF_STATE);
    wf_time_ref got;
    CHECK_ST(wf_time_last_reference(WF_TB_SPECIFIC0 + 1u, &got, NULL), WF_OK);
    CHECK_EQ(got.value.ns, 1000);
    /* TAI = K_TAI + terminal, 2 us uncertainty, provided by this (the "Linux") process */
    int64_t stamp = terminal_now();
    wf_time_ref tai = {.value = {.ns = K_TAI + stamp, .uncertainty_ns = 2000u}, .stamp_terminal_ns = stamp};
    CHECK_ST(wf_time_provide(WF_TB_TAI, &tai, WF_TIME_SOURCE_SIMULATED), WF_OK);
    int status = -1;
    CHECK(waitpid(pid, &status, 0) == pid);
    CHECK(WIFEXITED(status));
    CHECK_EQ(WEXITSTATUS(status), 0);
    /* the child's reference reached this process */
    uint16_t src = 0u;
    CHECK_ST(wf_time_last_reference(WF_TB_SPECIFIC0 + 3u, &got, &src), WF_OK);
    CHECK_EQ(got.value.ns, 4242);
    CHECK_EQ(src, WF_TIME_SOURCE_APP0);
    CHECK_ST(wf_time_shared_close(), WF_OK);
    CHECK(!wf_time_shared_active());
    CHECK_ST(wf_time_shared_close(), WF_STATE);
    /* the last shared values stay in the local table */
    CHECK_ST(wf_time_last_reference(WF_TB_SPECIFIC0 + 3u, &got, NULL), WF_OK);
    CHECK_EQ(got.value.ns, 4242);
    wf_time t;
    CHECK_ST(wf_time_now(WF_TB_TAI, &t), WF_OK);
    CHECK_ST(wf_time_forget(WF_TB_TAI), WF_OK);
}

static void test_shared_peer_without_owner(void)
{
    CHECK_ST(wf_time_shared_open("", false, 0u), WF_INVALID);
    CHECK_ST(wf_time_shared_open(NULL, false, 0u), WF_INVALID);
    uint64_t t0 = wf_now_us();
    CHECK_ST(wf_time_shared_open("test_time_shared.nobody", false, 20u), WF_TIMEOUT);
    CHECK(wf_now_us() - t0 >= 15000u);
    CHECK(!wf_time_shared_active());
    CHECK_ST(wf_time_shared_close(), WF_STATE);
}

/* Maps the object of `dep` as another process would. Returns the table or NULL. */
static wf_time_table_ *map_table(const char *dep, char *name, size_t cap, size_t *bytes)
{
    const char *run = getenv("WF_RUN_ID");
    snprintf(name, cap, "/wf.time.%s.%s", dep, run != NULL ? run : "0");
    int fd = shm_open(name, O_RDWR, 0);
    if (fd < 0) {
        return NULL;
    }
    struct stat sb;
    unsigned char *map = MAP_FAILED;
    if (fstat(fd, &sb) == 0 && (size_t)sb.st_size > sizeof(wf_time_table_)) {
        *bytes = (size_t)sb.st_size;
        map = mmap(NULL, *bytes, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    }
    (void)close(fd);
    return (map == MAP_FAILED) ? NULL : (wf_time_table_ *)(map + *bytes - sizeof(wf_time_table_));
}

/* A writer that died inside its write section: readers give up after about a second and
 * report the entry unknown; the next writer takes the entry over. */
static void test_shared_dead_writer(void)
{
    const char *dep = "test_time_shared.dead";
    CHECK_ST(wf_time_shared_open(dep, true, 0u), WF_OK);
    wf_time_ref ref = {.value = {.ns = 5, .uncertainty_ns = 1u}, .stamp_terminal_ns = terminal_now()};
    CHECK_ST(wf_time_provide(WF_TB_XCVR0, &ref, WF_TIME_SOURCE_SIMULATED), WF_OK);
    char name[160];
    size_t bytes = 0u;
    wf_time_table_ *tbl = map_table(dep, name, sizeof name, &bytes);
    CHECK(tbl != NULL);
    if (tbl != NULL) {
        uint32_t seq = atomic_load(&tbl->maps[WF_TB_XCVR0].seq);
        CHECK((seq & 1u) == 0u && seq != 0u);
        atomic_store(&tbl->maps[WF_TB_XCVR0].seq, seq + 1u);   /* the "dead" writer */
        wf_time t;
        uint64_t t0 = wf_now_us();
        CHECK_ST(wf_time_now(WF_TB_XCVR0, &t), WF_UNAVAILABLE);
        CHECK(wf_now_us() - t0 >= 900000u);
        CHECK_EQ(t.uncertainty_ns, WF_TIME_UNCERTAINTY_UNKNOWN);
        CHECK_ST(wf_time_provide(WF_TB_XCVR0, &ref, WF_TIME_SOURCE_SIMULATED), WF_OK);   /* takes over */
        CHECK((atomic_load(&tbl->maps[WF_TB_XCVR0].seq) & 1u) == 0u);
        CHECK_ST(wf_time_now(WF_TB_XCVR0, &t), WF_OK);
        /* other entries were never affected */
        CHECK_ST(wf_time_now(WF_TB_XCVR0 + 1u, &t), WF_UNAVAILABLE);
        (void)munmap((unsigned char *)tbl + sizeof(wf_time_table_) - bytes, bytes);
    }
    CHECK_ST(wf_time_shared_close(), WF_OK);
    CHECK(shm_open(name, O_RDONLY, 0) < 0);   /* the owner removed the name */
}

/* An object of an earlier run under the same name, whose owner is gone, is replaced by a new
 * owner and never used by a peer. */
static void test_shared_stale_object(void)
{
    const char *dep = "test_time_shared.stale";
    pid_t pid = fork();
    if (pid == 0) {
        /* an owner that dies without closing: its object stays */
        wf_time_ref ref = {.value = {.ns = 99, .uncertainty_ns = 1u}, .stamp_terminal_ns = 0};
        (void)wf_time_provide(WF_TB_SPECIFIC0 + 5u, &ref, WF_TIME_SOURCE_OPERATOR);
        _exit(wf_time_shared_open(dep, true, 0u) == WF_OK ? 0 : 1);
    }
    int status = -1;
    CHECK(waitpid(pid, &status, 0) == pid);
    CHECK(WIFEXITED(status) && WEXITSTATUS(status) == 0);
    /* a peer does not take the dead owner's object */
    CHECK_ST(wf_time_shared_open(dep, false, 10u), WF_TIMEOUT);
    /* a new owner replaces it: the old reference is not in the new table */
    CHECK_ST(wf_time_shared_open(dep, true, 0u), WF_OK);
    wf_time_ref got;
    CHECK_ST(wf_time_last_reference(WF_TB_SPECIFIC0 + 5u, &got, NULL), WF_UNAVAILABLE);
    CHECK_ST(wf_time_shared_close(), WF_OK);
}

/* ---- synchronisation with a drifting simulated counter -------------------------------- */

/* The largest rate error (ppb) a least-squares line through `s` can have when every sample is
 * off by at most half its read window: max|e| * sum|x - mean| / sum (x - mean)^2, over the
 * samples the estimator keeps (window <= 2 * smallest + 100 ns), x the window midpoints.
 * Derived from the measured spread, so it holds on a loaded or emulated machine too. */
static double rate_error_bound_ppb(const wf_time_sync_sample *s, uint32_t n)
{
    int64_t rtt_min = INT64_MAX;
    for (uint32_t i = 0; i < n; i++) {
        int64_t w = s[i].local_after_ns - s[i].local_before_ns;
        rtt_min = (w < rtt_min) ? w : rtt_min;
    }
    const int64_t keep = 2 * rtt_min + 100;
    double sum = 0.0, cnt = 0.0, emax = 0.0;
    for (uint32_t i = 0; i < n; i++) {
        int64_t w = s[i].local_after_ns - s[i].local_before_ns;
        if (w <= keep) {
            sum += (double)(s[i].local_before_ns - s[0].local_before_ns) + (double)(w / 2);
            cnt += 1.0;
            emax = ((double)w / 2.0 + 1.0 > emax) ? (double)w / 2.0 + 1.0 : emax;
        }
    }
    const double mean = sum / cnt;
    double abs_dev = 0.0, sq_dev = 0.0;
    for (uint32_t i = 0; i < n; i++) {
        int64_t w = s[i].local_after_ns - s[i].local_before_ns;
        if (w <= keep) {
            double d = (double)(s[i].local_before_ns - s[0].local_before_ns) + (double)(w / 2) - mean;
            abs_dev += (d < 0.0) ? -d : d;
            sq_dev += d * d;
        }
    }
    return (sq_dev > 0.0) ? emax * 1.001 * abs_dev / sq_dev * 1e9 + 2.0 : 2e9;
}

/* Checks an estimate from samples of simulated domain 1 against the simulated truth, with
 * bounds derived from the samples themselves, then applies it and reads the other counter. */
static void check_sync(const wf_time_sync_sample *s, uint32_t n, int32_t drift_ppb, bool apply)
{
    wf_time_sync_result r;
    CHECK_ST(wf_time_sync_estimate(s, n, &r), WF_OK);
    CHECK(r.used >= 1u && r.used <= n);
    int64_t truth;
    CHECK_ST(wf_time_sim_read(1u, r.stamp_ns, &truth), WF_OK);
    CHECK(abs64(r.remote_ns - truth) <= (int64_t)r.uncertainty_ns);
    const double bound = rate_error_bound_ppb(s, n);
    const int64_t rate_err = abs64((int64_t)r.rate_ppb - drift_ppb);
    if (r.used >= 3u) {
        CHECK((double)rate_err <= bound);
    }
    CHECK(r.uncertainty_ns >= r.rtt_min_ns / 2u);
    if (!apply) {
        return;
    }
    /* applied: this domain now reads the other counter, within the stated uncertainty plus
     * the rate error over the time since the estimate */
    CHECK_ST(wf_time_sync_apply(WF_TB_XCVR0 + 2u, &r, WF_TIME_SOURCE_APP0), WF_OK);
    int32_t rate = 0;
    CHECK_ST(wf_time_rate_ppb(WF_TB_XCVR0 + 2u, &rate), WF_OK);
    CHECK_EQ(rate, r.rate_ppb);
    wf_time now;
    int64_t t0 = terminal_now();
    CHECK_ST(wf_time_now(WF_TB_XCVR0 + 2u, &now), WF_OK);
    int64_t t1 = terminal_now();
    int64_t lo, hi;
    CHECK_ST(wf_time_sim_read(1u, t0, &lo), WF_OK);
    CHECK_ST(wf_time_sim_read(1u, t1, &hi), WF_OK);
    int64_t since = t1 - r.stamp_ns;
    int64_t slack = (int64_t)now.uncertainty_ns + rate_err * (since / 1000000 + 1) / 1000 + 2;
    CHECK(now.ns >= lo - slack && now.ns <= hi + slack);
}

/* Real reads of the simulated counter: the read windows are whatever this machine gives. */
static void run_sync(int32_t drift_ppb, int64_t offset, uint32_t latency, uint32_t jitter)
{
    wf_time_sim_domain cfg = {.offset_ns = offset, .drift_ppb = drift_ppb, .read_latency_ns = latency,
                              .jitter_ns = jitter, .seed = 12345u};
    CHECK_ST(wf_time_sim_domain_set(1u, &cfg), WF_OK);
    wf_time_sync_sample s[64];
    for (uint32_t i = 0; i < 64u; i++) {
        CHECK_ST(wf_time_sim_sample(1u, &s[i]), WF_OK);
        CHECK(s[i].local_after_ns - s[i].local_before_ns >= (int64_t)latency);
        wf_sleep_us(500u);   /* the samples span 32 ms or more */
    }
    check_sync(s, 64u, drift_ppb, true);
}

/* Injected stamps: samples on a fixed grid of terminal times, the counter read exactly at a
 * known instant inside each window (wf_time_sim_read), so the result does not depend on how
 * fast this machine is. One interrupted read per 16 is left out by the estimator. */
static void run_sync_injected(int32_t drift_ppb, int64_t offset, uint32_t latency, uint32_t jitter)
{
    wf_time_sim_domain cfg = {.offset_ns = offset, .drift_ppb = drift_ppb, .read_latency_ns = latency,
                              .jitter_ns = jitter, .seed = 1u};
    CHECK_ST(wf_time_sim_domain_set(1u, &cfg), WF_OK);
    const int64_t base = terminal_now() - 200000000;   /* 0.2 s ago: the line ends near now */
    wf_time_sync_sample s[64];
    uint32_t rng = 777u;
    for (uint32_t i = 0; i < 64u; i++) {
        rng ^= rng << 13;
        rng ^= rng >> 17;
        rng ^= rng << 5;
        int64_t before = base + (int64_t)i * 3000000;   /* every 3 ms: a span of 189 ms */
        int64_t window = (i % 16u == 7u) ? (int64_t)latency * 10 + 1000 : (int64_t)latency;
        int64_t shift = (jitter == 0u) ? 0 : (int64_t)(rng % (2u * jitter + 1u)) - (int64_t)jitter;
        int64_t at = before + window / 2 + shift;
        s[i].local_before_ns = before;
        s[i].local_after_ns = before + window;
        CHECK_ST(wf_time_sim_read(1u, at, &s[i].remote_ns), WF_OK);
    }
    wf_time_sync_result r;
    CHECK_ST(wf_time_sync_estimate(s, 64u, &r), WF_OK);
    CHECK_EQ(r.used, 60);                       /* the four long reads are left out */
    CHECK_EQ(r.rtt_min_ns, latency);
    CHECK_EQ(r.stamp_ns, s[63].local_before_ns + (int64_t)latency / 2);
    /* half a window w over 189 ms of evenly spread reads: about 3 (w / 2) / span, 16 ppb per ns */
    CHECK(rate_error_bound_ppb(s, 64u) < 20.0 * ((double)latency / 2.0 + 1.0) + 2.0);
    check_sync(s, 64u, drift_ppb, true);
    if (jitter == 0u) {   /* exact reads at the midpoints: the line is exact */
        CHECK(abs64((int64_t)r.rate_ppb - drift_ppb) <= 1);
        CHECK(r.uncertainty_ns <= latency / 2u + 3u);
    }
}

static void test_sync_estimator(void)
{
    run_sync_injected(0, 0, 200u, 0u);
    run_sync_injected(50000, 123456789, 400u, 0u);     /* +50 ppm, as from a cheap crystal */
    run_sync_injected(50000, 123456789, 400u, 150u);
    run_sync_injected(-20000, -987654321, 1000u, 500u);  /* -20 ppm, slow reads (an MMIO read over AXI) */
    run_sync_injected(-1000000, 42, 100u, 50u);          /* the limit */
    run_sync(0, 0, 200u, 0u);
    run_sync(50000, 123456789, 400u, 50u);
    run_sync(-20000, -987654321, 1000u, 300u);
}

static void test_sync_edges(void)
{
    wf_time_sync_result r;
    wf_time_sync_sample s[4] = {{100, 1100, 120}, {200, 1200, 220}, {300, 1300, 900}, {400, 1400, 420}};
    CHECK_ST(wf_time_sync_estimate(NULL, 1u, &r), WF_INVALID);
    CHECK_ST(wf_time_sync_estimate(s, 0u, &r), WF_INVALID);
    CHECK_ST(wf_time_sync_estimate(s, 4u, NULL), WF_INVALID);
    CHECK_ST(wf_time_sync_estimate(s, 4u, &r), WF_OK);
    CHECK_EQ(r.used, 3);            /* the interrupted read (window 600) is left out */
    CHECK_EQ(r.rtt_min_ns, 20);
    CHECK_EQ(r.stamp_ns, 410);
    CHECK_EQ(r.remote_ns, 1400);    /* offset +990 at the midpoint 410 */
    CHECK_EQ(r.rate_ppb, 0);
    CHECK_EQ(r.uncertainty_ns, 11); /* half the window + exact fit + 1 */
    /* an exact drift of +1000 ppm (the limit) is found exactly */
    wf_time_sync_sample d[3] = {{0, 10000, 0}, {1000000, 10000 + 1001000, 1000000}, {2000000, 10000 + 2002000, 2000000}};
    CHECK_ST(wf_time_sync_estimate(d, 3u, &r), WF_OK);
    CHECK_EQ(r.rate_ppb, 1000000);
    CHECK_EQ(r.remote_ns, 2012000);
    CHECK_EQ(r.uncertainty_ns, 1);
    /* beyond the limit: clamped */
    d[2].remote_ns = 10000 + 2000000 + 10000000;
    CHECK_ST(wf_time_sync_estimate(d, 3u, &r), WF_OK);
    CHECK_EQ(r.rate_ppb, 1000000);
    wf_time_sync_sample one = {1000, 5000, 1010};
    CHECK_ST(wf_time_sync_estimate(&one, 1u, &r), WF_OK);
    CHECK_EQ(r.remote_ns, 5000);
    CHECK_EQ(r.rate_ppb, 0);
    CHECK_EQ(r.used, 1);
    wf_time_sync_sample bad = {10, 0, 5};
    CHECK_ST(wf_time_sync_estimate(&bad, 1u, &r), WF_INVALID);
    CHECK_ST(wf_time_sync_apply(WF_TB_TERMINAL, &r, 0u), WF_INVALID);   /* terminal time is never set */
    CHECK_ST(wf_time_sync_apply(WF_TB_XCVR0, NULL, 0u), WF_INVALID);
    wf_time_sim_domain cfg = {.drift_ppb = 2000000};
    CHECK_ST(wf_time_sim_domain_set(0u, &cfg), WF_INVALID);
    cfg.drift_ppb = 0;
    cfg.read_latency_ns = 10u;
    cfg.jitter_ns = 6u;
    CHECK_ST(wf_time_sim_domain_set(0u, &cfg), WF_INVALID);
    CHECK_ST(wf_time_sim_domain_set(0u, NULL), WF_INVALID);
    CHECK_ST(wf_time_sim_domain_set(WF_TIME_SIM_DOMAINS, &cfg), WF_INVALID);
    int64_t v;
    wf_time_sync_sample smp;
    CHECK_ST(wf_time_sim_read(3u, 0, &v), WF_UNAVAILABLE);
    CHECK_ST(wf_time_sim_sample(3u, &smp), WF_UNAVAILABLE);
    CHECK_ST(wf_time_sim_read(WF_TIME_SIM_DOMAINS, 0, &v), WF_INVALID);
    CHECK_ST(wf_time_sim_sample(0u, NULL), WF_INVALID);
}

/* ---- nanosecond frame stamps ---------------------------------------------------------- */

static void test_frame_stamps(void)
{
    uint8_t frame[WF_FRAME_HEADER_BYTES];
    memset(frame, 0, sizeof frame);
    /* an old sender: flags 0 -> microseconds, uncertainty 1 us */
    wf_wr_u64le(frame + 16, 1234567u);
    wf_time t;
    CHECK_ST(wf_frame_stamp_read(frame, sizeof frame, &t), WF_OK);
    CHECK_EQ(t.ns, 1234567000LL);
    CHECK_EQ(t.uncertainty_ns, 1000);
    CHECK_EQ(t.tb, WF_TB_TERMINAL);
    /* a new sender: the microsecond field is what an old receiver reads, unchanged */
    wf_wr_u32le(frame + 12, 0x00010000u);   /* another flag bit is preserved */
    wf_frame_stamp_write(frame, 1234567891ULL);
    CHECK_EQ(wf_rd_u64le(frame + 16), 1234567u);
    CHECK_EQ(wf_rd_u32le(frame + 12), (long long)(0x00010000u | WF_FRAME_F_STAMP_NS | 891u));
    CHECK_ST(wf_frame_stamp_read(frame, sizeof frame, &t), WF_OK);
    CHECK_EQ(t.ns, 1234567891LL);
    CHECK_EQ(t.uncertainty_ns, wf_time_resolution_ns());
    /* rewritten with a whole microsecond: the rest is cleared, not or-ed */
    wf_frame_stamp_write(frame, 5000000ULL);
    CHECK_EQ(wf_rd_u32le(frame + 12), (long long)(0x00010000u | WF_FRAME_F_STAMP_NS));
    CHECK_ST(wf_frame_stamp_read(frame, sizeof frame, &t), WF_OK);
    CHECK_EQ(t.ns, 5000000LL);
    /* damaged rest, short frame, NULL */
    wf_wr_u32le(frame + 12, WF_FRAME_F_STAMP_NS | 1000u);
    CHECK_ST(wf_frame_stamp_read(frame, sizeof frame, &t), WF_INVALID);
    CHECK_ST(wf_frame_stamp_read(frame, WF_FRAME_HEADER_BYTES - 1u, &t), WF_INVALID);
    CHECK_ST(wf_frame_stamp_read(NULL, WF_FRAME_HEADER_BYTES, &t), WF_INVALID);
    CHECK_ST(wf_frame_stamp_read(frame, sizeof frame, NULL), WF_INVALID);
    CHECK_ST(wf_time_from_us(77u, &t), WF_OK);
    CHECK_EQ(t.ns, 77000);
    CHECK_EQ(t.uncertainty_ns, 1000);
    CHECK_ST(wf_time_from_us(UINT64_MAX, &t), WF_INVALID);
    CHECK_ST(wf_time_from_us(1u, NULL), WF_INVALID);
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    CHECK_ST(wf_runtime_init(), WF_OK);
    RUN(test_frame_stamps);
    RUN(test_sync_edges);
    RUN(test_sync_estimator);
    RUN(test_shared_peer_without_owner);
    RUN(test_shared_two_processes);
    RUN(test_shared_dead_writer);
    RUN(test_shared_stale_object);
    wf_runtime_shutdown();
    return wf_test_finish("test_time_shared");
}
