/* Fuzz harness for the generated message codecs (Pdu, Burst of the reference waveform).
 *
 * Plain random mode (gcc or clang, ASan+UBSan):
 *   cc -g -O1 -fsanitize=address,undefined -fno-sanitize-recover=undefined -I<runtime>/include -I<out>/gen/common \
 *      fuzz_codec.c <out>/gen/common/Pdu_codec.c <out>/gen/common/Burst_codec.c -o fuzz_codec && ./fuzz_codec 20000000
 * libFuzzer mode (clang): add -DLIBFUZZER -fsanitize=fuzzer,address,undefined and run ./fuzz_codec_lf -max_total_time=60
 *
 * Properties: decode never reads outside [buf, buf+len) and never writes outside *msg (exact-size heap blocks under ASan);
 * decode ok => encode gives back exactly the same bytes (canonical form); encode never writes past cap;
 * encode ok => decode(encode(x)) == x on every field that is in use; out-of-range lengths are refused. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "Pdu.h"
#include "Burst.h"

static void die(const char *what) { fprintf(stderr, "PROPERTY VIOLATED: %s\n", what); abort(); }

#define CHECK_TYPE(T, MAXW, ENC, DEC, EQ)                                                             \
    static void bytes_first_##T(const uint8_t *data, size_t len)                                      \
    {                                                                                                 \
        uint8_t *in = malloc(len ? len : 1); T *m = malloc(sizeof(T));                                \
        memcpy(in, data, len); memset(m, 0xA5, sizeof(T));                                            \
        uint8_t *exact = len ? malloc(len) : NULL;                                                    \
        if (len) memcpy(exact, data, len);                                                            \
        wf_status st = DEC(len ? exact : in, len, m);                                                 \
        if (st == WF_OK) {                                                                            \
            if (len > MAXW) die(#T ": decode accepted more than MAX_WIRE_BYTES");                     \
            uint8_t *out = malloc(len ? len : 1); size_t n = 0;                                       \
            if (ENC(m, out, len, &n) != WF_OK) die(#T ": decode ok but encode into the same size failed"); \
            if (n != len || memcmp(out, data, len) != 0) die(#T ": encode(decode(bytes)) != bytes");  \
            if (len > 0 && ENC(m, out, len - 1, &n) != WF_TOO_SMALL) die(#T ": encode into cap-1 did not say too_small"); \
            free(out);                                                                                \
        } else if (st != WF_INVALID) die(#T ": decode returned something other than ok/invalid");     \
        free(in); free(m); free(exact);                                                               \
    }                                                                                                 \
    static void struct_first_##T(const T *src, size_t cap)                                            \
    {                                                                                                 \
        T *m = malloc(sizeof(T)); memcpy(m, src, sizeof(T));                                          \
        uint8_t *out = malloc(cap ? cap : 1); size_t n = (size_t)-1;                                  \
        wf_status st = ENC(m, out, cap, &n);                                                          \
        if (m->payload_len > sizeof m->payload) { if (st != WF_INVALID) die(#T ": encode accepted an out-of-range length"); } \
        else if (st == WF_OK) {                                                                       \
            if (n > cap || n > MAXW) die(#T ": encode reported more bytes than cap/max");             \
            uint8_t *exact = malloc(n ? n : 1); memcpy(exact, out, n);                                \
            T *back = malloc(sizeof(T)); memset(back, 0x5A, sizeof(T));                               \
            if (DEC(exact, n, back) != WF_OK) die(#T ": decode(encode(x)) failed");                   \
            if (!EQ(m, back)) die(#T ": decode(encode(x)) != x");                                     \
            free(exact); free(back);                                                                  \
        } else if (st != WF_TOO_SMALL) die(#T ": encode returned something unexpected");              \
        free(m); free(out);                                                                           \
    }

static int eq_Pdu(const Pdu *a, const Pdu *b) { return a->seq == b->seq && a->dst == b->dst && a->payload_len == b->payload_len && memcmp(a->payload, b->payload, a->payload_len) == 0; }
static int eq_Burst(const Burst *a, const Burst *b) { return a->slot == b->slot && a->seq == b->seq && a->payload_len == b->payload_len && memcmp(a->payload, b->payload, a->payload_len) == 0; }
CHECK_TYPE(Pdu, PDU_MAX_WIRE_BYTES, Pdu_encode, Pdu_decode, eq_Pdu)
CHECK_TYPE(Burst, BURST_MAX_WIRE_BYTES, Burst_encode, Burst_decode, eq_Burst)

static void one_input(const uint8_t *data, size_t size)
{
    bytes_first_Pdu(data, size); bytes_first_Burst(data, size);
    if (size >= 2) {
        Pdu p; Burst b; memset(&p, 0, sizeof p); memset(&b, 0, sizeof b);
        size_t cap = (size_t)(data[0] | (data[1] << 8)) % 300;
        memcpy(&p, data + 2, size - 2 < sizeof p ? size - 2 : sizeof p);
        memcpy(&b, data + 2, size - 2 < sizeof b ? size - 2 : sizeof b);
        struct_first_Pdu(&p, cap); struct_first_Burst(&b, cap);
    }
}
#ifdef LIBFUZZER
int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size) { if (size <= 600) one_input(data, size); return 0; }
#else
static uint64_t rs = 0x243F6A8885A308D3ull;
static uint32_t rnd(void) { rs ^= rs << 13; rs ^= rs >> 7; rs ^= rs << 17; return (uint32_t)(rs >> 16); }
int main(int argc, char **argv)
{
    unsigned long long n = argc > 1 ? strtoull(argv[1], 0, 0) : 1000000ull, accepted = 0;
    static uint8_t buf[700];
    for (unsigned long long i = 0; i < n; i++) {
        size_t len = rnd() % 280;
        if (rnd() % 4 == 0) len = rnd() % 16;
        for (size_t k = 0; k < len + 8 && k < sizeof buf; k++) buf[k] = (uint8_t)rnd();
        if (rnd() % 2 && len >= 8) {                       /* half of the inputs: a plausible length prefix so decode gets deep */
            uint16_t l = (uint16_t)((rnd() % 3 == 0) ? rnd() % 300 : (len - 8));
            int at = (rnd() % 2) ? 6 : 8; buf[at] = (uint8_t)l; buf[at + 1] = (uint8_t)(l >> 8);
        }
        Pdu probe; if (Pdu_decode(buf, len, &probe) == WF_OK) accepted++;
        one_input(buf, len);
        /* struct-first with every interesting length around the limit */
        Pdu p; memcpy(&p, buf, sizeof p > sizeof buf ? sizeof buf : sizeof p); p.payload_len = (uint16_t)(rnd() % 260);
        struct_first_Pdu(&p, rnd() % 270);
        Burst b; memcpy(&b, buf, sizeof b); b.payload_len = (uint16_t)(rnd() % 260);
        struct_first_Burst(&b, rnd() % 270);
    }
    printf("fuzz_codec: %llu iterations, %llu random inputs decoded as valid Pdu, no property violated\n", n, accepted);
    return 0;
}
#endif
