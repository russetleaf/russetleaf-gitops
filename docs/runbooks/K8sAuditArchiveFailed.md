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

1. **The last runs:**

    ```bash
    kubectl -n logging-host get jobs -l app.kubernetes.io/name=logging-k8s-audit-archive --sort-by=.status.startTime
    kubectl -n logging-host logs job/<the latest failed job> --tail=30
    ```

    The script names what failed: `the upload of bytes ... failed` (AWS refused it: the next line from the AWS CLI says why), `... is not installed` (the image changed), or a file error.
2. **The key:** `kubectl -n logging-host get externalsecret logging-k8s-audit-archive`: `SecretSynced` `True`.
3. **The bucket and the Object Lock** (AWS access portal, Log Archive, `admin`): the newest objects under `rl-onprem/<node>/`.

## Likely causes

- The key refused: rotated or revoked (`AccessDenied`, `InvalidAccessKeyId`).
- The bucket's policy or name changed (a rebuild gives a new suffix; the CronJobs name the bucket in `platform/logging-host/base/k8s-audit-archive.yaml`).
- The node down (its CronJob is pinned to it, so it cannot run elsewhere).

## Fixes

- **The key** (risk low, reversible, command): check `rl/onprem/logging-host/k8s-audit-archive-access-key` in Secrets Manager, then `kubectl -n logging-host annotate externalsecret logging-k8s-audit-archive force-sync=$(date +%s) --overwrite`, and run the job by hand: `kubectl -n logging-host create job --from=cronjob/<cronjob> <cronjob>-manual`.
- **The bucket name** (risk low, reversible, Git): correct `--bucket` in the three CronJobs.
- **The node down:** bring it back; the run after it returns catches up.

## Escalation

Failing for over 12 hours: a gap is close; declare a SEV2 and copy the node's files by hand (`talosctl -n <node> copy /var/log/audit/kube <folder>`) before Talos rotates them away.

## Related

[`KubeAuditLogMissing.md`](KubeAuditLogMissing.md); the script, `scripts/k8s-audit-archive/archive-k8s-audit.sh`.
