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
#   4. WordPress's keys and salts (step 5.2, decision 2A), once their ExternalSecret
#      exists: new values through External Secrets (the force-sync annotation on
#      wordpress-salts), then a WordPress restart, which signs everyone out.
#   It posts nothing itself: Alertmanager reports a successful run to #rl-deploys
#   (SecretRotationSucceeded) and a failed one, or none successful for 100 days, to
#   #rl-security (SecretRotationFailed), both from kube-state-metrics' Job metrics.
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
  # Every API call gives up after 30 seconds instead of hanging the run
  readonly KUBECTL_TIMEOUT="--request-timeout=30s"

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
  # Each wait ends after this many seconds of the clock, or as many polls; the CronJob
  # gives 300, and a run's 16 waits then fit its activeDeadlineSeconds.
  timeout_seconds=600
  only=""
  done_parts=()
}

########################################
# Parse script parameters
# Globals:
#   no_color, verbose, namespace, mariadb_host, valkey_host, ca_file,
#   timeout_seconds, only (set)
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
      --namespace | --mariadb-host | --valkey-host | --ca-file | --timeout | --only)
        if [[ $# -eq 0 || -z "$1" ]]; then
          die "${ERR_USAGE}" "${param} needs a value (see ${SCRIPT_NAME} --help)"
        fi
        case "${param}" in
          --namespace) namespace="$1" ;;
          --mariadb-host) mariadb_host="$1" ;;
          --valkey-host) valkey_host="$1" ;;
          --ca-file) ca_file="$1" ;;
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
    "" | wordpress-users | root | valkey | salts) ;;
    *) die "${ERR_USAGE}" "--only takes wordpress-users, root, valkey or salts" ;;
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
downtime), MariaDB's root, Valkey's ACL users and WordPress's keys and salts, in
that order. Runs inside the
cluster as the CronJob secret-rotation; Alertmanager reports its result.

Available options:
  -h|--help                Display help
  --namespace NS           Namespace of MariaDB, Valkey and WordPress (default: wordpress)
  --mariadb-host HOST      MariaDB's primary Service
                           (default: mariadb-primary.wordpress.svc.cluster.local)
  --valkey-host HOST       Valkey's Service (default: valkey.wordpress.svc.cluster.local)
  --ca-file FILE           The internal CA's root certificate, to verify MariaDB's
                           server certificate (default: /etc/russetleaf/internal-ca/ca.crt)
  --timeout SECONDS        How long to wait for each change to take effect (default: 600)
  --only PART              Rotate one part only: wordpress-users, root, valkey or salts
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

  encoded="$(kubectl "${KUBECTL_TIMEOUT}" -n "${namespace}" get secret "${name}" -o "jsonpath={.data.${key}}")"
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
    kubectl "${KUBECTL_TIMEOUT}" -n "${namespace}" patch secret "${name}" --type merge --patch-file /dev/stdin >/dev/null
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

  kubectl "${KUBECTL_TIMEOUT}" -n "${namespace}" annotate externalsecret "${name}" \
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
  local name="$1" key="$2" old="$3" waited=0 deadline

  deadline=$((SECONDS + timeout_seconds))

  while [[ "$(secret_value "${name}" "${key}")" == "${old}" ]]; do
    if ((waited >= timeout_seconds || SECONDS >= deadline)); then
      die "${ERR_CHECK}" "the Secret ${name} got no new ${key} within ${timeout_seconds} s"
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
  local user="$1" password="$2" waited=0 deadline

  deadline=$((SECONDS + timeout_seconds))

  until mariadb_query "${user}" "${password}" "SELECT 1" >/dev/null; do
    if ((waited >= timeout_seconds || SECONDS >= deadline)); then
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
  local name="$1" waited=0 deadline state generation observed updated available replicas

  deadline=$((SECONDS + timeout_seconds))

  if [[ -z "$(kubectl "${KUBECTL_TIMEOUT}" -n "${namespace}" get deployment "${name}" --ignore-not-found -o name)" ]]; then
    log_warn "no Deployment ${name} in ${namespace}: nothing to restart"
    return 0
  fi
  kubectl "${KUBECTL_TIMEOUT}" -n "${namespace}" rollout restart deployment "${name}" >/dev/null
  while :; do
    sleep "${POLL_SECONDS}"
    waited=$((waited + POLL_SECONDS))
    state="$(kubectl "${KUBECTL_TIMEOUT}" -n "${namespace}" get deployment "${name}" -o \
      'jsonpath={.metadata.generation} {.status.observedGeneration} {.status.updatedReplicas} {.status.availableReplicas} {.spec.replicas}')"
    read -r generation observed updated available replicas <<<"${state}"
    if ((${observed:-0} >= ${generation:-1} && ${updated:-0} == ${replicas:-1} && ${available:-0} == ${replicas:-1})); then
      log_ok "Deployment ${name} restarted"
      return 0
    fi
    if ((waited >= timeout_seconds || SECONDS >= deadline)); then
      die "${ERR_CHECK}" "Deployment ${name} did not finish restarting within ${timeout_seconds} s"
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
  local waited=0 deadline

  deadline=$((SECONDS + timeout_seconds))

  until [[ "$(kubectl "${KUBECTL_TIMEOUT}" -n "${namespace}" get mariadb mariadb -o \
    'jsonpath={.status.conditions[?(@.type=="Ready")].status}')" == "True" ]]; do
    if ((waited >= timeout_seconds || SECONDS >= deadline)); then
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
    command -v "${tool}" >/dev/null || die "${ERR_CONFIG}" "${tool} is not installed"
  done
  [[ -r "${ca_file}" ]] || die "${ERR_CONFIG}" "cannot read the CA certificate ${ca_file}"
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
  local active inactive old_password new_password sessions waited=0 deadline

  log_step "Rotating the MariaDB users wordpress_a and wordpress_b"
  wait_mariadb_ready || die "${ERR_CHECK}" "the MariaDB mariadb is not ready"
  active="$(secret_value wordpress-db-active username)"
  if [[ -z "${active}" ]]; then
    # First run: wordpress_a becomes the active user, with its current password.
    old_password="$(secret_value mariadb-wordpress-a password)"
    [[ -n "${old_password}" ]] || die "${ERR_CONFIG}" "the Secret mariadb-wordpress-a has no password"
    patch_secret wordpress-db-active username=wordpress_a "password=${old_password}"
    active="wordpress_a"
    log_ok "First run: wordpress-db-active set to wordpress_a"
  fi
  case "${active}" in
    wordpress_a) inactive="wordpress_b" ;;
    wordpress_b) inactive="wordpress_a" ;;
    *) die "${ERR_CONFIG}" "wordpress-db-active names an unknown user: ${active}" ;;
  esac

  # 1. The inactive user's new password, applied by the operator.
  old_password="$(secret_value "mariadb-${inactive/_/-}" password)"
  force_sync "mariadb-${inactive/_/-}"
  wait_secret_changed "mariadb-${inactive/_/-}" password "${old_password}"
  new_password="$(secret_value "mariadb-${inactive/_/-}" password)"
  wait_login "${inactive}" "${new_password}" ||
    die "${ERR_CHECK}" "${inactive} cannot log in with its new password; ${active} stays active and unchanged"
  log_ok "${inactive} logs in with its new password"

  # 2. WordPress switches to it.
  patch_secret wordpress-db-active "username=${inactive}" "password=${new_password}"
  log_ok "wordpress-db-active switched to ${inactive}"
  restart_deployment wordpress

  # 3. No session of the old user remains.
  deadline=$((SECONDS + timeout_seconds))
  until sessions="$(mariadb_query root "$(secret_value mariadb-root password)" \
    "SELECT COUNT(*) FROM information_schema.PROCESSLIST WHERE USER = '${active}'")" &&
    [[ "${sessions}" == "0" ]]; do
    if ((waited >= timeout_seconds || SECONDS >= deadline)); then
      die "${ERR_CHECK}" "sessions of ${active} remain after ${timeout_seconds} s; ${active} keeps its password"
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
    die "${ERR_CHECK}" "${active} cannot log in with its new password (not in use; the operator applies it at its next reconcile)"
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
  wait_mariadb_ready || die "${ERR_CHECK}" "the MariaDB mariadb is not ready"
  old_password="$(secret_value mariadb-root password)"
  [[ -n "${old_password}" ]] || die "${ERR_CONFIG}" "the Secret mariadb-root has no password"
  new_password="$(new_root_password)"
  [[ "${#new_password}" -eq "${ROOT_LENGTH}" ]] || die "${ERR_CHECK}" "could not generate a root password"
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
    die "${ERR_CHECK}" "the operator did not apply root's new password; the old one is back in mariadb-root"
  fi
  die "${ERR_CHECK}" "root logs in with neither password: see the SecretRotationFailed runbook"
}

