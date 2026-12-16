#ifndef DST_STATE_H
#define DST_STATE_H
#include <stdint.h>
typedef struct { uint32_t seen, last, gaps; } Dst_state;
#endif
