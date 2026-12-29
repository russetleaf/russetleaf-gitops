# Runbook: MariaDBReplicationBroken

- **Alert:** `MariaDBReplicationBroken`
- **Severity:** warning
- **Components:** MariaDB Operator, the `MariaDB` `mariadb`'s replica
- **Related decisions:** [ADR 1043](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1043-database-encryption/), [ADR 1046](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1046-incident-response-and-runbook-index/)

## Summary

The replica's I/O thread (reading the primary's binary log) or SQL thread (applying it) has not run for 5 minutes. The replica falls behind and cannot be promoted, so a failure of the primary would take the database down.

## Symptoms

`MariaDBReplicationBroken` in `#rl-onprem-alerts`, naming the replica. `kubectl -n wordpress get mariadb mariadb -o jsonpath='{.status.replication}'` shows `slaveIORunning` or `slaveSQLRunning` `false` and an error.

## Impact

No redundancy: **SEV3**, raised to SEV2 if it lasts past a working day.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig.

1. **The replication status:** `kubectl -n wordpress get mariadb mariadb -o jsonpath='{.status.replication}' | jq`; `lastIOError` and `lastSQLError` give the reason.
2. **The events:** `kubectl -n wordpress get events --field-selector involvedObject.name=mariadb --sort-by=.lastTimestamp`.
3. **TLS:** replication runs over TLS with the server certificate verified; `kubectl -n wordpress get certificates` (all `READY` `True`).
4. **A recovery in progress:** `kubectl -n wordpress get mariadb mariadb` shows `STATUS` `Recovering replicas` while the operator rebuilds a replica; `kubectl -n wordpress get physicalbackups` lists the recovery's copy of the template, `mariadb-pb-recovery`, and `kubectl -n wordpress get mariadb mariadb -o jsonpath='{.status.conditions[?(@.type=="ReplicaRecovered")]}'` gains `"reason":"ReplicaRecovered"` when it has finished.

## Likely causes

- Error 1236: the replica asks for a GTID the primary's binary log does not hold. Either the primary purged binary logs the replica still needed (after a long outage of the replica), or the replica is a former primary after a failover: before `log_slave_updates=1`, a replica did not write the transactions it applied to its own binary log, so the promoted primary's log starts at its promotion (failover test, 2026-12-27).
- A TLS failure: an expired or reissued certificate the replica does not trust yet.
- A conflicting write applied on the replica, which stops the SQL thread.

## Fixes

- **Error 1236, or any other replication error lasting 5 minutes** (risk low, automatic): the operator recovers the replica itself. MariaDB Operator v26.10.2's replication documentation: "The operator has the ability to automatically recover replicas that become unavailable and report a specific error code in the replication status", and "To perform the recovery, the operator will take a physical backup from a ready replica, restore it to the failed replica PVC, and reconfigure the replica to connect to the primary from the GTID position stored in the backup." It uses the `PhysicalBackup` template `mariadb-replica-bootstrap` (`spec.replication.replica.bootstrapFrom`), which writes to `s3://rl-onprem-db-backups-9qod2kqx/mariadb-physical/`; with two members there is no other ready replica, so the backup is taken from the primary. `spec.replication.replica.recovery.enabled` is `true`, and `errorDurationThreshold: 5m` is "the duration after which, a replica reporting an unknown error code will be considered for recovery". Watch it with Checks 1, 2 and 4: the status goes `Recovering replicas`, then `Running`; the condition `ReplicaRecovered` appears; `lastIOErrno` and `lastSQLErrno` under `.status.replication.replicas` return to `0`.
- **Cancel a recovery** (risk low, change in Git): "You have the ability to cancel the recovery operation by setting `spec.replication.replica.recovery.enabled=false`." Set it in `platform/mariadb/base/mariadb.yaml` through a pull request, so Argo CD does not put it back.
- **The recovery fails** (risk medium): read the recovery's backup Job and the replica's restore init container: `kubectl -n wordpress get pods | grep -E 'pb-recovery|pb-init'` then `kubectl -n wordpress logs <pod>`. An `AccessDenied` points to the key `rl/onprem/wordpress/db-physical-backup-access-key` (the `ExternalSecret` `mariadb-physical-backup-s3` must be `SecretSynced`) or its IAM policy. Do not delete the replica's claim by hand: a replica set up empty cannot start from the promoted primary's binary log, which lacks the history before its promotion. Then escalate (below).
- **A certificate problem** (risk low): follow [`CertificateNotReady.md`](CertificateNotReady.md); the operator restarts the members when their certificates change.

## Escalation

If the automatic recovery fails or the replica stays broken past a working day, treat it as SEV2 under the [incident response runbook](incident-response.md), and take a manual backup first (`kubectl -n wordpress create job --from=cronjob/wordpress-6h wordpress-6h-manual-$(date -u +%Y%m%d%H%M)`). From step 4.7 on, that command needs a member of `russetleaf-platform-admin@russetleaf.dev`: the `operator` role may not create Jobs, since a Job's pod can take any ServiceAccount's rights and mount any Secret in its namespace (step 4.7, `platform/rbac/base/clusterroles.yaml`).

## Related

[`MariaDBDown.md`](MariaDBDown.md).
