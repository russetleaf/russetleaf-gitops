#!/usr/bin/env bash
# shellcheck source-path=SCRIPTDIR
set -Eeuo pipefail

# rotate-secrets.sh
#
# Rotates the passwords the on-premises cluster generates for itself (Phase 1 step 4.5;
# ADR 1047; the Phase 1 design's "the rotation job"). It runs as the CronJob
# secret-rotation in the namespace wordpress every quarter, and by hand as the first
# response to a leak (platform/secret-rotation/README.md):
#
#   1. The MariaDB users wordpress_a and wordpress_b, alternately: a new password for the
#      user WordPress does not use, through External Secrets (the force-sync annotation
#      on its ExternalSecret; MariaDB Operator applies the new Secret), and a login with
#      it; then the Secret wordpress-db-active switches to that user, WordPress restarts
#      once it exists, no session of the old user remains, and the old user gets a new
#      password too. It stops at the first failed check, before the old user changes.
#   2. MariaDB's root, which the backup Job also connects as: a new random value in the
#      Secret mariadb-root, which MariaDB Operator applies with ALTER USER and reverts if
#      that fails; the script waits for the MariaDB to be ready and checks a login, and
#      puts the old value back if the new one was not applied.
#   3. Valkey's ACL users: new passwords through External Secrets, a Valkey restart (its
#      init container hashes the new passwords into the ACL file), a login as
#      wordpress, then a WordPress restart once it exists.
#   4. A report to #rl-deploys, when a Slack token file is given. A failed run, or none
#      successful for 100 days, fires SecretRotationFailed (kube-state-metrics).
#
# It never prints a password (except in --verbose's trace, which is never used on
# rl-onprem), and never passes one on a command line: logins read a client option file
# from a pipe, Valkey's password comes from the environment, and Secrets are patched
# from standard input.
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
  readonly POLL_SECONDS=5
  readonly ROOT_CHARSET='A-Za-z0-9'
  readonly ROOT_LENGTH=32

  # Exit codes (any other non-zero code is that of a failed command)
  readonly ERR_CHECK=1   # A check failed: a login, a timeout, sessions left
  readonly ERR_USAGE=64  # Invalid option or missing argument
  readonly ERR_CONFIG=78 # A file or object the script needs is missing

  # Global variables
  no_color="false"
  verbose="false"
  namespace="wordpress"
  mariadb_host="mariadb-primary.wordpress.svc.cluster.local"
  valkey_host="valkey.wordpress.svc.cluster.local"
  ca_file="/etc/russetleaf/internal-ca/ca.crt"
  slack_token_file=""
  slack_channel="#rl-deploys"
  timeout_seconds=600
  only=""
  done_parts=()
}

########################################
# Parse script parameters
# Globals:
#   no_color, verbose, namespace, mariadb_host, valkey_host, ca_file,
#   slack_token_file, slack_channel, timeout_seconds, only (set)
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
      --namespace | --mariadb-host | --valkey-host | --ca-file | --slack-token-file | \
        --slack-channel | --timeout | --only)
        if [[ $# -eq 0 || -z "$1" ]]; then
          die "${ERR_USAGE}" "${param} needs a value (see ${SCRIPT_NAME} --help)"
        fi
        case "${param}" in
          --namespace) namespace="$1" ;;
          --mariadb-host) mariadb_host="$1" ;;
          --valkey-host) valkey_host="$1" ;;
          --ca-file) ca_file="$1" ;;
          --slack-token-file) slack_token_file="$1" ;;
          --slack-channel) slack_channel="$1" ;;
          --timeout) timeout_seconds="$1" ;;
          --only) only="$1" ;;
        esac
        shift
        ;;
      *)
        die "${ERR_USAGE}" "invalid option: ${param} (see ${SCRIPT_NAME} --help)"
        ;;
    esac
  done

  if [[ ! "${timeout_seconds}" =~ ^[0-9]+$ ]]; then
    die "${ERR_USAGE}" "--timeout needs a number of seconds"
  fi
  case "${only}" in
    "" | wordpress-users | root | valkey) ;;
    *) die "${ERR_USAGE}" "--only takes wordpress-users, root or valkey" ;;
  esac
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
Usage: ${SCRIPT_NAME} [options]

