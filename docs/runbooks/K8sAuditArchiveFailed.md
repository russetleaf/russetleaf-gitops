# Runbook: K8sAuditArchiveFailed

- **Alert:** `K8sAuditArchiveFailed`
- **Severity:** warning
- **Components:** the CronJobs `logging-k8s-audit-archive-cp01`, `-cp02` and `-cp03` (`logging-host`), the archive bucket `rl-org-k8s-audit-<suffix>` (Log Archive), the IAM user `rl-onprem-k8s-audit-archive`
- **Related decisions:** [ADR 1033](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1033-identity-and-access/); the [step 4.6 spec](https://docs.russetleaf.dev/specs/phase-1/4.6-logging/), decisions 4 and 5

## Summary

A node's archive CronJob has not succeeded for an hour, or never in its first hour. Each run uploads what the API server wrote since the last success, so nothing is lost while the node still has the files: Talos keeps ten 100 MB files, under a day on the busiest node.

## Symptoms

`K8sAuditArchiveFailed` in `#rl-security`, naming the CronJob.

## Impact

The year-long, unchangeable copy of the audit log falls behind; a gap becomes permanent once Talos deletes the oldest file. **SEV3**, **SEV2** after 12 hours.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig.

1. **The last runs, and the newest failed one's log:**

    ```bash
    kubectl -n logging-host get jobs -l app.kubernetes.io/name=logging-k8s-audit-archive --sort-by=.status.startTime
    failed="$(kubectl -n logging-host get jobs -l app.kubernetes.io/name=logging-k8s-audit-archive --sort-by=.status.startTime \
      -o jsonpath='{range .items[?(@.status.failed)]}{.metadata.name}{"\n"}{end}' | tail -n 1)"
    [ -n "${failed}" ] && kubectl -n logging-host logs "job/${failed}" --tail=30 || echo "No failed Job kept"
    unset failed
    ```

    The script names what failed: `the upload of bytes ... failed` (AWS refused it: the next line from the AWS CLI says why), `... is not installed` (the image changed), or a file error.
2. **The key:** `kubectl -n logging-host get externalsecret logging-k8s-audit-archive`: `SecretSynced` `True`.
3. **The newest objects in the archive** for each node (read-only). The AWS sign-in, when `aws sts get-caller-identity --profile rl-logs-admin` fails: `aws sso login --sso-session russetleaf` opens the AWS access portal, `https://russetleaf.awsapps.com/start`, which asks, in the order it shows them, for the IAM Identity Center user's name and then its password, both in the Bitwarden item `AWS Identity Center russetleaf - operator login`, then a touch of a YubiKey (no PIN), then, if it appears, an approval screen for a client whose name begins with `botocore-client-` (select its allow button); the profile `rl-logs-admin` is russetleaf-log-archive with the `admin` permission set.

    ```bash
    b="$(aws s3api list-buckets --profile rl-logs-admin --query "Buckets[?starts_with(Name,'rl-org-k8s-audit-')].Name" --output text)"
    for n in cp01 cp02 cp03; do
      printf 'rl-onprem-%s: ' "${n}"
      aws s3api list-objects-v2 --profile rl-logs-admin --bucket "${b}" --prefix "rl-onprem/rl-onprem-${n}/$(date -u +%Y/%m/%d)/" \
        --query 'sort_by(Contents, &LastModified)[-1].[LastModified,Key]' --output text
    done
    unset b n
    ```

    Expected: each node's newest object from today, within the last 15 minutes when its CronJob works; `None` for a node with nothing today.

## Likely causes

- The key refused: rotated or revoked (`AccessDenied`, `InvalidAccessKeyId`).
- The bucket's policy or name changed (a rebuild gives a new suffix; the CronJobs name the bucket in `platform/logging-host/base/k8s-audit-archive.yaml`).
- The node down (its CronJob is pinned to it, so it cannot run elsewhere).

## Fixes

- **The key** (risk low, reversible, command): replace it as the [credential leak runbook](https://docs.russetleaf.dev/runbooks/credential-leak/#lokis-and-the-audit-archives-keys) says; its last step syncs the Secret and runs a Job by hand. To rerun one node's CronJob by hand at any time (`cp01`, `cp02` or `cp03` in `n`):

    ```bash
    n=cp01
    j="logging-k8s-audit-archive-${n}-manual-$(date -u +%Y%m%d%H%M%S)"
    kubectl -n logging-host create job --from="cronjob/logging-k8s-audit-archive-${n}" "${j}"
    kubectl -n logging-host wait "job/${j}" --for=condition=Complete --timeout=600s
    unset n j
    ```

    Expected: the Job `created`, then `condition met`. `kubectl create job` needs a member of `russetleaf-platform-admin@russetleaf.dev`: the `operator` role may not create Jobs, since a Job's pod can take any ServiceAccount's rights and mount any Secret in its namespace (step 4.7, `platform/rbac/base/clusterroles.yaml`).
- **The bucket name** (risk low, reversible, Git): correct `--bucket` in the three CronJobs.
- **The node down:** bring it back; the run after it returns catches up.

## Escalation

Failing for over 12 hours: a gap is close; declare a SEV2 and copy the node's files by hand before Talos rotates them away, into a folder of the incident's own (the node's address: `10.10.0.11` for cp01, `.12` for cp02, `.13` for cp03). `talosctl copy` needs the `os:admin` talosconfig, from the Bitwarden item `rl-onprem - talosconfig`, which is for break-glass and change-time use only ([ADR 1033](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1033-identity-and-access/)); the day-to-day talosconfig's `os:reader` role grants only Talos's "safe" methods. Point `TALOSCONFIG` at it for this command only, and record its use in the SEV2's thread:

```bash
mkdir -p ~/incident/k8s-audit-$(date -u +%Y%m%d) && talosctl -n 10.10.0.11 copy /var/log/audit/kube ~/incident/k8s-audit-$(date -u +%Y%m%d)/
```

## Related

[`KubeAuditLogMissing.md`](KubeAuditLogMissing.md); the script, `scripts/k8s-audit-archive/archive-k8s-audit.sh`.
