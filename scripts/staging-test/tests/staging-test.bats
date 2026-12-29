#!/usr/bin/env bats
# shellcheck source-path=SCRIPTDIR
#
# staging-test.bats
#
# Tests for staging-test.sh. The script runs with an isolated PATH of stubs: kubectl and
# curl answer from files under the test's temporary folder (the Applications Argo CD
# returns, a Job's status and log, Prometheus's and Loki's numbers, Slack's answer) and
# record how they were called, so nothing reaches a cluster, Argo CD or Slack.
#
# This program is licensed under the terms of the GNU General Public License v3.0.

# shellcheck source=SCRIPTDIR/../../lib/bats-helpers.bash
source "${BATS_TEST_DIRNAME}/../../lib/bats-helpers.bash"

SCRIPT="${BATS_TEST_DIRNAME}/../staging-test.sh"
DIGEST="sha256:1111111111111111111111111111111111111111111111111111111111111111"

########################################
# Build the stubs, a fake checkout with staging's values, and the token files
# Globals:
#   BATS_TEST_TMPDIR (read); BIN, STATE, WORK (set)
# Arguments:
#   None
########################################
function setup() {
  local util

  make_isolated_bin
  for util in sed jq mkdir wc rm tr; do
    ln -s "$(command -v "${util}")" "${BIN}/${util}"
  done
  STATE="${BATS_TEST_TMPDIR}/state"
  WORK="${BATS_TEST_TMPDIR}/work"
  export STATE
  mkdir -p "${STATE}" "${WORK}/apps/wordpress/overlays/onprem-staging" "${WORK}/jobs"
  : >"${STATE}/calls"
  printf 'argocd-secret-token' >"${STATE}/argocd-token"
  printf 'slack-secret-token' >"${STATE}/slack-token"
  cat >"${WORK}/apps/wordpress/overlays/onprem-staging/values.yaml" <<EOF
image:
  # a comment
  digest: ${DIGEST}
exporter:
  image:
    digest: sha256:2222222222222222222222222222222222222222222222222222222222222222
EOF
  cat >"${WORK}/jobs/job.yaml" <<'EOF'
apiVersion: batch/v1
kind: Job
metadata:
  name: staging-scrub
spec:
  template:
    spec:
      containers:
        - image: ghcr.io/russetleaf/russetleaf-wordpress@IMAGE_DIGEST
EOF

  # make_isolated_bin links the real sleep and date; a link is replaced, never written
  rm -f "${BIN}/sleep"
  stub_script sleep ":"
  stub date "1700003600"
  # shellcheck disable=SC2016 # the stubs' bodies expand when they run, not here
  stub_script kubectl '
echo "kubectl $*" >>"${STATE}/calls"
args=("$@")
[[ "${args[0]}" == --request-timeout=30s ]] || { echo "no --request-timeout: $*" >&2; exit 1; }
[[ "${args[1]} ${args[2]}" == "-n wordpress-staging" ]] || { echo "not wordpress-staging: $*" >&2; exit 1; }
case "${args[3]} ${args[4]}" in
  "create -f") cat >"${STATE}/created.yaml" ;;
  "get job") cat "${STATE}/job.json" ;;
  "logs job/staging-scrub" | "logs job/staging-zap") cat "${STATE}/job.log" ;;
  "delete job") echo "job.batch \"${args[5]}\" deleted" ;;
  "get restores") cat "${STATE}/restores.json" ;;
  "get all,pvc,mariadb,restores") cat "${STATE}/left" 2>/dev/null || true ;;
  *) echo "unexpected kubectl call: $*" >&2; exit 1 ;;
esac'
  # shellcheck disable=SC2016
  stub_script curl '