Rotates the MariaDB users wordpress_a and wordpress_b (alternately, with no
downtime), MariaDB's root and Valkey's ACL users, in that order, and reports the
result to Slack. Runs inside the cluster as the CronJob secret-rotation.

Available options:
  -h|--help                Display help
  --namespace NS           Namespace of MariaDB, Valkey and WordPress (default: wordpress)
  --mariadb-host HOST      MariaDB's primary Service
                           (default: mariadb-primary.wordpress.svc.cluster.local)
  --valkey-host HOST       Valkey's Service (default: valkey.wordpress.svc.cluster.local)
  --ca-file FILE           The internal CA's root certificate, to verify MariaDB's
                           server certificate (default: /etc/russetleaf/internal-ca/ca.crt)
  --slack-token-file FILE  A Slack bot token, to post the result; no post without it
  --slack-channel CHANNEL  Where to post (default: #rl-deploys)
  --timeout SECONDS        How long to wait for each change to take effect (default: 600)
  --only PART              Rotate one part only: wordpress-users, root or valkey
  -n|--no-color            Turn off text colors (also off when NO_COLOR is set, or the
                           output is not a terminal)
  -v|--verbose             Trace every command. The trace shows the values the
                           script handles, passwords included: never on rl-onprem

Exit codes:
  0    Success
  1    A check failed (a login, a timeout, sessions of the old user left)
  64   Invalid option or missing argument
  78   A file or object the script needs is missing
  Any other non-zero code is that of the command that failed.
EOF
}

########################################
# Read one key of a Secret, decoded; empty when the key is missing
# Globals:
#   namespace (read)
# Arguments:
#   $1 (required): Secret name
#   $2 (required): Key
# Outputs:
#   Writes the value to stdout
########################################
function secret_value() {
  local name="$1" key="$2" encoded

  encoded="$(kubectl -n "${namespace}" get secret "${name}" -o "jsonpath={.data.${key}}")"
  if [[ -n "${encoded}" ]]; then
    printf '%s' "${encoded}" | base64 -d
  fi
}

########################################
# Write string values into a Secret, from standard input (merge patch)
# Globals:
#   namespace (read)
# Arguments:
#   $1 (required): Secret name
#   $@ (required): key=value pairs, after the name; values hold no quote or backslash
########################################
function patch_secret() {
  local name="$1" pair patch="" separator=""
  shift

  for pair in "$@"; do
    patch+="${separator}\"${pair%%=*}\":\"${pair#*=}\""
    separator=","
  done
  printf '{"stringData":{%s}}' "${patch}" |
    kubectl -n "${namespace}" patch secret "${name}" --type merge --patch-file /dev/stdin >/dev/null
}

########################################
# Ask External Secrets to generate new values for an ExternalSecret's Secret
# Globals:
#   namespace (read)
# Arguments:
#   $1 (required): ExternalSecret name
########################################
function force_sync() {
  local name="$1"

  kubectl -n "${namespace}" annotate externalsecret "${name}" \
    "force-sync=$(date +%s)" --overwrite >/dev/null
}

########################################
# Wait until a Secret's key holds a value other than the old one
# Globals:
#   POLL_SECONDS, timeout_seconds, ERR_CHECK (read)
# Arguments:
#   $1 (required): Secret name
#   $2 (required): Key
#   $3 (required): The old value
########################################
function wait_secret_changed() {
  local name="$1" key="$2" old="$3" waited=0

  while [[ "$(secret_value "${name}" "${key}")" == "${old}" ]]; do
    if ((waited >= timeout_seconds)); then
      fail "${ERR_CHECK}" "the Secret ${name} got no new ${key} within ${timeout_seconds} s"
    fi
    sleep "${POLL_SECONDS}"
    waited=$((waited + POLL_SECONDS))
  done
}

