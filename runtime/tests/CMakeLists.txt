# Runtime tests. Every test is an executable that defines wf_main() and gets main()
# from a platform target, exactly like a generated process.
#
# Portable tests use only the wf API, so the same source also runs as FreeRTOS tasks on
# the POSIX simulator ("<name>_freertos") when the kernel has been fetched.

set(WF_TEST_TIMEOUT 180)

# Transport names carry WF_RUN_ID. Two builds of this suite may run at the same time on one
# host (they share /dev/shm and the abstract socket namespace), and since a second owner or a
# second peer of a live ring is refused, each build directory gets its own run id.
string(MD5 WF_TEST_RUN_TAG "${CMAKE_BINARY_DIR}")
string(SUBSTRING "${WF_TEST_RUN_TAG}" 0 8 WF_TEST_RUN_TAG)

function(wf_test_target target source platform)
    add_executable(${target} ${source})
    wf_runtime_private_settings(${target})
    target_link_libraries(${target} PRIVATE wf_runtime ${platform} ${ARGN})
endfunction()

function(wf_register_test name target)
    add_test(NAME ${name} COMMAND ${target} ${ARGN})
    set_tests_properties(${name} PROPERTIES TIMEOUT ${WF_TEST_TIMEOUT}
        ENVIRONMENT "WF_RUN_ID=ctest.${WF_TEST_RUN_TAG}.${name}")
endfunction()

set(WF_SIM_TESTS OFF)
if(WF_HAVE_FREERTOS AND WF_SANITIZE STREQUAL "")
    set(WF_SIM_TESTS ON)   # the simulator port is third-party code; it is not run under sanitizers
endif()

# name, timing-sensitive?
set(WF_PORTABLE_TESTS test_pool test_context test_conn test_ingress test_app test_sca test_review02_local)
# WINNF-TIME: the time service and one-shot / absolute timers (timing-sensitive).
list(APPEND WF_PORTABLE_TESTS test_time)
list(APPEND WF_PORTABLE_TESTS test_events)   # WP-B: event channels and log service
list(APPEND WF_PORTABLE_TESTS test_ctl)   # WP-F: control-message codec, agent, link
list(APPEND WF_PORTABLE_TESTS test_loan_tag)   # FIX-RT R14: stale loan handles are refused
list(APPEND WF_PORTABLE_TESTS test_component_stop)   # STOP-BUG: failed stops, release after one (was never built)
list(APPEND WF_PORTABLE_TESTS test_conn_retarget)   # FIX-SCA S-08: connections made at run time
list(APPEND WF_PORTABLE_TESTS test_remote_lock)   # FIX-RT R15: REMOTE encode and send outside the short lock
list(APPEND WF_PORTABLE_TESTS test_log_lock)   # FIX-RT R15: wf_log formats outside the console lock
set(WF_TIMING_TESTS test_context test_conn)
list(APPEND WF_TIMING_TESTS test_time)   # WINNF-TIME
list(APPEND WF_TIMING_TESTS test_remote_lock)   # FIX-RT R15: measures lock hold times
list(APPEND WF_TIMING_TESTS test_log_lock)   # FIX-RT R15: measures lock hold times; redirects stdout
# WINNF-TIME2: nanosecond send stamps (frame header flag, wf_time_msg_stamp); timing-sensitive.
list(APPEND WF_PORTABLE_TESTS test_time_stamps)
list(APPEND WF_TIMING_TESTS test_time_stamps)

foreach(t IN LISTS WF_PORTABLE_TESTS)
    if(NOT EXISTS ${CMAKE_CURRENT_SOURCE_DIR}/${t}.c)
        continue()
    endif()
    if(WF_PLATFORM STREQUAL "posix")
        wf_test_target(${t} ${t}.c wf_platform_posix)
        wf_register_test(${t} ${t})
    endif()
    if(WF_SIM_TESTS)
        wf_test_target(${t}_freertos ${t}.c wf_platform_freertos_sim)
        wf_register_test(${t}_freertos ${t}_freertos)
    endif()
    if(t IN_LIST WF_TIMING_TESTS)
        foreach(n ${t} ${t}_freertos)
            if(TEST ${n})
                set_tests_properties(${n} PROPERTIES RUN_SERIAL ON)
            endif()
        endforeach()
    endif()
endforeach()

# A reported failure must turn the exit status into 1 although wf_main returns 0
# (2 would mean a failed check). Portable: both platform entry points do it.
function(wf_register_exit_test name target expect)
    add_test(NAME ${name} COMMAND ${CMAKE_COMMAND} -DEXE=$<TARGET_FILE:${target}> -DEXPECT=${expect}
                                  -P ${CMAKE_CURRENT_SOURCE_DIR}/expect_exit.cmake)
    set_tests_properties(${name} PROPERTIES TIMEOUT ${WF_TEST_TIMEOUT} ENVIRONMENT "WF_RUN_ID=ctest.${WF_TEST_RUN_TAG}.${name}")
endfunction()
if(WF_PLATFORM STREQUAL "posix")
    wf_test_target(test_verdict test_verdict.c wf_platform_posix)
    wf_register_exit_test(test_verdict test_verdict 1)
endif()
if(WF_SIM_TESTS)
    wf_test_target(test_verdict_freertos test_verdict.c wf_platform_freertos_sim)
    wf_register_exit_test(test_verdict_freertos test_verdict_freertos 1)
endif()

