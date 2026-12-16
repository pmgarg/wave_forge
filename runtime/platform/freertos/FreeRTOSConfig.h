/* FreeRTOS configuration for the WaveForge RTOS domain on the POSIX simulator port.
 *
 * Static allocation only: the kernel is built without a heap (no heap_x.c is
 * linked). Every task, semaphore and queue lives in caller-provided storage.
 * Note: the simulator *port* (third-party port.c) itself calls malloc for its
 * per-thread bookkeeping when a task is created; that is host emulation, not
 * the kernel and not the WaveForge runtime, and it does not exist on a target. */
#ifndef FREERTOS_CONFIG_H
#define FREERTOS_CONFIG_H

/* ---- memory ------------------------------------------------------------- */
#define configSUPPORT_STATIC_ALLOCATION 1
#define configSUPPORT_DYNAMIC_ALLOCATION 0
#define configKERNEL_PROVIDED_STATIC_MEMORY 0   /* wf_main_freertos.c provides the idle task memory */
#define configAPPLICATION_ALLOCATED_HEAP 0

/* ---- scheduler ------------------------------------------------------------ */
#define configUSE_PREEMPTION 1
#define configUSE_TIME_SLICING 1
#define configUSE_PORT_OPTIMISED_TASK_SELECTION 0
#define configUSE_TICKLESS_IDLE 0
#define configIDLE_SHOULD_YIELD 1
#define configMAX_PRIORITIES 32
#define configMAX_TASK_NAME_LEN 16
#define configNUMBER_OF_CORES 1

/* The simulator's tick is a host thread that sleeps one period and then signals the
 * running task, so real ticks are somewhat longer than nominal. The runtime never
 * derives time from the tick count (it reads the host monotonic clock); ticks only
 * bound how late a sleeping context wakes up. 10 kHz keeps that below a few hundred
 * microseconds, which a 1 ms model timer needs. Override with -DWF_SIM_TICK_HZ=n. */
#ifndef WF_SIM_TICK_HZ
#define WF_SIM_TICK_HZ 10000
#endif
#define configTICK_RATE_HZ ((TickType_t)WF_SIM_TICK_HZ)
#define configTICK_TYPE_WIDTH_IN_BITS TICK_TYPE_WIDTH_64_BITS

/* The port runs every task on its own host thread with a host-sized stack; the
 * buffer passed to xTaskCreateStatic only has to hold the port's thread record. */
#define configMINIMAL_STACK_SIZE ((configSTACK_DEPTH_TYPE)1024)
#define configSTACK_DEPTH_TYPE uint32_t

/* ---- features --------------------------------------------------------------- */
#define configUSE_MUTEXES 1
#define configUSE_RECURSIVE_MUTEXES 0
#define configUSE_COUNTING_SEMAPHORES 1
#define configUSE_TASK_NOTIFICATIONS 1
#define configTASK_NOTIFICATION_ARRAY_ENTRIES 1
#define configUSE_QUEUE_SETS 0
#define configQUEUE_REGISTRY_SIZE 0
#define configNUM_THREAD_LOCAL_STORAGE_POINTERS 2
#define configUSE_TIMERS 0
#define configUSE_CO_ROUTINES 0
#define configUSE_NEWLIB_REENTRANT 0
#define configUSE_POSIX_ERRNO 0
#define configENABLE_BACKWARD_COMPATIBILITY 0
#define configUSE_TRACE_FACILITY 0
#define configGENERATE_RUN_TIME_STATS 0
#define configUSE_STATS_FORMATTING_FUNCTIONS 0

/* ---- hooks -------------------------------------------------------------------- */
#define configUSE_IDLE_HOOK 1            /* sleeps the host thread until the next tick */
#define configUSE_TICK_HOOK 0
#define configUSE_MALLOC_FAILED_HOOK 0
#define configCHECK_FOR_STACK_OVERFLOW 0 /* host stacks; see above */
#define configUSE_DAEMON_TASK_STARTUP_HOOK 0

/* ---- optional API ---------------------------------------------------------------- */
#define INCLUDE_vTaskDelete 1
#define INCLUDE_vTaskDelay 1
#define INCLUDE_xTaskDelayUntil 0
#define INCLUDE_vTaskSuspend 1           /* portMAX_DELAY blocks indefinitely */
#define INCLUDE_vTaskPrioritySet 0
#define INCLUDE_uxTaskPriorityGet 0
#define INCLUDE_xTaskGetSchedulerState 1
#define INCLUDE_xTaskGetCurrentTaskHandle 1
#define INCLUDE_xTaskGetIdleTaskHandle 0
#define INCLUDE_eTaskGetState 0
#define INCLUDE_uxTaskGetStackHighWaterMark 0
#define INCLUDE_xTaskAbortDelay 0
#define INCLUDE_xTaskResumeFromISR 0

/* ---- assertions ------------------------------------------------------------------- */
#ifdef __cplusplus
extern "C" {
#endif
void wf_freertos_assert_failed(const char *file, int line);
#ifdef __cplusplus
}
#endif
#define configASSERT(x)                                    \
    do {                                                   \
        if (!(x)) {                                        \
            wf_freertos_assert_failed(__FILE__, __LINE__); \
        }                                                  \
    } while (0)

#endif /* FREERTOS_CONFIG_H */
