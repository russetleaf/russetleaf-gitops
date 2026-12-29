#!/usr/bin/env bash
# shellcheck source-path=SCRIPTDIR
set -Eeuo pipefail

# staging-test.sh
#
# The steps of the workflow staging-test (Phase 1 step 5.6; ADR 1029), run on the
# staging runner pod (the rl-onprem-staging scale set, step 5.5) from a checkout of this
# repository's main. The workflow calls one command per step (see --help), in the
# spec's order, so that nothing reads the copy of production's data before it is
# scrubbed: the inputs checked against staging's values, mariadb-staging synced, its
# Restore waited for, the scrub Job, wordpress-staging synced, the smoke and ZAP Jobs,
# the soak, the PHP errors in Loki; then, whatever happened, both Applications deleted
# with cascade, the namespace checked empty, and the result posted to
# #rl-onprem-staging.
#
# Each command appends to the run's summary (--results DIR/summary.md), the Markdown
# step 5.7 attaches to the production pull request: results, counts and HTTP codes only,
# never a token, a password or personal data. Tokens are read from files mounted from
# Kubernetes Secrets and passed to curl on standard input, never on a command line.
# Kubernetes access is the runner pod's ServiceAccount, staging-test-runner, which may
# act only in wordpress-staging.
#
# This program is licensed under the terms of the GNU General Public License v3.0.

########################################
# Initialize constants, exit codes and global variables
# Arguments:
#   None
########################################
function init_script() {
  # Constants
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  readonly SCRIPT_DIR
  readonly SCRIPT_NAME="${0##*/}"
  readonly NAMESPACE="wordpress-staging"
  readonly STAGING_VALUES="apps/wordpress/overlays/onprem-staging/values.yaml"
  readonly STAGING_APPS="mariadb-staging wordpress-staging"
  readonly VERSION_PATTERN='^v[0-9]+\.[0-9]+\.[0-9]+$'
  readonly DIGEST_PATTERN='^sha256:[0-9a-f]{64}$'
  readonly PLACEHOLDER_DIGEST="sha256:0000000000000000000000000000000000000000000000000000000000000000"
  readonly SLACK_CHANNEL="#rl-onprem-staging"
  readonly KUBECTL_TIMEOUT="--request-timeout=30s"
  # Services inside the cluster; each can be overridden for a test
  readonly ARGOCD_SERVER="${ARGOCD_SERVER:-http://argocd-server.argocd.svc.cluster.local}"
  readonly PROMETHEUS_URL="${PROMETHEUS_URL:-http://monitoring-kube-prometheus-prometheus.monitoring.svc.cluster.local:9090}"
  readonly LOKI_URL="${LOKI_URL:-http://logging-loki.logging.svc.cluster.local:3100}"
  readonly STAGING_GATEWAY="${STAGING_GATEWAY:-http://cilium-gateway-ingress-public.ingress.svc.cluster.local}"
  readonly SLACK_API="${SLACK_API:-https://slack.com/api}"
  readonly POLL_SECONDS="${STAGING_POLL_SECONDS:-10}"

  # Exit codes (any other non-zero code is that of a failed command)
  readonly ERR_CHECK=1   # A check or a test failed, or a wait timed out
  readonly ERR_USAGE=64  # Invalid option, command or argument
  readonly ERR_CONFIG=78 # A file the command needs is missing

  # Global variables
  no_color="false"
  verbose="false"
  results_dir="results"
  timeout_seconds=1200
  soak_minutes=30
  argocd_token_file="/run/secrets/staging-test/argocd/token"
  slack_token_file="/run/secrets/staging-test/slack/token"
  command=""
  arguments=()
}

