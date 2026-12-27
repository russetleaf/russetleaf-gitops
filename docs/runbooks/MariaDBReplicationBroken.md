# Runbook: MariaDBReplicationBroken

- **Alert:** `MariaDBReplicationBroken`
- **Severity:** warning
- **Components:** MariaDB Operator, the `MariaDB` `mariadb`'s replica
- **Related decisions:** [ADR 1043](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1043-database-encryption/)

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

## Likely causes

- Error 1236: the primary purged binary logs the replica still needed (after a long outage of the replica).
- A TLS failure: an expired or reissued certificate the replica does not trust yet.
- A conflicting write applied on the replica, which stops the SQL thread.

## Fixes

- **Error 1236 or a diverged replica** (risk medium, command): rebuild the replica from the primary. Delete the replica's claim and pod (`kubectl -n wordpress delete pvc storage-<replica> --wait=false` then `kubectl -n wordpress delete pod <replica>`); the operator sets it up again from the primary. Make sure the member being deleted is the replica (`PRIMARY` column), never the primary.
- **A certificate problem** (risk low): follow [`CertificateNotReady.md`](CertificateNotReady.md); the operator restarts the members when their certificates change.

## Escalation

If the replica cannot be rebuilt, treat it as SEV2 and take a manual backup first.

## Related

[`MariaDBDown.md`](MariaDBDown.md).
