# WaveForge runtime.
#
# Usable standalone (cmake -S runtime -B build) and with add_subdirectory() from a
# generated project. Targets:
#
#   wf_runtime                 OS-neutral core + host transports (static library)
#   wf_osal_posix              POSIX/Linux OS abstraction, without main()
#   wf_platform_posix          wf_osal_posix + main() that calls wf_main()
#   wf_platform_freertos_sim   FreeRTOS kernel (POSIX simulator port) + OS abstraction +
#                              main() that runs wf_main() in a start-up task
#                              (only when third_party/freertos has been fetched)
#   wf_heap_guard              allocator wrappers and the -Wl,--wrap options (INTERFACE)
#
# An executable links wf_runtime and exactly one wf_platform_* target and defines
# wf_main(). The same wf_runtime library serves both platforms, so one project can
# build Linux and RTOS-simulator processes side by side.
#
# Options:
#   WF_SANITIZE=address|thread|undefined   (address also enables undefined)
#   WF_PLATFORM=posix|freertos_sim         platform used by this directory's own tests
#   WF_BUILD_TESTS=ON|OFF                  default ON when built standalone
cmake_minimum_required(VERSION 3.16)

if(CMAKE_SOURCE_DIR STREQUAL CMAKE_CURRENT_SOURCE_DIR)
    set(WF_RUNTIME_STANDALONE ON)
    if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
        set(CMAKE_BUILD_TYPE RelWithDebInfo CACHE STRING "Build type")
    endif()
else()
    set(WF_RUNTIME_STANDALONE OFF)
endif()

project(wf_runtime_project C)

