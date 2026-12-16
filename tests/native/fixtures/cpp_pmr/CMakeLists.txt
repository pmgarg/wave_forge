# Test project for wf/wf_pmr.hpp and the C++ heap guard (REQ-07); built by tests/native/test_cpp_pmr.py.
#   cmake -S tests/native/fixtures/cpp_pmr -B build -DWF_RUNTIME_DIR=<waveforge>/runtime
cmake_minimum_required(VERSION 3.16)
project(wf_cpp_pmr_probe LANGUAGES C CXX)

set(WF_FREERTOS_DIR "" CACHE PATH "not used here" FORCE)
add_subdirectory("${WF_RUNTIME_DIR}" "${CMAKE_CURRENT_BINARY_DIR}/wf_runtime")

set(PROBE_FLAGS "$<$<COMPILE_LANGUAGE:CXX>:-std=c++17;-O2;-Wall;-Wextra;-Wpedantic;-Werror;-fno-rtti>")

# As C++ components are built: no exceptions (exhaustion -> handler -> abort).
add_executable(probe_noexc probe.cpp)
target_compile_options(probe_noexc PRIVATE ${PROBE_FLAGS} $<$<COMPILE_LANGUAGE:CXX>:-fno-exceptions>)
target_link_libraries(probe_noexc PRIVATE wf_runtime wf_osal_posix)

# With exceptions: exhaustion throws std::bad_alloc.
add_executable(probe_exc probe.cpp)
target_compile_options(probe_exc PRIVATE ${PROBE_FLAGS})
target_link_libraries(probe_exc PRIVATE wf_runtime wf_osal_posix)

# Full heap guard of a strict build with C++ components: malloc wrappers + operator new/delete.
add_executable(probe_guard probe.cpp)
target_compile_options(probe_guard PRIVATE ${PROBE_FLAGS} $<$<COMPILE_LANGUAGE:CXX>:-fno-exceptions>)
target_link_libraries(probe_guard PRIVATE wf_heap_guard_cxx wf_runtime wf_osal_posix)

# The malloc wrappers alone (what a strict build had before REQ-07): blind to operator new.
add_executable(probe_wrap_only probe.cpp)
target_compile_options(probe_wrap_only PRIVATE ${PROBE_FLAGS} $<$<COMPILE_LANGUAGE:CXX>:-fno-exceptions>)
target_link_libraries(probe_wrap_only PRIVATE wf_heap_guard wf_runtime wf_osal_posix)

# Thread sanitizer: a shared arena (wf_osal_lock) used by two threads at once.
include(CheckCXXSourceCompiles)
set(CMAKE_REQUIRED_FLAGS -fsanitize=thread)
set(CMAKE_REQUIRED_LINK_OPTIONS -fsanitize=thread)
check_cxx_source_compiles("int main() { return 0; }" WF_PROBE_HAVE_TSAN)
unset(CMAKE_REQUIRED_FLAGS)
unset(CMAKE_REQUIRED_LINK_OPTIONS)
if(WF_PROBE_HAVE_TSAN)
  add_executable(probe_tsan probe.cpp)
  target_compile_options(probe_tsan PRIVATE ${PROBE_FLAGS} $<$<COMPILE_LANGUAGE:CXX>:-fno-exceptions> -fsanitize=thread -g)
  target_link_options(probe_tsan PRIVATE -fsanitize=thread)
  target_link_libraries(probe_tsan PRIVATE wf_runtime wf_osal_posix)
endif()
