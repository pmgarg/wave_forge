#!/usr/bin/env bash
# Fetch the official FreeRTOS kernel (MIT licence) into third_party/freertos/.
#
# The directory is git-ignored on purpose: WaveForge does not vendor the kernel.
# The release tag and the commit it must resolve to are pinned below, so a moved
# tag is detected instead of silently building something else.
#
# Usage: third_party/fetch_freertos.sh [--force]
set -euo pipefail

FREERTOS_URL="https://github.com/FreeRTOS/FreeRTOS-Kernel.git"
FREERTOS_TAG="V11.2.0"
FREERTOS_COMMIT="0adc196d4bd52a2d91102b525b0aafc1e14a2386"

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
dest="${here}/freertos"
stamp="${dest}/.wf-fetched"

if [[ "${1:-}" == "--force" ]]; then
    rm -rf "${dest}"
fi

if [[ -f "${stamp}" ]] && grep -qx "${FREERTOS_COMMIT}" "${stamp}"; then
    echo "FreeRTOS-Kernel ${FREERTOS_TAG} already present in ${dest}"
    exit 0
fi

command -v git >/dev/null 2>&1 || { echo "error: git is required" >&2; exit 2; }

tmp="${dest}.tmp.$$"
rm -rf "${tmp}"
trap 'rm -rf "${tmp}"' EXIT

echo "Fetching FreeRTOS-Kernel ${FREERTOS_TAG} from ${FREERTOS_URL}"
git -c advice.detachedHead=false clone --quiet --depth 1 --branch "${FREERTOS_TAG}" \
    "${FREERTOS_URL}" "${tmp}"

got="$(git -C "${tmp}" rev-parse HEAD)"
if [[ "${got}" != "${FREERTOS_COMMIT}" ]]; then
    echo "error: tag ${FREERTOS_TAG} resolved to ${got}, expected ${FREERTOS_COMMIT}" >&2
    exit 3
fi

# Keep only what the simulator build needs: the kernel sources, the public headers,
# the GCC/Posix port (and its utils) and the licence.
rm -rf "${tmp}/.git" "${tmp}/.github" "${tmp}/examples"
find "${tmp}/portable" -mindepth 1 -maxdepth 1 \
    ! -name ThirdParty ! -name MemMang ! -name CMakeLists.txt ! -name readme.txt -exec rm -rf {} +
find "${tmp}/portable/ThirdParty" -mindepth 1 -maxdepth 1 ! -name GCC -exec rm -rf {} +
find "${tmp}/portable/ThirdParty/GCC" -mindepth 1 -maxdepth 1 ! -name Posix -exec rm -rf {} +

rm -rf "${dest}"
mv "${tmp}" "${dest}"
printf '%s\n' "${FREERTOS_COMMIT}" > "${stamp}"
echo "FreeRTOS-Kernel ${FREERTOS_TAG} (${FREERTOS_COMMIT}) is in ${dest}"
