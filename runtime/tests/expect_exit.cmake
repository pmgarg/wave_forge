# Runs EXE and requires the exit code EXPECT: cmake -DEXE=<path> -DEXPECT=<n> -P expect_exit.cmake
execute_process(COMMAND ${EXE} RESULT_VARIABLE rc)
if(NOT "${rc}" STREQUAL "${EXPECT}")
    message(FATAL_ERROR "${EXE} exited with '${rc}', expected ${EXPECT}")
endif()
