/* n5 of review 04: wf_logl prints with a level and a time stamp, and the console level filters
 * what is printed (the record still goes to the log service). stdout is redirected to a file
 * for the checks, so this test runs on POSIX only. */
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

#include "wf_test.h"

static char g_path[] = "/tmp/wf_test_log_console_XXXXXX";
static int g_saved = -1;
static int g_fd = -1;

static void capture_begin(void)
{
    g_fd = mkstemp(g_path);
    CHECK(g_fd >= 0);
    fflush(stdout);
    g_saved = dup(STDOUT_FILENO);
    CHECK(dup2(g_fd, STDOUT_FILENO) == STDOUT_FILENO);
}

/* Ends the capture and returns what was printed (static buffer). */
static const char *capture_end(void)
{
    static char text[4096];
    fflush(stdout);
    CHECK(dup2(g_saved, STDOUT_FILENO) == STDOUT_FILENO);
    (void)close(g_saved);
    ssize_t n = pread(g_fd, text, sizeof(text) - 1u, 0);
    text[n > 0 ? n : 0] = '\0';
    (void)close(g_fd);
    (void)unlink(g_path);
    return text;
}

static void test_level_and_time_stamp(void)
{
    wf_logsvc_reset();
    uint16_t before = wf_log_get_level();
    capture_begin();
    wf_log_set_level(WF_LOG_ADMINISTRATIVE_EVENT);
    CHECK_ST(wf_logl(WF_LOG_ADMINISTRATIVE_EVENT, "n5.producer", "shown %d", 1), WF_OK);
    CHECK_ST(wf_logl(WF_LOG_STATISTIC_REPORT, "n5.producer", "kept but not printed"), WF_OK);
    wf_log_set_level(0u);
    CHECK_ST(wf_logl(WF_LOG_SECURITY_ALARM, "n5.producer", "silenced"), WF_OK);
    wf_log_set_level(before);
    const char *out = capture_end();

    /* "[<seconds>.<6 digits>] [ADMINISTRATIVE_EVENT] n5.producer: shown 1" */
    const char *line = strstr(out, "] [ADMINISTRATIVE_EVENT] n5.producer: shown 1");
    CHECK(line != NULL);
    if (line != NULL) {
        const char *open = line;
        while (open > out && open[-1] != '\n' && *open != '[') {
            open--;
        }
        CHECK(*open == '[');
        const char *dot = strchr(open, '.');
        CHECK(dot != NULL && dot < line);
        if (dot != NULL && dot < line) {
            CHECK(line - dot - 1 == 6); /* microseconds, zero padded */
            for (const char *c = open + 1; c < line; c++) {
                CHECK(c == dot || (*c >= '0' && *c <= '9'));
            }
        }
    }
    CHECK(strstr(out, "kept but not printed") == NULL);
    CHECK(strstr(out, "silenced") == NULL);
    /* filtered from the console, not from the log */
    CHECK_EQ(wf_logsvc_count_level(WF_LOG_STATISTIC_REPORT), 1);
    CHECK_EQ(wf_logsvc_count_level(WF_LOG_SECURITY_ALARM), 1);
    wf_logsvc_reset();
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    CHECK_ST(wf_runtime_init(), WF_OK);
    RUN(test_level_and_time_stamp);
    wf_runtime_shutdown();
    return wf_test_finish("test_log_console");
}
