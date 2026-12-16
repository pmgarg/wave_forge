/* Process entry for the FreeRTOS POSIX simulator.
 *
 * main() creates one start-up task and starts the scheduler. The start-up task
 * calls the generated wf_main(); when that returns the scheduler is ended and
 * the process exits with wf_main's return value. */
#define _GNU_SOURCE
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "FreeRTOS.h"
#include "task.h"

#include "wf/wf_osal.h"

#define WF_MAIN_STACK_WORDS 8192u /* 64 KiB of storage; the simulator port runs the task on a host stack */

static StaticTask_t g_main_tcb;
static StackType_t g_main_stack[WF_MAIN_STACK_WORDS];
static StaticTask_t g_idle_tcb;
static StackType_t g_idle_stack[configMINIMAL_STACK_SIZE];

static int g_argc;
static char **g_argv;
static volatile int g_exit_code = 1;

static void main_task(void *arg)
{
    (void)arg;
    g_exit_code = wf_exit_code(wf_main(g_argc, g_argv));
    vTaskEndScheduler(); /* hands control back to main(); does not return on this port */
    for (;;) {
        vTaskSuspend(NULL);
    }
}

int main(int argc, char **argv)
{
    g_argc = argc;
    g_argv = argv;
    if (wf_osal_init() != WF_OK) {
        return 1;
    }
    if (xTaskCreateStatic(main_task, "wf_main", WF_MAIN_STACK_WORDS, NULL, configMAX_PRIORITIES - 1, g_main_stack,
                          &g_main_tcb) == NULL) {
        return 1;
    }
    vTaskStartScheduler(); /* returns after vTaskEndScheduler() */
    return g_exit_code;
}

/* ---- kernel callbacks ----------------------------------------------------------- */

void vApplicationGetIdleTaskMemory(StaticTask_t **tcb, StackType_t **stack, configSTACK_DEPTH_TYPE *stack_words)
{
    *tcb = &g_idle_tcb;
    *stack = g_idle_stack;
    *stack_words = configMINIMAL_STACK_SIZE;
}

/* Nothing is ready: give the host CPU away until the next tick signal interrupts the
 * sleep. This is the one place a simulator task may sit in a host call, because the
 * idle task holds no lock and the tick wakes it. */
void vApplicationIdleHook(void)
{
    struct timespec ts = { .tv_sec = 0, .tv_nsec = 1000000000L / (long)configTICK_RATE_HZ };
    (void)nanosleep(&ts, NULL);
}

void wf_freertos_assert_failed(const char *file, int line)
{
    static const char head[] = "FreeRTOS assertion failed: ";
    char num[16];
    int n = 0;
    unsigned v = (line > 0) ? (unsigned)line : 0u;
    do {
        num[n++] = (char)('0' + (v % 10u));
        v /= 10u;
    } while (v != 0u && n < (int)sizeof(num));
    (void)!write(STDERR_FILENO, head, sizeof(head) - 1u);
    (void)!write(STDERR_FILENO, file, strlen(file));
    (void)!write(STDERR_FILENO, ":", 1u);
    while (n > 0) {
        (void)!write(STDERR_FILENO, &num[--n], 1u);
    }
    (void)!write(STDERR_FILENO, "\n", 1u);
    abort();
}