echo "curl $*" >>"${STATE}/calls"
[[ " $* " == *" --header @- "* ]] && cat >"${STATE}/curl-stdin"
url="${*: -1}"
case "${url}" in
  http://argocd.test/api/v1/applications/*/sync) printf "{}\n200" ;;
  http://argocd.test/api/v1/applications/*\?cascade=true*)
    app="${url#http://argocd.test/api/v1/applications/}"; app="${app%%\?*}"
    rm -f "${STATE}/app-${app}.json"; printf "{}\n200" ;;
  http://argocd.test/api/v1/applications/*)
    app="${url#http://argocd.test/api/v1/applications/}"
    if [[ -f "${STATE}/app-${app}.json" ]]; then cat "${STATE}/app-${app}.json"; printf "\n200"; else printf "{}\n404"; fi ;;
  http://prometheus.test/*)
    case "$*" in
      *restarts*) n="$(cat "${STATE}/restarts" 2>/dev/null || echo 0)" ;;
      *) n="$(cat "${STATE}/oom" 2>/dev/null || echo 0)" ;;
    esac
    printf "{\"data\":{\"result\":[{\"value\":[1,\"%s\"]}]}}" "${n}" ;;
  http://loki.test/*) printf "{\"data\":{\"result\":[{\"value\":[1,\"%s\"]}]}}" "$(cat "${STATE}/loki")" ;;
  http://gateway.test/*) printf "%s" "$(cat "${STATE}/http-code" 2>/dev/null || echo 200)" ;;
  http://slack.test/api/chat.postMessage) cat "${STATE}/slack-answer" ;;
  *) echo "unexpected curl call: $*" >&2; exit 1 ;;
esac'
}

########################################
# Run the script in the fake checkout with the test services and token files
# Globals:
#   BIN, STATE, WORK (read)
# Arguments:
#   $@ (optional): The script's options and command
########################################
function run_script() {
  # shellcheck disable=SC2016 # the inner shell expands its own positional parameters
  run env PATH="${BIN}" STATE="${STATE}" ARGOCD_SERVER=http://argocd.test \
    PROMETHEUS_URL=http://prometheus.test LOKI_URL=http://loki.test \
    STAGING_GATEWAY=http://gateway.test SLACK_API=http://slack.test/api STAGING_POLL_SECONDS=30 \
    GITHUB_SERVER_URL=https://github.com GITHUB_REPOSITORY=russetleaf/russetleaf-onprem-jobs GITHUB_RUN_ID=42 \
    "${BIN}/bash" -c 'cd "$1" && shift && exec "$@"' _ "${WORK}" "${BIN}/bash" "${SCRIPT}" \
    --results "${WORK}/results" --argocd-token-file "${STATE}/argocd-token" \
    --slack-token-file "${STATE}/slack-token" "$@"
}

@test "--help shows the commands and exit codes, and exits 0" {
  run "${SCRIPT}" --help
  [ "${status}" -eq 0 ]
  [[ "${output}" == *"Usage: staging-test.sh"* ]]
  [[ "${output}" == *"check-inputs VERSION DIGEST"* ]]
  [[ "${output}" == *"Exit codes:"* ]]
}

@test "an unknown option exits 64" {
  run "${SCRIPT}" --bogus
  [ "${status}" -eq 64 ]
  [[ "${output}" == *"invalid option: --bogus"* ]]
}

@test "no command exits 64" {
  run "${SCRIPT}"
  [ "${status}" -eq 64 ]
  [[ "${output}" == *"a command is needed"* ]]
}

@test "an unknown command exits 64" {
  run_script deploy-prod
  [ "${status}" -eq 64 ]
  [[ "${output}" == *"unknown command: deploy-prod"* ]]
}

@test "an option missing its value exits 64" {
  run "${SCRIPT}" --timeout
  [ "${status}" -eq 64 ]
  [[ "${output}" == *"--timeout needs a value"* ]]
}

@test "check-inputs accepts the version and the digest staging's values name" {
  run_script check-inputs v1.2.3 "${DIGEST}"
  [ "${status}" -eq 0 ]
  grep -q "russetleaf-wordpress v1.2.3" "${WORK}/results/summary.md"
}

@test "check-inputs refuses a version that is not vX.Y.Z" {
  run_script check-inputs 'v1.2.3; rm -rf /' "${DIGEST}"
  [ "${status}" -eq 64 ]
}

