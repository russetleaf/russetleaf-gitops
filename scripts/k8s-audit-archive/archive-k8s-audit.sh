#!/usr/bin/env bash
# shellcheck source-path=SCRIPTDIR
set -Eeuo pipefail

# archive-k8s-audit.sh
#
# Copies a control-plane node's Kubernetes API server audit log to the archive bucket
# in the Log Archive account (Phase 1 step 4.6, decision 4; ADR 1033), where Object Lock
# keeps every object for a year. It runs every 15 minutes as the CronJobs
# logging-k8s-audit-archive-cp01, -cp02 and -cp03, one pinned to each node, in the
# namespace logging-host (platform/logging-host/base/k8s-audit-archive.yaml).
#
# Talos writes the log as kube-apiserver.log in --log-dir, renames it to
# kube-apiserver-<time>.log at 100 MB and keeps ten such files. Each run uploads, from
# every one of those files, the bytes added since the last run: the ledger in
# --state-dir (on the node, so it outlives the pod) records how far each file has been
# read, keyed by its inode and a hash of its first bytes, so a renamed file is
# recognized and a new file that reuses an inode is not. Each part is compressed with
# gzip (Python's, as the AWS CLI image has no gzip) and uploaded to a new key, never
# overwriting one, with a SHA-256 checksum:
#
#   rl-onprem/<node>/<yyyy>/<mm>/<dd>/kube-apiserver-<time>-<inode>-<offset>.log.gz
#
# Concatenating a file's parts in offset order gives the file back. A failed upload
# leaves that file's ledger entry where it was, so the next run sends the same bytes
# again, and the script exits 75; the CronJob's failed Job fires K8sAuditArchiveFailed.
# The key comes from the environment (AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY, from
# the Secret logging-k8s-audit-archive) and is never printed.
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
  readonly PREFIX="rl-onprem"
  # Bytes hashed to tell files apart; a file shorter than this waits for the next run.
  readonly HEAD_BYTES=256

  # Exit codes (any other non-zero code is that of a failed command)
  readonly ERR_USAGE=64        # Invalid option or missing argument
  readonly ERR_MISSING_TOOL=69 # A required command is not installed
  readonly ERR_UPLOAD=75       # An upload failed; the next run retries it

  # Global variables
  no_color="false"
  verbose="false"
  bucket=""
  node=""
  log_dir="/var/log/audit/kube"
  state_dir="/var/lib/k8s-audit-archive"
  work_dir="${TMPDIR:-/tmp}"
  failures=0
  declare -gA ledger=()
}

########################################
# Parse script parameters
# Globals:
#   no_color, verbose, bucket, node, log_dir, state_dir, work_dir (set)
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
      --bucket | --node | --log-dir | --state-dir | --work-dir)
        if [[ $# -eq 0 || -z "$1" ]]; then
          die "${ERR_USAGE}" "${param} needs a value (see ${SCRIPT_NAME} --help)"
        fi
        case "${param}" in
          --bucket) bucket="$1" ;;
          --node) node="$1" ;;
          --log-dir) log_dir="$1" ;;
          --state-dir) state_dir="$1" ;;
          --work-dir) work_dir="$1" ;;
        esac
        shift
        ;;
      -v | --verbose)
        verbose="true"
        ;;
      *)
        die "${ERR_USAGE}" "invalid option: ${param} (see ${SCRIPT_NAME} --help)"
        ;;
    esac
  done

  if [[ -z "${bucket}" || -z "${node}" ]]; then
    die "${ERR_USAGE}" "--bucket and --node are required (see ${SCRIPT_NAME} --help)"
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
Usage: ${SCRIPT_NAME} --bucket BUCKET --node NODE [--log-dir DIR] [--state-dir DIR]
       [--work-dir DIR] [-h|--help] [-n|--no-color] [-v|--verbose]

Uploads the new part of each Kubernetes audit log file on this node to the archive
bucket, compressed, under ${PREFIX}/NODE/.

Available options:
  --bucket BUCKET   The archive bucket (rl-org-k8s-audit-<suffix>)
  --node NODE       This node's name, used in the object keys
  --log-dir DIR     Where Talos writes the audit log (default: /var/log/audit/kube)
  --state-dir DIR   Where the ledger is kept (default: /var/lib/k8s-audit-archive)
  --work-dir DIR    Where each part is compressed (default: \$TMPDIR or /tmp)
  -h|--help         Display help
  -n|--no-color     Turn off text colors (also off when NO_COLOR is set, or the
                    output is not a terminal)
  -v|--verbose      Trace every command

Exit codes:
  0    Success
  64   Invalid option or missing argument
  69   A required command is not installed
  75   An upload failed; the next run sends the same bytes again
  Any other non-zero code is that of the command that failed.
EOF
}

