/* Reviewer's injector for the generated Verilated bridge (wf_pl_sim): plays the CPU side of both rings.
 * Modes: malformed | backpressure | sigterm_inflight | sigterm_blocked
 * usage: inject <mode> <pid of wf_pl_sim>   (WF_RUN_ID must match the wf_pl_sim process) */
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "wf/wf.h"
#define HASH 0xA11AADB1u
#define MAXW 266u
static wf_transport_state txs, rxs;
static uint8_t f[WF_FRAME_HEADER_BYTES + MAXW + 64], r[WF_FRAME_HEADER_BYTES + MAXW];
static uint32_t seq, sent_ok, got, bad;
static uint32_t expect_len[100000], expect_seed[100000], n_expect, n_checked;
static void fill(uint8_t *p, uint32_t n, uint32_t seed) { for (uint32_t i = 0; i < n; i++) p[i] = (uint8_t)(seed * 131u + i * 7u + (seed >> 8)); }
static void poll_rx(void);
static int no_poll;
static int send_raw(const uint8_t *b, size_t n) {
    for (int tries = 0; tries < 200000; tries++) {
        wf_status st = wf_transport_shm_ring.try_send(&txs, b, n);
        if (st == WF_OK) return 1;
        if (st != WF_FULL && st != WF_UNAVAILABLE) { printf("  try_send(len %zu) -> %s\n", n, wf_status_str(st)); return 0; }
        if (!no_poll) poll_rx();
        usleep(50);
    }
    printf("  try_send: ring stayed full\n"); return 0;
}
static void hdr(uint32_t hash, uint32_t s, uint32_t plen) { wf_wr_u32le(f, hash); wf_wr_u32le(f + 4, s); wf_wr_u32le(f + 8, plen); wf_wr_u32le(f + 12, 0); wf_wr_u64le(f + 16, wf_now_us()); }
static void send_valid(uint32_t plen) {
    hdr(HASH, seq, plen); fill(f + WF_FRAME_HEADER_BYTES, plen, seq);
    if (send_raw(f, WF_FRAME_HEADER_BYTES + plen)) { expect_len[n_expect] = plen; expect_seed[n_expect] = seq; n_expect++; sent_ok++; }
    seq++;
}
static void poll_rx(void) {
    for (;;) {
        size_t len = 0; wf_status st = wf_transport_shm_ring.try_recv(&rxs, r, sizeof r, &len);
        if (st != WF_OK) return;
        got++;
        uint32_t plen = wf_rd_u32le(r + 8); uint8_t e[MAXW];
        if (n_checked >= n_expect) { bad++; printf("  unexpected extra frame len %u\n", plen); continue; }
        fill(e, expect_len[n_checked], expect_seed[n_checked]);
        if (wf_rd_u32le(r) != HASH || plen != len - WF_FRAME_HEADER_BYTES || plen != expect_len[n_checked] || memcmp(e, r + WF_FRAME_HEADER_BYTES, plen) || wf_rd_u32le(r + 4) != n_checked) {
            bad++; if (bad < 6) printf("  frame %u differs: len %u (expected %u) seq %u\n", n_checked, plen, expect_len[n_checked], wf_rd_u32le(r + 4)); }
        n_checked++;
    }
}
static void settle(int ms) { for (int i = 0; i < ms * 2; i++) { poll_rx(); usleep(500); } }
int main(int argc, char **argv) {
    const char *mode = argc > 1 ? argv[1] : "malformed"; pid_t pid = argc > 2 ? (pid_t)atoi(argv[2]) : 0;
    setvbuf(stdout, NULL, _IOLBF, 0); wf_runtime_init(); signal(SIGTERM, SIG_DFL); signal(SIGINT, SIG_DFL);
    wf_transport_config tc = {0}, rc = {0};
    tc.endpoint = "RefWaveform.c_mac_phy"; tc.max_frame_bytes = WF_FRAME_HEADER_BYTES + MAXW; tc.queue_depth = 32; tc.sender = true; tc.owner = true;
    rc.endpoint = "RefWaveform.c_phy_mac"; rc.max_frame_bytes = WF_FRAME_HEADER_BYTES + MAXW; rc.queue_depth = 32; rc.sender = false; rc.owner = false;
    if (wf_transport_shm_ring.init(&txs, &tc) != WF_OK || wf_transport_shm_ring.init(&rxs, &rc) != WF_OK) { printf("init failed\n"); return 2; }
    wf_transport_shm_ring.start(&txs);
    for (int i = 0; i < 4000 && wf_transport_shm_ring.start(&rxs) != WF_OK; i++) usleep(500);
    usleep(20000);
    if (!strcmp(mode, "malformed")) {
        for (int i = 0; i < 50; i++) send_valid(1 + (uint32_t)(i * 37) % MAXW);
        memset(f, 0xEE, sizeof f); printf("inject: 10-byte frame (shorter than the header)\n"); send_raw(f, 10);
        printf("inject: 0-byte frame\n"); send_raw(f, 0);
        hdr(0xDEADBEEFu, 1000, 16); printf("inject: wrong type hash\n"); send_raw(f, WF_FRAME_HEADER_BYTES + 16);
        hdr(HASH, 1001, 200); printf("inject: payload_len 200 in a frame carrying 16\n"); send_raw(f, WF_FRAME_HEADER_BYTES + 16);
        hdr(HASH, 1002, 8); printf("inject: payload_len 8 in a frame carrying 16\n"); send_raw(f, WF_FRAME_HEADER_BYTES + 16);
        hdr(HASH, 1003, 0); printf("inject: header only, payload_len 0\n"); send_raw(f, WF_FRAME_HEADER_BYTES);
        hdr(HASH, 1004, 0xFFFFFFFFu); printf("inject: payload_len 0xFFFFFFFF\n"); send_raw(f, WF_FRAME_HEADER_BYTES + 16);
        hdr(HASH, 1005, MAXW + 1); printf("inject: frame one byte longer than the ring's frame size\n"); send_raw(f, WF_FRAME_HEADER_BYTES + MAXW + 1);
        seq += 5; printf("inject: sequence gap of 5, then 50 valid frames (lengths 1, 2, 3, 4, 5, 266 included)\n");
        static const uint32_t L[] = {1, 2, 3, 4, 5, 7, 8, 9, 266, 265, 264, 263};
        for (int i = 0; i < 50; i++) send_valid(i < 12 ? L[i] : 1 + (uint32_t)(i * 53) % MAXW);
        settle(1500);
    } else if (!strcmp(mode, "backpressure")) {
        printf("backpressure: 400 frames sent while the FPGA->CPU ring is not read for the first 1.5 s\n");
        uint64_t t0 = wf_now_us(); int i = 0;
        while (i < 400) { hdr(HASH, seq, 100); fill(f + WF_FRAME_HEADER_BYTES, 100, seq);
            wf_status st = wf_transport_shm_ring.try_send(&txs, f, WF_FRAME_HEADER_BYTES + 100);
            if (st == WF_OK) { expect_len[n_expect] = 100; expect_seed[n_expect] = seq; n_expect++; sent_ok++; seq++; i++; }
            else { usleep(200); if (wf_now_us() - t0 > 1500000) poll_rx(); } }
        printf("  all 400 accepted after %llu ms\n", (unsigned long long)((wf_now_us() - t0) / 1000));
        settle(1500);
    } else if (!strcmp(mode, "sigterm_inflight")) {
        printf("sigterm_inflight: 32 frames written, SIGTERM sent to wf_pl_sim immediately\n");
        for (int i = 0; i < 32; i++) send_valid(266);
        kill(pid, SIGTERM); settle(2500);
    } else if (!strcmp(mode, "sigterm_blocked")) {
        printf("sigterm_blocked: 200 frames offered, FPGA->CPU ring never read, then SIGTERM\n");
        for (int i = 0; i < 200; i++) { hdr(HASH, seq, 266); fill(f + WF_FRAME_HEADER_BYTES, 266, seq);
            int ok = 0; for (int t = 0; t < 2000 && !ok; t++) { ok = wf_transport_shm_ring.try_send(&txs, f, WF_FRAME_HEADER_BYTES + 266) == WF_OK; if (!ok) usleep(100); }
            if (!ok) break; sent_ok++; seq++; }
        kill(pid, SIGTERM); usleep(2500000);
    }
    printf("injector: valid frames sent %u, frames received back %u, compared %u, differing %u, missing %u\n", sent_ok, got, n_checked, bad, n_expect - n_checked);
    wf_transport_shm_ring.stop(&txs); wf_transport_shm_ring.stop(&rxs); wf_transport_shm_ring.release(&rxs); wf_transport_shm_ring.release(&txs);
    return 0;
}
