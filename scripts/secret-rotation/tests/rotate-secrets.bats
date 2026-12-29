#!/usr/bin/env bats
# shellcheck source-path=SCRIPTDIR
#
# rotate-secrets.bats
#
# Tests for rotate-secrets.sh. The script runs with an isolated PATH of stubs that keep
# a small fake cluster in files under the test's temporary folder: Secrets (one file per
# key, plain values), Deployments, and the database, which, like MariaDB Operator,
# accepts whatever password a user's Secret holds unless a test refuses it. Nothing
# reaches a real cluster or database.
#
# This program is licensed under the terms of the GNU General Public License v3.0.

# shellcheck source=SCRIPTDIR/../../lib/bats-helpers.bash
source "${BATS_TEST_DIRNAME}/../../lib/bats-helpers.bash"

SCRIPT="${BATS_TEST_DIRNAME}/../rotate-secrets.sh"

########################################
# Build the stubs and a fake cluster holding the Secrets a first run finds
# Globals:
#   BATS_TEST_TMPDIR (read); BIN, STATE (set)
# Arguments:
#   None
########################################
function setup() {
  local util

  make_isolated_bin
  for util in base64 tr cut sed mkdir ls rm printf; do
    ln -s "$(command -v "${util}")" "${BIN}/${util}"
  done
  STATE="${BATS_TEST_TMPDIR}/state"
  export STATE
  mkdir -p "${STATE}/secret/mariadb-wordpress-a" "${STATE}/secret/mariadb-wordpress-b" \
    "${STATE}/secret/mariadb-root" "${STATE}/secret/valkey-users" \
    "${STATE}/secret/wordpress-db-active" "${STATE}/deployment/valkey"
  printf 'a-1' >"${STATE}/secret/mariadb-wordpress-a/password"
  printf 'b-1' >"${STATE}/secret/mariadb-wordpress-b/password"
  printf 'root-1' >"${STATE}/secret/mariadb-root/password"
  printf 'v-1' >"${STATE}/secret/valkey-users/wordpress"
  printf 'cert' >"${BATS_TEST_TMPDIR}/ca.crt"
  : >"${STATE}/calls"

  stub date "1700000000"
  # make_isolated_bin links the real sleep; a link is replaced, never written through
  rm -f "${BIN}/sleep"
  stub_script sleep ":"
  # shellcheck disable=SC2016 # the stub's body expands when the stub runs, not here
  stub_script kubectl '
echo "kubectl $*" >>"${STATE}/calls"
args=("$@")
[[ "${args[0]}" == --request-timeout=30s ]] || { echo "kubectl called without --request-timeout=30s: $*" >&2; exit 1; }
args=("${args[@]:1}")
[[ "${args[0]}" == "-n" ]] && args=("${args[@]:2}")
verb="${args[0]}" kind="${args[1]}" name="${args[2]}"
case "${verb} ${kind}" in
  "get secret")
    key="$(printf "%s" "${args[4]}" | sed -E "s/jsonpath=\{\.data\.(.*)\}/\1/")"
    [[ -f "${STATE}/secret/${name}/${key}" ]] && base64 -w0 <"${STATE}/secret/${name}/${key}"
    exit 0 ;;
  "patch secret")
    body="$(cat)"
    for pair in $(printf "%s" "${body}" | sed -E "s/.*\{\"stringData\":\{(.*)\}\}/\1/" | tr "," " "); do
      key="$(printf "%s" "${pair}" | cut -d: -f1 | tr -d "\"")"
      value="$(printf "%s" "${pair}" | cut -d: -f2- | tr -d "\"")"
      printf "%s" "${value}" >"${STATE}/secret/${name}/${key}"
    done ;;
  "annotate externalsecret")
    [[ -f "${STATE}/no-sync" ]] && exit 0
    for file in "${STATE}/secret/${name}"/*; do
      if [[ "${name}" == valkey-users || "${name}" == wordpress-salts || "${file##*/}" == password ]]; then
        printf "%s-new" "$(cat "${file}")" >"${file}"
      fi
    done ;;
  "get deployment")
    [[ -d "${STATE}/deployment/${name}" ]] || exit 0
    if [[ "${args[3]}" == "--ignore-not-found" ]]; then echo "deployment.apps/${name}"; else echo "2 2 1 1 1"; fi ;;
  "rollout restart") echo restarted >>"${STATE}/deployment/${args[3]}/restarts" ;;
  "get mariadb") echo True ;;
  "get externalsecret") [[ -f "${STATE}/externalsecret-${name}" ]] && echo "externalsecret.external-secrets.io/${name}"; exit 0 ;;
  *) echo "unexpected kubectl call: $*" >&2; exit 1 ;;
