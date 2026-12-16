#!/usr/bin/env bash
# Verify a commit or tag of WaveForge in a clean clone with its own virtual environment.
#
#   scripts/verify_clean_clone.sh <git-ref> <work-dir>
#
# Clones this repository into <work-dir>/src, checks out <git-ref>, installs it into
# <work-dir>/venv, fetches the third-party files, then runs, each into its own log in <work-dir>:
#   1. the complete test suite                          suite.log
#   2. the showcase script                              demo.log
#   3. the SCA showcase: generate, strict build, test   showcase_<deployment>.log
#   4. sca_demo on the showcase                         sca_demo.log
#   5. the CORBA server and client on the showcase      corba.log
#   6. the plan tracker with its slow checks            plan.log
# and prints one line per step. Exit code 0 only when every step passed.
set -u
ref=${1:?usage: verify_clean_clone.sh <git-ref> <work-dir>}
work=${2:?usage: verify_clean_clone.sh <git-ref> <work-dir>}
here=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "$work"
work=$(cd "$work" && pwd)
src=$work/src
failures=0

step() {   # step <name> <log> <command...>
    local name=$1 log=$2; shift 2
    local t0=$SECONDS
    if "$@" >"$work/$log" 2>&1; then
        printf '%-28s PASS  (%ss, %s)\n' "$name" $((SECONDS - t0)) "$log"
    else
        printf '%-28s FAIL  (%ss, %s)\n' "$name" $((SECONDS - t0)) "$log"
        failures=$((failures + 1))
    fi
}

rm -rf "$src" "$work/venv"
git clone -q --no-hardlinks "$here" "$src" || exit 2
git -C "$src" checkout -q "$ref" || exit 2
echo "commit $(git -C "$src" rev-parse HEAD) ($ref)"

python3 -m venv "$work/venv" || exit 2
# shellcheck disable=SC1091
. "$work/venv/bin/activate"
export WF_HOME=$src
unset PYTHONPATH
step "install"                  install.log   pip install -q -e "$src[test,agent]"
step "fetch FreeRTOS"           fetch_freertos.log "$src/third_party/fetch_freertos.sh"
step "fetch SCA 4.1 reference"  fetch_sca41.log    "$src/third_party/fetch_sca41_reference.sh"

cd "$src" || exit 2
step "test suite"               suite.log     python -m pytest tests -q -p no:cacheprovider
step "showcase script"          demo.log      scripts/demo.sh host_linux

out=$work/out
rm -rf "$out"
for dep in host_linux host_split; do
    step "sca_showcase $dep"    "showcase_$dep.log" bash -c "
        wf generate examples/sca_showcase/model.json --deployment $dep --out '$out/$dep' &&
        wf build '$out/$dep' --strict && wf test '$out/$dep' --strict"
done
step "sca_demo"                 sca_demo.log  bash -c "
    '$out/host_linux/build/sca/framework/sca_demo' && grep -q '^SCA_DEMO_RESULT {\"status\": \"ok\"' '$work/sca_demo.log'"

if command -v omniidl >/dev/null 2>&1; then
    step "CORBA server and client" corba.log bash -c "
        set -e
        cmake -S '$out/host_linux/gen/sca_corba' -B '$out/build-corba' -G Ninja \
              -DWF_RUNTIME_DIR='$src/runtime' -DWF_USER_DIR='$src/examples/sca_showcase/user' -DWF_STRICT=ON
        cmake --build '$out/build-corba' --target scashowcase_corba_server sca_corba_client
        ior='$work/showcase.ior'; rm -f \"\$ior\"
        '$out/build-corba/scashowcase_corba_server' --ior-file \"\$ior\" & server=\$!
        for _ in \$(seq 100); do [ -s \"\$ior\" ] && break; sleep 0.1; done
        '$out/build-corba/sca_corba_client' --ior-file \"\$ior\" --expect modem.frames_ok=400
        wait \$server"
else
    printf '%-28s SKIP  (omniORB not installed)\n' "CORBA server and client"
fi

step "plan tracker (full)"      plan.log      python scripts/verify_plan.py --full --no-write

echo "failed steps: $failures"
[ "$failures" -eq 0 ]
