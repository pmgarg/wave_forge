/* Test fixture: the code of the field a refused command is named for (C and C++). */
#ifndef CHECKER_CODES_H
#define CHECKER_CODES_H

#include <stdint.h>
#include <string.h>

static inline uint8_t checker_field_code(const char *field)
{
    static const char *const names[] = {"level", "trim", "gain", "stamp", "taps"};

    for (uint8_t i = 0u; field != NULL && i < 5u; i++) {
        if (strcmp(field, names[i]) == 0) {
            return (uint8_t)(i + 1u);
        }
    }
    return 0xFFu;   /* not a ranged field: the driver counts a mismatch */
}

#endif /* CHECKER_CODES_H */
