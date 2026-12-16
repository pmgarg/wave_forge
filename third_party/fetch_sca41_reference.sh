#!/usr/bin/env bash
# Fetch a reference copy of the SCA 4.1 DTDs (Appendix D-1) and Core Framework IDL (Appendix C)
# into third_party/sca41/, for validating what WaveForge generates.
#
# This is a THIRD-PARTY copy (GitHub repository Geontech/sca-jtnc), not the official distribution.
# Its files carry the JTNC headers "Version: 4.1, 20 August 2015" and "Distribution Statement A -
# Approved for public release". Passing validation against it is evidence, not a compliance claim.
#
# The directory is git-ignored on purpose: WaveForge does not vendor these files.
# Usage: third_party/fetch_sca41_reference.sh [--force]
set -euo pipefail

SCA_URL="https://github.com/Geontech/sca-jtnc.git"
SCA_COMMIT="9059fc29fb333d81d2e39a83995ff13c7460b431"

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
dest="${here}/sca41"
stamp="${dest}/.wf-fetched"

if [[ "${1:-}" == "--force" ]]; then
    rm -rf "${dest}"
fi
if [[ -f "${stamp}" ]] && grep -qx "${SCA_COMMIT}" "${stamp}"; then
    echo "SCA 4.1 reference copy already present in ${dest}"
    exit 0
fi
command -v git >/dev/null 2>&1 || { echo "error: git is required" >&2; exit 2; }

tmp="${dest}.tmp.$$"
rm -rf "${tmp}"
trap 'rm -rf "${tmp}"' EXIT
git init -q "${tmp}"
git -C "${tmp}" remote add origin "${SCA_URL}"
git -C "${tmp}" fetch -q --depth 1 origin "${SCA_COMMIT}"
git -C "${tmp}" checkout -q FETCH_HEAD
got="$(git -C "${tmp}" rev-parse HEAD)"
[[ "${got}" == "${SCA_COMMIT}" ]] || { echo "error: fetched ${got}, expected ${SCA_COMMIT}" >&2; exit 3; }

rm -rf "${dest}"
mkdir -p "${dest}/dtd" "${dest}/idl"
cp "${tmp}"/xml/dtd/*.4.1.dtd "${dest}/dtd/"
cp -r "${tmp}"/idl/sca/CF "${dest}/idl/CF"
cp "${tmp}/COPYRIGHT" "${dest}/COPYRIGHT.sca-jtnc"
echo "${SCA_COMMIT}" > "${stamp}"
trap - EXIT
rm -rf "${tmp}"
echo "SCA 4.1 reference copy: $(ls "${dest}/dtd" | wc -l) DTD file(s), $(ls "${dest}/idl/CF" | wc -l) IDL file(s) in ${dest}"