########################################
# Check that the commands the script needs are installed
# Arguments:
#   None
########################################
function check_tools() {
  local tool

  for tool in aws python3 stat tail head sha256sum date mv; do
    if ! command -v "${tool}" >/dev/null 2>&1; then
      die "${ERR_MISSING_TOOL}" "${tool} is not installed"
    fi
  done
}

########################################
# Read the ledger: one line per file, "<key> <bytes uploaded>"
# Globals:
#   state_dir (read), ledger (set)
# Arguments:
#   None
########################################
function read_ledger() {
  local key offset

  if [[ ! -f "${state_dir}/ledger" ]]; then
    log_warn "no ledger in ${state_dir}: every file is uploaded from its start"
    return 0
  fi
  while read -r key offset; do
    if [[ -n "${key}" && "${offset}" =~ ^[0-9]+$ ]]; then
      ledger["${key}"]="${offset}"
    fi
  done <"${state_dir}/ledger"
}

########################################
# A file's ledger key: its inode and a hash of its first bytes
# Globals:
#   HEAD_BYTES (read)
# Arguments:
#   $1 (required): The file
# Outputs:
#   Writes the key to stdout
########################################
function file_key() {
  local file="$1" inode hash

  inode="$(stat -c %i "${file}")"
  hash="$(head -c "${HEAD_BYTES}" "${file}" | sha256sum)"
  printf '%s-%s\n' "${inode}" "${hash:0:16}"
}

########################################
# Compress and upload bytes [start, end) of a file
# Globals:
#   bucket, node, work_dir, PREFIX (read)
# Arguments:
#   $1 (required): The file
#   $2 (required): First byte (0-based)
#   $3 (required): Byte after the last
#   $4 (required): The file's inode, for the object key
# Returns:
#   0 when the upload succeeded, 1 otherwise
########################################
function upload_part() {
  local file="$1" start="$2" end="$3" inode="$4" part key

  part="${work_dir}/part.log.gz"
  key="${PREFIX}/${node}/$(date -u +%Y/%m/%d)/kube-apiserver-$(date -u +%Y%m%dT%H%M%SZ)-${inode}-${start}.log.gz"
  tail -c "+$((start + 1))" "${file}" | head -c "$((end - start))" | python3 -m gzip >"${part}"
  if aws s3 cp "${part}" "s3://${bucket}/${key}" --checksum-algorithm SHA256 \
    --only-show-errors --no-progress; then
    log_ok "${file##*/}: bytes ${start}-${end} uploaded as ${key}"
    rm -f "${part}"
    return 0
  fi
  log_error "${file##*/}: the upload of bytes ${start}-${end} failed"
  rm -f "${part}"
  return 1
}

########################################
# Upload the new part of every audit log file, oldest first
# Globals:
#   log_dir, HEAD_BYTES (read), ledger, failures (set)
# Arguments:
#   None
########################################
function archive_files() {
  local file key inode size offset
  local -a files=()
  local -A seen=()

  log_step "Uploading the new parts of the audit log in ${log_dir}"
  # The rotated files sort by their time; the current file comes last.
  for file in "${log_dir}"/kube-apiserver-*.log; do
    [[ -f "${file}" ]] && files+=("${file}")
  done
  [[ -f "${log_dir}/kube-apiserver.log" ]] && files+=("${log_dir}/kube-apiserver.log")
  if [[ ${#files[@]} -eq 0 ]]; then
    log_warn "no audit log files in ${log_dir}"
    return 0
  fi

  for file in "${files[@]}"; do
    size="$(stat -c %s "${file}")"
    if ((size < HEAD_BYTES)); then
      continue
    fi
    key="$(file_key "${file}")"
    inode="${key%%-*}"
    seen["${key}"]=1
    offset="${ledger[${key}]:-0}"
    if ((size <= offset)); then
      continue
    fi
    if upload_part "${file}" "${offset}" "${size}" "${inode}"; then
      ledger["${key}"]="${size}"
    else
      failures=$((failures + 1))
    fi
  done

  # Forget the files Talos has deleted.
  for key in "${!ledger[@]}"; do
    [[ -n "${seen[${key}]:-}" ]] || unset 'ledger[${key}]'
  done
}

########################################
# Write the ledger, replacing the old one in one step
# Globals:
#   state_dir, ledger (read)
# Arguments:
#   None
########################################
function write_ledger() {
  local key

  for key in "${!ledger[@]}"; do
    printf '%s %s\n' "${key}" "${ledger[${key}]}"
  done >"${state_dir}/ledger.new"
  mv "${state_dir}/ledger.new" "${state_dir}/ledger"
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

  check_tools
  read_ledger
  archive_files
  write_ledger
  if ((failures > 0)); then
    die "${ERR_UPLOAD}" "${failures} upload(s) failed; the next run retries them"
  fi
  log_ok "The audit log is archived."
}

########################################
# Invoke main function
########################################
main "$@"
