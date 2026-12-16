/* CPU side of the two-process FPGA bridge test.
 *
 * Plays the software end of two connections of the reference waveform against the Verilated
 * FPGA process (wf_pl_sim):
 *   TX  <model>.<tx connection>.<run id>   this program sends (and therefore owns the ring)
 *   RX  <model>.<rx connection>.<run id>   this program receives (wf_pl_sim owns the ring)
 * It sends COUNT Burst messages (wire encoding: slot u32 | seq u32 | u16 length + payload,
 * little endian) in 24-byte-header frames and expects each one back, intact and in order,
 * in a frame with a correct header (type hash, incrementing seq, payload_len, flags 0).
 *
 *   cpu_side <model> <tx connection> <rx connection> <type_hash32> <max_wire_bytes> <queue_depth> <count> [bad|slowrx|noread]
 * "bad" appends one frame with a wrong type hash and one with a wrong length after the good
 * ones; the FPGA process must count and drop them. "slowrx" does not read the return ring
 * until sending has been stuck for 300 ms (or everything was sent), so the return ring fills
 * and the FPGA process has to push back into the RTL. "noread" never reads the return ring:
 * it sends until COUNT frames are sent or sending has been stuck for 500 ms, then keeps both
 * rings open for 3 s (the test stops the FPGA process meanwhile: frames are stranded on both
 * sides of it) and reports status "ok" with what it sent.
 * Prints one "CPU_RESULT {json}" line; exit code 0 when everything came back intact.
 */
#define _POSIX_C_SOURCE 200809L
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "wf/wf.h"

#define MAX_PAYLOAD 256u

static uint32_t rng_state = 0x2468ACE1u;
static uint32_t rnd(void)
{
    rng_state ^= rng_state << 13;
    rng_state ^= rng_state >> 17;
    rng_state ^= rng_state << 5;
    return rng_state;
}

/* Encoded Burst number n: deterministic, so the receiver can rebuild what it expects. */
static size_t make_burst(uint32_t n, uint8_t *buf)
{
    static const uint16_t directed[] = {0, 1, 2, 3, 4, 5, 6, 7, 8, 255, 256, 254, 61, 62, 63, 64};
    uint32_t seed = n * 2654435761u + 12345u;
    const uint16_t len = n < sizeof directed / sizeof directed[0] ? directed[n] : (uint16_t)((seed >> 8) % (MAX_PAYLOAD + 1u));

    wf_wr_u32le(buf, n / 7u);          /* slot */
    wf_wr_u32le(buf + 4, n);           /* seq */
    wf_wr_u16le(buf + 8, len);
    for (uint16_t i = 0; i < len; i++) {
        seed = seed * 1664525u + 1013904223u;
        buf[10 + i] = (uint8_t)(seed >> 24);
    }
    return 10u + len;
}