@test "check-inputs refuses the placeholder digest" {
  run_script check-inputs v1.2.3 "sha256:$(printf '0%.0s' {1..64})"
  [ "${status}" -eq 64 ]
}

@test "check-inputs fails when the digest is not the one staging's values name" {
  run_script check-inputs v1.2.3 "sha256:$(printf '3%.0s' {1..64})"
  [ "${status}" -eq 1 ]
  [[ "${output}" == *"not the one"* ]]
}

@test "sync passes once Argo CD reports the operation Succeeded, without the token on a command line" {
  echo '{"metadata":{"uid":"u1"},"status":{"operationState":{"phase":"Succeeded"}}}' >"${STATE}/app-mariadb-staging.json"
  run_script sync mariadb-staging
  [ "${status}" -eq 0 ]
  grep -q "Sync mariadb-staging:\*\* PASS" "${WORK}/results/summary.md"
  [ "$(grep -c "argocd-secret-token" "${STATE}/calls")" -eq 0 ]
  grep -q "Authorization: Bearer argocd-secret-token" "${STATE}/curl-stdin"
}

@test "sync fails when the operation fails" {
  echo '{"status":{"operationState":{"phase":"Failed","message":"one or more objects failed"}}}' >"${STATE}/app-wordpress-staging.json"
  run_script sync wordpress-staging
  [ "${status}" -eq 1 ]
  [[ "${output}" == *"ended Failed"* ]]
}

@test "sync refuses an Application outside staging" {
  run_script sync wordpress
  [ "${status}" -eq 64 ]
  [[ "${output}" == *"not a staging Application"* ]]
}

@test "a missing Argo CD token file exits 78" {
  rm "${STATE}/argocd-token"
  run_script wait-healthy mariadb-staging
  [ "${status}" -eq 78 ]
}

@test "wait-healthy passes once the Application is Healthy" {
  echo '{"status":{"health":{"status":"Healthy"}}}' >"${STATE}/app-wordpress-staging.json"
  run_script wait-healthy wordpress-staging
  [ "${status}" -eq 0 ]
}

@test "wait-restore passes once every Restore is Complete" {
  echo '{"items":[{"status":{"conditions":[{"type":"Complete","status":"True"}]}}]}' >"${STATE}/restores.json"
  run_script wait-restore
  [ "${status}" -eq 0 ]
}

@test "wait-restore fails when no Restore completes in time" {
  echo '{"items":[]}' >"${STATE}/restores.json"
  run_script --timeout 0 wait-restore
  [ "${status}" -eq 1 ]
}

@test "run-job runs the release's image, keeps the RESULT lines and deletes the Job" {
  echo '{"status":{"succeeded":1}}' >"${STATE}/job.json"
  printf 'noise\nRESULT Scrub check passed: no address\n' >"${STATE}/job.log"
  run_script run-job jobs/job.yaml "${DIGEST}"
  [ "${status}" -eq 0 ]
  grep -q "russetleaf-wordpress@${DIGEST}" "${STATE}/created.yaml"
  grep -q -- "- Scrub check passed: no address" "${WORK}/results/summary.md"
  grep -q "delete job staging-scrub" "${STATE}/calls"
  grep -q "noise" "${WORK}/results/staging-scrub.log"
}

@test "run-job fails, and still deletes the Job, when the Job fails" {
  echo '{"status":{"failed":1}}' >"${STATE}/job.json"
  printf 'RESULT Check FAILED: 2 row(s)\n' >"${STATE}/job.log"
  run_script run-job jobs/job.yaml "${DIGEST}"
  [ "${status}" -eq 1 ]
  grep -q "staging-scrub:\*\* FAIL" "${WORK}/results/summary.md"
  grep -q "delete job staging-scrub" "${STATE}/calls"
}

