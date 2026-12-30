# Runbook: MariaDBReplicationBroken

- **Alert:** `MariaDBReplicationBroken`
- **Severity:** warning
- **Components:** MariaDB Operator, the `MariaDB` `mariadb`'s replica
- **Related decisions:** [ADR 1043](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1043-database-encryption/), [ADR 1046](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1046-incident-response-and-runbook-index/)

## Summary

The replica's I/O thread (reading the primary's binary log) or SQL thread (applying it) has not run for 5 minutes. The replica falls behind and cannot be promoted, so a failure of the primary would take the database down.

## Symptoms

`MariaDBReplicationBroken` in `#rl-onprem-alerts`, naming the replica. `kubectl -n wordpress get mariadb mariadb -o jsonpath='{.status.replication.replicas}'` shows, under the replica's name, `slaveIORunning` or `slaveSQLRunning` `false` and an error.

## Impact

No redundancy: **SEV3**, raised to SEV2 if it lasts past a working day.

## Checks

Commands run from the workstation with the operator's kubeconfig. They change nothing. First, bring the WireGuard tunnel up and confirm which cluster `kubectl` talks to:

```bash
nmcli connection up rl-onprem-vpn
ping -c 3 10.10.0.1
kubectl config current-context
```

**Expected:** `Connection successfully activated`; `3 received` from the router, `10.10.0.1`; then `admin@rl-onprem`. If the context differs, stop: the commands below would run against another cluster. Switch with `kubectl config use-context admin@rl-onprem` and run the block again.

1. **Which member is the primary, and the replication status,** before anything else:

    ```bash
    kubectl -n wordpress get mariadb mariadb
    kubectl -n wordpress get mariadb mariadb -o jsonpath='{.status.replication}' | jq
    ```

    **Expected:** `PRIMARY` names the primary (`mariadb-0` or `mariadb-1`); note it, since no fix below touches it. In the JSON, `roles` names each member `Primary` or `Replica`, and `.status.replication.replicas.<replica>` shows the broken replica with `slaveIORunning` or `slaveSQLRunning` `false`; its `lastIOErrno` and `lastIOError`, or `lastSQLErrno` and `lastSQLError`, give the reason (`1236` for the purged binary log below).

2. **The events:** `kubectl -n wordpress get events --field-selector involvedObject.name=mariadb --sort-by=.lastTimestamp`.

    **Expected:** the operator's events for `mariadb`, newest last; a replication or TLS error among them names the cause.

3. **TLS:** replication runs over TLS with the server certificate verified; `kubectl -n wordpress get certificates`.

    **Expected:** every certificate `READY` `True`. A certificate that is not ready points to the TLS cause below.

4. **A recovery in progress:**

    ```bash
    kubectl -n wordpress get physicalbackups
    kubectl -n wordpress get mariadb mariadb -o jsonpath='{.status.conditions[?(@.type=="ReplicaRecovered")]}'; echo
    ```

    **Expected:** while the operator rebuilds a replica, Check 1 shows `STATUS` `Recovering replicas`, and the list holds the recovery's copy of the template, `mariadb-pb-recovery`, beside `mariadb-replica-bootstrap` (`Suspended`); the condition gains `"reason":"ReplicaRecovered"` when it has finished.

## Likely causes

- Error 1236: the replica asks for a GTID the primary's binary log does not hold. Either the primary purged binary logs the replica still needed (after a long outage of the replica), or the replica is a former primary after a failover: before `log_slave_updates=1`, a replica did not write the transactions it applied to its own binary log, so the promoted primary's log starts at its promotion (failover test, 2026-12-27).
- A TLS failure: an expired or reissued certificate the replica does not trust yet.
- A conflicting write applied on the replica, which stops the SQL thread.

## Fixes

