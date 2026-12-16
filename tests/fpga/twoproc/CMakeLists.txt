# Two-process test of the Verilated FPGA process (tests/fpga): builds wf_<process> from a
# generated output tree and a small C program that plays the CPU side.
#
#   cmake -S tests/fpga/twoproc -B <build> -DWF_OUT=<generated out dir> -DWF_USER_DIR=<user dir> \
#         -DWF_RUNTIME_DIR=<waveforge>/runtime [-DWF_STANDIN=ON]
#
# WF_STANDIN=ON replaces the runtime library by wf_standin_runtime.c (same header, private
# shared-memory ring) so the bridge can be tested before the runtime is ready. The project is
# C only on purpose: the generated fpga/sim/CMakeLists.txt has to enable C++ itself, as it does
# under the native generator's top-level CMakeLists.txt.
cmake_minimum_required(VERSION 3.16)
project(wf_fpga_twoproc LANGUAGES C)

option(WF_STANDIN "Use the test stand-in instead of the runtime library" OFF)
if(NOT DEFINED WF_OUT OR NOT DEFINED WF_RUNTIME_DIR OR NOT DEFINED WF_USER_DIR)
  message(FATAL_ERROR "Set WF_OUT, WF_USER_DIR and WF_RUNTIME_DIR")
endif()

if(WF_STANDIN)
  add_library(wf_runtime STATIC wf_standin_runtime.c)
  target_include_directories(wf_runtime PUBLIC "${WF_RUNTIME_DIR}/include")
  target_compile_options(wf_runtime PRIVATE -std=c11 -Wall -Wextra)
  target_link_libraries(wf_runtime PUBLIC rt)
else()
  add_subdirectory("${WF_RUNTIME_DIR}" "${CMAKE_CURRENT_BINARY_DIR}/wf_runtime")
endif()

add_subdirectory("${WF_OUT}/gen/fpga/sim" "${CMAKE_CURRENT_BINARY_DIR}/fpga_sim")

add_executable(cpu_side cpu_side.c)
target_compile_options(cpu_side PRIVATE -std=c11 -Wall -Wextra -Werror)
target_include_directories(cpu_side PRIVATE "${WF_RUNTIME_DIR}/include")
target_link_libraries(cpu_side PRIVATE wf_runtime)
target_compile_definitions(cpu_side PRIVATE WF_TEST_OWN_MAIN=1)
if(TARGET wf_osal_posix)
  target_link_libraries(cpu_side PRIVATE wf_osal_posix)      # OS layer of the real runtime, without main()
endif()