########################################
# Parse script parameters
# Globals:
#   no_color, verbose, results_dir, timeout_seconds, soak_minutes, argocd_token_file,
#   slack_token_file, command, arguments (set)
# Arguments:
#   $@ (optional): Options passed to the script
########################################
function parse_params() {
  local param

  while [[ $# -gt 0 ]]; do
    param="$1"
    shift
    case "${param}" in
      -h | --help)
        usage
        exit 0
        ;;
      -n | --no-color)
        no_color="true"
        ;;
      -v | --verbose)
        verbose="true"
        ;;
      --results | --timeout | --minutes | --argocd-token-file | --slack-token-file)
        if [[ $# -eq 0 || -z "$1" ]]; then
          die "${ERR_USAGE}" "${param} needs a value (see ${SCRIPT_NAME} --help)"
        fi
        case "${param}" in
          --results) results_dir="$1" ;;
          --timeout) timeout_seconds="$1" ;;
          --minutes) soak_minutes="$1" ;;
          --argocd-token-file) argocd_token_file="$1" ;;
          --slack-token-file) slack_token_file="$1" ;;
        esac
        shift
        ;;
      -*)
        die "${ERR_USAGE}" "invalid option: ${param} (see ${SCRIPT_NAME} --help)"
        ;;
      *)
        command="${param}"
        arguments=("$@")
        break
        ;;
    esac
  done

  if [[ -z "${command}" ]]; then
    die "${ERR_USAGE}" "a command is needed (see ${SCRIPT_NAME} --help)"
  fi
  if [[ ! "${timeout_seconds}" =~ ^[0-9]+$ || ! "${soak_minutes}" =~ ^[0-9]+$ ]]; then
    die "${ERR_USAGE}" "--timeout and --minutes take whole numbers"
  fi
}

########################################
# Usage
# Arguments:
#   None
# Outputs:
#   Writes usage instructions to stdout
########################################
function usage() {
  cat <<EOF
Usage: ${SCRIPT_NAME} [-h|--help] [-n|--no-color] [-v|--verbose] [--results DIR]
       [--timeout SECONDS] [--minutes N] [--argocd-token-file FILE]
       [--slack-token-file FILE] COMMAND [ARGUMENTS]

The steps of the workflow staging-test (step 5.6), one command per step.

Commands:
  check-inputs VERSION DIGEST   Check the release's version and image digest
  sync APP                      Sync a staging Application and wait for the result
  wait-healthy APP              Wait until a staging Application is Healthy
  wait-restore                  Wait until the MariaDB's Restore has completed
  run-job FILE DIGEST           Run a test Job with the release's image, keep its results
  soak                          Requests and Prometheus checks for --minutes
  php-errors START              PHP errors in Loki since START (seconds since the epoch)
  delete APP                    Delete a staging Application with cascade
  check-empty                   Wait until nothing is left in ${NAMESPACE}
  notify RESULT VERSION         Post the result and the summary to ${SLACK_CHANNEL}

Available options:
  -h|--help                   Display help
  -n|--no-color               Turn off text colors (also off when NO_COLOR is set, or
                              the output is not a terminal)
  -v|--verbose                Trace every command (tracing is off while a token is read
                              and written, so no token is printed)
  --results DIR               The run's results folder (default: results)
  --timeout SECONDS           How long a wait may last (default: 1200)
  --minutes N                 The soak's length (default: 30)
  --argocd-token-file FILE    The Argo CD account's token
                              (default: /run/secrets/staging-test/argocd/token)
  --slack-token-file FILE     The Slack bot's token
                              (default: /run/secrets/staging-test/slack/token)

Exit codes:
  0    Success
  1    A check or a test failed, or a wait timed out
  64   Invalid option, command or argument
  78   A file the command needs is missing
  Any other non-zero code is that of the command that failed.
EOF
}

########################################
# Append lines to the run's summary
# Globals:
#   results_dir (read)
# Arguments:
#   $@ (required): Lines, one per argument
########################################
function summary() {
  mkdir -p "${results_dir}"
  printf '%s\n' "$@" >>"${results_dir}/summary.md"
}