########################################
# Run a statement on MariaDB's primary as a user, over TLS with the server's certificate
# verified. The password reaches the client in an option file read from a pipe.
# Globals:
#   mariadb_host, ca_file (read)
# Arguments:
#   $1 (required): Database user
#   $2 (required): Password
#   $3 (required): SQL statement
# Outputs:
#   Writes the result, without column names, to stdout
# Returns:
#   The client's exit code
########################################
function mariadb_query() {
  local user="$1" password="$2" sql="$3"

  mariadb --defaults-extra-file=<(printf '[client]\nuser=%s\npassword=%s\n' "${user}" "${password}") \
    --host="${mariadb_host}" --ssl --ssl-ca="${ca_file}" --ssl-verify-server-cert \
    --connect-timeout=5 --batch --skip-column-names --execute="${sql}" 2>/dev/null
}

########################################
# Wait until a user can log in to MariaDB with a password
# Globals:
#   POLL_SECONDS, timeout_seconds (read)
# Arguments:
#   $1 (required): Database user
#   $2 (required): Password
# Returns:
#   0 once the login works, 1 after the timeout
########################################
function wait_login() {
  local user="$1" password="$2" waited=0

  until mariadb_query "${user}" "${password}" "SELECT 1" >/dev/null; do
    if ((waited >= timeout_seconds)); then
      return 1
    fi
    sleep "${POLL_SECONDS}"
    waited=$((waited + POLL_SECONDS))
  done
}

########################################
# Restart a Deployment if it exists, and wait until its new pods are available
# Globals:
#   namespace, POLL_SECONDS, timeout_seconds, ERR_CHECK (read)
# Arguments:
#   $1 (required): Deployment name
########################################
function restart_deployment() {
  local name="$1" waited=0 state generation observed updated available replicas

  if [[ -z "$(kubectl -n "${namespace}" get deployment "${name}" --ignore-not-found -o name)" ]]; then
    log_warn "no Deployment ${name} in ${namespace}: nothing to restart"
    return 0
  fi
  kubectl -n "${namespace}" rollout restart deployment "${name}" >/dev/null
  while :; do
    sleep "${POLL_SECONDS}"
    waited=$((waited + POLL_SECONDS))
    state="$(kubectl -n "${namespace}" get deployment "${name}" -o \
      'jsonpath={.metadata.generation} {.status.observedGeneration} {.status.updatedReplicas} {.status.availableReplicas} {.spec.replicas}')"
    read -r generation observed updated available replicas <<<"${state}"
    if ((${observed:-0} >= ${generation:-1} && ${updated:-0} == ${replicas:-1} && ${available:-0} == ${replicas:-1})); then
      log_ok "Deployment ${name} restarted"
      return 0
    fi
    if ((waited >= timeout_seconds)); then
      fail "${ERR_CHECK}" "Deployment ${name} did not finish restarting within ${timeout_seconds} s"
    fi
  done
}

########################################
# Wait until the MariaDB reports Ready
# Globals:
#   namespace, POLL_SECONDS, timeout_seconds (read)
# Arguments:
#   None
# Returns:
#   0 once ready, 1 after the timeout
########################################
function wait_mariadb_ready() {
  local waited=0

  until [[ "$(kubectl -n "${namespace}" get mariadb mariadb -o \
    'jsonpath={.status.conditions[?(@.type=="Ready")].status}')" == "True" ]]; do
    if ((waited >= timeout_seconds)); then
      return 1
    fi
    sleep "${POLL_SECONDS}"
    waited=$((waited + POLL_SECONDS))
  done
}

########################################
# Check that the tools and files the script needs are there
# Globals:
#   ca_file, ERR_CONFIG (read)
# Arguments:
#   None
########################################
function check_prerequisites() {
  local tool

  log_step "Checking the prerequisites"
  for tool in kubectl mariadb valkey-cli base64 date; do
    command -v "${tool}" >/dev/null || fail "${ERR_CONFIG}" "${tool} is not installed"
  done
  [[ -r "${ca_file}" ]] || fail "${ERR_CONFIG}" "cannot read the CA certificate ${ca_file}"
  if [[ -n "${slack_token_file}" && ! -r "${slack_token_file}" ]]; then
    log_warn "cannot read the Slack token ${slack_token_file}: the result is not posted"
    slack_token_file=""
  fi
  log_ok "Prerequisites found"
}

