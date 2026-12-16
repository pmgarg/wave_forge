#ifndef SRC_STATE_H
#define SRC_STATE_H
#include <stdbool.h>
#include <stdint.h>
typedef struct {
    uint32_t rounds;
    bool started;
} Src_state;
#endif