########################################
# Check that a command got exactly the arguments it needs
# Globals:
#   arguments, command (read)
# Arguments:
#   $1 (required): The number of arguments
#   $2 (required): Their names, for the message
########################################
function need_arguments() {
  if [[ "${#arguments[@]}" -ne "$1" ]]; then
    die "${ERR_USAGE}" "${command} takes ${2} (see ${SCRIPT_NAME} --help)"
  fi
}

########################################
# Check that an Application is one of the staging Applications
# Globals:
#   STAGING_APPS (read)
# Arguments:
#   $1 (required): The Application's name
########################################
function check_app() {
  if [[ " ${STAGING_APPS} " != *" $1 "* ]]; then
    die "${ERR_USAGE}" "not a staging Application: $1 (only ${STAGING_APPS})"
  fi
}

########################################
# Write an Authorization header with the token read from a file, with tracing turned
# off while the token is read and written, so --verbose never prints it
# Arguments:
#   $1 (required): The token file
# Outputs:
#   Writes "Authorization: Bearer <token>" to stdout
########################################
function auth_header() {
  local tracing="false"

  if [[ "$-" == *x* ]]; then
    tracing="true"
  fi
  { set +x; } 2>/dev/null
  printf 'Authorization: Bearer %s\n' "$(<"$1")"
  if [[ "${tracing}" == "true" ]]; then
    set -x
  fi
}

########################################
# Call Argo CD's API with the account's token, read from its file into curl's standard
# input, so it never appears on a command line
# Globals:
#   ARGOCD_SERVER, argocd_token_file (read)
# Arguments:
#   $1 (required): HTTP method
#   $2 (required): Path under /api/v1/
#   $3 (optional): JSON body
# Outputs:
#   Writes the response body to stdout, then a last line with the HTTP status
########################################
function argocd_api() {
  local method="$1" path="$2"
  local data=()

  if [[ ! -s "${argocd_token_file}" ]]; then
    die "${ERR_CONFIG}" "the Argo CD token file ${argocd_token_file} is missing or empty"
  fi
  if [[ -n "${3:-}" ]]; then
    data=(--data "$3")
  fi
  auth_header "${argocd_token_file}" |
    curl -sS -X "${method}" -H 'Content-Type: application/json' --header @- \
      "${data[@]}" -w '\n%{http_code}' "${ARGOCD_SERVER}/api/v1/${path}"
}

########################################
# Read an Application from Argo CD
# Arguments:
#   $1 (required): The Application's name
# Outputs:
#   Writes the Application's JSON to stdout, or nothing when it does not exist
# Returns:
#   0, or ERR_CHECK on any answer but 200 and 404
########################################
function get_app() {
  local response status

  response="$(argocd_api GET "applications/$1")"
  status="${response##*$'\n'}"
  case "${status}" in
    200) printf '%s\n' "${response%$'\n'*}" ;;
    404) ;;
    *)
      log_error "Argo CD answered HTTP ${status} for the Application $1"
      return "${ERR_CHECK}"
      ;;
  esac
}

