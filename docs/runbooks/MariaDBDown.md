# Runbook: MariaDBDown

- **Alert:** `MariaDBDown`
- **Severity:** critical
- **Components:** MariaDB Operator, the `MariaDB` `mariadb` (two members), mysqld-exporter
- **Related decisions:** [ADR 1043](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1043-database-encryption/), [ADR 1010](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1010-local-storage-no-ceph/)

## Summary

mysqld-exporter cannot query a MariaDB member, or reports no member at all, for 5 minutes. With one member down, the other serves (after a failover, if the primary was lost); with both down, or no exporter, WordPress has no database.

## Symptoms

`MariaDBDown` in `#rl-critical`, naming the member (`instance`), or with no member when nothing reports. WordPress errors ("Error establishing a database connection") if both are down.

## Impact

One member down: no redundancy, **SEV3** (SEV2 if it lasts past a working day). Both down: the site is down, **SEV1**.

## Checks

Commands run from the workstation with the operator's kubeconfig. First, bring the WireGuard tunnel up and confirm which cluster `kubectl` talks to:

```bash
nmcli connection up rl-onprem-vpn
ping -c 3 10.10.0.1
kubectl config current-context
```

**Expected:** `Connection successfully activated`; `3 received` from the router, `10.10.0.1`; then `admin@rl-onprem`. If the context differs, stop: the commands below would run against another cluster. Switch with `kubectl config use-context admin@rl-onprem` and run the block again.

1. **The MariaDB:** `kubectl -n wordpress get mariadb mariadb` (`READY`, `STATUS`, `PRIMARY`) and `kubectl -n wordpress get mariadb mariadb -o jsonpath='{.status.replication}' | jq`.
2. **The pods:** `kubectl -n wordpress get pods -l app.kubernetes.io/instance=mariadb -o wide`; a member `Pending` on a node that is down, or restarting, shows here. Then `kubectl -n wordpress describe pod <member>` and `kubectl -n wordpress logs <member> -c mariadb --tail=100`.
3. **The exporter:** `kubectl -n wordpress get deployment mariadb-metrics` and `kubectl -n wordpress logs deployment/mariadb-metrics --tail=30`.

    **Expected:** `READY` `1/1`, and no error-level lines in the log. `0/1`, or errors such as `Error pinging mysqld` or `Access denied`, mean the exporter is the failing part; if only the exporter is down, the database itself is up.

4. **The operator:** `kubectl -n mariadb-operator get pods`.

    **Expected:** every pod `Running` with all its containers ready. A failover needs the operator running, so a pod that is not ready here explains a primary that was not replaced.

5. **The nodes:** `kubectl get nodes`.

    **Expected:** the three nodes `Ready`. A node `NotReady` is the likely cause: Check 2 shows whether a member was on it.

## Likely causes

- A node is down or restarting: the member on it stops, and the operator promotes the other if it was the primary.
- The member cannot start: a full volume (`kubectl -n wordpress exec <member> -c mariadb -- df -h /var/lib/mysql`), a configuration error after a change in Git, or an expired TLS certificate.
- A restarted former primary stays read-only by design (`semiSyncBootAsReplica`) until the operator reconciles it; it is up but not writable.
- Only the exporter failed (its monitoring user's password or its certificate).

## Fixes

- **A node down** (risk low, command): bring the node back; the member rejoins as a replica. Nothing to do on the database.

    **Expected:** the node `Ready`; Check 1 shows `READY` `True`, `STATUS` `Running`, and the member under `.status.replication.replicas` with `slaveIORunning` and `slaveSQLRunning` `true`. If it shows an error instead, follow [`MariaDBReplicationBroken.md`](MariaDBReplicationBroken.md).

- **A full volume** (risk medium, Git): raise `storage.size` in `platform/mariadb/base/mariadb.yaml` if the StorageClass allows expansion, otherwise free space by purging old binary logs as the operator's replication documentation describes.

    **Expected:** the `df -h /var/lib/mysql` above shows free space; Check 2 shows both members `Running` with every container ready, and Check 1 `READY` `True`.

- **A bad change in Git** (risk low, reversible, Git): revert the pull request.

    **Expected:** once Argo CD has applied the revert, Check 2 shows both members `Running` with every container ready, and Check 1 `READY` `True`, `STATUS` `Running`.

- **Both members down with damaged data** (risk high): restore from the newest backup as the data rollback runbook (`rollback-data.md`, step 7.8) describes; the restore test in [`platform/mariadb/README.md`](../../platform/mariadb/README.md) shows the mechanics.

    **Expected:** the rollback runbook's own checks pass, and Check 1 shows `READY` `True`.

## Escalation

Both members down: declare a SEV1 incident ([`incident-response.md`](incident-response.md)).

## Related

[`MariaDBReplicationBroken.md`](MariaDBReplicationBroken.md), [`MariaDBBackupTooOld.md`](MariaDBBackupTooOld.md).
