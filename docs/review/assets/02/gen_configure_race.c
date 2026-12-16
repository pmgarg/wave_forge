/* Review 02: generated op_configure stores the new value BEFORE the user hook validates it and
 * restores the old one afterwards (AppSource_gen.c:142-152). Any other thread that reads the property
 * in between sees a value the component rejected.
 *
 * Thread A plays an application manager that keeps trying payload_len = 65535 (always rejected by
 * AppSource_on_configure, limit 256). The main thread plays the context that reads the property the way
 * AppSource_on_timer_tick does (AppSource_linux_c.c:132, app_pdu_fill(pdu, seq, AppSource_get_payload_len(self))
 * writes that many bytes into Pdu.payload[256]).
 *
 * Build: see build_generated_tests.sh in this directory (links the generated AppSource component,
 * its generated harness and the runtime). Run: gen_configure_race [seconds]
 */
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>

#include "AppSource.h"
#include "AppSource_harness.h"
#include "wf/wf.h"

static atomic_bool g_stop;
static atomic_ulong g_rejected, g_accepted;

void AppSource_user_tests(void) {}

static void *configurer(void *arg)
{
    (void)arg;
    while (!atomic_load(&g_stop)) {
        if (AppSource_harness_configure_payload_len(65535u) == WF_OK) {
            atomic_fetch_add(&g_accepted, 1u);
        } else {
            atomic_fetch_add(&g_rejected, 1u);
        }
    }
    return NULL;
}

int wf_main(int argc, char **argv)
{
    double seconds = (argc > 1) ? atof(argv[1]) : 2.0;
    unsigned long reads = 0, bad = 0;
    uint16_t worst = 0;

    if (wf_runtime_init() != WF_OK) {
        return 2;
    }
    AppSource_harness_reset();
    if (AppSource_harness_bring_up() != WF_OK) {
        printf("bring_up failed\n");
        return 2;
    }
    pthread_t th;
    pthread_create(&th, NULL, configurer, NULL);
    uint64_t end = wf_now_us() + (uint64_t)(seconds * 1e6);
    while (wf_now_us() < end) {
        for (int i = 0; i < 1000; i++) {
            uint16_t v = AppSource_get_payload_len(AppSource_harness_self());
            reads++;
            if (v > 256u) {
                bad++;
                if (v > worst) {
                    worst = v;
                }
            }
        }
    }
    atomic_store(&g_stop, true);
    pthread_join(th, NULL);
    printf("configure(payload_len=65535): rejected %lu times, accepted %lu times\n", atomic_load(&g_rejected), atomic_load(&g_accepted));
    printf("reader: %lu reads of payload_len, %lu saw a rejected value (> 256), largest %u\n", reads, bad, (unsigned)worst);
    printf("final payload_len = %u\n", (unsigned)AppSource_get_payload_len(AppSource_harness_self()));
    if (bad != 0) {
        printf("DEFECT: a value the component rejected was visible to another thread %lu times; the reference tick handler "
               "would have written up to %u bytes into Pdu.payload[256]\n", bad, (unsigned)worst);
    } else {
        printf("HELD: no rejected value observed\n");
    }
    (void)AppSource_harness_shut_down();
    wf_runtime_shutdown();
    return bad != 0 ? 1 : 0;
}