########################################
# Check the release's version and image digest against their patterns and against the
# digest staging's values name, so a run never reports one release while testing
# another
# Globals:
#   arguments, STAGING_VALUES, VERSION_PATTERN, DIGEST_PATTERN, PLACEHOLDER_DIGEST (read)
# Arguments:
#   None
########################################
function cmd_check_inputs() {
  local version digest staged

  need_arguments 2 "VERSION and DIGEST"
  version="${arguments[0]}"
  digest="${arguments[1]}"
  log_step "The release's version and digest"
  if [[ ! "${version}" =~ ${VERSION_PATTERN} ]]; then
    die "${ERR_USAGE}" "the version does not match vX.Y.Z"
  fi
  if [[ ! "${digest}" =~ ${DIGEST_PATTERN} || "${digest}" == "${PLACEHOLDER_DIGEST}" ]]; then
    die "${ERR_USAGE}" "the digest is not sha256:<64 hex>, or is the placeholder"
  fi
  if [[ ! -f "${STAGING_VALUES}" ]]; then
    die "${ERR_CONFIG}" "${STAGING_VALUES} not found: run from the root of a checkout of russetleaf-gitops"
  fi
  # image.digest: the first digest indented by two spaces (the exporter's is by four)
  staged="$(sed -nE 's/^  digest: (sha256:[0-9a-f]{64})[[:space:]]*$/\1/p' "${STAGING_VALUES}" | head -n 1)"
  if [[ "${staged}" != "${digest}" ]]; then
    summary "- **Inputs:** FAIL, the digest given is not the one staging's values name (${staged:-none})"
    die "${ERR_CHECK}" "the digest given is not the one ${STAGING_VALUES} names (${staged:-none})"
  fi
  summary "# staging-test: russetleaf-wordpress ${version}" "" \
    "- **Release:** ${version}, image \`${digest}\`"
  log_ok "${version} with ${digest}, as staging's values name"
}

########################################
# Sync a staging Application and wait for the operation's result
# Globals:
#   arguments, timeout_seconds, POLL_SECONDS (read)
# Arguments:
#   None
########################################
function cmd_sync() {
  local app response status phase message attempt=0 attempts

  need_arguments 1 "APP"
  app="${arguments[0]}"
  check_app "${app}"
  log_step "Sync ${app}"
  response="$(argocd_api POST "applications/${app}/sync" '{"prune":true}')"
  status="${response##*$'\n'}"
  if [[ "${status}" != "200" ]]; then
    summary "- **Sync ${app}:** FAIL, Argo CD answered HTTP ${status}"
    die "${ERR_CHECK}" "Argo CD refused the sync of ${app} (HTTP ${status})"
  fi
  attempts=$((timeout_seconds / POLL_SECONDS + 1))
  while ((attempt < attempts)); do
    attempt=$((attempt + 1))
    sleep "${POLL_SECONDS}"
    response="$(get_app "${app}")"
    phase="$(jq -r '.status.operationState.phase // ""' <<<"${response}")"
    case "${phase}" in
      Succeeded)
        summary "- **Sync ${app}:** PASS"
        log_ok "${app} synced"
        return 0
        ;;
      Failed | Error)
        message="$(jq -r '.status.operationState.message // ""' <<<"${response}")"
        summary "- **Sync ${app}:** FAIL, ${phase}: ${message}"
        die "${ERR_CHECK}" "the sync of ${app} ended ${phase}: ${message}"
        ;;
    esac
  done
  summary "- **Sync ${app}:** FAIL, not finished in ${timeout_seconds} seconds"
  die "${ERR_CHECK}" "the sync of ${app} did not finish in ${timeout_seconds} seconds"
}

########################################
# Wait until a staging Application is Healthy
# Globals:
#   arguments, timeout_seconds, POLL_SECONDS (read)
# Arguments:
#   None
########################################
function cmd_wait_healthy() {
  local app health="" attempt=0 attempts

  need_arguments 1 "APP"
  app="${arguments[0]}"
  check_app "${app}"
  log_step "Wait until ${app} is Healthy"
  attempts=$((timeout_seconds / POLL_SECONDS + 1))
  while ((attempt < attempts)); do
    attempt=$((attempt + 1))
    health="$(get_app "${app}" | jq -r '.status.health.status // ""')"
    if [[ "${health}" == "Healthy" ]]; then
      summary "- **${app} healthy:** PASS"
      log_ok "${app} is Healthy"
      return 0
    fi
    sleep "${POLL_SECONDS}"
  done
  summary "- **${app} healthy:** FAIL, ${health:-unknown} after ${timeout_seconds} seconds"
  die "${ERR_CHECK}" "${app} is ${health:-unknown}, not Healthy, after ${timeout_seconds} seconds"
}

