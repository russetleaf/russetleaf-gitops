# Runbook: MariaDBBackupTooOld

- **Alert:** `MariaDBBackupTooOld`
- **Severity:** critical
- **Components:** MariaDB Operator, the `Backup` `wordpress-6h` and its CronJob, the backup bucket `rl-onprem-db-backups-9qod2kqx`, the IAM user `rl-onprem-db-backup`
- **Related decisions:** [ADR 1043](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1043-database-encryption/), [ADR 1010](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1010-local-storage-no-ceph/)

## Summary

The database's 6-hourly logical backup has not succeeded for more than 7 hours, so the recovery point objective of 6 hours is no longer met. Replication still covers a node failure; a deletion, corruption or the loss of the on-premises environment would lose more than 6 hours of posts and settings.

## Symptoms

`MariaDBBackupTooOld` in `#rl-critical` and `#rl-onprem-alerts`. The newest object under `mariadb/` in the backup bucket is more than 7 hours old.

## Impact

No data is lost while it lasts, but the next disaster would lose more than the objective allows: **SEV2** until a backup succeeds.

## Checks

Commands run from the workstation with the operator's kubeconfig. First, bring the WireGuard tunnel up and confirm which cluster `kubectl` talks to:

```bash
nmcli connection up rl-onprem-vpn
ping -c 3 10.10.0.1
kubectl config current-context
```

**Expected:** `Connection successfully activated`; `3 received` from the router, `10.10.0.1`; then `admin@rl-onprem`. If the context differs, stop: the commands below would run against another cluster. Switch with `kubectl config use-context admin@rl-onprem` and run the block again.

1. **The Backup and its Jobs:** `kubectl -n wordpress get backup wordpress-6h` (`COMPLETE` and `STATUS`), then `kubectl -n wordpress get cronjob wordpress-6h` and `kubectl -n wordpress get jobs --sort-by=.metadata.creationTimestamp | grep wordpress-6h`.
2. **The newest Job's log:** `kubectl -n wordpress logs job/<newest wordpress-6h job> --all-containers`. The first container runs `mariadb-dump`; the second uploads to S3. The bucket's 30-day lifecycle rule deletes old dumps, and the `Backup`'s `maxRetention` (60 days) is longer, so the Job never deletes anything; an `error removing old backup` line means a dump older than 60 days is still listed, so check the bucket's lifecycle rule (it does not fail the Job).
3. **The key's Secret:** `kubectl -n wordpress get externalsecret mariadb-backup-s3` (`SecretSynced`, `READY` `True`).
4. **The database:** `kubectl -n wordpress get mariadb mariadb` (`READY` `True`); the Backup waits for a ready MariaDB.

## Likely causes

- The MariaDB was not ready at the scheduled time (a failover or an update in progress), so the Job waited or failed.
- The dump failed: a table changed by DDL during the dump (a plugin update), or root's password changed while the Job ran.
- The upload failed: the key was replaced or revoked (`AccessDenied` or `InvalidAccessKeyId`), the External Secrets store is down, or S3 was unreachable.
- The CronJob is suspended (`schedule.suspend`).

## Fixes

- **Run a backup now** (risk low, reversible, command): `kubectl -n wordpress create job --from=cronjob/wordpress-6h wordpress-6h-manual-$(date -u +%Y%m%d%H%M)`, then follow it with `kubectl -n wordpress logs -f --pod-running-timeout=2m --all-containers job/<name>`, which waits up to 2 minutes for the Job's pod to run; the alert clears once the CronJob records a success at the next scheduled run, or at once if the manual Job is counted (kube-state-metrics reads the CronJob's own last success).

    **Expected:** `job.batch/wordpress-6h-manual-<time> created`; the log ends with the upload and no error; `kubectl -n wordpress get job wordpress-6h-manual-<time>` shows `COMPLETIONS` `1/1`.

- **A replaced or revoked key** (risk low, Git or command): check the Secrets Manager entry `rl/onprem/wordpress/db-backup-access-key`, then force a refresh with `kubectl -n wordpress annotate externalsecret mariadb-backup-s3 force-sync=$(date +%s) --overwrite`.

    **Expected:** `externalsecret.external-secrets.io/mariadb-backup-s3 annotated`; Check 3 shows `STATUS` `SecretSynced` and `READY` `True`; then run a backup now, as above.

- **A suspended schedule** (risk low, Git): set `schedule.suspend: false` in `platform/mariadb/base/backup.yaml`.

    **Expected:** once Argo CD has applied it, `kubectl -n wordpress get cronjob wordpress-6h` shows `SUSPEND` `False`, and the next scheduled run completes `1/1`.

## Escalation

If no backup can be written for 24 hours, declare an incident (SEV2), and take a manual dump to the workstation with the restore test's client as a stopgap.

## Related

[`MariaDBDown.md`](MariaDBDown.md); the restore test in [`platform/mariadb/README.md`](../../platform/mariadb/README.md).