########################################
# Rotate the MariaDB users wordpress_a and wordpress_b, the inactive one first
# Globals:
#   ERR_CHECK, ERR_CONFIG, timeout_seconds (read); done_parts (changed)
# Arguments:
#   None
########################################
function rotate_wordpress_users() {
  local active inactive old_password new_password sessions waited=0

  log_step "Rotating the MariaDB users wordpress_a and wordpress_b"
  wait_mariadb_ready || fail "${ERR_CHECK}" "the MariaDB mariadb is not ready"
  active="$(secret_value wordpress-db-active username)"
  if [[ -z "${active}" ]]; then
    # First run: wordpress_a becomes the active user, with its current password.
    old_password="$(secret_value mariadb-wordpress-a password)"
    [[ -n "${old_password}" ]] || fail "${ERR_CONFIG}" "the Secret mariadb-wordpress-a has no password"
    patch_secret wordpress-db-active username=wordpress_a "password=${old_password}"
    active="wordpress_a"
    log_ok "First run: wordpress-db-active set to wordpress_a"
  fi
  case "${active}" in
    wordpress_a) inactive="wordpress_b" ;;
    wordpress_b) inactive="wordpress_a" ;;
    *) fail "${ERR_CONFIG}" "wordpress-db-active names an unknown user: ${active}" ;;
  esac

  # 1. The inactive user's new password, applied by the operator.
  old_password="$(secret_value "mariadb-${inactive/_/-}" password)"
  force_sync "mariadb-${inactive/_/-}"
  wait_secret_changed "mariadb-${inactive/_/-}" password "${old_password}"
  new_password="$(secret_value "mariadb-${inactive/_/-}" password)"
  wait_login "${inactive}" "${new_password}" ||
    fail "${ERR_CHECK}" "${inactive} cannot log in with its new password; ${active} stays active and unchanged"
  log_ok "${inactive} logs in with its new password"

  # 2. WordPress switches to it.
  patch_secret wordpress-db-active "username=${inactive}" "password=${new_password}"
  log_ok "wordpress-db-active switched to ${inactive}"
  restart_deployment wordpress

  # 3. No session of the old user remains.
  until sessions="$(mariadb_query root "$(secret_value mariadb-root password)" \
    "SELECT COUNT(*) FROM information_schema.PROCESSLIST WHERE USER = '${active}'")" &&
    [[ "${sessions}" == "0" ]]; do
    if ((waited >= timeout_seconds)); then
      fail "${ERR_CHECK}" "sessions of ${active} remain after ${timeout_seconds} s; ${active} keeps its password"
    fi
    sleep "${POLL_SECONDS}"
    waited=$((waited + POLL_SECONDS))
  done
  log_ok "No session of ${active} remains"

  # 4. The old user's new password.
  old_password="$(secret_value "mariadb-${active/_/-}" password)"
  force_sync "mariadb-${active/_/-}"
  wait_secret_changed "mariadb-${active/_/-}" password "${old_password}"
  new_password="$(secret_value "mariadb-${active/_/-}" password)"
  wait_login "${active}" "${new_password}" ||
    fail "${ERR_CHECK}" "${active} cannot log in with its new password (not in use; the operator applies it at its next reconcile)"
  log_ok "${active} logs in with its new password; ${inactive} is now active"
  done_parts+=("wordpress users (${inactive} now active)")
}

########################################
# Generate a random root password
# Globals:
#   ROOT_CHARSET, ROOT_LENGTH (read)
# Arguments:
#   None
# Outputs:
#   Writes the password to stdout
########################################
function new_root_password() {
  head -c 96 /dev/urandom | base64 | tr -dc "${ROOT_CHARSET}" | cut -c "1-${ROOT_LENGTH}"
}