@test "run-job keeps ZAP's report as a file of its own" {
  sed -i 's/staging-scrub/staging-zap/' "${WORK}/jobs/job.yaml"
  echo '{"status":{"succeeded":1}}' >"${STATE}/job.json"
  printf 'start\n---ZAP-REPORT-BEGIN---\n{"site":[]}\n---ZAP-REPORT-END---\nRESULT PASS ZAP baseline scan\n' >"${STATE}/job.log"
  run_script run-job jobs/job.yaml "${DIGEST}"
  [ "${status}" -eq 0 ]
  [ "$(cat "${WORK}/results/zap-report.json")" = '{"site":[]}' ]
  [ "$(grep -c "ZAP-REPORT" "${WORK}/results/staging-zap.log")" -eq 0 ]
}

@test "run-job refuses a file that is not a staging test Job" {
  sed -i 's/staging-scrub/wordpress/' "${WORK}/jobs/job.yaml"
  run_script run-job jobs/job.yaml "${DIGEST}"
  [ "${status}" -eq 78 ]
}

@test "soak passes with no 5xx, restart or OOM kill" {
  run_script --minutes 1 soak
  [ "${status}" -eq 0 ]
  grep -q "of which 5xx or no answer: 0" "${WORK}/results/summary.md"
}

@test "soak fails on a 5xx answer" {
  echo 502 >"${STATE}/http-code"
  run_script --minutes 1 soak
  [ "${status}" -eq 1 ]
}

@test "soak fails on a restart" {
  echo 1 >"${STATE}/restarts"
  run_script --minutes 1 soak
  [ "${status}" -eq 1 ]
}

@test "php-errors passes with no PHP error and fails with one" {
  echo 0 >"${STATE}/loki"
  run_script php-errors 1700000000
  [ "${status}" -eq 0 ]
  echo 3 >"${STATE}/loki"
  run_script php-errors 1700000000
  [ "${status}" -eq 1 ]
}

@test "delete waits until the Application is gone" {
  echo '{"metadata":{"uid":"u1"}}' >"${STATE}/app-wordpress-staging.json"
  run_script delete wordpress-staging
  [ "${status}" -eq 0 ]
  grep -q "cascade=true&propagationPolicy=foreground" "${STATE}/calls"
}

@test "delete passes when the Application does not exist" {
  run_script delete mariadb-staging
  [ "${status}" -eq 0 ]
}

@test "check-empty passes when nothing is left and fails otherwise" {
  run_script check-empty
  [ "${status}" -eq 0 ]
  echo "pod/staging-zap-abcde" >"${STATE}/left"
  run_script --timeout 0 check-empty
  [ "${status}" -eq 1 ]
}

@test "notify posts the summary to #rl-onprem-staging, without the token on a command line" {
  echo '{"ok":true}' >"${STATE}/slack-answer"
  mkdir -p "${WORK}/results"
  echo "- **Soak:** PASS" >"${WORK}/results/summary.md"
  run_script notify passed v1.2.3
  [ "${status}" -eq 0 ]
  grep -q "rl-onprem-staging" "${STATE}/calls"
  [ "$(grep -c "slack-secret-token" "${STATE}/calls")" -eq 0 ]
}

@test "notify fails when Slack refuses the post" {
  echo '{"ok":false,"error":"not_in_channel"}' >"${STATE}/slack-answer"
  run_script notify failed v1.2.3
  [ "${status}" -eq 1 ]
  [[ "${output}" == *"not_in_channel"* ]]
}

@test "--verbose traces sync without printing the Argo CD token" {
  echo '{"metadata":{"uid":"u1"},"status":{"operationState":{"phase":"Succeeded"}}}' >"${STATE}/app-mariadb-staging.json"
  run_script -v sync mariadb-staging
  [ "${status}" -eq 0 ]
  [[ "${output}" == *"+ "* ]]
  [ "$(grep -c "argocd-secret-token" <<<"${output}")" -eq 0 ]
  grep -q "Authorization: Bearer argocd-secret-token" "${STATE}/curl-stdin"
}

@test "--verbose traces notify without printing the Slack token" {
  echo '{"ok":true}' >"${STATE}/slack-answer"
  run_script -v notify passed v1.2.3
  [ "${status}" -eq 0 ]
  [[ "${output}" == *"+ "* ]]
  [ "$(grep -c "slack-secret-token" <<<"${output}")" -eq 0 ]
}