esac'
  # shellcheck disable=SC2016 # the stub's body expands when the stub runs, not here
  stub_script mariadb '
# The option file is a pipe: read it once.
options="$(cat "${1#--defaults-extra-file=}")"
user="$(printf "%s\n" "${options}" | sed -n "s/^user=//p")"
password="$(printf "%s\n" "${options}" | sed -n "s/^password=//p")"
case "${user}" in
  root) secret=mariadb-root ;;
  *) secret="mariadb-${user/_/-}" ;;
esac
[[ -f "${STATE}/refuse-${user}" ]] && exit 1
[[ "${password}" == "$(cat "${STATE}/secret/${secret}/password")" ]] || exit 1
for arg in "$@"; do
  [[ "${arg}" == *PROCESSLIST* ]] && { cat "${STATE}/sessions" 2>/dev/null || echo 0; exit 0; }
done
echo 1'
  # shellcheck disable=SC2016 # the stub's body expands when the stub runs, not here
  stub_script valkey-cli '
[[ "${VALKEYCLI_AUTH}" == "$(cat "${STATE}/secret/valkey-users/wordpress")" ]] && echo PONG || echo "WRONGPASS"'
}

########################################
# Run the script against the fake cluster, with a short timeout
# Arguments:
#   $@ (optional): Extra options
########################################
function rotate() {
  run_isolated "${SCRIPT}" --ca-file "${BATS_TEST_TMPDIR}/ca.crt" --timeout 10 "$@"
}

@test "--help shows the options and exit codes, and exits 0" {
  run "${SCRIPT}" --help
  [ "${status}" -eq 0 ]
  [[ "${output}" == *"Usage: rotate-secrets.sh"* ]]
  [[ "${output}" == *"Exit codes:"* ]]
}

@test "an unknown option exits 64" {
  run "${SCRIPT}" --bogus
  [ "${status}" -eq 64 ]
  [[ "${output}" == *"invalid option: --bogus"* ]]
}

@test "an option missing its value exits 64" {
  run "${SCRIPT}" --only
  [ "${status}" -eq 64 ]
  [[ "${output}" == *"--only needs a value"* ]]
}

@test "an unknown part for --only exits 64" {
  run "${SCRIPT}" --only everything
  [ "${status}" -eq 64 ]
  [[ "${output}" == *"--only takes wordpress-users, root, valkey or salts"* ]]
}

@test "a missing CA certificate exits 78" {
  run_isolated "${SCRIPT}" --ca-file "${BATS_TEST_TMPDIR}/missing.crt"
  [ "${status}" -eq 78 ]
  [[ "${output}" == *"cannot read the CA certificate"* ]]
}

@test "a first run makes wordpress_b active and rotates everything" {
  rotate
  [ "${status}" -eq 0 ]
  [ "$(cat "${STATE}/secret/wordpress-db-active/username")" = "wordpress_b" ]
  [ "$(cat "${STATE}/secret/wordpress-db-active/password")" = "b-1-new" ]
  [ "$(cat "${STATE}/secret/mariadb-wordpress-a/password")" = "a-1-new" ]
  [ "$(cat "${STATE}/secret/valkey-users/wordpress")" = "v-1-new" ]
  root="$(cat "${STATE}/secret/mariadb-root/password")"
  [ "${root}" != "root-1" ]
  [ "${#root}" -eq 32 ]
  [ "$(cat "${STATE}/deployment/valkey/restarts")" = "restarted" ]
  [[ "${output}" == *"no Deployment wordpress in wordpress: nothing to restart"* ]]
  [[ "${output}" == *"no ExternalSecret wordpress-salts in wordpress: nothing to rotate"* ]]
  [[ "${output}" == *"Rotated: wordpress users (wordpress_b now active) root valkey"* ]]
}

@test "no password appears in the output" {
  rotate
  [ "${status}" -eq 0 ]
  [[ "${output}" != *"a-1"* && "${output}" != *"b-1"* && "${output}" != *"v-1"* && "${output}" != *"root-1"* ]]
}