set(WF_SANITIZE "" CACHE STRING "Sanitizer: address, thread or undefined")
set(WF_PLATFORM "posix" CACHE STRING "Platform for the runtime's own tests: posix or freertos_sim")
option(WF_BUILD_TESTS "Build the runtime tests" ${WF_RUNTIME_STANDALONE})
set(WF_FREERTOS_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../third_party/freertos" CACHE PATH "FreeRTOS-Kernel checkout")

set(WF_WARNINGS -Wall -Wextra -Wpedantic -Wshadow -Wconversion)

set(WF_SANITIZE_FLAGS "")
if(WF_SANITIZE STREQUAL "address")
    set(WF_SANITIZE_FLAGS -fsanitize=address,undefined -fno-sanitize-recover=undefined -fno-omit-frame-pointer)
elseif(WF_SANITIZE STREQUAL "thread")
    set(WF_SANITIZE_FLAGS -fsanitize=thread -fno-omit-frame-pointer)
elseif(WF_SANITIZE STREQUAL "undefined")
    set(WF_SANITIZE_FLAGS -fsanitize=undefined -fno-sanitize-recover=undefined -fno-omit-frame-pointer)
elseif(NOT WF_SANITIZE STREQUAL "")
    message(FATAL_ERROR "WF_SANITIZE must be address, thread or undefined (got '${WF_SANITIZE}')")
endif()

find_package(Threads REQUIRED)

# Private build settings shared by every first-party runtime target.
function(wf_runtime_private_settings target)
    set_target_properties(${target} PROPERTIES C_STANDARD 11 C_STANDARD_REQUIRED ON C_EXTENSIONS OFF
                                               POSITION_INDEPENDENT_CODE ON)
    target_compile_options(${target} PRIVATE ${WF_WARNINGS} ${WF_SANITIZE_FLAGS})
endfunction()

# ---- core + transports -------------------------------------------------------
add_library(wf_runtime STATIC
    src/wf_core.c
    src/wf_pool.c
    src/wf_context.c
    src/wf_mq.c
    src/wf_conn.c
    src/wf_ingress.c
    src/wf_app.c
    src/wf_heap.c
    src/wf_time.c
    src/wf_time_sync.c   # WINNF-TIME2: offset/rate estimation, drift simulation, ns frame stamps
    src/wf_event.c
    src/wf_logsvc.c
    src/wf_ctl.c   # WP-F: control plane between CPU domains
    src/wf_liveness.c   # FIX-RT R20: peer liveness of remote links
    transports/wf_transport_util.c
    transports/wf_shm_ring.c
    transports/wf_time_shm.c   # WINNF-TIME2: time table shared between the processes of a deployment
    transports/wf_unix_socket.c)
wf_runtime_private_settings(wf_runtime)
target_include_directories(wf_runtime PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)
target_include_directories(wf_runtime PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src)
# Sanitizer flags reach everything that links the runtime, so a project only sets WF_SANITIZE.
target_compile_options(wf_runtime INTERFACE ${WF_SANITIZE_FLAGS})
target_link_options(wf_runtime INTERFACE ${WF_SANITIZE_FLAGS})
# shm_open lives in librt on older C libraries; libatomic backs 64-bit atomics on some 32-bit targets.
include(CheckLibraryExists)
check_library_exists(rt shm_open "" WF_HAVE_LIBRT)
if(WF_HAVE_LIBRT)
    target_link_libraries(wf_runtime INTERFACE rt)
endif()

# ---- POSIX platform ----------------------------------------------------------
# Object libraries wrapped in INTERFACE targets: the objects are always linked, so the
# order of wf_runtime and the platform on the link line does not matter.
add_library(wf_osal_posix_obj OBJECT platform/posix/wf_osal_posix.c)
wf_runtime_private_settings(wf_osal_posix_obj)
target_include_directories(wf_osal_posix_obj PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/include)

add_library(wf_osal_posix INTERFACE)
target_sources(wf_osal_posix INTERFACE $<TARGET_OBJECTS:wf_osal_posix_obj>)
target_link_libraries(wf_osal_posix INTERFACE wf_runtime Threads::Threads)

add_library(wf_main_posix_obj OBJECT platform/posix/wf_main_posix.c)
wf_runtime_private_settings(wf_main_posix_obj)
target_include_directories(wf_main_posix_obj PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/include)

add_library(wf_platform_posix INTERFACE)
target_sources(wf_platform_posix INTERFACE $<TARGET_OBJECTS:wf_main_posix_obj>)
target_link_libraries(wf_platform_posix INTERFACE wf_osal_posix)

# ---- FreeRTOS POSIX-simulator platform ----------------------------------------
set(WF_HAVE_FREERTOS OFF)
if(EXISTS "${WF_FREERTOS_DIR}/tasks.c" AND EXISTS "${WF_FREERTOS_DIR}/portable/ThirdParty/GCC/Posix/port.c")
    set(WF_HAVE_FREERTOS ON)
    set(WF_FREERTOS_PORT "${WF_FREERTOS_DIR}/portable/ThirdParty/GCC/Posix")

    # Third-party code: built as it is, warnings off, no sanitizers.
    add_library(wf_freertos_kernel STATIC
        ${WF_FREERTOS_DIR}/tasks.c
        ${WF_FREERTOS_DIR}/queue.c
        ${WF_FREERTOS_DIR}/list.c
        ${WF_FREERTOS_PORT}/port.c
        ${WF_FREERTOS_PORT}/utils/wait_for_event.c)
    set_target_properties(wf_freertos_kernel PROPERTIES C_STANDARD 11 C_EXTENSIONS ON POSITION_INDEPENDENT_CODE ON)
    target_compile_options(wf_freertos_kernel PRIVATE -w)
    target_compile_definitions(wf_freertos_kernel PRIVATE _GNU_SOURCE)
    target_include_directories(wf_freertos_kernel PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}/platform/freertos
        ${WF_FREERTOS_DIR}/include
        ${WF_FREERTOS_PORT}
        ${WF_FREERTOS_PORT}/utils)
    target_link_libraries(wf_freertos_kernel PUBLIC Threads::Threads)

    add_library(wf_platform_freertos_sim_obj OBJECT
        platform/freertos/wf_osal_freertos.c
        platform/freertos/wf_main_freertos.c)
    wf_runtime_private_settings(wf_platform_freertos_sim_obj)
    target_compile_definitions(wf_platform_freertos_sim_obj PRIVATE WF_FREERTOS_POSIX_SIM=1)
    target_include_directories(wf_platform_freertos_sim_obj PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/include)
    target_include_directories(wf_platform_freertos_sim_obj SYSTEM PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/platform/freertos
        ${WF_FREERTOS_DIR}/include
        ${WF_FREERTOS_PORT}
        ${WF_FREERTOS_PORT}/utils)

    add_library(wf_platform_freertos_sim INTERFACE)
    target_sources(wf_platform_freertos_sim INTERFACE $<TARGET_OBJECTS:wf_platform_freertos_sim_obj>)
    target_link_libraries(wf_platform_freertos_sim INTERFACE wf_runtime wf_freertos_kernel Threads::Threads)
