#ifndef DST_STATE_H
#define DST_STATE_H
#include <stdbool.h>
#include <stdint.h>
#include <pthread.h>
typedef struct {
    pthread_t own_thread;     /* thread of context `rx`, learnt in the timer hook */
    bool own_known;
    uint32_t foreign_calls;
    uint32_t own_calls;
} Dst_state;
#endif
