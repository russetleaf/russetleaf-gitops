# Runbook: MariaDBReplicationBroken

- **Alert:** `MariaDBReplicationBroken`
- **Severity:** warning
- **Components:** MariaDB Operator, the `MariaDB` `mariadb`'s replica
- **Related decisions:** [ADR 1043](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1043-database-encryption/)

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

## Likely causes

- Error 1236: the primary purged binary logs the replica still needed (after a long outage of the replica), or the replica asks for history the primary's binary log does not hold.
- A TLS failure: an expired or reissued certificate the replica does not trust yet.
- A conflicting write applied on the replica, which stops the SQL thread.

## Fixes

- **Error 1236, or another replication error that lasts** (risk low, automatic once enabled; needs the operator's production change first): MariaDB Operator's documented [replica recovery](https://github.com/mariadb-operator/mariadb-operator/blob/main/docs/replication.md#replica-recovery): "The operator has the ability to automatically recover replicas that become unavailable and report a specific error code in the replication status", and "To perform the recovery, the operator will take a physical backup from a ready replica, restore it to the failed replica PVC, and reconfigure the replica to connect to the primary from the GTID position stored in the backup." It needs a `PhysicalBackup` template referenced in `spec.replication.replica.bootstrapFrom.physicalBackupTemplateRef` and `spec.replication.replica.recovery.enabled: true`, since recovery "is disabled by default"; `errorDurationThreshold` (default `5m`) is "the duration after which, a replica reporting an unknown error code will be considered for recovery".

    **Not yet in force:** `platform/mariadb/base/mariadb.yaml` on `main` sets neither field. The recovery, with its template `mariadb-replica-bootstrap`, is built in [pull request #65](https://github.com/russetleaf/russetleaf-gitops/pull/65) and takes effect only once the operator applies that production change. Until then, do not delete the replica's claim or pod to rebuild it: the operator's documentation deletes a replica's PVC only in a demonstration marked "Do not perform the following steps in a production environment", and a replica set up empty cannot start from a primary whose binary log lacks the earlier history. Take a manual backup and escalate (below).

    **Once it is in force,** watch the recovery with Check 1 and:

    ```bash
    kubectl -n wordpress get physicalbackups
    kubectl -n wordpress get mariadb mariadb -o jsonpath='{.status.conditions[?(@.type=="ReplicaRecovered")]}'; echo
    ```

    **Expected:** `STATUS` `Recovering replicas`, then `Running` with `READY` `True` and the same `PRIMARY` as before; the recovery's copy of the template, `mariadb-pb-recovery`, listed; the condition with `"reason":"ReplicaRecovered"`; and in Check 1, `.status.replication.replicas.<replica>` with `slaveIORunning` and `slaveSQLRunning` `true` and `lastIOErrno` and `lastSQLErrno` `0`. The documentation's way to cancel a recovery is "setting `spec.replication.replica.recovery.enabled=false`", done through a pull request so Argo CD does not put it back.

- **A certificate problem** (risk low): follow [`CertificateNotReady.md`](CertificateNotReady.md); the operator restarts the members when their certificates change.

    **Expected:** once the certificates are `READY` `True` and the members restarted, Check 1 shows both threads `true` and both error numbers `0` for the replica.

## Escalation

If the replica cannot be recovered, or the recovery is not yet in force, treat it as SEV2 under [`incident-response.md`](incident-response.md), and take a manual backup first:

```bash
kubectl -n wordpress create job --from=cronjob/wordpress-6h wordpress-6h-manual-$(date -u +%Y%m%d%H%M)
```

**Expected:** `job.batch/wordpress-6h-manual-<time> created`; then `kubectl -n wordpress get job wordpress-6h-manual-<time>` shows `COMPLETIONS` `1/1` once the dump is uploaded.

## Related

[`MariaDBDown.md`](MariaDBDown.md).