elseif(WF_FREERTOS_DIR STREQUAL "")
    # DEMO-AUDIT: a deployment without an RTOS domain sets no kernel; say so instead of "not found in ;".
    message(STATUS "WaveForge runtime: no FreeRTOS kernel needed by this deployment")
else()
    message(STATUS "WaveForge runtime: FreeRTOS kernel not found in ${WF_FREERTOS_DIR}; "
                   "run third_party/fetch_freertos.sh to enable wf_platform_freertos_sim")
endif()

# ---- BAREMETAL hook: bare-metal executive, host build ---------------------------
# wf_platform_baremetal_sim: the run-to-completion superloop of runtime/platform/baremetal
# with its host port (POSIX monotonic clock as tick source, one thread). The target build of
# the same OSAL needs no CMake target: `wf build` compile-checks it with the domain tool chain.
add_library(wf_platform_baremetal_sim_obj OBJECT
    platform/baremetal/wf_osal_baremetal.c
    platform/baremetal/wf_bm_port_host.c
    platform/baremetal/wf_main_baremetal.c)
wf_runtime_private_settings(wf_platform_baremetal_sim_obj)
target_compile_definitions(wf_platform_baremetal_sim_obj PRIVATE WF_BM_HOST=1)
target_include_directories(wf_platform_baremetal_sim_obj PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/include
                                                                  ${CMAKE_CURRENT_SOURCE_DIR}/platform/baremetal)
add_library(wf_platform_baremetal_sim INTERFACE)
target_sources(wf_platform_baremetal_sim INTERFACE $<TARGET_OBJECTS:wf_platform_baremetal_sim_obj>)
target_include_directories(wf_platform_baremetal_sim INTERFACE ${CMAKE_CURRENT_SOURCE_DIR}/platform/baremetal)
target_link_libraries(wf_platform_baremetal_sim INTERFACE wf_runtime)
# ---- end BAREMETAL hook ----

# ---- heap guard --------------------------------------------------------------
add_library(wf_heap_guard INTERFACE)
target_sources(wf_heap_guard INTERFACE ${CMAKE_CURRENT_SOURCE_DIR}/src/wf_heap_guard.c)
target_link_options(wf_heap_guard INTERFACE
    -Wl,--wrap=malloc -Wl,--wrap=calloc -Wl,--wrap=realloc -Wl,--wrap=free
    -Wl,--wrap=aligned_alloc -Wl,--wrap=posix_memalign)
target_link_libraries(wf_heap_guard INTERFACE wf_runtime)

# ---- PMR hook (REQ-07): heap guard for C++ -----------------------------------------
# wf_heap_guard_cxx: replacement global operator new/delete that allocate through the
# wrapped malloc, so C++ heap use (including from inside libstdc++) is counted. Only for
# projects that enable CXX; generated projects with C++ components link it in strict builds.
add_library(wf_heap_guard_cxx INTERFACE)
target_sources(wf_heap_guard_cxx INTERFACE ${CMAKE_CURRENT_SOURCE_DIR}/src/wf_heap_guard_cxx.cpp)
target_link_libraries(wf_heap_guard_cxx INTERFACE wf_heap_guard)
# ---- end PMR hook ----

# ---- tests -------------------------------------------------------------------
if(WF_BUILD_TESTS)
    enable_testing()
    add_subdirectory(tests)
endif()
