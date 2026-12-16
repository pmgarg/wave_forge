#ifndef SRC_STATE_H
#define SRC_STATE_H
#include <stdint.h>
typedef struct { uint32_t ticks; uint32_t seq; uint32_t rc[4][4]; } Src_state;
#endif