########################################
# Rotate Valkey's ACL users' passwords
# Globals:
#   valkey_host, ERR_CHECK, POLL_SECONDS, timeout_seconds (read); done_parts (changed)
# Arguments:
#   None
########################################
function rotate_valkey() {
  local old_password new_password reply waited=0 deadline

  log_step "Rotating Valkey's ACL users"
  old_password="$(secret_value valkey-users wordpress)"
  force_sync valkey-users
  wait_secret_changed valkey-users wordpress "${old_password}"
  restart_deployment valkey
  new_password="$(secret_value valkey-users wordpress)"
  deadline=$((SECONDS + timeout_seconds))
  until reply="$(VALKEYCLI_AUTH="${new_password}" REDISCLI_AUTH="${new_password}" \
    valkey-cli -h "${valkey_host}" --user wordpress --no-auth-warning ping 2>&1)" &&
    [[ "${reply}" == "PONG" ]]; do
    if ((waited >= timeout_seconds || SECONDS >= deadline)); then
      die "${ERR_CHECK}" "Valkey refuses wordpress's new password"
    fi
    sleep "${POLL_SECONDS}"
    waited=$((waited + POLL_SECONDS))
  done
  log_ok "Valkey answers wordpress with its new password"
  restart_deployment wordpress
  done_parts+=("valkey")
}

########################################
# Rotate WordPress's keys and salts, once their ExternalSecret exists
# Globals:
#   namespace (read); done_parts (changed)
# Arguments:
#   None
########################################
function rotate_salts() {
  local old_value

  log_step "Rotating WordPress's keys and salts"
  if [[ -z "$(kubectl "${KUBECTL_TIMEOUT}" -n "${namespace}" get externalsecret wordpress-salts --ignore-not-found -o name)" ]]; then
    log_warn "no ExternalSecret wordpress-salts in ${namespace}: nothing to rotate"
    return 0
  fi
  old_value="$(secret_value wordpress-salts AUTH_KEY)"
  force_sync wordpress-salts
  wait_secret_changed wordpress-salts AUTH_KEY "${old_value}"
  log_ok "wordpress-salts has new keys and salts"
  restart_deployment wordpress
  done_parts+=("salts")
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
  if [[ -z "${only}" || "${only}" == "salts" ]]; then
    rotate_salts
  fi

  log_step "Done"
  log_ok "Rotated: ${done_parts[*]}"
}

########################################
# Invoke main function
########################################
main "$@"