int wf_main(int argc, char **argv)
{
    static uint8_t frame[WF_FRAME_HEADER_BYTES + 4096u], expect[4096u];
    static char ep_tx[256], ep_rx[256];
    wf_transport_state tx_state, rx_state;
    wf_transport_config tx_cfg, rx_cfg;
    const wf_transport_v1 *t = &wf_transport_shm_ring;
    uint32_t type_hash, max_wire, depth, rx_depth, count, sent = 0, received = 0, mismatches = 0, header_errors = 0, bad_left = 0;
    uint64_t full = 0, t0, deadline, last_tx_progress;
    char *end = NULL;
    bool rx_up = false, tx_up = false, timed_out = false, slow_rx = false, rx_open = true, geometry_mismatch = false;
    bool no_read = false;

    if (argc < 8) {
        fprintf(stderr, "usage: cpu_side <model> <tx conn> <rx conn> <type_hash32> <max_wire> <tx depth>[:<rx depth>] <count> [bad|slowrx|noread]\n");
        return 2;
    }
    type_hash = (uint32_t)strtoul(argv[4], NULL, 0);
    max_wire = (uint32_t)strtoul(argv[5], NULL, 0);
    depth = (uint32_t)strtoul(argv[6], &end, 0);      /* "<tx depth>" or "<tx depth>:<rx depth>" */
    rx_depth = (*end == ':') ? (uint32_t)strtoul(end + 1, NULL, 0) : depth;
    count = (uint32_t)strtoul(argv[7], NULL, 0);
    if (argc > 8 && strcmp(argv[8], "bad") == 0) {
        bad_left = 2;
    }
    if (argc > 8 && strcmp(argv[8], "slowrx") == 0) {
        slow_rx = true;
        rx_open = false;
    }
    if (argc > 8 && strcmp(argv[8], "noread") == 0) {
        no_read = true;
        rx_open = false;
    }
    if (max_wire > 4096u || wf_runtime_init() != WF_OK) {
        return 2;
    }
    /* "<model id>.<connection id>": the transport appends WF_RUN_ID itself */
    snprintf(ep_tx, sizeof ep_tx, "%s.%s", argv[1], argv[2]);
    snprintf(ep_rx, sizeof ep_rx, "%s.%s", argv[1], argv[3]);
    memset(&tx_cfg, 0, sizeof tx_cfg);
    tx_cfg.endpoint = ep_tx;
    tx_cfg.max_frame_bytes = WF_FRAME_HEADER_BYTES + max_wire;
    tx_cfg.queue_depth = depth;
    tx_cfg.sender = true;
    tx_cfg.owner = true;
    rx_cfg = tx_cfg;
    rx_cfg.endpoint = ep_rx;
    rx_cfg.queue_depth = rx_depth;
    rx_cfg.sender = false;
    rx_cfg.owner = false;
    if (t->init(&tx_state, &tx_cfg) != WF_OK || t->init(&rx_state, &rx_cfg) != WF_OK) {
        printf("CPU_RESULT {\"status\": \"failed\", \"error\": \"transport init\"}\n");
        return 1;
    }

    t0 = wf_now_us();
    deadline = t0 + 60u * 1000000u;
    last_tx_progress = t0;
    while (received < count || bad_left > 0u) {
        bool progress = false;
        size_t len = 0;
        wf_status st;

        if (!tx_up) {
            st = t->start(&tx_state);
            tx_up = st == WF_OK;
            geometry_mismatch = geometry_mismatch || st == WF_VERSION;
        }
        if (!rx_up) {
            st = t->start(&rx_state);
            rx_up = st == WF_OK;
            geometry_mismatch = geometry_mismatch || st == WF_VERSION;
        }
        if (geometry_mismatch) {
            break;      /* the other process made or attached a ring with another depth or frame size */
        }
        if (tx_up && sent < count) {
            const size_t n = make_burst(sent, frame + WF_FRAME_HEADER_BYTES);

            wf_wr_u32le(frame, type_hash);
            wf_wr_u32le(frame + 4, sent);
            wf_wr_u32le(frame + 8, (uint32_t)n);
            wf_wr_u32le(frame + 12, 0u);
            wf_wr_u64le(frame + 16, wf_now_us());
            st = t->try_send(&tx_state, frame, WF_FRAME_HEADER_BYTES + n);
            if (st == WF_OK) {
                sent++;
                progress = true;
                last_tx_progress = wf_now_us();
            } else if (st == WF_FULL) {
                full++;
            }
        } else if (tx_up && bad_left > 0u) {
            /* 2: wrong type hash; 1: payload_len disagrees with the frame length */
            const size_t n = make_burst(0, frame + WF_FRAME_HEADER_BYTES);

            wf_wr_u32le(frame, bad_left == 2u ? type_hash ^ 0x00010000u : type_hash);
            wf_wr_u32le(frame + 4, count + (2u - bad_left));
            wf_wr_u32le(frame + 8, bad_left == 2u ? (uint32_t)n : (uint32_t)n + 3u);
            wf_wr_u32le(frame + 12, 0u);
            wf_wr_u64le(frame + 16, wf_now_us());
            if (t->try_send(&tx_state, frame, WF_FRAME_HEADER_BYTES + n) == WF_OK) {
                bad_left--;
                progress = true;
            }
        }
        if (no_read && (sent == count || (sent > 0u && wf_now_us() - last_tx_progress > 500000u))) {
            break;
        }
        if (slow_rx && !rx_open && (sent == count || wf_now_us() - last_tx_progress > 300000u)) {
            rx_open = true;
        }
        if (rx_up && rx_open) {
            st = t->try_recv(&rx_state, frame, sizeof frame, &len);
            if (st == WF_OK) {
                const size_t n = make_burst(received, expect);
                const bool header_ok = len >= WF_FRAME_HEADER_BYTES && wf_rd_u32le(frame) == type_hash
                                       && wf_rd_u32le(frame + 4) == received
                                       && wf_rd_u32le(frame + 8) == len - WF_FRAME_HEADER_BYTES
                                       && wf_rd_u32le(frame + 12) == 0u && wf_rd_u64le(frame + 16) >= t0;

                if (!header_ok) {
                    header_errors++;
                }
                if (len != WF_FRAME_HEADER_BYTES + n || memcmp(frame + WF_FRAME_HEADER_BYTES, expect, n) != 0) {
                    mismatches++;
                }
                received++;
                progress = true;
            }
        }
        if (!progress) {
            if (wf_now_us() > deadline) {
                timed_out = true;
                break;
            }
            if ((rnd() & 3u) == 0u) {
                wf_sleep_us(50);
            }
        }
    }
    /* Leave the rings up briefly so the FPGA process can drain what is in flight ("noread":
     * long enough for the test to stop the FPGA process with frames stranded). */
    wf_sleep_us(no_read ? 3000000u : 100000u);
    (void)t->stop(&rx_state);
    (void)t->release(&rx_state);
    (void)t->stop(&tx_state);
    (void)t->release(&tx_state);
    {
        const bool ok = no_read ? (!timed_out && sent > 0u)
                                : (!timed_out && sent == count && received == count && mismatches == 0u && header_errors == 0u);

        printf("CPU_RESULT {\"status\": \"%s\", \"sent\": %u, \"received\": %u, \"mismatches\": %u, \"header_errors\": %u, "
               "\"full\": %llu, \"timed_out\": %s, \"geometry_mismatch\": %s, \"slow_rx\": %s, \"elapsed_ms\": %llu}\n",
               ok ? "ok" : "failed", sent, received, mismatches, header_errors, (unsigned long long)full,
               timed_out ? "true" : "false", geometry_mismatch ? "true" : "false", slow_rx ? "true" : "false", (unsigned long long)((wf_now_us() - t0) / 1000u));
        fflush(stdout);
        return ok ? 0 : 1;
    }
}

#ifdef WF_TEST_OWN_MAIN
int main(int argc, char **argv) { return wf_main(argc, argv); }
#endif
