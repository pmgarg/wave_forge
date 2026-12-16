/* Termination signals (review item R12).
 *
 * wf_runtime_init() catches SIGINT and SIGTERM so that a program can stop in order. A
 * program that does not look at the request (it is not in wf_app_wait, or it hangs) must
 * still be stoppable without SIGKILL: a further signal, one second or more after the first,
 * ends the process with the default action. Signals closer together count as one request.
 *
 * The same source is both programs:
 *   test_signal                  the checks; the signalled program is a forked copy of itself
 *   test_signal <child-exe>      the checks; the signalled program is child-exe, started as below
 *   <exe> deaf <fd>              wf_runtime_init, one byte to <fd>, then never looks at the request
 *   <exe> polite <fd>            wf_runtime_init, one byte to <fd>, wf_app_wait, returns 0
 * The child-exe can be the FreeRTOS-simulator build of this file ("test_signal_freertos"). */
#define _GNU_SOURCE
#include <errno.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>

#include "wf_test.h"

static wf_app g_app;

static int child_main(const char *role, const char *fd_text)
{
    int fd = atoi(fd_text);
    if (wf_runtime_init() != WF_OK) {
        return 3;
    }
    char byte = 'r';
    while (write(fd, &byte, 1) < 0 && errno == EINTR) {
    }
    if (strcmp(role, "polite") == 0) {
        (void)wf_app_wait(&g_app, 0u);
        return (wf_app_wait_reason() == WF_WAIT_SIGNAL) ? 0 : 4;
    }
    for (;;) {
        wf_sleep_us(10000u); /* never asks whether it should stop */
    }
}

static const char *g_child;

/* Starts the child and returns once its signal handling is installed. */
static pid_t start_child(const char *role)
{
    int fds[2];
    if (pipe(fds) != 0) {
        return -1;
    }
    char fd_text[16];
    (void)snprintf(fd_text, sizeof(fd_text), "%d", fds[1]);
    pid_t pid = fork();
    if (pid == 0) {
        (void)close(fds[0]);
        if (g_child == NULL) {
            _exit(child_main(role, fd_text)); /* no exec: also works under a user-mode emulator */
        }
        execl(g_child, g_child, role, fd_text, (char *)NULL);
        _exit(127);
    }
    (void)close(fds[1]);
    char byte = 0;
    ssize_t n;
    while ((n = read(fds[0], &byte, 1)) < 0 && errno == EINTR) {
    }
    (void)close(fds[0]);
    if (pid > 0 && n != 1) {
        (void)kill(pid, SIGKILL);
        (void)waitpid(pid, NULL, 0);
        return -1;
    }
    return pid;
}

/* Exit status, 1000 + signal number when a signal ended it, -1 when it had to be killed. */
static int wait_exit(pid_t pid, uint64_t timeout_us)
{
    uint64_t until = wf_now_us() + timeout_us;
    int status = 0;
    for (;;) {
        pid_t r = waitpid(pid, &status, WNOHANG);
        if (r == pid) {
            return WIFEXITED(status) ? WEXITSTATUS(status) : 1000 + (WIFSIGNALED(status) ? WTERMSIG(status) : 0);
        }
        if (r < 0 || wf_now_us() > until) {
            (void)kill(pid, SIGKILL);
            (void)waitpid(pid, &status, 0);
            return -1;
        }
        wf_sleep_us(2000u);
    }
}

static bool alive_after(pid_t pid, uint64_t us)
{
    int status = 0;
    wf_sleep_us(us);
    return waitpid(pid, &status, WNOHANG) == 0;
}

static void test_polite_program_stops_on_first_signal(void)
{
    pid_t pid = start_child("polite");
    CHECK(pid > 0);
    if (pid <= 0) {
        return;
    }
    CHECK_EQ(kill(pid, SIGTERM), 0);
    CHECK_EQ(kill(pid, SIGTERM), 0); /* what `timeout` does: the process, then its group */
    CHECK_EQ(wait_exit(pid, 10000000u), 0);
}

static void deaf_program(int first, int second)
{
    pid_t pid = start_child("deaf");
    CHECK(pid > 0);
    if (pid <= 0) {
        return;
    }
    CHECK_EQ(kill(pid, first), 0);
    CHECK(alive_after(pid, 150000u));  /* the first one is only a request */
    CHECK_EQ(kill(pid, second), 0);
    CHECK(alive_after(pid, 150000u));  /* within a second: the same request */
    wf_sleep_us(1200000u);
    CHECK_EQ(kill(pid, second), 0);    /* later: the program did not stop, end it */
    CHECK_EQ(wait_exit(pid, 10000000u), 1000 + second);
}

static void test_deaf_program_ends_on_later_sigterm(void) { deaf_program(SIGTERM, SIGTERM); }
static void test_deaf_program_ends_on_later_sigint(void) { deaf_program(SIGINT, SIGINT); }
static void test_deaf_program_mixed_signals(void) { deaf_program(SIGINT, SIGTERM); }

/* WP-B: SIGQUIT (SCA167, SCA314) stops in order like SIGTERM, and a later one ends a deaf program. */
static void test_polite_program_stops_on_sigquit(void)
{
    pid_t pid = start_child("polite");
    CHECK(pid > 0);
    if (pid <= 0) {
        return;
    }
    CHECK_EQ(kill(pid, SIGQUIT), 0);
    CHECK_EQ(wait_exit(pid, 10000000u), 0);
}
static void test_deaf_program_ends_on_later_sigquit(void)
{
    struct rlimit no_core = { 0, 0 };   /* the default action of SIGQUIT would write a core file */
    (void)setrlimit(RLIMIT_CORE, &no_core);
    deaf_program(SIGQUIT, SIGQUIT);
}

int wf_main(int argc, char **argv)
{
    if (argc == 3 && (strcmp(argv[1], "deaf") == 0 || strcmp(argv[1], "polite") == 0)) {
        return child_main(argv[1], argv[2]);
    }
    g_child = (argc >= 2) ? argv[1] : NULL;
    CHECK_ST(wf_runtime_init(), WF_OK);
    RUN(test_polite_program_stops_on_first_signal);
    RUN(test_deaf_program_ends_on_later_sigterm);
    RUN(test_deaf_program_ends_on_later_sigint);
    RUN(test_deaf_program_mixed_signals);
    RUN(test_polite_program_stops_on_sigquit);
    RUN(test_deaf_program_ends_on_later_sigquit);
    wf_log("test_signal: %d checks, %d failures", wf_test_checks, wf_test_failures);
    wf_runtime_shutdown();
    return (wf_test_failures == 0) ? 0 : 2;
}