########################################
# Wait until MariaDB Operator's Restore (made by the MariaDB's bootstrapFrom) has
# completed, by its own Complete condition
# Globals:
#   NAMESPACE, KUBECTL_TIMEOUT, timeout_seconds, POLL_SECONDS (read)
# Arguments:
#   None
########################################
function cmd_wait_restore() {
  local restores complete count attempt=0 attempts

  need_arguments 0 "no arguments"
  log_step "Wait for the restore of the newest production dump"
  attempts=$((timeout_seconds / POLL_SECONDS + 1))
  while ((attempt < attempts)); do
    attempt=$((attempt + 1))
    restores="$(kubectl "${KUBECTL_TIMEOUT}" -n "${NAMESPACE}" get restores -o json)"
    count="$(jq '.items | length' <<<"${restores}")"
    complete="$(jq -r '[.items[] | .status.conditions[]? | select(.type == "Complete" and .status == "True")] | length' <<<"${restores}")"
    if ((count > 0 && complete == count)); then
      summary "- **Restore of the newest production dump:** PASS"
      log_ok "The restore has completed"
      return 0
    fi
    sleep "${POLL_SECONDS}"
  done
  summary "- **Restore of the newest production dump:** FAIL, not complete after ${timeout_seconds} seconds"
  die "${ERR_CHECK}" "no completed Restore in ${NAMESPACE} after ${timeout_seconds} seconds"
}

########################################
# Run a test Job with the release's image: create it, wait for it, keep its log and its
# RESULT lines, and delete it
# Globals:
#   arguments, NAMESPACE, KUBECTL_TIMEOUT, DIGEST_PATTERN, results_dir,
#   timeout_seconds, POLL_SECONDS (read)
# Arguments:
#   None
########################################
function cmd_run_job() {
  local file digest name job succeeded failed outcome="" attempt=0 attempts log

  need_arguments 2 "FILE and DIGEST"
  file="${arguments[0]}"
  digest="${arguments[1]}"
  if [[ ! -f "${file}" ]]; then
    die "${ERR_CONFIG}" "the Job file ${file} does not exist"
  fi
  if [[ ! "${digest}" =~ ${DIGEST_PATTERN} ]]; then
    die "${ERR_USAGE}" "the digest is not sha256:<64 hex>"
  fi
  name="$(sed -nE 's/^  name: ([a-z0-9-]+)[[:space:]]*$/\1/p' "${file}" | head -n 1)"
  if [[ ! "${name}" =~ ^staging-[a-z]+$ ]]; then
    die "${ERR_CONFIG}" "${file} is not a staging test Job (its name is '${name}')"
  fi
  log_step "Run the Job ${name}"
  sed "s|IMAGE_DIGEST|${digest}|g" "${file}" | kubectl "${KUBECTL_TIMEOUT}" -n "${NAMESPACE}" create -f -

  attempts=$((timeout_seconds / POLL_SECONDS + 1))
  while ((attempt < attempts)); do
    attempt=$((attempt + 1))
    sleep "${POLL_SECONDS}"
    job="$(kubectl "${KUBECTL_TIMEOUT}" -n "${NAMESPACE}" get job "${name}" -o json)"
    succeeded="$(jq -r '.status.succeeded // 0' <<<"${job}")"
    failed="$(jq -r '.status.failed // 0' <<<"${job}")"
    if ((succeeded > 0)); then
      outcome="PASS"
      break
    fi
    if ((failed > 0)) || jq -e '.status.conditions[]? | select(.type == "Failed" and .status == "True")' <<<"${job}" >/dev/null; then
      outcome="FAIL"
      break
    fi
  done

  mkdir -p "${results_dir}"
  log="${results_dir}/${name}.log"
  kubectl "${KUBECTL_TIMEOUT}" -n "${NAMESPACE}" logs "job/${name}" --tail=-1 >"${log}" 2>&1 || true
  # ZAP's report, between its marker lines, is kept as a file of its own
  if grep -q '^---ZAP-REPORT-BEGIN---$' "${log}"; then
    sed -n '/^---ZAP-REPORT-BEGIN---$/,/^---ZAP-REPORT-END---$/{//!p}' "${log}" >"${results_dir}/zap-report.json"
    sed -i '/^---ZAP-REPORT-BEGIN---$/,/^---ZAP-REPORT-END---$/d' "${log}"
  fi
  summary "" "## ${name}" ""
  grep '^RESULT ' "${log}" | sed 's/^RESULT /- /' >>"${results_dir}/summary.md" || true
  kubectl "${KUBECTL_TIMEOUT}" -n "${NAMESPACE}" delete job "${name}" --cascade=foreground --wait=true

  case "${outcome}" in
    PASS)
      summary "- **${name}:** PASS"
      log_ok "${name} passed"
      ;;
    FAIL)
      summary "- **${name}:** FAIL"
      die "${ERR_CHECK}" "${name} failed (its log: ${log})"
      ;;
    *)
      summary "- **${name}:** FAIL, not finished in ${timeout_seconds} seconds"
      die "${ERR_CHECK}" "${name} did not finish in ${timeout_seconds} seconds"
      ;;
  esac
}

