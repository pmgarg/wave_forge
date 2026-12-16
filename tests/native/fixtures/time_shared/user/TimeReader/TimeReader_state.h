/* Test fixture (WINNF-TIME2): state of the TimeReader component. */
#ifndef TIMEREADER_STATE_H
#define TIMEREADER_STATE_H

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint32_t checked, bad;
    bool finished;
} TimeReader_state;

#endif /* TIMEREADER_STATE_H */
