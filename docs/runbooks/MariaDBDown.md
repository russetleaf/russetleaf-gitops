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

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig.

1. **The MariaDB:** `kubectl -n wordpress get mariadb mariadb` (`READY`, `STATUS`, `PRIMARY`) and `kubectl -n wordpress get mariadb mariadb -o jsonpath='{.status.replication}' | jq`.
2. **The pods:** `kubectl -n wordpress get pods -l app.kubernetes.io/instance=mariadb -o wide`; a member `Pending` on a node that is down, or restarting, shows here. Then `kubectl -n wordpress describe pod <member>` and `kubectl -n wordpress logs <member> -c mariadb --tail=100`.
3. **The exporter:** `kubectl -n wordpress get deployment mariadb-metrics` and its log; if only the exporter is down, the database itself is up.
4. **The operator:** `kubectl -n mariadb-operator get pods`; a failover needs it running.
5. **The nodes:** `kubectl get nodes`.

## Likely causes

- A node is down or restarting: the member on it stops, and the operator promotes the other if it was the primary.
- The member cannot start: a full volume (`kubectl -n wordpress exec <member> -c mariadb -- df -h /var/lib/mysql`), a configuration error after a change in Git, or an expired TLS certificate.
- A restarted former primary stays read-only by design (`semiSyncBootAsReplica`) until the operator reconciles it; it is up but not writable.
- Only the exporter failed (its monitoring user's password or its certificate).

## Fixes

- **A node down** (risk low, command): bring the node back; the member rejoins as a replica. Nothing to do on the database.
- **A full volume** (risk medium, Git): raise `storage.size` in `platform/mariadb/base/mariadb.yaml` if the StorageClass allows expansion, otherwise free space by purging old binary logs as the operator's replication documentation describes.
- **A bad change in Git** (risk low, reversible, Git): revert the pull request.
- **Both members down with damaged data** (risk high): restore from the newest backup as the data rollback runbook (`rollback-data.md`, step 7.8) describes; the restore test in [`platform/mariadb/README.md`](../../platform/mariadb/README.md) shows the mechanics.

## Escalation

Both members down: declare a SEV1 incident ([`incident-response.md`](incident-response.md)).

## Related

[`MariaDBReplicationBroken.md`](MariaDBReplicationBroken.md), [`MariaDBBackupTooOld.md`](MariaDBBackupTooOld.md).