- **Error 1236, or any other replication error lasting 5 minutes** (risk low, automatic): the operator recovers the replica itself. MariaDB Operator v26.10.2's [replication documentation](https://github.com/mariadb-operator/mariadb-operator/blob/v26.10.2/docs/replication.md): "The operator has the ability to automatically recover replicas that become unavailable and report a specific error code in the replication status", and "To perform the recovery, the operator will take a physical backup from a ready replica, restore it to the failed replica PVC, and reconfigure the replica to connect to the primary from the GTID position stored in the backup." It uses the `PhysicalBackup` template `mariadb-replica-bootstrap` (`spec.replication.replica.bootstrapFrom.physicalBackupTemplateRef`), which writes to `s3://rl-onprem-db-backups-9qod2kqx/mariadb-physical/`; with two members there is no other ready replica, so the backup is taken from the primary. `spec.replication.replica.recovery.enabled` is `true`, and `errorDurationThreshold: 5m` is "the duration after which, a replica reporting an unknown error code will be considered for recovery". Watch it with Checks 1, 2 and 4.

    **Expected:** `STATUS` `Recovering replicas`, then `Running` with `READY` `True` and the same `PRIMARY` as before; the condition `ReplicaRecovered` appears; in Check 1, `.status.replication.replicas.<replica>` shows `slaveIORunning` and `slaveSQLRunning` `true` and `lastIOErrno` and `lastSQLErrno` `0`, and the alert resolves.

- **Cancel a recovery** (risk low, change in Git): "You have the ability to cancel the recovery operation by setting `spec.replication.replica.recovery.enabled=false`." Set it in `platform/mariadb/base/mariadb.yaml` through a pull request, so Argo CD does not put it back.

    **Expected:** once Argo CD has applied it, Check 1 no longer shows `Recovering replicas`, and `kubectl -n wordpress get mariadb mariadb -o jsonpath='{.spec.replication.replica.recovery.enabled}'; echo` prints `false`.

- **The recovery fails** (risk medium): read the recovery's backup Job and the replica's restore init container: `kubectl -n wordpress get pods | grep -E 'pb-recovery|pb-init'` then `kubectl -n wordpress logs <pod>`. An `AccessDenied` points to the key `rl/onprem/wordpress/db-physical-backup-access-key` (the `ExternalSecret` `mariadb-physical-backup-s3` must be `SecretSynced`) or its IAM policy. Do not delete the replica's claim by hand: the operator's documentation deletes a replica's PVC only in a demonstration marked "Do not perform the following steps in a production environment", and a replica set up empty cannot start from the promoted primary's binary log, which lacks the history before its promotion. Then escalate (below).

    **Expected:** the pods' logs name the failing step; `kubectl -n wordpress get externalsecret mariadb-physical-backup-s3` shows `STATUS` `SecretSynced` and `READY` `True` once the key is fixed, and the next recovery attempt meets the Expected of the first fix.

- **A certificate problem** (risk low): follow [`CertificateNotReady.md`](CertificateNotReady.md); the operator restarts the members when their certificates change.

    **Expected:** once the certificates are `READY` `True` and the members restarted, Check 1 shows both threads `true` and both error numbers `0` for the replica.

## Escalation

If the automatic recovery fails or the replica stays broken past a working day, treat it as SEV2 under the [incident response runbook](incident-response.md), and take a manual backup first:

```bash
kubectl -n wordpress create job --from=cronjob/wordpress-6h wordpress-6h-manual-$(date -u +%Y%m%d%H%M)
```

**Expected:** `job.batch/wordpress-6h-manual-<time> created`; then `kubectl -n wordpress get job wordpress-6h-manual-<time>` shows `COMPLETIONS` `1/1` once the dump is uploaded.

From step 4.7 on, that command needs a member of `russetleaf-platform-admin@russetleaf.dev`: the `operator` role may not create Jobs, since a Job's pod can take any ServiceAccount's rights and mount any Secret in its namespace (step 4.7, `platform/rbac/base/clusterroles.yaml`).

## Related

[`MariaDBDown.md`](MariaDBDown.md).
