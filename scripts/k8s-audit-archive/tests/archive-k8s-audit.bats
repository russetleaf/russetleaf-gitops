#!/usr/bin/env bats
# shellcheck source-path=SCRIPTDIR
#
# archive-k8s-audit.bats
#
# Tests for archive-k8s-audit.sh. The script runs with an isolated PATH: the real
# utilities it reads files with, Python's gzip, and a stub aws that copies each
# upload into a folder (or fails when told to), so nothing reaches AWS.
#
# This program is licensed under the terms of the GNU General Public License v3.0.

# shellcheck source=SCRIPTDIR/../../lib/bats-helpers.bash
source "${BATS_TEST_DIRNAME}/../../lib/bats-helpers.bash"

SCRIPT="${BATS_TEST_DIRNAME}/../archive-k8s-audit.sh"

setup() {
  local util

  make_isolated_bin
  for util in stat tail date mv rm mkdir cp; do
    ln -sf "$(command -v "${util}")" "${BIN}/${util}"
  done
  # Link the interpreter itself, not what PATH finds: on a workstation with mise,
  # python3 on PATH is a shim, which fails under the isolated PATH and environment
  ln -sf "$(python3 -c 'import sys; print(sys.executable)')" "${BIN}/python3"
  LOGS="${BATS_TEST_TMPDIR}/logs"
  STATE="${BATS_TEST_TMPDIR}/state"
  WORK="${BATS_TEST_TMPDIR}/work"
  UPLOADED="${BATS_TEST_TMPDIR}/uploaded"
  mkdir -p "${LOGS}" "${STATE}" "${WORK}" "${UPLOADED}"
  # The stub aws: "s3 cp <file> s3://<bucket>/<key> ..." copies the file to
  # UPLOADED/<n>, numbered in order, with its key and options in UPLOADED/<n>.args;
  # it fails when FAIL_UPLOADS is set.
  stub_script aws "
[ -n \"\${FAIL_UPLOADS:-}\" ] && exit 1
n=\$(( \$(ls '${UPLOADED}' 2>/dev/null | grep -c '\\.args\$') + 1 ))
cp \"\$3\" '${UPLOADED}'/\"\${n}\"
echo \"\$*\" >'${UPLOADED}'/\"\${n}\".args"
  ln -sf "$(command -v ls)" "${BIN}/ls"
}

# Run the script with the test's folders
archive() {
  run_isolated "${SCRIPT}" --bucket rl-org-k8s-audit-test --node rl-onprem-cp01 \
    --log-dir "${LOGS}" --state-dir "${STATE}" --work-dir "${WORK}" --no-color
}

# Write N audit lines, numbered from START, to a file (appending)
lines() {
  local file="$1" start="$2" count="$3" i

  for ((i = start; i < start + count; i++)); do
    printf '{"kind":"Event","auditID":"%08d","stage":"ResponseComplete","verb":"get"}\n' "${i}"
  done >>"${file}"
}

# The decompressed content of upload N
uploaded() {
  python3 -m gzip -d <"${UPLOADED}/$1"
}

@test "--help shows the options and exit codes, and exits 0" {
  run "${SCRIPT}" --help
  [ "${status}" -eq 0 ]
  [[ "${output}" == *"Usage: archive-k8s-audit.sh"* ]]
  [[ "${output}" == *"Exit codes:"* ]]
}

@test "an unknown option exits 64" {
  run "${SCRIPT}" --bogus
  [ "${status}" -eq 64 ]
  [[ "${output}" == *"invalid option: --bogus"* ]]
}

@test "an option missing its value exits 64" {
  run "${SCRIPT}" --bucket
  [ "${status}" -eq 64 ]
  [[ "${output}" == *"--bucket needs a value"* ]]
}

@test "without --bucket and --node it exits 64" {
  run "${SCRIPT}" --node rl-onprem-cp01
  [ "${status}" -eq 64 ]
  [[ "${output}" == *"--bucket and --node are required"* ]]
}

@test "a missing tool exits 69" {
  rm "${BIN}/python3"
  archive
  [ "${status}" -eq 69 ]
  [[ "${output}" == *"python3 is not installed"* ]]
}

@test "the first run uploads every file whole, oldest first, compressed" {
  lines "${LOGS}/kube-apiserver-2026-12-26T01-00-00.000.log" 0 10
  lines "${LOGS}/kube-apiserver-2026-12-26T03-00-00.000.log" 10 10
  lines "${LOGS}/kube-apiserver.log" 20 5
  archive
  [ "${status}" -eq 0 ]
  [ "$(uploaded 1)" = "$(cat "${LOGS}/kube-apiserver-2026-12-26T01-00-00.000.log")" ]
  [ "$(uploaded 2)" = "$(cat "${LOGS}/kube-apiserver-2026-12-26T03-00-00.000.log")" ]
  [ "$(uploaded 3)" = "$(cat "${LOGS}/kube-apiserver.log")" ]
  [ ! -e "${UPLOADED}/4" ]
  grep -q '^s3 cp .* s3://rl-org-k8s-audit-test/rl-onprem/rl-onprem-cp01/[0-9]\{4\}/[0-9][0-9]/[0-9][0-9]/kube-apiserver-[0-9TZ]*-[0-9]*-0\.log\.gz --checksum-algorithm SHA256' "${UPLOADED}/1.args"
  [[ "${output}" == *"The audit log is archived."* ]]
}

@test "a later run uploads only the bytes added since" {
  lines "${LOGS}/kube-apiserver.log" 0 5
  archive
  [ "${status}" -eq 0 ]
  size="$(stat -c %s "${LOGS}/kube-apiserver.log")"
  lines "${LOGS}/kube-apiserver.log" 5 3
  archive
  [ "${status}" -eq 0 ]
  [ "$(uploaded 2)" = "$(tail -c "+$((size + 1))" "${LOGS}/kube-apiserver.log")" ]
  grep -q -- "-${size}\.log\.gz " "${UPLOADED}/2.args"
  archive
  [ "${status}" -eq 0 ]
  [ ! -e "${UPLOADED}/3" ]
}

@test "after a rotation, the renamed file's remainder and the new file are uploaded" {
  lines "${LOGS}/kube-apiserver.log" 0 5
  archive
  [ "${status}" -eq 0 ]
  size="$(stat -c %s "${LOGS}/kube-apiserver.log")"
  lines "${LOGS}/kube-apiserver.log" 5 4
  mv "${LOGS}/kube-apiserver.log" "${LOGS}/kube-apiserver-2026-12-26T05-00-00.000.log"
  lines "${LOGS}/kube-apiserver.log" 100 6
  archive
  [ "${status}" -eq 0 ]
  [ "$(uploaded 2)" = "$(tail -c "+$((size + 1))" "${LOGS}/kube-apiserver-2026-12-26T05-00-00.000.log")" ]
  [ "$(uploaded 3)" = "$(cat "${LOGS}/kube-apiserver.log")" ]
  # The parts of the renamed file, joined, give the file back.
  [ "$(
    uploaded 1
    uploaded 2
  )" = "$(cat "${LOGS}/kube-apiserver-2026-12-26T05-00-00.000.log")" ]
}

@test "a failed upload exits 75 and the next run sends the same bytes" {
  lines "${LOGS}/kube-apiserver.log" 0 5
  FAIL_UPLOADS=1 archive
  [ "${status}" -eq 75 ]
  [[ "${output}" == *"1 upload(s) failed"* ]]
  [ ! -e "${UPLOADED}/1" ]
  archive
  [ "${status}" -eq 0 ]
  [ "$(uploaded 1)" = "$(cat "${LOGS}/kube-apiserver.log")" ]
}

@test "a deleted file leaves the ledger" {
  lines "${LOGS}/kube-apiserver-2026-12-26T01-00-00.000.log" 0 10
  lines "${LOGS}/kube-apiserver.log" 10 5
  archive
  [ "${status}" -eq 0 ]
  [ "$(grep -c . "${STATE}/ledger")" -eq 2 ]
  rm "${LOGS}/kube-apiserver-2026-12-26T01-00-00.000.log"
  archive
  [ "${status}" -eq 0 ]
  [ "$(grep -c . "${STATE}/ledger")" -eq 1 ]
}

@test "a failed read is not uploaded and the next run sends the same bytes" {
  lines "${LOGS}/kube-apiserver.log" 0 5
  # python3 fails only the compression step, so the read fails and the hash works.
  real_python="$(readlink "${BIN}/python3")"
  rm "${BIN}/python3"
  stub_script python3 "case \"\$*\" in *GzipFile*) exit 1 ;; *) exec ${real_python} \"\$@\" ;; esac"
  archive
  [ "${status}" -eq 75 ]
  [[ "${output}" == *"could not be read and compressed"* ]]
  [ ! -e "${UPLOADED}/1" ]
  rm "${BIN}/python3"
  ln -s "${real_python}" "${BIN}/python3"
  archive
  [ "${status}" -eq 0 ]
  [ "$(uploaded 1)" = "$(cat "${LOGS}/kube-apiserver.log")" ]
}

@test "a file shorter than the hashed head waits for the next run" {
  printf 'short\n' >"${LOGS}/kube-apiserver.log"
  archive
  [ "${status}" -eq 0 ]
  [ ! -e "${UPLOADED}/1" ]
}
