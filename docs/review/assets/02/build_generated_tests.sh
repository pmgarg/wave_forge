#!/bin/sh
# Review 02: builds the reproduction programs that need a generated tree.
#   build_generated_tests.sh <generated dir (contains gen/)> <user dir> <runtime dir> <build dir>
# Generates nothing and changes nothing outside <build dir>.
set -e
GEN=$1/gen; USER=$2; RT=$3; B=$4
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$B"
cmake -S "$GEN" -B "$B/gen" -G Ninja -DWF_RUNTIME_DIR="$RT" -DWF_USER_DIR="$USER" >/dev/null
ninja -C "$B/gen" wf_component_AppSource_linux_c wf_gen_test wf_gen_common wf_runtime wf_osal_posix_obj wf_main_posix_obj >/dev/null
gcc -std=c11 -O1 -g -D_GNU_SOURCE -I"$RT/include" -I"$GEN/common" -I"$GEN/components/AppSource" -I"$GEN/tests" -I"$GEN/tests/AppSource" -I"$USER/AppSource" \
    "$HERE/gen_configure_race.c" "$GEN/tests/AppSource/AppSource_harness.c" \
    "$B/gen/libwf_component_AppSource_linux_c.a" "$B/gen/libwf_gen_test.a" "$B/gen/libwf_gen_common.a" \
    $(find "$B/gen/wf_runtime" -name 'wf_osal_posix.c.o' -o -name 'wf_main_posix.c.o') "$B/gen/wf_runtime/libwf_runtime.a" \
    -lpthread -lrt -o "$B/gen_configure_race"
echo "built $B/gen_configure_race"