########################################
# Query Prometheus for one number
# Globals:
#   PROMETHEUS_URL (read)
# Arguments:
#   $1 (required): The PromQL query, returning one series or none
# Outputs:
#   Writes the value, rounded up, to stdout (0 when there is no series)
########################################
function prometheus_value() {
  curl -sS --fail -G --data-urlencode "query=$1" "${PROMETHEUS_URL}/api/v1/query" |
    jq -r '(.data.result[0].value[1] // "0") | tonumber | ceil'
}

########################################
# The soak: requests through the Gateway for --minutes, counting 5xx answers, then
# Prometheus for restarts and OOM kills in wordpress-staging
# Pending the operator: spec 5.6 decision 23 (counting 5xx answers to the soak's own
# requests, rather than reading them from Prometheus as the plan asks).
# Globals:
#   NAMESPACE, STAGING_GATEWAY, soak_minutes, POLL_SECONDS (read)
# Arguments:
#   None
########################################
function cmd_soak() {
  local rounds round=0 path code requests=0 errors=0 restarts oom

  need_arguments 0 "no arguments"
  log_step "Soak for ${soak_minutes} minutes"
  rounds=$((soak_minutes * 60 / POLL_SECONDS))
  while ((round < rounds)); do
    round=$((round + 1))
    for path in / /feed/ /wp-json/; do
      code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 30 \
        -H 'Host: staging.russetleaf.dev' \
        "${STAGING_GATEWAY}${path}" || true)"
      requests=$((requests + 1))
      if [[ "${code}" =~ ^5 || "${code}" == "000" ]]; then
        errors=$((errors + 1))
      fi
    done
    sleep "${POLL_SECONDS}"
  done
  restarts="$(prometheus_value "sum(max_over_time(kube_pod_container_status_restarts_total{namespace=\"${NAMESPACE}\"}[2h]))")"
  oom="$(prometheus_value "sum(max_over_time(kube_pod_container_status_last_terminated_reason{namespace=\"${NAMESPACE}\", reason=\"OOMKilled\"}[2h]))")"
  summary "" "## Soak (${soak_minutes} minutes)" "" \
    "- Requests through the Gateway: ${requests}, of which 5xx or no answer: ${errors}" \
    "- Container restarts in ${NAMESPACE} (Prometheus): ${restarts}" \
    "- OOM kills in ${NAMESPACE} (Prometheus): ${oom}"
  if ((errors > 0 || restarts > 0 || oom > 0)); then
    summary "- **Soak:** FAIL"
    die "${ERR_CHECK}" "the soak found ${errors} failed request(s), ${restarts} restart(s) and ${oom} OOM kill(s)"
  fi
  summary "- **Soak:** PASS"
  log_ok "The soak found no error, restart or OOM kill"
}

########################################
# PHP fatal errors, parse errors and warnings in the staging pods' logs since the run
# began, from Loki's tenant apps
# Globals:
#   arguments, NAMESPACE, LOKI_URL (read)
# Arguments:
#   None
########################################
function cmd_php_errors() {
  local start now seconds count

  need_arguments 1 "START"
  start="${arguments[0]}"
  if [[ ! "${start}" =~ ^[0-9]+$ ]]; then
    die "${ERR_USAGE}" "START is seconds since the epoch"
  fi
  log_step "PHP errors in Loki since the run began"
  now="$(date +%s)"
  seconds=$((now - start + 60))
  count="$(curl -sS --fail -G -H 'X-Scope-OrgID: apps' \
    --data-urlencode "query=sum(count_over_time({namespace=\"${NAMESPACE}\"} |~ \"PHP (Fatal error|Parse error|Warning)\" [${seconds}s]))" \
    "${LOKI_URL}/loki/api/v1/query" |
    jq -r '(.data.result[0].value[1] // "0") | tonumber | floor')"
  summary "" "## PHP errors" "" "- PHP fatal errors, parse errors and warnings in ${NAMESPACE} during the run (Loki): ${count}"
  if ((count > 0)); then
    summary "- **PHP errors:** FAIL"
    die "${ERR_CHECK}" "${count} PHP error line(s) in ${NAMESPACE}'s logs during the run"
  fi
  summary "- **PHP errors:** PASS"
  log_ok "No PHP error in the logs"
}

########################################
# Delete a staging Application with cascade (its resources, the restore's staging area
# and the MariaDB's ephemeral data with it) and wait until it is gone; the root
# Application then recreates it from Git, not synced
# Globals:
#   arguments, timeout_seconds, POLL_SECONDS (read)
# Arguments:
#   None
########################################
function cmd_delete() {
  local app before after response status attempt=0 attempts

  need_arguments 1 "APP"
  app="${arguments[0]}"
  check_app "${app}"
  log_step "Delete ${app} with cascade"
  before="$(get_app "${app}" | jq -r '.metadata.uid // ""')"
  if [[ -z "${before}" ]]; then
    summary "- **Delete ${app}:** PASS, not present"
    log_ok "${app} does not exist"
    return 0
  fi
  response="$(argocd_api DELETE "applications/${app}?cascade=true&propagationPolicy=foreground")"
  status="${response##*$'\n'}"
  if [[ "${status}" != "200" ]]; then
    summary "- **Delete ${app}:** FAIL, Argo CD answered HTTP ${status}"
    die "${ERR_CHECK}" "Argo CD refused to delete ${app} (HTTP ${status})"
  fi
  attempts=$((timeout_seconds / POLL_SECONDS + 1))
  while ((attempt < attempts)); do
    attempt=$((attempt + 1))
    sleep "${POLL_SECONDS}"
    after="$(get_app "${app}" | jq -r '.metadata.uid // ""')"
    if [[ "${after}" != "${before}" ]]; then
      summary "- **Delete ${app}:** PASS"
      log_ok "${app} deleted"
      return 0
    fi
  done
  summary "- **Delete ${app}:** FAIL, still present after ${timeout_seconds} seconds"
  die "${ERR_CHECK}" "${app} is still being deleted after ${timeout_seconds} seconds"
}

########################################
# Wait until nothing the run made is left in wordpress-staging
# Globals:
#   NAMESPACE, KUBECTL_TIMEOUT, timeout_seconds, POLL_SECONDS (read)
# Arguments:
#   None
########################################
function cmd_check_empty() {
  local left="" attempt=0 attempts

  need_arguments 0 "no arguments"
  log_step "Check that nothing is left in ${NAMESPACE}"
  attempts=$((timeout_seconds / POLL_SECONDS + 1))
  while ((attempt < attempts)); do
    attempt=$((attempt + 1))
    left="$(kubectl "${KUBECTL_TIMEOUT}" -n "${NAMESPACE}" get all,pvc,mariadb,restores -o name)"
    if [[ -z "${left}" ]]; then
      summary "- **Nothing left in ${NAMESPACE}:** PASS"
      log_ok "${NAMESPACE} is empty"
      return 0
    fi
    sleep "${POLL_SECONDS}"
  done
  summary "- **Nothing left in ${NAMESPACE}:** FAIL, $(wc -l <<<"${left}") object(s) remain"
  log_error "Left in ${NAMESPACE}:"
  printf '%s\n' "${left}" >&2
  die "${ERR_CHECK}" "${NAMESPACE} is not empty after ${timeout_seconds} seconds"
}

########################################
# Post the run's result and summary to #rl-onprem-staging with the bot's token, read
# from its file into curl's standard input
# Globals:
#   arguments, SLACK_API, SLACK_CHANNEL, slack_token_file, results_dir,
#   GITHUB_SERVER_URL, GITHUB_REPOSITORY, GITHUB_RUN_ID (read)
# Arguments:
#   None
########################################
function cmd_notify() {
  local result version run_url="" text body answer

  need_arguments 2 "RESULT and VERSION"
  result="${arguments[0]}"
  version="${arguments[1]}"
  if [[ ! -s "${slack_token_file}" ]]; then
    die "${ERR_CONFIG}" "the Slack token file ${slack_token_file} is missing or empty"
  fi
  log_step "Post the result to ${SLACK_CHANNEL}"
  if [[ -n "${GITHUB_RUN_ID:-}" ]]; then
    run_url="${GITHUB_SERVER_URL:-https://github.com}/${GITHUB_REPOSITORY:-}/actions/runs/${GITHUB_RUN_ID}"
  fi
  text="staging-test ${result} for russetleaf-wordpress ${version}${run_url:+ (${run_url})}"
  if [[ -f "${results_dir}/summary.md" ]]; then
    text+=$'\n'"$(grep -E '^- ' "${results_dir}/summary.md" | head -c 3500)"
  fi
  body="$(jq -n --arg channel "${SLACK_CHANNEL}" --arg text "${text}" '{channel: $channel, text: $text}')"
  answer="$(auth_header "${slack_token_file}" |
    curl -sS --fail -X POST -H 'Content-Type: application/json; charset=utf-8' --header @- \
      --data "${body}" "${SLACK_API}/chat.postMessage")"
  if [[ "$(jq -r '.ok' <<<"${answer}")" != "true" ]]; then
    die "${ERR_CHECK}" "Slack refused the post: $(jq -r '.error // "no error given"' <<<"${answer}")"
  fi
  log_ok "Posted to ${SLACK_CHANNEL}"
}

########################################
# Main function
# Arguments:
#   $@ (optional): Options passed to the script
########################################
function main() {
  init_script
  # shellcheck source=../lib/common.sh
  source "${SCRIPT_DIR}/../lib/common.sh"
  install_traps
  parse_params "$@"
  init_colors "${no_color}"
  if [[ "${verbose}" == "true" ]]; then
    enable_trace
  fi

  case "${command}" in
    check-inputs) cmd_check_inputs ;;
    sync) cmd_sync ;;
    wait-healthy) cmd_wait_healthy ;;
    wait-restore) cmd_wait_restore ;;
    run-job) cmd_run_job ;;
    soak) cmd_soak ;;
    php-errors) cmd_php_errors ;;
    delete) cmd_delete ;;
    check-empty) cmd_check_empty ;;
    notify) cmd_notify ;;
    *) die "${ERR_USAGE}" "unknown command: ${command} (see ${SCRIPT_NAME} --help)" ;;
  esac
}

########################################
# Invoke main function
########################################
main "$@"