@test "the next run switches back to wordpress_a" {
  printf 'wordpress_b' >"${STATE}/secret/wordpress-db-active/username"
  printf 'b-1' >"${STATE}/secret/wordpress-db-active/password"
  rotate --only wordpress-users
  [ "${status}" -eq 0 ]
  [ "$(cat "${STATE}/secret/wordpress-db-active/username")" = "wordpress_a" ]
  [ "$(cat "${STATE}/secret/wordpress-db-active/password")" = "a-1-new" ]
  [ "$(cat "${STATE}/secret/mariadb-wordpress-b/password")" = "b-1-new" ]
}

@test "WordPress is restarted once it exists" {
  mkdir -p "${STATE}/deployment/wordpress"
  rotate --only wordpress-users
  [ "${status}" -eq 0 ]
  [ "$(cat "${STATE}/deployment/wordpress/restarts")" = "restarted" ]
}

@test "a refused login with the new password stops before the switch" {
  touch "${STATE}/refuse-wordpress_b"
  rotate --only wordpress-users
  [ "${status}" -eq 1 ]
  [[ "${output}" == *"wordpress_b cannot log in with its new password; wordpress_a stays active"* ]]
  [ "$(cat "${STATE}/secret/wordpress-db-active/username")" = "wordpress_a" ]
  [ "$(cat "${STATE}/secret/mariadb-wordpress-a/password")" = "a-1" ]
}

@test "sessions of the old user left stop before its password changes" {
  printf '3' >"${STATE}/sessions"
  rotate --only wordpress-users
  [ "${status}" -eq 1 ]
  [[ "${output}" == *"sessions of wordpress_a remain"* ]]
  [ "$(cat "${STATE}/secret/wordpress-db-active/username")" = "wordpress_b" ]
  [ "$(cat "${STATE}/secret/mariadb-wordpress-a/password")" = "a-1" ]
}

@test "a password External Secrets never regenerates times out" {
  touch "${STATE}/no-sync"
  rotate --only valkey
  [ "${status}" -eq 1 ]
  [[ "${output}" == *"the Secret valkey-users got no new wordpress within 10 s"* ]]
}

@test "a root password the operator did not apply is put back" {
  touch "${STATE}/refuse-root"
  # shellcheck disable=SC2016 # the stub's body expands when the stub runs, not here
  stub_script mariadb '
password="$(sed -n "s/^password=//p" "${1#--defaults-extra-file=}")"
[[ "${password}" == root-1 ]] && echo 1 || exit 1'
  rotate --only root
  [ "${status}" -eq 1 ]
  [[ "${output}" == *"the old one is back in mariadb-root"* ]]
  [ "$(cat "${STATE}/secret/mariadb-root/password")" = "root-1" ]
}

@test "--only valkey rotates only Valkey" {
  rotate --only valkey
  [ "${status}" -eq 0 ]
  [ "$(cat "${STATE}/secret/valkey-users/wordpress")" = "v-1-new" ]
  [ "$(cat "${STATE}/secret/mariadb-root/password")" = "root-1" ]
  [ ! -f "${STATE}/secret/wordpress-db-active/username" ]
}

@test "--only salts regenerates WordPress's keys and salts and restarts WordPress" {
  mkdir -p "${STATE}/secret/wordpress-salts" "${STATE}/deployment/wordpress"
  touch "${STATE}/externalsecret-wordpress-salts"
  printf 'salt-1' >"${STATE}/secret/wordpress-salts/AUTH_KEY"
  printf 'salt-2' >"${STATE}/secret/wordpress-salts/NONCE_SALT"
  rotate --only salts
  [ "${status}" -eq 0 ]
  [ "$(cat "${STATE}/secret/wordpress-salts/AUTH_KEY")" = "salt-1-new" ]
  [ "$(cat "${STATE}/secret/wordpress-salts/NONCE_SALT")" = "salt-2-new" ]
  [ "$(cat "${STATE}/deployment/wordpress/restarts")" = "restarted" ]
  [ "$(cat "${STATE}/secret/valkey-users/wordpress")" = "v-1" ]
  [[ "${output}" != *"salt-1"* ]]
  [[ "${output}" == *"Rotated: salts"* ]]
}

@test "salts External Secrets never regenerates time out" {
  mkdir -p "${STATE}/secret/wordpress-salts"
  touch "${STATE}/externalsecret-wordpress-salts" "${STATE}/no-sync"
  printf 'salt-1' >"${STATE}/secret/wordpress-salts/AUTH_KEY"
  rotate --only salts
  [ "${status}" -eq 1 ]
  [[ "${output}" == *"the Secret wordpress-salts got no new AUTH_KEY within 10 s"* ]]
}