if(WF_PLATFORM STREQUAL "posix")
    foreach(t test_shm_ring test_unix_socket test_sca_remote test_review02_transports test_peer_liveness test_log_console)   # FIX-RT: R20 test_peer_liveness, n5 test_log_console
        if(EXISTS ${CMAKE_CURRENT_SOURCE_DIR}/${t}.c)
            wf_test_target(${t} ${t}.c wf_platform_posix)
            wf_register_test(${t} ${t})
        endif()
    endforeach()

    # WINNF-TIME2: time table shared between processes (fork), sync estimator, ns frame stamps.
    # It looks into the private table layout (runtime/src/wf_time_internal.h).
    if(EXISTS ${CMAKE_CURRENT_SOURCE_DIR}/test_time_shared.c)
        wf_test_target(test_time_shared test_time_shared.c wf_platform_posix)
        target_include_directories(test_time_shared PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/../src)
        wf_register_test(test_time_shared test_time_shared)
        set_tests_properties(test_time_shared PROPERTIES RUN_SERIAL ON)
    endif()

    # A program that ignores the first termination signal ends on a later one. The checks run
    # on Linux; the program they signal is this build and, when present, the simulator build.
    if(EXISTS ${CMAKE_CURRENT_SOURCE_DIR}/test_signal.c)
        wf_test_target(test_signal test_signal.c wf_platform_posix)
        wf_register_test(test_signal test_signal)
        if(WF_SIM_TESTS)
            wf_test_target(wf_test_signal_freertos test_signal.c wf_platform_freertos_sim)
            wf_register_test(test_signal_freertos test_signal $<TARGET_FILE:wf_test_signal_freertos>)
        endif()
    endif()

    # Linked with the allocator wrappers.
    if(EXISTS ${CMAKE_CURRENT_SOURCE_DIR}/test_heap_guard.c)
        wf_test_target(test_heap_guard test_heap_guard.c wf_platform_posix wf_heap_guard)
        wf_register_test(test_heap_guard test_heap_guard)
    endif()

    # A FreeRTOS-simulator process and a plain Linux process exchanging frames over shm_ring.
    if(WF_SIM_TESTS AND EXISTS ${CMAKE_CURRENT_SOURCE_DIR}/test_freertos_sim.c)
        wf_test_target(wf_test_freertos_node test_freertos_sim.c wf_platform_freertos_sim)
        target_compile_definitions(wf_test_freertos_node PRIVATE WF_TEST_ROLE_NODE=1)
        wf_test_target(test_freertos_sim test_freertos_sim.c wf_platform_posix)
        wf_register_test(test_freertos_sim test_freertos_sim $<TARGET_FILE:wf_test_freertos_node>)
        set_tests_properties(test_freertos_sim PROPERTIES RUN_SERIAL ON)
    endif()
endif()

# ---- BAREMETAL hook: the bare-metal executive (host build) ----
# test_baremetal: scheduler order, run-to-completion, timers, full queue, nested wait, stop.
# Portable tests that also run unchanged on the superloop get a "<name>_baremetal" build.
if(WF_SANITIZE STREQUAL "" AND TARGET wf_platform_baremetal_sim)
    wf_test_target(test_baremetal test_baremetal.c wf_platform_baremetal_sim)
    wf_register_test(test_baremetal test_baremetal)
    set_tests_properties(test_baremetal PROPERTIES RUN_SERIAL ON)
    # test_review02_local is left out: its handlers wait on a gate that wf_main opens later. With
    # one stack wf_main cannot go on while a handler waits above it, so that test needs threads.
    set(WF_BAREMETAL_PORTABLE_TESTS test_pool test_context test_conn test_ingress test_app test_sca
                                    test_time test_events test_ctl test_loan_tag
                                    test_time_stamps   # WINNF-TIME2
                                    test_conn_retarget)   # FIX-SCA S-08
    list(APPEND WF_BAREMETAL_PORTABLE_TESTS test_remote_lock test_log_lock)   # FIX-RT R15
    foreach(t IN LISTS WF_BAREMETAL_PORTABLE_TESTS)
        if(EXISTS ${CMAKE_CURRENT_SOURCE_DIR}/${t}.c)
            wf_test_target(${t}_baremetal ${t}.c wf_platform_baremetal_sim)
            wf_register_test(${t}_baremetal ${t}_baremetal)
            set_tests_properties(${t}_baremetal PROPERTIES RUN_SERIAL ON)
        endif()
    endforeach()
    # Termination signals: the checks of test_signal (POSIX build) signal the bare-metal build.
    if(TARGET test_signal)
        wf_test_target(wf_test_signal_baremetal test_signal.c wf_platform_baremetal_sim)
        wf_register_test(test_signal_baremetal test_signal $<TARGET_FILE:wf_test_signal_baremetal>)
    endif()
endif()

# FIX-RT R15: test_remote_lock checks the platform's lock behaviour, so it is told which one it
# runs on (bare metal: cooperative tasks, and it reads wf_bm_stats from wf_bm_port.h).
if(TARGET test_remote_lock_freertos)
    target_compile_definitions(test_remote_lock_freertos PRIVATE WF_TEST_FREERTOS)
endif()
if(TARGET test_remote_lock_baremetal)
    target_compile_definitions(test_remote_lock_baremetal PRIVATE WF_TEST_BAREMETAL)
endif()
if(TARGET test_log_lock_baremetal)
    target_compile_definitions(test_log_lock_baremetal PRIVATE WF_TEST_BAREMETAL)
endif()