########################################
# Rotate MariaDB's root password through the Secret mariadb-root
# Globals:
#   ROOT_LENGTH, ERR_CHECK, ERR_CONFIG (read); done_parts (changed)
# Arguments:
#   None
########################################
function rotate_root() {
  local old_password new_password

  log_step "Rotating MariaDB's root password"
  wait_mariadb_ready || fail "${ERR_CHECK}" "the MariaDB mariadb is not ready"
  old_password="$(secret_value mariadb-root password)"
  [[ -n "${old_password}" ]] || fail "${ERR_CONFIG}" "the Secret mariadb-root has no password"
  new_password="$(new_root_password)"
  [[ "${#new_password}" -eq "${ROOT_LENGTH}" ]] || fail "${ERR_CHECK}" "could not generate a root password"
  patch_secret mariadb-root "password=${new_password}"
  # The operator changes root, then updates its data plane, which restarts the members
  # one at a time; a failed change it reverts.
  sleep "${POLL_SECONDS}"
  if wait_mariadb_ready && wait_login root "${new_password}"; then
    log_ok "root logs in with its new password"
    done_parts+=("root")
    return 0
  fi
  if mariadb_query root "${old_password}" "SELECT 1" >/dev/null; then
    patch_secret mariadb-root "password=${old_password}"
    fail "${ERR_CHECK}" "the operator did not apply root's new password; the old one is back in mariadb-root"
  fi
  fail "${ERR_CHECK}" "root logs in with neither password: see the SecretRotationFailed runbook"
}

########################################
# Rotate Valkey's ACL users' passwords
# Globals:
#   valkey_host, ERR_CHECK, POLL_SECONDS, timeout_seconds (read); done_parts (changed)
# Arguments:
#   None
########################################
function rotate_valkey() {
  local old_password new_password reply waited=0

  log_step "Rotating Valkey's ACL users"
  old_password="$(secret_value valkey-users wordpress)"
  force_sync valkey-users
  wait_secret_changed valkey-users wordpress "${old_password}"
  restart_deployment valkey
  new_password="$(secret_value valkey-users wordpress)"
  until reply="$(VALKEYCLI_AUTH="${new_password}" REDISCLI_AUTH="${new_password}" \
    valkey-cli -h "${valkey_host}" --user wordpress --no-auth-warning ping 2>&1)" &&
    [[ "${reply}" == "PONG" ]]; do
    if ((waited >= timeout_seconds)); then
      fail "${ERR_CHECK}" "Valkey refuses wordpress's new password"
    fi
    sleep "${POLL_SECONDS}"
    waited=$((waited + POLL_SECONDS))
  done
  log_ok "Valkey answers wordpress with its new password"
  restart_deployment wordpress
  done_parts+=("valkey")
}

########################################
# Post the result to Slack, if a token file was given; never fails the run
# Globals:
#   slack_token_file, slack_channel (read)
# Arguments:
#   $1 (required): The message
########################################
function report() {
  local text="$1"

  if [[ -z "${slack_token_file}" ]]; then
    return 0
  fi
  if ! curl -sS --fail --max-time 20 -H @<(printf 'Authorization: Bearer %s\n' "$(cat "${slack_token_file}")") \
    -H 'Content-type: application/json; charset=utf-8' \
    --data "{\"channel\":\"${slack_channel}\",\"text\":\"${text}\"}" \
    https://slack.com/api/chat.postMessage >/dev/null; then
    log_warn "could not post the result to Slack"
  fi
}

########################################
# Report a failure and exit
# Globals:
#   namespace (read)
# Arguments:
#   $1 (required): Exit code
#   $@ (required): Message text, after the exit code
########################################
function fail() {
  local code="$1"
  shift
  trap - EXIT
  report ":x: secret-rotation in ${namespace} failed: $*"
  die "${code}" "$*"
}

########################################
# Report an unexpected exit (a failed command), from the EXIT trap
# Globals:
#   namespace (read)
# Arguments:
#   $1 (required): Exit code
########################################
function on_exit() {
  local code="$1"

  if ((code != 0)); then
    report ":x: secret-rotation in ${namespace} failed with exit code ${code} (see the Job's log)"
  fi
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
  trap 'on_exit "$?"' EXIT

  check_prerequisites
  if [[ -z "${only}" || "${only}" == "wordpress-users" ]]; then
    rotate_wordpress_users
  fi
  if [[ -z "${only}" || "${only}" == "root" ]]; then
    rotate_root
  fi
  if [[ -z "${only}" || "${only}" == "valkey" ]]; then
    rotate_valkey
  fi

  log_step "Done"
  log_ok "Rotated: ${done_parts[*]}"
  report ":white_check_mark: secret-rotation in ${namespace} rotated: ${done_parts[*]}"
}

########################################
# Invoke main function
########################################
main "$@"
