# Runbook: SecretRotationFailed

- **Alert:** `SecretRotationFailed`
- **Severity:** warning, in `#rl-security`
- **Components:** the CronJob `secret-rotation` in `wordpress`, External Secrets, MariaDB Operator, Valkey
- **Related decisions:** [ADR 1047](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1047-in-cluster-credentials-and-rotation/), [ADR 1043](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1043-database-encryption/)

## Summary

A run of the password rotation job failed, or no run has succeeded for 100 days. The job rotates, in order, the MariaDB users `wordpress_a` and `wordpress_b`, MariaDB's root, Valkey's ACL users and WordPress's keys and salts, and stops at its first failed check ([`platform/secret-rotation/README.md`](../../platform/secret-rotation/README.md)).

## Symptoms

`SecretRotationFailed` in `#rl-security`, naming the failed Job, or saying no run succeeded for 100 days. The job posts nothing itself; a successful run shows as the notice `SecretRotationSucceeded` in `#rl-deploys`.

## Impact

The site keeps working in every case the job is designed for: it never changes the password of the user WordPress uses before the switch has worked. The risk is passwords older than the quarterly schedule allows: **SEV3**, SEV2 if the run was the response to a leak.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig.

1. **The Job's log:** `kubectl -n wordpress get jobs -l app.kubernetes.io/name=secret-rotation --sort-by=.metadata.creationTimestamp`, then `kubectl -n wordpress logs job/<failed job>`. The last `==>` heading names the part that failed, and the `error:` line the check.
2. **Which user is active:** `kubectl -n wordpress get secret wordpress-db-active -o jsonpath='{.data.username}' | base64 -d; echo`.
3. **The objects the job waits on:** `kubectl -n wordpress get mariadb mariadb`, `kubectl -n wordpress get externalsecrets`, `kubectl -n wordpress get deployment valkey`.

## Likely causes

- **"cannot log in with its new password":** MariaDB Operator did not apply the new password: the operator is down, or the Secret lost its `k8s.mariadb.com/watch` label.
- **"got no new password within":** External Secrets did not regenerate: the controller is down, or the ExternalSecret has lost `refreshPolicy: OnChange`.
- **"sessions of ... remain":** WordPress was not restarted, or something else logs in as the old user.
- **"did not apply root's new password":** the operator reverted the change; the old value is back in `mariadb-root`, and nothing else changed.
- **No run for 100 days:** the CronJob is suspended, its image cannot be pulled, or its runs were deleted.

## Fixes

- **Fix the cause, then run the job by hand** (risk low, command): `kubectl -n wordpress create job --from=cronjob/secret-rotation secret-rotation-manual-$(date -u +%Y%m%d%H%M)`, then `kubectl -n wordpress logs -f --pod-running-timeout=2m job/<name>`, which waits up to 2 minutes for the Job's pod to run. A run is safe to repeat: it always starts from the user `wordpress-db-active` names. Then delete the failed Job, which keeps the alert firing while it exists: `kubectl -n wordpress delete job <failed job>`.
- **Root logs in with neither password** (risk high): stop and treat it as SEV2. The members' agents hold the value the operator last applied; follow MariaDB Operator's root password documentation with the old and new values, and take a backup as soon as root works.

## Escalation

If the run was the response to a suspected leak and cannot complete, declare a SEV2 incident and follow the credential leak runbook (`https://docs.russetleaf.dev/runbooks/credential-leak/`).

## Related

[`ValkeyDown.md`](ValkeyDown.md), [`MariaDBDown.md`](MariaDBDown.md).
