# Runbook: MariaDBConnectionsNearLimit

- **Alert:** `MariaDBConnectionsNearLimit`
- **Severity:** warning
- **Components:** the `MariaDB` `mariadb`, WordPress
- **Related decisions:** [ADR 1043](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1043-database-encryption/)

## Summary

A member has held more than 80% of `max_connections` (200) for 10 minutes. When the limit is reached, MariaDB refuses new connections and WordPress fails its requests. Each WordPress user is also limited to 50 connections (`maxUserConnections`).

## Symptoms

`MariaDBConnectionsNearLimit` in `#rl-onprem-alerts`; WordPress slower, or "Too many connections" errors in its log.

## Impact

Degraded, near an outage: **SEV3**, SEV2 once connections are refused.

## Checks

Commands run from the workstation with the operator's kubeconfig. First, bring the WireGuard tunnel up and confirm which cluster `kubectl` talks to:

```bash
nmcli connection up rl-onprem-vpn
ping -c 3 10.10.0.1
kubectl config current-context
```

**Expected:** `Connection successfully activated`; `3 received` from the router, `10.10.0.1`; then `admin@rl-onprem`. If the context differs, stop: the commands below would run against another cluster. Switch with `kubectl config use-context admin@rl-onprem` and run the block again.

1. **Who holds the connections:** as root on the primary, without showing the password:

    ```bash
    kubectl -n wordpress exec -it "$(kubectl -n wordpress get mariadb mariadb -o jsonpath='{.status.currentPrimary}')" -c mariadb -- \
      sh -c 'mariadb -uroot -p"${MARIADB_ROOT_PASSWORD}" -e "SELECT USER, COUNT(*) FROM information_schema.PROCESSLIST GROUP BY USER"'
    ```

2. **WordPress's replicas and traffic:** `kubectl -n wordpress get deployment wordpress` (or its Rollout) and the site's request rate in Grafana.

## Likely causes

- A traffic spike, or a crawler, multiplied by WordPress's PHP workers.
- Slow queries holding connections open ([`MariaDBSlowQueriesRising.md`](MariaDBSlowQueriesRising.md)).
- A leak after a rotation: connections of the old user that never closed.

## Fixes

- **Slow queries** (risk low): follow [`MariaDBSlowQueriesRising.md`](MariaDBSlowQueriesRising.md).

    **Expected:** once the slow queries are fixed, Check 1's counts fall, and the alert resolves.

- **A real increase in load** (risk low, Git): raise `max_connections` in the MariaDB's `myCnf` (`platform/mariadb/base/mariadb.yaml`), within the memory limit; the operator restarts the members one at a time.

    **Expected:** once both members have restarted, `kubectl -n wordpress get mariadb mariadb` shows `READY` `True` and `STATUS` `Running`, both members `Running` with every container ready, and the alert resolves.

- **Abusive traffic** (risk low): block it at Cloudflare.

    **Expected:** the site's request rate in Grafana falls, and Check 1's counts with it.

## Escalation

If connections are refused, declare a SEV2 incident.

## Related

[`MariaDBDown.md`](MariaDBDown.md).
